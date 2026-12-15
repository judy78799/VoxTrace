"""
Transcript Management API

Handles transcript editing, history tracking, and export
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import TranscriptEdit, TranscriptSegment
from app.schemas.transcript import (
    SegmentEditRequest,
    SegmentEditResponse,
    TranscriptUpdate,
    TranscriptHistory,
    TranscriptExport,
)

router = APIRouter()


@router.patch("/segments/{segment_id}", response_model=SegmentEditResponse)
async def edit_segment(segment_id: str, body: SegmentEditRequest, db: AsyncSession = Depends(get_db)):
    """
    사용자 검증 텍스트 저장.

    original_text(AI 출력)는 바꾸지 않고 edited_text에만 쓴다. 모든 변경은
    transcript_edits에 남는다. AI 원문과 같은 텍스트를 보내면 수정을 되돌린다.
    """
    result = await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id))
    segment = result.scalar_one_or_none()
    if not segment:
        raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")

    new_text = body.edited_text.strip()
    if not new_text:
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
            notes="AI 원문으로 되돌림" if reverted else None,
        ))
        segment.edited_text = None if reverted else new_text
        segment.is_edited = not reverted
        await db.commit()

    return SegmentEditResponse(
        segment_id=segment.id,
        original_text=segment.original_text,
        edited_text=segment.edited_text,
        is_edited=segment.is_edited,
        edited_at=datetime.now(),
    )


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
