"""
Transcript Management Schemas
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class TranscriptSegmentUpdate(BaseModel):
    """Update a transcript segment"""

    text: str
    speaker: Optional[str] = None


class TranscriptUpdate(BaseModel):
    """Update transcript metadata or segments"""

    segments: Optional[list[TranscriptSegmentUpdate]] = None
    notes: Optional[str] = None


class TranscriptHistory(BaseModel):
    """Transcript edit history entry"""

    timestamp: datetime
    segment_index: int
    original_text: str
    edited_text: str
    editor: str = "user"


class TranscriptExport(BaseModel):
    """Export format options"""

    format: str = Field(..., pattern="^(txt|srt|vtt|json)$")
    include_timestamps: bool = True
    include_speakers: bool = True
    include_confidence: bool = False


class SegmentEditRequest(BaseModel):
    """세그먼트 텍스트 수정 (원본 AI 텍스트는 그대로 보존)"""

    edited_text: str = Field(..., max_length=10000)


class SegmentEditResponse(BaseModel):
    segment_id: str
    original_text: str
    edited_text: Optional[str]  # None이면 AI 원문으로 되돌림
    is_edited: bool
    edited_at: datetime
