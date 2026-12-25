"""
Audio Processing Schemas

Pydantic models for audio upload, processing, and results
"""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class AudioUploadResponse(BaseModel):
    """Response after uploading audio"""

    file_id: str = Field(..., description="Unique file identifier")
    filename: str
    duration: Optional[float] = Field(None, description="Duration in seconds")
    sample_rate: Optional[int] = None
    channels: Optional[int] = None
    format: str
    size_bytes: int
    uploaded_at: datetime
    sha256: Optional[str] = None
    # 같은 내용의 녹음이 이미 있어 새로 저장하지 않고 그 녹음을 돌려준 경우 (2026-12-23)
    duplicate: bool = False
    uploaded_filename: Optional[str] = None  # 이번에 올린 파일 이름 (filename은 기존 녹음의 이름)
    project_id: Optional[str] = None  # 녹음의 현재 프로젝트
    project_name: Optional[str] = None


class TranscriptionRequest(BaseModel):
    """Request to transcribe audio"""

    file_id: str
    enable_vad: bool = True  # VAD 음성 조각별 독립 전사 (끄면 파일 전체를 한 번에 전사)
    enable_diarization: bool = True
    enable_enhancement: bool = False
    # 기본 noisereduce. 두 엔진 모두 비교 실험에서 CER을 크게 올림 (docs/2026-12-19-…, docs/2026-12-23-noisereduce-experiment.md).
    # 잡음 제거 자체는 enable_enhancement 기본 False
    enhancement_method: Literal["deepfilternet", "noisereduce"] = "noisereduce"
    enable_auto_filter: bool = False  # 의심 세그먼트 자동 필터링
    language: str = "ko"
    initial_prompt: Optional[str] = Field(
        None,
        max_length=1000,
        description="참석자 이름, 전문 용어 등. 모든 음성 조각에 적용 (프롬프트 문구가 출력에 새어 나올 수 있음)",
    )
    # 통제 실험용. 비우면 기본값 (VAD 0.2, 환각 침묵 2.0초). 실제 값은 transcripts.decode_options에 남는다
    vad_threshold: Optional[float] = Field(None, ge=0.05, le=0.95)
    # 화자 분리 (2026-12-19). 화자 수를 모르면 비운다. 참여자 이름은 화자에 이름을 붙일 때 고를 목록
    num_speakers: Optional[int] = Field(None, ge=1, le=10)
    participants: list[str] = Field(default_factory=list, max_length=10)
    participants_ordered: bool = False  # 참여자를 말을 먼저 시작한 순서로 적었음
    hallucination_silence_threshold: Optional[float] = Field(None, ge=0.5, le=10.0)


class QualityFlag(BaseModel):
    """Quality flag for segment analysis"""

    type: str = Field(..., description="Flag type (e.g., 'repetition', 'low_confidence')")
    severity: str = Field(..., description="Severity level ('warning' or 'error')")
    reason: str = Field(..., description="Human-readable explanation")


class WordTiming(BaseModel):
    """단어별 시각과 Whisper 단어 확률"""

    word: str
    start: float
    end: float
    probability: float = Field(..., ge=0.0, le=1.0)
    speaker: Optional[str] = Field(None, description="화자 분리 결과 (그 시각에 가장 많이 겹친 화자)")


class TranscriptionSegment(BaseModel):
    """Single transcription segment"""

    id: Optional[str] = Field(None, description="DB transcript_segments.id (편집 저장에 사용)")
    start: float = Field(..., description="Start time in seconds")
    end: float = Field(..., description="End time in seconds")
    text: str
    edited_text: Optional[str] = Field(None, description="사용자 수정본. None = 수정 안 함, 빈 문자열 = 말소리 없음")
    speaker: Optional[str] = Field(None, description="화자 분리 결과 (AI). SPEAKER_00 = 처음 말한 사람")
    edited_speaker: Optional[str] = Field(None, description="사용자가 고친 화자")
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)

    # Post-processing quality flags
    quality_flags: list["QualityFlag"] = Field(default_factory=list, description="Detected quality issues")
    is_suspicious: bool = Field(False, description="Whether segment is flagged as suspicious")
    is_filtered: bool = Field(False, description="Whether segment is filtered out")

    # 근거 데이터 (인스펙터 패널용)
    words: list[WordTiming] = Field(default_factory=list)
    word_confidence: Optional[float] = Field(None, description="단어 확률 평균")
    compression_ratio: Optional[float] = Field(None, description="압축률 (반복 환각 지표)")


