"""편집 기록 조회, 여러 구간 한꺼번에 고치기, 내보내기 (Phase 1 더미 대체, 2026-12-23)"""

import json
from datetime import datetime
from urllib.parse import unquote

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import transcripts
from app.db.base import Base, get_db
from app.db.init_db import _backfill_edit_transcripts
from app.db.models import AddedUtterance, AudioFile, Transcript, TranscriptEdit, TranscriptSegment
from app.utils import export as ex

W = [{"word": "네", "start": 0, "end": 1, "probability": 0.8}, {"word": "요", "start": 1, "end": 2, "probability": 0.6}]


@pytest_asyncio.fixture
async def client(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as s:
            yield s

    async with maker() as s:
        s.add(AudioFile(id="f", project_id="p", filename="회의 녹음.m4a", original_path=str(tmp_path / "a"),
                        duration=10.0, format="m4a", size_bytes=1))
        s.add(Transcript(id="t", audio_file_id="f", model_name="whisper", model_version="large-v3-turbo",
                         language="ko", processing_time=1.0, created_at=datetime(2026, 12, 19, 10, 0),
                         speaker_names={"SPEAKER_00": "홍길동"}))
        s.add(TranscriptSegment(id="s0", transcript_id="t", start_time=0, end_time=2, original_text="네요",
                                segment_index=0, speaker="SPEAKER_00", words=W))
        s.add(TranscriptSegment(id="s1", transcript_id="t", start_time=2, end_time=4, original_text="a<b>",
                                segment_index=1, speaker="SPEAKER_01"))
        s.add(TranscriptSegment(id="s2", transcript_id="t", start_time=4, end_time=6, original_text="지어낸 말",
                                segment_index=2, speaker="SPEAKER_00"))
        await s.commit()

    app = FastAPI()
    app.include_router(transcripts.router, prefix="/t")
    app.dependency_overrides[get_db] = override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as c:
        c.maker = maker
        yield c
    await engine.dispose()


@pytest.mark.asyncio
async def test_history_lists_real_edits_including_deleted_utterance(client):
    await client.patch("/t/segments/s0", json={"edited_text": "네 맞아요"})
    await client.put("/t/segments/s1/speaker", json={"speaker": "SPEAKER_00"})
    await client.put("/t/t/speakers", json={"names": {"SPEAKER_01": "김영희"}})
    r = await client.post("/t/t/utterances", json={"start": 7, "end": 8, "text": "빠진 말"})
    uid = r.json()["added"][0]["id"]
    await client.delete(f"/t/utterances/{uid}")

    r = await client.get("/t/t/history")
    assert r.status_code == 200
    rows = r.json()
    assert [(x["target"], x["edit_type"]) for x in rows] == [
        ("segment", "text"), ("segment", "speaker"), ("speakers", "speaker"),
        ("utterance", "add"), ("utterance", "delete"),
    ]
    assert rows[0]["before"] == "네요" and rows[0]["after"] == "네 맞아요"
    assert rows[0]["segment_index"] == 0 and rows[0]["start"] == 0
    assert rows[4]["before"] == "빠진 말" and rows[4]["start"] is None  # 지운 말은 시각 없음
    assert (await client.get("/t/nope/history")).status_code == 404


@pytest.mark.asyncio
async def test_backfill_links_old_edits_to_transcript(client):
    async with client.maker() as s:
        s.add(AddedUtterance(id="u", transcript_id="t", start_time=7, end_time=8, text="x"))
        for i, target, kind in [(1, "s0", "text"), (2, "u", "add"), (3, "t", "speaker"), (4, "f", "reference"),
                                (5, "gone", "delete")]:
            s.add(TranscriptEdit(id=f"e{i}", segment_id=target, original_text="", edited_text="", edit_type=kind))
        await s.commit()
        await s.run_sync(lambda ss: _backfill_edit_transcripts(ss.connection()))
        await s.commit()
        rows = dict((await s.execute(text("select id, transcript_id from transcript_edits"))).all())
    # 정답 교체는 녹음 단위라 비워 두고, 원래 행이 없는 지운 말도 비워 둔다
    assert rows == {"e1": "t", "e2": "t", "e3": "t", "e4": None, "e5": None}
    # 비어 있는 정답 교체 기록은 이 녹음의 전사 기록에 보인다
    targets = [x["target"] for x in (await client.get("/t/t/history")).json()]
    assert targets == ["segment", "utterance", "speakers", "reference"]


@pytest.mark.asyncio
async def test_bulk_edit_applies_same_rules_and_is_all_or_nothing(client):
    # 하나라도 잘못되면 아무것도 안 바뀐다
    r = await client.patch("/t/t", json={"segments": [{"segment_id": "s0", "edited_text": "바뀜"},
                                                      {"segment_id": "s1", "edited_text": "  "}]})
    assert r.status_code == 422
    r = await client.patch("/t/t", json={"segments": [{"segment_id": "s0", "edited_text": "바뀜"},
                                                      {"segment_id": "other", "edited_text": "x"}]})
    assert r.status_code == 404
    assert (await client.get("/t/t/history")).json() == []

    r = await client.patch("/t/t", json={"segments": [
        {"segment_id": "s0", "edited_text": "네 맞아요", "speaker": "SPEAKER_01"},
        {"segment_id": "s1", "speaker": "SPEAKER_01"},  # AI 화자와 같음 → 바뀐 것 없음
        {"segment_id": "s2", "no_speech": True},
    ]})
    assert r.json() == {"transcript_id": "t", "segments_changed": 2, "edits_logged": 3}

    # speaker를 null로 보내면 AI 화자로 되돌리고, 안 보내면 그대로
    r = await client.patch("/t/t", json={"segments": [{"segment_id": "s0", "speaker": None},
                                                      {"segment_id": "s2", "edited_text": "지어낸 말"}]})
    assert r.json()["segments_changed"] == 2
    async with client.maker() as s:
        s0, s2 = await s.get(TranscriptSegment, "s0"), await s.get(TranscriptSegment, "s2")
        assert (s0.original_text, s0.edited_text, s0.edited_speaker) == ("네요", "네 맞아요", None)
        assert (s2.is_edited, s2.edited_text) == (False, None)  # AI 원문을 보내 되돌림
        assert s0.reviewed_at is None  # 한꺼번에 고친 것은 '확인함'이 아님

    assert (await client.patch("/t/t", json={"segments": [{"segment_id": "s0"}, {"segment_id": "s0"}]})).status_code == 422


@pytest.mark.asyncio
async def test_export_marks_status_and_skips_no_speech(client):
    await client.patch("/t/segments/s2", json={"no_speech": True})
    await client.put("/t/segments/s1/speaker", json={"speaker": "SPEAKER_02"})
    await client.put("/t/segments/s0/reviewed", json={"reviewed": True})
    await client.post("/t/t/utterances", json={"start": 6.5, "end": 7.25, "text": "빠진 말"})

    r = await client.post("/t/t/export", json={"format": "txt", "include_confidence": True})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert unquote(r.headers["content-disposition"].split("UTF-8''")[1]) == "회의 녹음.txt"
    lines = r.text.splitlines()
    assert "# 검토: 2/4곳 확인" in lines  # 구간 3 + 끝의 빈 곳 1 중 s0(확인), s2(말소리 없음으로 저장)
    body = [x for x in lines if x and not x.startswith("#")]
    assert body == [
        "[00:00:00 - 00:00:02] 홍길동: 네요 (신뢰도 0.70)",
        "[00:00:02 - 00:00:04] 화자 3: a<b> [미확인]",
        "[00:00:06 - 00:00:07] 화자 모름: 빠진 말 [직접 추가]",
    ]
    assert "지어낸 말" not in r.text

    plain = (await client.post("/t/t/export", json={"format": "txt", "include_timestamps": False,
                                                    "include_speakers": False, "mark_status": False})).text
    assert [x for x in plain.splitlines() if x and not x.startswith("#")] == ["네요", "a<b>", "빠진 말"]

    srt = (await client.post("/t/t/export", json={"format": "srt"})).text
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,000\n홍길동: 네요\n\n2\n")
    assert "3\n00:00:06,500 --> 00:00:07,250\n화자 모름: 빠진 말 [직접 추가]\n" in srt

    vtt = (await client.post("/t/t/export", json={"format": "vtt"})).text
    assert vtt.startswith("WEBVTT\n\nNOTE\n파일: 회의 녹음.m4a\n")
    assert "00:00:02.000 --> 00:00:04.000\n<v 화자 3>a&lt;b&gt; [미확인]\n" in vtt

    data = json.loads((await client.post("/t/t/export", json={"format": "json"})).text)
    assert [(x["id"], x["status"]) for x in data["items"]] == [
        ("s0", "reviewed"), ("s1", "unreviewed"), ("s2", "no_speech"), (data["items"][3]["id"], "added")]
    assert data["items"][2]["original_text"] == "지어낸 말"  # json에는 AI 원문이 남는다
    assert (data["items"][1]["speaker"], data["items"][1]["ai_speaker"]) == ("SPEAKER_02", "SPEAKER_01")
    assert data["review"] == {"done": 2, "total": 4, "complete": False, "unreviewed_gaps": 1}

    assert (await client.post("/t/t/export", json={"format": "docx"})).status_code == 422
    assert (await client.post("/t/nope/export", json={"format": "txt"})).status_code == 404


def test_speaker_display_matches_frontend():
    assert ex.speaker_display("SPEAKER_00", {}) == "화자 1"
    assert ex.speaker_display("SPEAKER_00", {"SPEAKER_00": "홍길동"}) == "홍길동"
    assert ex.speaker_display(None, {}) == "화자 모름"


def test_suspicious_unreviewed_gets_its_own_marker():
    meta = ex.ExportMeta("t", "a.wav", datetime(2026, 12, 23), "m", "v", "ko", 0, 2, 0, {})
    items = [ex.ExportItem("a", "segment", 0, 1, None, None, None, "구독 좋아요", "구독 좋아요", "unreviewed", None, True),
             ex.ExportItem("b", "segment", 1, 2, None, None, None, "네", "네", "reviewed", None, True)]
    body = [x for x in ex.to_txt(meta, items).splitlines() if x and not x.startswith("#")]
    assert body == ["[00:00:00 - 00:00:01] 구독 좋아요 [미확인·환각 의심]", "[00:00:01 - 00:00:02] 네"]


def test_clock_and_confidence():
    assert ex._clock(3725.5, ",") == "01:02:05,500"
    assert ex._clock(-1, ".") == "00:00:00.000"
    assert ex.mean_word_confidence(W) == pytest.approx(0.7)
    assert ex.mean_word_confidence(None) is None
    assert ex.segment_status(True, "", False) == "no_speech"
