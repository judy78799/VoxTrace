"""
Transcript Management API

Handles transcript editing, history tracking, and export
"""

import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import (
    AddedUtterance,
    AudioFile,
    ReferenceText,
    ReviewedGap,
    Transcript,
    TranscriptEdit,
    TranscriptSegment,
)
from app.evaluation.metrics import clean_reference, normalize_for_cer
from app.schemas.transcript import (
    ReferenceFromReviewIn,
    ReviewedIn,
    ReviewGap,
    ReviewState,
    SegmentEditRequest,
    SegmentEditResponse,
    SegmentSpeakerIn,
    SpeakerNamesIn,
    TranscriptUpdate,
    TranscriptHistory,
    TranscriptExport,
    UtteranceIn,
    UtteranceOut,
)
from app.utils.review import reference_from_review, silent_gaps

router = APIRouter()


@router.patch("/segments/{segment_id}", response_model=SegmentEditResponse)
async def edit_segment(segment_id: str, body: SegmentEditRequest, db: AsyncSession = Depends(get_db)):
    """
    사용자 검증 텍스트 저장.

    original_text(AI 출력)는 바꾸지 않고 edited_text에만 쓴다. 모든 변경은
    transcript_edits에 남는다. AI 원문과 같은 텍스트를 보내면 수정을 되돌린다.
    no_speech는 AI가 지어낸 구간이라는 표시로, 빈 텍스트를 저장한다.
    수정은 듣고 하는 일이므로 저장하면 '확인함'으로 표시한다.
    """
    result = await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id))
    segment = result.scalar_one_or_none()
    if not segment:
        raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")

    new_text = "" if body.no_speech else body.edited_text.strip()
    if not new_text and not body.no_speech:
        raise HTTPException(status_code=422, detail="빈 텍스트로는 저장할 수 없습니다")

    previous = segment.edited_text if segment.is_edited else segment.original_text
    if new_text == previous:
        pass  # 바뀐 것이 없으면 기록하지 않음
    else:
        reverted = new_text == segment.original_text
        db.add(TranscriptEdit(
            id=str(uuid.uuid4()),
            segment_id=segment.id,
            original_text=previous,
            edited_text=new_text,
            edit_type="text",
            edited_by="user",
            edited_at=datetime.now(),
            notes="AI 원문으로 되돌림" if reverted else "말소리 없음" if body.no_speech else None,
        ))
        segment.edited_text = None if reverted else new_text
        segment.is_edited = not reverted
    segment.reviewed_at = datetime.now()
    await db.commit()

    return SegmentEditResponse(
        segment_id=segment.id,
        original_text=segment.original_text,
        edited_text=segment.edited_text,
        is_edited=segment.is_edited,
        edited_at=datetime.now(),
    )


# ---------------------------------------------------------------------------
# 검수: 듣고 확인하기, 빠진 말 추가, 수정본을 정답으로
# ---------------------------------------------------------------------------

async def _get_transcript(transcript_id: str, db: AsyncSession) -> tuple[Transcript, float]:
    transcript = await db.get(Transcript, transcript_id)
    if not transcript:
        raise HTTPException(status_code=404, detail=f"Transcript not found: {transcript_id}")
    audio = await db.get(AudioFile, transcript.audio_file_id)
    return transcript, (audio.duration if audio and audio.duration else 0.0)


async def _segments(transcript_id: str, db: AsyncSession) -> list[TranscriptSegment]:
    return list((await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.transcript_id == transcript_id)
        .order_by(TranscriptSegment.segment_index)
    )).scalars().all())


async def _added(transcript_id: str, db: AsyncSession) -> list[AddedUtterance]:
    return list((await db.execute(
        select(AddedUtterance)
        .where(AddedUtterance.transcript_id == transcript_id)
        .order_by(AddedUtterance.start_time)
    )).scalars().all())


async def _review_state(transcript_id: str, db: AsyncSession) -> ReviewState:
    transcript, duration = await _get_transcript(transcript_id, db)
    segs = await _segments(transcript_id, db)
    reviewed_gaps = set((await db.execute(
        select(ReviewedGap.after_index).where(ReviewedGap.transcript_id == transcript_id)
    )).scalars().all())
    gaps = [
        ReviewGap(after_index=after, start=start, end=end, reviewed=after in reviewed_gaps)
        for after, start, end in silent_gaps([(s.start_time, s.end_time) for s in segs], duration)
    ]
    reviewed = [s.id for s in segs if s.reviewed_at]
    done = len(reviewed) + sum(g.reviewed for g in gaps)
    total = len(segs) + len(gaps)
    reference = await db.get(ReferenceText, transcript.audio_file_id)
    return ReviewState(
        transcript_id=transcript_id,
        reviewed_segment_ids=reviewed,
        gaps=gaps,
        added=[UtteranceOut(id=u.id, start=u.start_time, end=u.end_time, text=u.text)
               for u in await _added(transcript_id, db)],
        done=done, total=total, complete=total > 0 and done == total,
        has_reference=reference is not None,
        reference_from_this=reference is not None and reference.source_transcript_id == transcript_id,
    )