class VADAnalysis(BaseModel):
    """VAD 분석 정보"""

    enabled: bool
    original_duration: Optional[float] = None
    processed_duration: Optional[float] = None
    silence_removed: Optional[float] = None
    speech_segments_count: Optional[int] = None


class AudioQualityMetrics(BaseModel):
    """오디오 품질 지표"""

    sample_rate: int
    channels: int
    duration: float
    file_size_mb: float


class FrequencyAnalysis(BaseModel):
    """주파수 분석 결과"""

    low_freq_energy: float = Field(..., description="저주파 에너지 (0-300Hz)")
    mid_freq_energy: float = Field(..., description="중간 주파수 에너지 (300-3000Hz)")
    high_freq_energy: float = Field(..., description="고주파 에너지 (3000Hz+)")
    spectral_centroid: float = Field(..., description="스펙트럼 중심 (Hz)")
    spectral_rolloff: float = Field(..., description="스펙트럼 롤오프 (Hz)")
    spectral_bandwidth: float = Field(..., description="스펙트럼 대역폭 (Hz)")


class SignalAnalysis(BaseModel):
    """오디오 신호 분석 결과"""

    # SNR
    snr_db: Optional[float] = Field(None, description="Signal-to-Noise Ratio (dB)")

    # 주파수 분석
    frequency_analysis: Optional[FrequencyAnalysis] = None

    # 클리핑/왜곡
    clipping_detected: bool = False
    clipping_percentage: float = 0.0

    # 에너지
    rms_energy: float = 0.0
    zero_crossing_rate: float = 0.0

    # 스펙트로그램 (Base64 PNG)
    spectrogram_base64: Optional[str] = None

    # 품질 평가
    quality_score: float = Field(..., ge=0.0, le=100.0, description="품질 점수 (0-100)")
    quality_issues: list[str] = Field(default_factory=list, description="감지된 품질 문제")


class EnhancementInfo(BaseModel):
    """잡음 제거 기록. recorded=False면 엔진을 기록하기 전(2026-12-19 이전) 전사"""

    requested: bool
    recorded: bool
    method: Optional[str] = None  # deepfilternet | noisereduce
    model: Optional[str] = None
    version: Optional[str] = None
    params: dict = Field(default_factory=dict)
    processing_time: Optional[float] = None
    error: Optional[str] = None  # 실패해서 원본으로 전사함


class DiarizationInfo(BaseModel):
    """화자 분리 상태와 사용자가 준 화자 정보"""

    enabled: bool  # 화자 분리를 돌려 결과가 있음
    found_speakers: Optional[int] = None
    num_speakers_requested: Optional[int] = None  # 사용자가 알려 준 화자 수 (None = 모름 → 자동 추정)
    participants: list[str] = Field(default_factory=list)
    participants_ordered: bool = False  # 참여자를 말한 순서로 적었다고 사용자가 표시함 (화자 번호도 처음 말한 순서)
    speaker_names: dict[str, str] = Field(default_factory=dict)  # {"SPEAKER_00": "이름"}
    processing_time: Optional[float] = None
    error: Optional[str] = None  # 화자 분리를 요청했지만 실패한 이유


class TranscriptionResult(BaseModel):
    """Complete transcription result"""

    file_id: str
    transcript_id: Optional[str] = None
    filename: Optional[str] = None
    segments: list[TranscriptionSegment]
    language: str
    processing_time: float
    model_version: str
    created_at: datetime

    # 분석 정보
    vad_analysis: Optional[VADAnalysis] = None
    audio_quality: Optional[AudioQualityMetrics] = None
    signal_analysis: Optional[SignalAnalysis] = None
    rtf: Optional[float] = Field(None, description="Real-Time Factor (processing_time / audio_duration)")
    initial_prompt_used: Optional[bool] = Field(False, description="None = 기록 없음 (예전 전사)")
    enhancement_requested: bool = Field(False, description="잡음 제거를 켜고 전사했는지")
    enhanced_audio_available: bool = Field(False, description="잡음 제거 오디오를 재생할 수 있는지")
    audio_available: bool = Field(True, description="원본 오디오 파일이 남아 있는지")
    diarization: Optional[DiarizationInfo] = None
    enhancement: Optional[EnhancementInfo] = None
