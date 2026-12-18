"""프로젝트 만들기·이름 바꾸기·지우기, 녹음 옮기기 (audio_files는 고치지 않음)"""

from datetime import datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import library, projects
from app.db.base import Base, get_db
from app.db.models import AudioFile, ProjectMove, Transcript


@pytest_asyncio.fixture
async def setup(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    app = FastAPI()
    app.include_router(projects.router, prefix="/p")
    app.include_router(library.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as client:
        yield client, maker
    await engine.dispose()


async def _add_file(maker, file_id: str, project_id: str) -> None:
    async with maker() as s:
        s.add(AudioFile(id=file_id, project_id=project_id, filename=f"{file_id}.wav",
                        original_path=f"/nowhere/{file_id}.wav", duration=1.0, format="wav", size_bytes=1))
        s.add(Transcript(id=f"t-{file_id}", audio_file_id=file_id, model_name="m", model_version="v",
                         language="ko", processing_time=1.0, created_at=datetime(2026, 12, 19)))
        await s.commit()


@pytest.mark.asyncio
async def test_default_project_is_created_and_protected(setup):
    c, _ = setup
    (default,) = (await c.get("/p/")).json()
    assert default["is_default"] and default["file_count"] == 0

    assert (await c.patch(f"/p/{default['id']}", json={"name": "다른 이름"})).status_code == 409
    assert (await c.delete(f"/p/{default['id']}")).status_code == 409
    assert (await c.post("/p/", json={"name": "Default Project"})).status_code == 409


@pytest.mark.asyncio
async def test_create_rename_and_unique_names(setup):
    c, _ = setup
    created = await c.post("/p/", json={"name": "  3월 팀 회의  "})
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "3월 팀 회의" and not project["is_default"]

    assert (await c.post("/p/", json={"name": "3월 팀 회의"})).status_code == 409
    assert (await c.post("/p/", json={"name": "   "})).status_code == 422

    other = (await c.post("/p/", json={"name": "다른 건"})).json()
    assert (await c.patch(f"/p/{other['id']}", json={"name": "3월 팀 회의"})).status_code == 409
    renamed = (await c.patch(f"/p/{project['id']}", json={"name": "3월 팀 회의(수정)"})).json()
    assert renamed["name"] == "3월 팀 회의(수정)"

    names = [p["name"] for p in (await c.get("/p/")).json()]
    assert names[0] == "Default Project" and set(names[1:]) == {"3월 팀 회의(수정)", "다른 건"}


@pytest.mark.asyncio
async def test_move_keeps_audio_file_and_records_history(setup):
    c, maker = setup
    default = (await c.get("/p/")).json()[0]
    target = (await c.post("/p/", json={"name": "3월 팀 회의"})).json()
    await _add_file(maker, "f1", default["id"])

    moved = (await c.put(f"/p/{target['id']}/files/f1")).json()
    assert moved == {"file_id": "f1", "from_project_id": default["id"], "project_id": target["id"], "moved": True}
    again = (await c.put(f"/p/{target['id']}/files/f1")).json()
    assert again["moved"] is False  # 같은 곳으로는 기록하지 않음

    counts = {p["name"]: p["file_count"] for p in (await c.get("/p/")).json()}
    assert counts == {"Default Project": 0, "3월 팀 회의": 1}

    (row,) = (await c.get("/t")).json()
    assert row["project_id"] == target["id"] and row["project_name"] == "3월 팀 회의"

    # 되돌려 옮기면 기록이 하나 더 쌓이고, 업로드한 프로젝트(audio_files)는 그대로
    await c.put(f"/p/{default['id']}/files/f1")
    async with maker() as s:
        audio = await s.get(AudioFile, "f1")
        moves = (await s.execute(select(ProjectMove).order_by(ProjectMove.moved_at))).scalars().all()
    assert audio.project_id == default["id"]
    assert [(m.from_project_id, m.to_project_id) for m in moves] == [
        (default["id"], target["id"]), (target["id"], default["id"]),
    ]
    assert (await c.get("/t")).json()[0]["project_id"] == default["id"]


@pytest.mark.asyncio
async def test_delete_only_empty_projects(setup):
    c, maker = setup
    target = (await c.post("/p/", json={"name": "3월 팀 회의"})).json()
    await _add_file(maker, "f1", target["id"])

    assert (await c.delete(f"/p/{target['id']}")).status_code == 409
    default = (await c.get("/p/")).json()[0]
    await c.put(f"/p/{default['id']}/files/f1")
    assert (await c.delete(f"/p/{target['id']}")).status_code == 200
    assert (await c.get(f"/p/{target['id']}")).status_code == 404
    assert (await c.put(f"/p/{target['id']}/files/f1")).status_code == 404


@pytest.mark.asyncio
async def test_move_unknown_file(setup):
    c, _ = setup
    target = (await c.post("/p/", json={"name": "3월 팀 회의"})).json()
    assert (await c.put(f"/p/{target['id']}/files/none")).status_code == 404
