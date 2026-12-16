"""검수 흐름: 듣고 확인하기, 말 없음, 빠진 말 추가, 수정본을 정답으로"""

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import transcripts
from app.db.base import Base, get_db
from app.db.models import AudioFile, ReferenceText, Transcript, TranscriptEdit, TranscriptSegment
from app.evaluation.metrics import clean_reference, normalize_for_cer
from app.utils.review import reference_from_review, silent_gaps


def test_silent_gaps_cover_head_middle_tail():
    gaps = silent_gaps([(2.0, 3.0), (3.5, 5.0), (9.0, 10.0)], 12.0)
    assert gaps == [(-1, 0.0, 2.0), (1, 5.0, 9.0), (2, 10.0, 12.0)]


def test_silent_gaps_ignore_overlap_and_empty_transcript():
    assert silent_gaps([(0.0, 8.0), (1.0, 2.0), (8.5, 9.0)], 9.2) == []
    assert silent_gaps([], 5.0) == [(-1, 0.0, 5.0)]


def test_reference_is_time_ordered_and_keeps_clock_times():
    text = reference_from_review([(5.0, "오후 3:30에 봅시다"), (9.0, ""), (2.0, "네")])
    assert text == "네\n오후 3 30에 봅시다"
    assert normalize_for_cer(clean_reference(text)) == "네오후330에봅시다"


@pytest.mark.asyncio
async def test_review_flow(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    async with maker() as s:
        s.add(AudioFile(id="f", project_id="p", filename="a.wav", original_path="a.wav",
                        duration=10.0, format="wav", size_bytes=1))
        s.add(Transcript(id="t", audio_file_id="f", model_name="m", model_version="v",
                         language="ko", processing_time=1.0))
        for i, (a, b, text) in enumerate([(0.0, 2.0, "오늘은 날씨가 조타"), (2.2, 4.0, "감사합니다"), (8.0, 10.0, "내일 봅시다")]):
            s.add(TranscriptSegment(id=f"s{i}", transcript_id="t", start_time=a, end_time=b,
                                    original_text=text, segment_index=i))
        await s.commit()

    app = FastAPI()
    app.include_router(transcripts.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        st = (await c.get("/t/t/review")).json()
        assert (st["done"], st["total"], st["complete"]) == (0, 4, False)
        assert [g["after_index"] for g in st["gaps"]] == [1]

        # 수정하면 확인함으로 표시, 빈 수정은 거절, '말 없음'은 허용
        assert (await c.patch("/t/segments/s0", json={"edited_text": "오늘은 날씨가 좋다"})).status_code == 200
        assert (await c.patch("/t/segments/s1", json={"edited_text": " "})).status_code == 422
        r = (await c.patch("/t/segments/s1", json={"no_speech": True})).json()
        assert r["is_edited"] and r["edited_text"] == "" and r["original_text"] == "감사합니다"
        st = (await c.put("/t/segments/s2/reviewed", json={"reviewed": True})).json()
        assert st["done"] == 3

        # 빈 곳을 듣기 전에는 정답으로 만들 수 없다
        assert (await c.post("/t/t/reference", json={})).status_code == 409
        assert (await c.post("/t/t/utterances", json={"start": 5, "end": 5, "text": "네"})).status_code == 422
        assert (await c.post("/t/t/utterances", json={"start": 9, "end": 20, "text": "네"})).status_code == 422
        st = (await c.post("/t/t/utterances", json={"start": 5, "end": 5.5, "text": "네"})).json()
        st = (await c.post("/t/t/utterances", json={"start": 6, "end": 6.5, "text": "잘못 넣음"})).json()
        st = (await c.delete(f"/t/utterances/{st['added'][1]['id']}")).json()
        assert [u["text"] for u in st["added"]] == ["네"]
        assert (await c.put("/t/t/gaps/0/reviewed", json={"reviewed": True})).status_code == 404
        st = (await c.put("/t/t/gaps/1/reviewed", json={"reviewed": True})).json()
        assert st["complete"] and not st["has_reference"]

        st = (await c.post("/t/t/reference", json={})).json()
        assert st["reference_from_this"]
        async with maker() as s:
            ref = await s.get(ReferenceText, "f")
            assert ref.text == "오늘은 날씨가 좋다\n네\n내일 봅시다"
            ref.text, ref.source_transcript_id = "따로 받아 적은 정답", None
            await s.commit()

        # 이미 있는 정답은 확인 없이 덮어쓰지 않고, 덮어쓰면 이전 텍스트를 이력에 남긴다
        assert (await c.post("/t/t/reference", json={})).status_code == 409
        assert (await c.post("/t/t/reference", json={"overwrite": True})).status_code == 200
        async with maker() as s:
            log = (await s.execute(select(TranscriptEdit).where(TranscriptEdit.edit_type == "reference"))).scalar_one()
            assert log.original_text == "따로 받아 적은 정답"
            seg = await s.get(TranscriptSegment, "s1")
            assert seg.original_text == "감사합니다"  # AI 원문 불변

        st = (await c.put("/t/segments/s2/reviewed", json={"reviewed": False})).json()
        assert not st["complete"]
    await engine.dispose()
