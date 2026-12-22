"""
Transcript Management API

Handles transcript editing, history tracking, and export
"""

import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from urllib.parse import quote

from fastapi.responses import Response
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
    EditHistoryEntry,
    SegmentSpeakerIn,
    SpeakerNamesIn,
    TranscriptBulkEditIn,
    TranscriptBulkEditOut,
    TranscriptExport,
    UtteranceIn,
    UtteranceOut,
)
from app.utils import export as exporter
from app.utils.post_processing import filter_suspicious_segments
from app.utils.review import reference_from_review, silent_gaps

router = APIRouter()


def _clean_text(edited_text: str, no_speech: bool) -> str:
    text = "" if no_speech else edited_text.strip()
    if not text and not no_speech:
        raise HTTPException(status_code=422, detail="빈 텍스트로는 저장할 수 없습니다")
    return text


def _apply_text(db: AsyncSession, segment: TranscriptSegment, new_text: str, no_speech: bool) -> bool:
    """AI 원문은 두고 edited_text에만 쓴다. 바뀌면 기록하고 True. AI 원문과 같으면 수정을 되돌린다"""
    previous = segment.edited_text if segment.is_edited else segment.original_text
    if new_text == previous:
        return False  # 바뀐 것이 없으면 기록하지 않음
    reverted = new_text == segment.original_text
    _log_edit(db, segment.transcript_id, segment.id, previous, new_text, "text",
              "AI 원문으로 되돌림" if reverted else "말소리 없음" if no_speech else None)
    segment.edited_text = None if reverted else new_text
    segment.is_edited = not reverted
    return True


def _check_speaker(segment: TranscriptSegment, speaker: str | None) -> str | None:
    """저장할 edited_speaker. AI 결과와 같거나 None이면 수정 없음(None)"""
    new = speaker if speaker and speaker != segment.speaker else None
    if new is not None and not new.startswith("SPEAKER_"):
        raise HTTPException(status_code=422, detail="화자 이름표가 올바르지 않습니다")
    return new


def _apply_speaker(db: AsyncSession, segment: TranscriptSegment, new: str | None) -> bool:
    if new == segment.edited_speaker:
        return False
    _log_edit(db, segment.transcript_id, segment.id, segment.edited_speaker or segment.speaker or "",
              new or segment.speaker or "", "speaker", "AI 화자로 되돌림" if new is None else None)
    segment.edited_speaker = new
    return True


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

    _apply_text(db, segment, _clean_text(body.edited_text, body.no_speech), body.no_speech)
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


