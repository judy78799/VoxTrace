"""같은 파일을 다시 올리면 새로 저장하지 않고 기존 녹음을 쓴다 (SHA-256, 2026-12-23)"""

import hashlib
import os
from datetime import datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import audio as audio_api
from app.core.config import settings
from app.db.base import Base, get_db
from app.db.init_db import _backfill_audio_hashes
from app.db.models import AudioFile, Project, ProjectMove

META = {"duration": 1.0, "sample_rate": 16000, "channels": 1, "format": "wav"}


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(audio_api, "extract_metadata_ffmpeg", lambda path: META)
    async with maker() as s:
        s.add(Project(id="p1", name="첫 프로젝트"))
        s.add(Project(id="p2", name="둘째 프로젝트"))
        await s.commit()

    app = FastAPI()
    app.include_router(audio_api.router, prefix="/a")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        c.maker, c.tmp = maker, tmp_path
        yield c
    await engine.dispose()


async def upload(c, content: bytes, name: str, project: str = "p1"):
    r = await c.post("/a/upload", files={"file": (name, content, "audio/wav")}, data={"project_id": project})
    assert r.status_code == 200, r.text
    return r.json()


async def count_files(c) -> int:
    async with c.maker() as s:
        return (await s.execute(select(func.count()).select_from(AudioFile))).scalar_one()


@pytest.mark.asyncio
async def test_same_content_reuses_first_recording(client):
    first = await upload(client, b"RIFF-same", "회의.wav")
    assert first["duplicate"] is False and first["sha256"] == hashlib.sha256(b"RIFF-same").hexdigest()

    again = await upload(client, b"RIFF-same", "회의 사본.wav")
    assert again["file_id"] == first["file_id"] and again["duplicate"] is True
    assert (again["filename"], again["uploaded_filename"]) == ("회의.wav", "회의 사본.wav")
    assert await count_files(client) == 1
    assert len(list((client.tmp / "uploads").iterdir())) == 1  # 원본을 한 벌 더 저장하지 않음

    other = await upload(client, b"RIFF-other", "회의.wav")
    assert other["file_id"] != first["file_id"] and other["duplicate"] is False


@pytest.mark.asyncio
async def test_duplicate_reports_current_project_without_moving(client):
    first = await upload(client, b"x", "a.wav", project="p1")
    async with client.maker() as s:
        s.add(ProjectMove(id="m", audio_file_id=first["file_id"], from_project_id="p1", to_project_id="p2",
                          moved_at=datetime(2026, 12, 23)))
        await s.commit()
    again = await upload(client, b"x", "a.wav", project="p1")
    assert (again["project_id"], again["project_name"]) == ("p2", "둘째 프로젝트")
    async with client.maker() as s:
        assert len((await s.execute(select(ProjectMove))).scalars().all()) == 1  # 옮기지 않음


@pytest.mark.asyncio
async def test_missing_original_is_not_reused(client):
    first = await upload(client, b"gone", "a.wav")
    async with client.maker() as s:
        path = (await s.get(AudioFile, first["file_id"])).original_path
    os.remove(path)
    again = await upload(client, b"gone", "a.wav")
    assert again["file_id"] != first["file_id"] and again["duplicate"] is False


@pytest.mark.asyncio
async def test_backfill_hashes_existing_files_and_marks_source(client):
    (client.tmp / "old.wav").write_bytes(b"old")
    async with client.maker() as s:
        for fid, path in [("old", client.tmp / "old.wav"), ("lost", client.tmp / "nope.wav")]:
            s.add(AudioFile(id=fid, project_id="p1", filename=f"{fid}.wav", original_path=str(path),
                            format="wav", size_bytes=3, uploaded_at=datetime(2026, 11, 1)))
        await s.commit()
        assert await s.run_sync(lambda ss: _backfill_audio_hashes(ss.connection())) == 1
        await s.commit()
        old, lost = await s.get(AudioFile, "old"), await s.get(AudioFile, "lost")
    assert (old.sha256, old.sha256_source) == (hashlib.sha256(b"old").hexdigest(), "backfill")
    assert lost.sha256 is None  # 원본이 없으면 비워 둔다
    # 나중에 채운 해시로도 같은 파일을 알아본다
    again = await upload(client, b"old", "old copy.wav")
    assert again["file_id"] == "old" and again["duplicate"] is True
