"""화자 분리 결과를 전사에 붙이고, 이름·수정을 AI 결과와 따로 저장"""

from dataclasses import dataclass, field
from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import library, transcripts
from app.api.audio import clean_participants
from app.db.base import Base, get_db
from app.db.models import AudioFile, Transcript, TranscriptEdit, TranscriptSegment
from app.utils.speakers import assign_speakers, relabel_by_first_turn


@dataclass
class Seg:
    start: float
    end: float
    words: list = field(default_factory=list)


def w(start, end):
    return {"word": "x", "start": start, "end": end, "probability": 0.9}


def test_relabel_by_first_turn():
    turns = relabel_by_first_turn([(5.0, 6.0, "SPEAKER_00"), (0.0, 2.0, "SPEAKER_01"), (3.0, 4.0, "SPEAKER_00")])
    assert turns == [(5.0, 6.0, "SPEAKER_01"), (0.0, 2.0, "SPEAKER_00"), (3.0, 4.0, "SPEAKER_01")]


def test_assign_by_word_duration_and_mark_words():
    turns = [(0.0, 2.0, "SPEAKER_00"), (2.0, 5.0, "SPEAKER_01")]
    mixed = Seg(1.0, 4.5, [w(1.0, 1.5), w(2.5, 4.5)])  # 0.5초 vs 2초 → 두 번째 화자
    silent = Seg(6.0, 7.0, [w(6.0, 7.0)])  # 어떤 화자와도 안 겹침
    no_words = Seg(0.2, 1.0)
    assert assign_speakers([mixed, silent, no_words], turns) == ["SPEAKER_01", None, "SPEAKER_00"]
    assert [x["speaker"] for x in mixed.words] == ["SPEAKER_00", "SPEAKER_01"]
    assert silent.words[0]["speaker"] is None


def test_clean_participants():
    assert clean_participants([" 가  나 ", "", "다", "가 나", "x" * 80]) == ["가 나", "다", "x" * 50]


@pytest.mark.asyncio
async def test_speaker_names_and_segment_fix_keep_ai_result(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    (tmp_path / "a.wav").write_bytes(b"x")
    async with maker() as s:
        s.add(AudioFile(id="f", project_id="p", filename="a.wav", original_path=str(tmp_path / "a.wav"),
                        duration=10.0, format="wav", size_bytes=1))
        s.add(Transcript(id="t", audio_file_id="f", model_name="m", model_version="v", language="ko",
                         processing_time=1.0, created_at=datetime(2026, 12, 19), diarization_enabled=True,
                         participants=["가", "나"], num_speakers=2,
                         decode_options={"diarization": {"engine": "sherpa-onnx", "found_speakers": 2}}))
        s.add(TranscriptSegment(id="s0", transcript_id="t", start_time=0, end_time=1, original_text="네",
                                segment_index=0, speaker="SPEAKER_00",
                                words=[{"word": "네", "start": 0, "end": 1, "probability": 0.9, "speaker": "SPEAKER_00"}]))
        await s.commit()

    app = FastAPI()
    app.include_router(transcripts.router, prefix="/t")
    app.include_router(library.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        r = await c.put("/t/t/speakers", json={"names": {"SPEAKER_00": " 나 ", "SPEAKER_01": "가"}})
        assert r.json()["speaker_names"] == {"SPEAKER_00": "나", "SPEAKER_01": "가"}
        r = await c.put("/t/t/speakers", json={"names": {"SPEAKER_01": ""}})
        assert r.json()["speaker_names"] == {"SPEAKER_00": "나"}
        assert (await c.put("/t/t/speakers", json={"names": {"홍길동": "x"}})).status_code == 422

        r = (await c.put("/t/segments/s0/speaker", json={"speaker": "SPEAKER_01"})).json()
        assert r == {"segment_id": "s0", "speaker": "SPEAKER_00", "edited_speaker": "SPEAKER_01"}
        r = (await c.put("/t/segments/s0/speaker", json={"speaker": "SPEAKER_00"})).json()
        assert r["edited_speaker"] is None  # AI 결과와 같으면 수정 없음

        res = (await c.get("/t/t/result")).json()
        assert res["diarization"] == {"enabled": True, "found_speakers": 2, "num_speakers_requested": 2,
                                      "participants": ["가", "나"], "participants_ordered": False, "speaker_names": {"SPEAKER_00": "나"},
                                      "processing_time": None, "error": None}
        assert res["segments"][0]["speaker"] == "SPEAKER_00"
        assert res["segments"][0]["words"][0]["speaker"] == "SPEAKER_00"
        st = (await c.get("/t/t/settings")).json()
        assert st["enable_diarization"] and st["num_speakers"] == 2 and st["participants"] == ["가", "나"]

    async with maker() as s:
        from sqlalchemy import select
        kinds = [e.edit_type for e in (await s.execute(select(TranscriptEdit))).scalars()]
        assert kinds == ["speaker"] * 4
    await engine.dispose()