def _log_edit(db: AsyncSession, transcript_id: str, target_id: str, before: str, after: str, edit_type: str,
              notes: str | None = None) -> None:
    db.add(TranscriptEdit(
        id=str(uuid.uuid4()), segment_id=target_id, transcript_id=transcript_id,
        original_text=before, edited_text=after,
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
    _log_edit(db, transcript_id, utterance.id, "", text, "add")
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
        _log_edit(db, utterance.transcript_id, utterance.id, utterance.text, text, "text")
    if (body.start, body.end) != (utterance.start_time, utterance.end_time):
        _log_edit(db, utterance.transcript_id, utterance.id, f"{utterance.start_time:.2f}-{utterance.end_time:.2f}",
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
    _log_edit(db, transcript_id, utterance.id, utterance.text, "", "delete")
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
        _log_edit(db, transcript_id, transcript.audio_file_id, reference.text, text, "reference", "수정본으로 정답 교체")
    if reference:
        reference.text = text
        reference.source_transcript_id = transcript_id
        reference.updated_at = datetime.now()
    else:
        db.add(ReferenceText(audio_file_id=transcript.audio_file_id, text=text,
                             source_transcript_id=transcript_id, updated_at=datetime.now()))
    await db.commit()
    return await _review_state(transcript_id, db)


# ---------------------------------------------------------------------------
# 편집 기록, 여러 구간 한꺼번에 고치기, 내보내기 (2026-12-23, Phase 1 더미 대체)
# ---------------------------------------------------------------------------

@router.get("/{transcript_id}/history", response_model=list[EditHistoryEntry])
async def get_edit_history(transcript_id: str, db: AsyncSession = Depends(get_db)):
    """
    이 전사에서 고친 기록을 오래된 것부터. 지운 말의 기록도 남아 있다.
    transcript_id 칸이 생기기 전의 정답 교체 기록은 어느 전사에서 했는지 몰라 이 녹음의 모든 전사에 보인다.
    """
    transcript, _ = await _get_transcript(transcript_id, db)
    rows = (await db.execute(
        select(TranscriptEdit).where(
            (TranscriptEdit.transcript_id == transcript_id)
            | ((TranscriptEdit.transcript_id.is_(None)) & (TranscriptEdit.edit_type == "reference")
               & (TranscriptEdit.segment_id == transcript.audio_file_id))
        ).order_by(TranscriptEdit.edited_at, TranscriptEdit.id)
    )).scalars().all()
    segments = {s.id: s for s in await _segments(transcript_id, db)}
    utterances = {u.id: u for u in await _added(transcript_id, db)}

    out = []
    for e in rows:
        seg, utt = segments.get(e.segment_id), utterances.get(e.segment_id)
        if e.edit_type == "reference":
            target = "reference"
        elif seg:
            target = "segment"
        elif e.segment_id == transcript_id:
            target = "speakers"
        else:
            target = "utterance"  # 지운 말이면 utt가 None
        span = seg and (seg.start_time, seg.end_time) or utt and (utt.start_time, utt.end_time) or (None, None)
        out.append(EditHistoryEntry(
            id=e.id, edited_at=e.edited_at, edit_type=e.edit_type, target=target, target_id=e.segment_id,
            segment_index=seg.segment_index if seg else None, start=span[0], end=span[1],
            before=e.original_text, after=e.edited_text, edited_by=e.edited_by, notes=e.notes,
        ))
    return out


@router.patch("/{transcript_id}", response_model=TranscriptBulkEditOut)
async def bulk_edit_segments(transcript_id: str, body: TranscriptBulkEditIn, db: AsyncSession = Depends(get_db)):
    """
    여러 구간의 글·화자를 한꺼번에 고친다. 규칙은 구간 하나 고치기와 같다 (AI 원문 보존, 모두 기록).
    전부 검사한 뒤 적용하므로 하나라도 잘못되면 아무것도 바뀌지 않는다.
    한꺼번에 고친다고 사람이 들었다는 뜻은 아니므로 '확인함'으로 표시하지 않는다.
    """
    await _get_transcript(transcript_id, db)
    segments = {s.id: s for s in await _segments(transcript_id, db)}
    ids = [item.segment_id for item in body.segments]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="같은 구간이 두 번 들어 있습니다")
    missing = [i for i in ids if i not in segments]
    if missing:
        raise HTTPException(status_code=404, detail=f"이 전사의 구간이 아닙니다: {', '.join(missing[:5])}")

    plan = []
    for item in body.segments:
        seg = segments[item.segment_id]
        text = None
        if item.no_speech or item.edited_text is not None:
            text = _clean_text(item.edited_text or "", item.no_speech)
        set_speaker = "speaker" in item.model_fields_set  # 보내지 않음 = 그대로, null = AI 화자로
        speaker = _check_speaker(seg, item.speaker) if set_speaker else None
        plan.append((seg, text, item.no_speech, set_speaker, speaker))

    changed = logged = 0
    for seg, text, no_speech, set_speaker, speaker in plan:
        text_changed = text is not None and _apply_text(db, seg, text, no_speech)
        speaker_changed = set_speaker and _apply_speaker(db, seg, speaker)
        changed += text_changed or speaker_changed
        logged += text_changed + speaker_changed  # 바뀐 것마다 기록 한 건
    await db.commit()
    return TranscriptBulkEditOut(transcript_id=transcript_id, segments_changed=changed, edits_logged=logged)


async def _export_data(transcript_id: str, db: AsyncSession) -> tuple[exporter.ExportMeta, list[exporter.ExportItem], str]:
    transcript, _ = await _get_transcript(transcript_id, db)
    audio = await db.get(AudioFile, transcript.audio_file_id)
    state = await _review_state(transcript_id, db)
    reviewed = set(state.reviewed_segment_ids)
    names = transcript.speaker_names or {}

    segs = await _segments(transcript_id, db)
    # 화면(저장된 전사 다시 열기)과 같은 기준으로 환각 의심을 계산한다
    flagged = filter_suspicious_segments([
        {"id": s.id, "start": s.start_time, "end": s.end_time, "text": s.original_text,
         "confidence": s.confidence if s.confidence is not None else 1.0,
         "compression_ratio": s.compression_ratio, "words": s.words or [],
         "word_confidence": exporter.mean_word_confidence(s.words), "speaker": s.speaker}
        for s in segs
    ], auto_filter=False)
    items = []
    for s, f in zip(segs, flagged):
        status = exporter.segment_status(s.is_edited, s.edited_text, s.id in reviewed)
        speaker = s.edited_speaker or s.speaker
        items.append(exporter.ExportItem(
            id=s.id, kind="segment", start=s.start_time, end=s.end_time,
            speaker=speaker, ai_speaker=s.speaker, speaker_name=names.get(speaker) if speaker else None,
            text=(s.edited_text or "") if s.is_edited else s.original_text, original_text=s.original_text,
            status=status,
            confidence=exporter.mean_word_confidence(s.words) if status in ("reviewed", "unreviewed") else None,
            suspicious=bool(f["is_suspicious"]),
        ))
    for u in await _added(transcript_id, db):
        items.append(exporter.ExportItem(
            id=u.id, kind="added", start=u.start_time, end=u.end_time, speaker=None, ai_speaker=None, speaker_name=None,
            text=u.text, original_text=None, status="added", confidence=None,
        ))

    filename = audio.filename if audio else transcript_id
    meta = exporter.ExportMeta(
        transcript_id=transcript_id, filename=filename, created_at=transcript.created_at,
        model_name=transcript.model_name, model_version=transcript.model_version, language=transcript.language,
        review_done=state.done, review_total=state.total,
        unreviewed_gaps=sum(not g.reviewed for g in state.gaps), speaker_names=dict(names),
    )
    return meta, items, filename


MEDIA_TYPES = {"txt": "text/plain", "srt": "application/x-subrip", "vtt": "text/vtt", "json": "application/json"}


@router.post("/{transcript_id}/export")
async def export_transcript(transcript_id: str, config: TranscriptExport, db: AsyncSession = Depends(get_db)):
    """
    전사를 파일로 내보낸다. 수정본을 우선 쓰고, 사람이 확인하지 않은 AI 문장은 [미확인]으로 남긴다.
    json은 AI 원문, 상태, 신뢰도를 모두 담는다.
    """
    meta, items, filename = await _export_data(transcript_id, db)
    opts = dict(include_speakers=config.include_speakers, include_confidence=config.include_confidence,
                mark_status=config.mark_status)
    if config.format == "txt":
        content = exporter.to_txt(meta, items, include_timestamps=config.include_timestamps, **opts)
    elif config.format == "srt":
        content = exporter.to_srt(meta, items, **opts)
    elif config.format == "vtt":
        content = exporter.to_vtt(meta, items, **opts)
    else:
        content = exporter.to_json(meta, items)

    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    name = f"{stem}.{config.format}"
    return Response(
        content=content, media_type=f"{MEDIA_TYPES[config.format]}; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=\"transcript.{config.format}\"; "
                                        f"filename*=UTF-8''{quote(name)}"},
    )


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
        _log_edit(db, transcript_id, transcript_id, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False),
                  "speaker", "화자 이름")
        await db.commit()
    return {"speaker_names": after}


@router.put("/segments/{segment_id}/speaker")
async def put_segment_speaker(segment_id: str, body: SegmentSpeakerIn, db: AsyncSession = Depends(get_db)):
    """구간 화자를 고친다. AI 결과와 같거나 None이면 수정을 지운다"""
    seg = await db.get(TranscriptSegment, segment_id)
    if not seg:
        raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")
    if _apply_speaker(db, seg, _check_speaker(seg, body.speaker)):
        await db.commit()
    return {"segment_id": seg.id, "speaker": seg.speaker, "edited_speaker": seg.edited_speaker}
