"""
Transcript Management Schemas
"""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class SegmentBulkEdit(BaseModel):
    """여러 구간 한꺼번에 고치기의 한 줄. 보낸 항목만 바뀐다"""

    segment_id: str
    edited_text: Optional[str] = Field(None, max_length=10000)  # None = 글은 그대로. AI 원문을 보내면 되돌림
    no_speech: bool = False  # 말소리가 없는데 AI가 지어낸 구간 (edited_text는 무시)
    speaker: Optional[str] = Field(None, max_length=50)  # 보내면 적용, null을 보내면 AI 화자로 되돌림


class TranscriptBulkEditIn(BaseModel):
    segments: list[SegmentBulkEdit] = Field(..., min_length=1, max_length=5000)


class TranscriptBulkEditOut(BaseModel):
    transcript_id: str
    segments_changed: int
    edits_logged: int


class EditHistoryEntry(BaseModel):
    """편집 기록 한 건 (transcript_edits)"""

    id: str
    edited_at: datetime
    edit_type: str  # text, speaker, timing, add, delete, reference
    target: Literal["segment", "utterance", "speakers", "reference"]
    target_id: str
    segment_index: Optional[int] = None  # 대상이 AI 구간일 때
    start: Optional[float] = None  # 대상의 지금 시각 (지운 말은 None)
    end: Optional[float] = None
    before: str
    after: str
    edited_by: str
    notes: Optional[str] = None


class TranscriptExport(BaseModel):
    """내보내기 옵션. json은 옵션과 상관없이 모든 정보를 담는다"""

    format: Literal["txt", "srt", "vtt", "json"]
    include_timestamps: bool = True  # txt만 (srt, vtt는 시각이 필수)
    include_speakers: bool = True
    include_confidence: bool = False
    mark_status: bool = True  # [미확인] [수정됨] [직접 추가] 표시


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
    project_id: Optional[str] = None  # 녹음의 현재 프로젝트 (옮긴 것 반영)
    project_name: Optional[str] = None


class RunSettings(BaseModel):
    """전사할 때 쓴 설정 (다시 전사·실행 비교용). 기록이 없으면 None"""

    known: bool  # False = 2026-12-14 이전 전사라 디코딩 설정이 저장되지 않음
    enable_vad: Optional[bool] = None
    vad_threshold: Optional[float] = None
    hallucination_silence_threshold: Optional[float] = None
    enable_enhancement: bool
    enhancement_method: Optional[str] = None  # deepfilternet | noisereduce (켰는데 None이면 엔진 기록 전 전사)
    initial_prompt: Optional[str] = None  # 이 컴퓨터의 DB에만 있음
    enable_diarization: bool = False
    num_speakers: Optional[int] = None
    participants: list[str] = Field(default_factory=list)
    participants_ordered: bool = False


class RunSummary(BaseModel):
    """같은 녹음의 전사 한 번 (통제 실험 비교표의 한 줄). 지표는 AI 원문 기준"""

    transcript_id: str
    created_at: datetime
    model_version: str
    settings: RunSettings
    segment_count: int
    processing_time: Optional[float]
    cer: Optional[float] = None
    swer: Optional[float] = None
    substitutions: Optional[int] = None
    deletions: Optional[int] = None
    insertions: Optional[int] = None
    missed_chars: Optional[int] = None  # 구간 사이에서 통째로 빠진 정답 글자


class SpeakerNamesIn(BaseModel):
    """화자 분리 이름(SPEAKER_00 …)에 사람 이름 붙이기. 빈 문자열이면 이름을 뗀다"""

    names: dict[str, str] = Field(..., max_length=20)


class SegmentSpeakerIn(BaseModel):
    """구간 화자 고치기. None이면 AI 결과로 되돌림"""

    speaker: Optional[str] = Field(None, max_length=50)