def _log_edit(db: AsyncSession, target_id: str, before: str, after: str, edit_type: str, notes: str | None = None) -> None:
    db.add(TranscriptEdit(
        id=str(uuid.uuid4()), segment_id=target_id, original_text=before, edited_text=after,
        edit_type=edit_type, edited_by="user", edited_at=datetime.now(), notes=notes,
    ))


def _check_utterance(body: UtteranceIn, duration: float) -> str:
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="빠진 말을 입력해 주세요")
    if body.end <= body.start:
        raise HTTPException(status_code=422, detail="끝 시각이 시작 시각보다 뒤여야 합니다")
    if duration and body.end > duration + 0.5:
        raise HTTPException(status_code=422, detail="끝 시각이 녹음 길이를 넘습니다")
    return text


@router.get("/{transcript_id}/review", response_model=ReviewState)
async def get_review(transcript_id: str, db: AsyncSession = Depends(get_db)):
    return await _review_state(transcript_id, db)


@router.put("/segments/{segment_id}/reviewed", response_model=ReviewState)
async def set_segment_reviewed(segment_id: str, body: ReviewedIn, db: AsyncSession = Depends(get_db)):
    segment = await db.get(TranscriptSegment, segment_id)
    if not segment:
        raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")
    segment.reviewed_at = datetime.now() if body.reviewed else None
    await db.commit()
    return await _review_state(segment.transcript_id, db)


@router.put("/{transcript_id}/gaps/{after_index}/reviewed", response_model=ReviewState)
async def set_gap_reviewed(transcript_id: str, after_index: int, body: ReviewedIn, db: AsyncSession = Depends(get_db)):
    state = await _review_state(transcript_id, db)
    if after_index not in {g.after_index for g in state.gaps}:
        raise HTTPException(status_code=404, detail="확인할 빈 구간이 아닙니다")
    row = await db.get(ReviewedGap, (transcript_id, after_index))
    if body.reviewed and not row:
        db.add(ReviewedGap(transcript_id=transcript_id, after_index=after_index, reviewed_at=datetime.now()))
    elif not body.reviewed and row:
        await db.delete(row)
    await db.commit()
    return await _review_state(transcript_id, db)


@router.post("/{transcript_id}/utterances", response_model=ReviewState)
async def add_utterance(transcript_id: str, body: UtteranceIn, db: AsyncSession = Depends(get_db)):
    """AI가 빠뜨린 말 추가"""
    _, duration = await _get_transcript(transcript_id, db)
    text = _check_utterance(body, duration)
    utterance = AddedUtterance(id=str(uuid.uuid4()), transcript_id=transcript_id,
                               start_time=body.start, end_time=body.end, text=text)
    db.add(utterance)
    _log_edit(db, utterance.id, "", text, "add")
    await db.commit()
    return await _review_state(transcript_id, db)


@router.put("/utterances/{utterance_id}", response_model=ReviewState)
async def update_utterance(utterance_id: str, body: UtteranceIn, db: AsyncSession = Depends(get_db)):
    utterance = await db.get(AddedUtterance, utterance_id)
    if not utterance:
        raise HTTPException(status_code=404, detail=f"Utterance not found: {utterance_id}")
    _, duration = await _get_transcript(utterance.transcript_id, db)
    text = _check_utterance(body, duration)
    if text != utterance.text:
        _log_edit(db, utterance.id, utterance.text, text, "text")
    if (body.start, body.end) != (utterance.start_time, utterance.end_time):
        _log_edit(db, utterance.id, f"{utterance.start_time:.2f}-{utterance.end_time:.2f}",
                  f"{body.start:.2f}-{body.end:.2f}", "timing")
    utterance.start_time, utterance.end_time, utterance.text = body.start, body.end, text
    utterance.updated_at = datetime.now()
    await db.commit()
    return await _review_state(utterance.transcript_id, db)


@router.delete("/utterances/{utterance_id}", response_model=ReviewState)
async def delete_utterance(utterance_id: str, db: AsyncSession = Depends(get_db)):
    """직접 넣은 말 삭제 (내용은 transcript_edits에 남는다)"""
    utterance = await db.get(AddedUtterance, utterance_id)
    if not utterance:
        raise HTTPException(status_code=404, detail=f"Utterance not found: {utterance_id}")
    transcript_id = utterance.transcript_id
    _log_edit(db, utterance.id, utterance.text, "", "delete")
    await db.execute(delete(AddedUtterance).where(AddedUtterance.id == utterance_id))
    await db.commit()
    return await _review_state(transcript_id, db)


