/**
 * TypeScript type definitions for VoxTrace
 * Phase 1: Basic types for API communication
 */

export interface AudioUploadResponse {
  file_id: string
  filename: string
  duration?: number
  sample_rate?: number
  channels?: number
  format: string
  size_bytes: number
  uploaded_at: string
  sha256?: string | null
  /** 같은 내용의 녹음이 이미 있어 새로 저장하지 않고 그 녹음을 돌려줌 */
  duplicate?: boolean
  uploaded_filename?: string | null
  project_id?: string | null
  project_name?: string | null
}

export interface QualityFlag {
  type: string  // e.g., 'repetition', 'low_confidence'
  severity: string  // 'warning' or 'error'
  reason: string  // Human-readable explanation
}

export interface WordTiming {
  word: string
  start: number
  end: number
  probability: number  // Whisper 단어 확률 (0-1)
  speaker?: string | null  // 화자 분리 결과: 그 시각에 가장 많이 겹친 화자
}

export interface TranscriptionSegment {
  id?: string  // DB transcript_segments.id (편집 저장용)
  start: number
  end: number
  text: string
  edited_text?: string | null  // 저장된 사용자 수정본. 빈 문자열 = 말소리 없음
  speaker?: string | null  // 화자 분리 결과 (AI). SPEAKER_00 = 처음 말한 사람
  edited_speaker?: string | null  // 사용자가 고친 화자
  confidence?: number | null
  quality_flags?: QualityFlag[]
  is_suspicious?: boolean
  is_filtered?: boolean
  words?: WordTiming[]
  word_confidence?: number | null
  compression_ratio?: number | null
}

export interface VADAnalysis {
  enabled: boolean
  original_duration?: number
  processed_duration?: number | null
  silence_removed?: number
  speech_segments_count?: number
}

export interface AudioQualityMetrics {
  sample_rate: number
  channels: number
  duration: number
  file_size_mb: number
}

export interface FrequencyAnalysis {
  low_freq_energy: number
  mid_freq_energy: number
  high_freq_energy: number
  spectral_centroid: number
  spectral_rolloff: number
  spectral_bandwidth: number
}

export interface SignalAnalysis {
  snr_db?: number
  frequency_analysis?: FrequencyAnalysis
  clipping_detected: boolean
  clipping_percentage: number
  rms_energy: number
  zero_crossing_rate: number
  spectrogram_base64?: string
  quality_score: number
  quality_issues: string[]
}

/** 화자 분리 상태와 사용자가 준 화자 정보 (backend DiarizationInfo) */
export interface DiarizationInfo {
  enabled: boolean
  found_speakers: number | null
  num_speakers_requested: number | null  // null = 모름 → 자동 추정
  participants: string[]
  /** 참여자를 말을 먼저 시작한 순서로 적었다고 표시함. 화자 번호도 처음 말한 순서라 맞추기 창에서 미리 고르는 데만 쓴다 */
  participants_ordered: boolean
  speaker_names: Record<string, string>  // { SPEAKER_00: '이름' }
  processing_time: number | null
  error: string | null
}

export interface TranscriptionResult {
  file_id: string
  transcript_id?: string
  filename?: string
  segments: TranscriptionSegment[]
  language: string
  processing_time: number
  model_version: string
  created_at: string
  vad_analysis?: VADAnalysis
  audio_quality?: AudioQualityMetrics
  signal_analysis?: SignalAnalysis
  rtf?: number  // Real-Time Factor
  initial_prompt_used?: boolean | null  // null = 기록 없음 (예전 전사)
  enhancement_requested?: boolean
  enhanced_audio_available?: boolean
  audio_available?: boolean
  diarization?: DiarizationInfo | null
  enhancement?: EnhancementInfo | null
}

export type EnhancementMethod = 'deepfilternet' | 'noisereduce'

/** 잡음 제거에 실제로 쓴 엔진 (backend EnhancementInfo, 2026-12-19부터 기록) */
export interface EnhancementInfo {
  requested: boolean
  recorded: boolean  // false + requested = 엔진을 기록하기 전 전사
  method: EnhancementMethod | null
  model: string | null
  version: string | null
  params: Record<string, unknown>
  processing_time: number | null
  error: string | null  // 실패해서 원본으로 전사함
}

/** 저장된 전사 목록의 한 줄 */
export interface TranscriptSummary {
  transcript_id: string
  file_id: string
  filename: string
  created_at: string
  duration: number | null
  model_version: string
  segment_count: number
  edited_count: number
  added_count: number
  review_done: number
  review_total: number
  cer: number | null
  has_word_confidence: boolean
  audio_available: boolean
  /** 녹음의 현재 프로젝트 (옮긴 것 반영) */
  project_id: string | null
  project_name: string | null
}

/** 전사할 때 쓴 설정 (backend RunSettings). 기록이 없으면 null */
export interface RunSettings {
  known: boolean  // false = 2026-12-14 이전 전사라 디코딩 설정이 저장되지 않음
  enable_vad: boolean | null
  vad_threshold: number | null
  hallucination_silence_threshold: number | null
  enable_enhancement: boolean
  enhancement_method: EnhancementMethod | null  // 켰는데 null = 엔진 기록 전 전사
  initial_prompt: string | null
  enable_diarization: boolean
  num_speakers: number | null
  participants: string[]
  participants_ordered: boolean
}

/** 같은 녹음의 전사 한 번 (backend RunSummary). 지표는 AI 원문 기준, 정답이 없으면 null */
export interface RunSummary {
  transcript_id: string
  created_at: string
  model_version: string
  settings: RunSettings
  segment_count: number
  processing_time: number | null
  cer: number | null
  swer: number | null
  substitutions: number | null
  deletions: number | null
  insertions: number | null
  missed_chars: number | null
}

export interface SegmentEditResponse {
  segment_id: string
  original_text: string
  edited_text: string | null  // null = AI 원문으로 되돌림
  is_edited: boolean
  edited_at: string
}

export interface ProjectResponse {
  id: string
  name: string
  description?: string
  created_at: string
  updated_at: string
  /** 지금 이 프로젝트에 있는 녹음 수 (옮긴 것 반영) */
  file_count: number
  /** 프로젝트를 고르지 않고 올린 녹음이 들어가는 곳. 이름 바꾸기·삭제 불가 */
  is_default: boolean
}

/** 녹음을 다른 프로젝트로 옮긴 결과 (audio_files는 그대로, 옮긴 기록만 추가) */
export interface ProjectMoveResponse {
  file_id: string
  from_project_id: string
  project_id: string
  moved: boolean
}

export interface HealthStatus {
  status: string
  models: {
    asr: string
    asr_name?: string
    diarization: string
    vad: string
    enhancement: string
  }
}
