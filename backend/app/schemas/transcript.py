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

    edited_text: str = Field("", max_length=10000)
    no_speech: bool = False  # 말소리가 없는데 AI가 지어낸 구간. edited_text는 빈 문자열로 저장


class SegmentEditResponse(BaseModel):
    segment_id: str
    original_text: str
    edited_text: Optional[str]  # None이면 AI 원문으로 되돌림
    is_edited: bool
    edited_at: datetime


class ReviewedIn(BaseModel):
    reviewed: bool


class UtteranceIn(BaseModel):
    start: float = Field(..., ge=0)
    end: float
    text: str = Field(..., max_length=10000)


class UtteranceOut(BaseModel):
    id: str
    start: float
    end: float
    text: str


class ReviewGap(BaseModel):
    """전사 구간이 없는 곳"""

    after_index: int
    start: float
    end: float
    reviewed: bool


class ReviewState(BaseModel):
    """전사 하나의 검수 상태. 구간과 빈 곳을 모두 확인해야 complete"""

    transcript_id: str
    reviewed_segment_ids: list[str]
    gaps: list[ReviewGap]
    added: list[UtteranceOut]
    done: int
    total: int
    complete: bool
    has_reference: bool
    reference_from_this: bool  # 지금 저장된 정답이 이 전사의 수정본으로 만든 것인지


class ReferenceFromReviewIn(BaseModel):
    overwrite: bool = False


class TranscriptSummary(BaseModel):
    """저장된 전사 목록의 한 줄"""

    transcript_id: str
    file_id: str
    filename: str
    created_at: datetime
    duration: Optional[float]
    model_version: str
    segment_count: int
    edited_count: int
    added_count: int
    review_done: int
    review_total: int
    cer: Optional[float] = None  # AI 원문 기준, 정답이 없으면 None
    has_word_confidence: bool  # 2026-12-15 이전 전사는 단어 확률이 저장되지 않았다
    audio_available: bool
