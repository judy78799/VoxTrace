"""
오류 분석 (Error Analysis) 스키마
"""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

# omission(빠뜨림)은 2026-12-18 추가. 구간 사이에서 통째로 빠진 말은 MissedGap으로 따로 센다
ErrorCategory = Literal["acoustic", "hallucination", "omission", "oov", "particle", "other"]
GuessCategory = Literal["acoustic", "hallucination", "omission"]


class ReferenceIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2_000_000)


class ReferenceOut(BaseModel):
    audio_file_id: str
    text: str
    updated_at: datetime
    source_transcript_id: Optional[str] = None  # 전사 수정본으로 만든 정답이면 그 전사 id


class ErrorTagIn(BaseModel):
    category: ErrorCategory
    note: Optional[str] = Field(None, max_length=2000)


class ErrorTagOut(BaseModel):
    segment_id: str
    category: ErrorCategory
    note: Optional[str] = None
    updated_at: datetime


class ErrorGuess(BaseModel):
    """S/D/I 비율로 자동 추정한 오류 유형 (사람이 붙인 태그와 별개, 저장하지 않음)"""

    category: GuessCategory
    reason: str
    mixed: bool  # 가장 많은 종류가 오류의 절반 미만 → 약한 추정


class WordAnalysis(BaseModel):
    word: str
    start: float
    end: float
    probability: float
    is_error: Optional[bool] = None  # 정답이 없거나 정렬할 수 없으면 None


class SegmentAnalysis(BaseModel):
    id: str
    index: int
    start: float
    end: float
    duration: float
    text: str  # AI 원문 (사용자 수정과 무관하게 모델 출력을 분석)
    is_edited: bool

    # 발화 특성
    chars: int
    chars_per_sec: Optional[float]
    gap_before: float  # 앞 구간과의 무음 길이 (첫 구간은 파일 시작부터)

    # 신뢰도
    word_confidence: Optional[float]
    min_word_confidence: Optional[float]
    low_words: int  # < 0.7
    risk_words: int  # < 0.4
    n_words: int
    compression_ratio: Optional[float]
    is_suspicious: bool
    flags: list[str]

    # 음향 (추정치)
    snr_db: Optional[float]
    level_dbfs: Optional[float]
    hf_ratio: Optional[float]

    # 정답 대조
    reference_text: Optional[str] = None
    substitutions: Optional[int] = None
    deletions: Optional[int] = None
    insertions: Optional[int] = None
    ref_chars: Optional[int] = None
    errors: Optional[int] = None
    cer: Optional[float] = None

    # 화자 (2026-12-19): 사용자가 고친 화자 우선. 다른 화자 단어가 25% 이상이면 섞임
    speaker: Optional[str] = None
    mixed_speakers: bool = False

    words: list[WordAnalysis]
    tag: Optional[ErrorTagOut] = None
    guess: Optional[ErrorGuess] = None  # 정답이 없거나 오류가 2자 미만이면 None


class MissedGap(BaseModel):
    """구간 사이에서 통째로 빠진 정답 (VAD 누락 또는 모델 건너뜀)"""

    after_index: int  # -1 = 첫 구간 앞
    start: float  # 빠진 구간의 대략적 시각 (앞 구간 끝 ~ 다음 구간 시작)
    end: float
    reference_text: str
    chars: int


class OverallMetrics(BaseModel):
    cer: float
    swer: float
    substitutions: int
    deletions: int
    insertions: int
    ref_chars: int
    missed_chars: int  # 그중 구간 사이 누락


class FileProfile(BaseModel):
    duration: float
    speech_ratio: Optional[float]
    noise_floor_dbfs: Optional[float]
    snr_db: Optional[float]
    quality_score: Optional[float]
    low_freq_energy: Optional[float]
    mid_freq_energy: Optional[float]
    high_freq_energy: Optional[float]
    clipping_ratio: Optional[float]
    reverberation_level: Optional[str]
    noise_level: Optional[str]


class TranscriptAnalysis(BaseModel):
    transcript_id: str
    file_id: str
    filename: str
    model_version: str
    has_reference: bool
    reference_source_transcript_id: Optional[str] = None
    reference_updated_at: Optional[datetime] = None
    overall: Optional[OverallMetrics] = None
    profile: FileProfile
    segments: list[SegmentAnalysis]
    missed_gaps: list[MissedGap]
    diarized: bool = False  # 화자 분리 결과가 있음
