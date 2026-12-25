"""저장된 전사 목록과 다시 열기"""

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from datetime import datetime

from app.api import library, transcripts
from app.db.base import Base, get_db
from app.db.models import AudioFile, ReferenceText, Transcript, TranscriptSegment


@pytest.mark.asyncio
async def test_list_and_reopen(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    (tmp_path / "a.wav").write_bytes(b"x")
    words = [{"word": "안녕", "start": 0.0, "end": 1.0, "probability": 0.5},
             {"word": " 하세요", "start": 1.0, "end": 2.0, "probability": 0.9}]
    async with maker() as s:
        s.add(AudioFile(id="f", project_id="p", filename="a.wav", original_path=str(tmp_path / "a.wav"),
                        duration=10.0, format="wav", size_bytes=1))
        s.add(AudioFile(id="gone", project_id="p", filename="b.wav", original_path=str(tmp_path / "b.wav"),
                        duration=2.0, format="wav", size_bytes=1))
        s.add(ReferenceText(audio_file_id="f", text="홍길동: 안녕하세요"))
        s.add(Transcript(id="new", audio_file_id="f", model_name="mlx-whisper", model_version="v", language="ko",
                         processing_time=1.0, created_at=datetime(2026, 12, 16),
                         decode_options={"chunk_count": 3, "vad": {"threshold": 0.2}, "vad_speech_s": 4.0}))
        s.add(Transcript(id="old", audio_file_id="gone", model_name="mlx-whisper", model_version="v", language="ko",
                         processing_time=1.0, created_at=datetime(2026, 11, 1)))
        s.add(TranscriptSegment(id="s0", transcript_id="new", start_time=0.0, end_time=2.0, words=words,
                                original_text="안녕 하세오", segment_index=0))
        s.add(TranscriptSegment(id="s1", transcript_id="new", start_time=2.0, end_time=3.0, words=None,
                                original_text="감사합니다", segment_index=1))
        s.add(TranscriptSegment(id="o0", transcript_id="old", start_time=0.0, end_time=2.0, words=None,
                                original_text="네", segment_index=0))
        await s.commit()

    app = FastAPI()
    app.include_router(transcripts.router, prefix="/t")
    app.include_router(library.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        await c.patch("/t/segments/s0", json={"edited_text": "안녕하세요"})
        await c.patch("/t/segments/s1", json={"no_speech": True})

        new, old = (await c.get("/t")).json()
        assert new["transcript_id"] == "new" and old["transcript_id"] == "old"
        assert (new["review_done"], new["review_total"], new["edited_count"]) == (2, 3, 2)  # 3초 이후가 빈 곳
        assert new["cer"] == pytest.approx(6 / 5)  # AI 원문 기준: 치환 1 + 삽입 5
        assert new["has_word_confidence"] and new["audio_available"]
        assert old["cer"] is None and not old["has_word_confidence"] and not old["audio_available"]

        r = (await c.get("/t/new/result")).json()
        assert [s["edited_text"] for s in r["segments"]] == ["안녕하세요", ""]
        assert r["segments"][0]["text"] == "안녕 하세오"
        assert r["segments"][0]["word_confidence"] == pytest.approx(0.7)
        assert r["vad_analysis"]["enabled"] and r["vad_analysis"]["processed_duration"] == 4.0
        assert r["initial_prompt_used"] is False

        # 예전 전사: 남아 있지 않은 값은 지어내지 않는다
        r = (await c.get("/t/old/result")).json()
        assert r["segments"][0]["confidence"] is None and r["segments"][0]["edited_text"] is None
        assert r["vad_analysis"] is None and r["initial_prompt_used"] is None and not r["audio_available"]
        assert (await c.get("/t/none/result")).status_code == 404
    await engine.dispose()


@pytest.mark.asyncio
async def test_runs_compare_against_the_same_reference(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    async with maker() as s:
        s.add(AudioFile(id="f", project_id="p", filename="a.wav", original_path=str(tmp_path / "a.wav"),
                        duration=10.0, format="wav", size_bytes=1))
        s.add(ReferenceText(audio_file_id="f", text="홍길동: 안녕하세요 네 반갑습니다"))
        s.add(Transcript(id="base", audio_file_id="f", model_name="mlx-whisper", model_version="v", language="ko",
                         processing_time=3.0, created_at=datetime(2026, 12, 16), initial_prompt="회의",
                         decode_options={"hallucination_silence_threshold": 2.0, "vad": {"threshold": 0.2}}))
        s.add(Transcript(id="exp", audio_file_id="f", model_name="mlx-whisper", model_version="v", language="ko",
                         processing_time=2.0, created_at=datetime(2026, 12, 17),
                         decode_options={"hallucination_silence_threshold": 1.0, "vad": None}))
        s.add(Transcript(id="old", audio_file_id="f", model_name="mlx-whisper", model_version="v", language="ko",
                         processing_time=1.0, created_at=datetime(2026, 11, 1)))
        for tid, texts in {"base": ["안녕하세요", "반갑습니다"], "exp": ["안녕하세요 네 반갑습니다"], "old": []}.items():
            for i, text in enumerate(texts):
                s.add(TranscriptSegment(id=f"{tid}{i}", transcript_id=tid, start_time=i, end_time=i + 0.5,
                                        original_text=text, segment_index=i))
        await s.commit()

    app = FastAPI()
    app.include_router(library.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        st = (await c.get("/t/base/settings")).json()
        assert st == {"known": True, "enable_vad": True, "vad_threshold": 0.2, "hallucination_silence_threshold": 2.0,
                      "enable_enhancement": False, "enhancement_method": None, "initial_prompt": "회의",
                      "enable_diarization": False, "num_speakers": None, "participants": [],
                      "participants_ordered": False}
        st = (await c.get("/t/old/settings")).json()
        assert st["known"] is False and st["enable_vad"] is None

        old, base, exp = (await c.get("/t/exp/runs")).json()  # 오래된 순
        assert [old["transcript_id"], base["transcript_id"], exp["transcript_id"]] == ["old", "base", "exp"]
        assert base["deletions"] == 1 and base["missed_chars"] == 1  # "네"가 구간 사이에서 빠짐
        assert exp["cer"] == 0 and exp["settings"]["enable_vad"] is False
        assert old["cer"] == 1.0 and old["segment_count"] == 0
        assert (await c.get("/t/none/runs")).status_code == 404
    await engine.dispose()


@pytest.mark.asyncio
async def test_participants_ordered_round_trip(tmp_path):
    """'말한 순서로 적었음' 표시가 다시 전사 설정과 화자 정보로 그대로 돌아온다"""
    from app.api.audio import diarization_info

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    t = Transcript(id="t", audio_file_id="f", model_name="m", model_version="v", language="ko",
                   processing_time=1.0, created_at=datetime(2026, 12, 25),
                   participants=["대표", "박민영"], participants_ordered=True, num_speakers=2,
                   decode_options={"diarization": {"found_speakers": 2}})
    async with maker() as s:
        s.add(t)
        await s.commit()

    info = diarization_info(t)
    assert info.participants == ["대표", "박민영"] and info.participants_ordered
    assert info.speaker_names == {}  # 순서를 알려 줘도 이름을 자동으로 붙이지 않는다

    app = FastAPI()
    app.include_router(library.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        settings = (await c.get("/t/t/settings")).json()
    assert settings["participants"] == ["대표", "박민영"] and settings["participants_ordered"] is True
    await engine.dispose()