@router.post("/{transcript_id}/reference", response_model=ReviewState)
async def reference_from_transcript(
    transcript_id: str, body: ReferenceFromReviewIn, db: AsyncSession = Depends(get_db)
):
    """
    확인이 끝난 수정본(+직접 추가한 말)을 이 녹음의 정답 텍스트로 저장한다.
    하나라도 듣지 않은 곳이 있으면 거절한다. AI 오류가 정답에 섞이면 CER이 실제보다 낮게 나온다.
    """
    state = await _review_state(transcript_id, db)
    if not state.complete:
        raise HTTPException(status_code=409, detail=f"아직 듣지 않은 곳이 {state.total - state.done}곳 있습니다")
    transcript, _ = await _get_transcript(transcript_id, db)
    items = [(s.start_time, (s.edited_text or "") if s.is_edited else s.original_text)
             for s in await _segments(transcript_id, db)]
    items += [(u.start_time, u.text) for u in await _added(transcript_id, db)]
    text = reference_from_review(items)
    if not normalize_for_cer(clean_reference(text)):
        raise HTTPException(status_code=422, detail="정답으로 쓸 글자가 없습니다")

    reference = await db.get(ReferenceText, transcript.audio_file_id)
    if reference and reference.text != text:
        if not body.overwrite:
            raise HTTPException(status_code=409, detail="이미 저장된 정답 텍스트가 있습니다")
        _log_edit(db, transcript.audio_file_id, reference.text, text, "reference", "수정본으로 정답 교체")
    if reference:
        reference.text = text
        reference.source_transcript_id = transcript_id
        reference.updated_at = datetime.now()
    else:
        db.add(ReferenceText(audio_file_id=transcript.audio_file_id, text=text,
                             source_transcript_id=transcript_id, updated_at=datetime.now()))
    await db.commit()
    return await _review_state(transcript_id, db)


@router.get("/{file_id}/history", response_model=list[TranscriptHistory])
async def get_transcript_history(file_id: str):
    """Get edit history for a transcript"""
    return [
        TranscriptHistory(
            timestamp=datetime.now(),
            segment_index=1,
            original_text="안녕하세요 이것은 테스트 음성입니다",
            edited_text="안녕하세요, 이것은 테스트 음성입니다.",
            editor="user",
        )
    ]


@router.patch("/{file_id}")
async def update_transcript(file_id: str, update: TranscriptUpdate):
    """Update transcript segments or metadata"""
    return {
        "status": "updated",
        "file_id": file_id,
        "segments_updated": len(update.segments) if update.segments else 0,
    }


@router.post("/{file_id}/export")
async def export_transcript(file_id: str, export_config: TranscriptExport):
    """
    Export transcript in specified format

    Phase 1: Returns simple text format
    """
    if export_config.format == "txt":
        content = """[SPEAKER_00] 0.0 - 3.5
안녕하세요 이것은 테스트 음성입니다

[SPEAKER_00] 3.5 - 7.2
음성 인식 시스템이 정상적으로 작동하고 있습니다

[SPEAKER_01] 8.0 - 11.5
저음질 환경에서도 견고한 인식을 목표로 합니다
"""
        return PlainTextResponse(content=content)

    return {"status": "exported", "format": export_config.format, "file_id": file_id}


# ---------------------------------------------------------------------------
# 화자 (2026-12-19): 화자 분리 결과(AI)는 그대로 두고 사용자 이름·수정을 따로 저장한다
# ---------------------------------------------------------------------------

@router.put("/{transcript_id}/speakers")
async def put_speaker_names(transcript_id: str, body: SpeakerNamesIn, db: AsyncSession = Depends(get_db)):
    """화자 분리 이름(SPEAKER_00 …)에 사람 이름을 붙인다. 보낸 화자만 바뀌고 빈 이름은 뗀다"""
    t = await db.get(Transcript, transcript_id)
    if not t:
        raise HTTPException(status_code=404, detail=f"Transcript not found: {transcript_id}")
    before = dict(t.speaker_names or {})
    after = dict(before)
    for label, name in body.names.items():
        name = " ".join(name.split())[:50]
        if not label.startswith("SPEAKER_") or len(label) > 20:
            raise HTTPException(status_code=422, detail=f"화자 이름표가 올바르지 않습니다: {label}")
        if name:
            after[label] = name
        else:
            after.pop(label, None)
    if after != before:
        t.speaker_names = after
        _log_edit(db, transcript_id, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False),
                  "speaker", "화자 이름")
        await db.commit()
    return {"speaker_names": after}


@router.put("/segments/{segment_id}/speaker")
async def put_segment_speaker(segment_id: str, body: SegmentSpeakerIn, db: AsyncSession = Depends(get_db)):
    """구간 화자를 고친다. AI 결과와 같거나 None이면 수정을 지운다"""
    seg = await db.get(TranscriptSegment, segment_id)
    if not seg:
        raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")
    new = body.speaker if body.speaker and body.speaker != seg.speaker else None
    if new is not None and not new.startswith("SPEAKER_"):
        raise HTTPException(status_code=422, detail="화자 이름표가 올바르지 않습니다")
    if new != seg.edited_speaker:
        _log_edit(db, seg.id, seg.edited_speaker or seg.speaker or "", new or seg.speaker or "", "speaker",
                  "AI 화자로 되돌림" if new is None else None)
        seg.edited_speaker = new
        await db.commit()
    return {"segment_id": seg.id, "speaker": seg.speaker, "edited_speaker": seg.edited_speaker}
