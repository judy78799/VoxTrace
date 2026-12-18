/** 오류 분석 API 타입 (backend/app/schemas/analysis.py와 같은 계약) */

export type ErrorCategory = 'acoustic' | 'hallucination' | 'omission' | 'oov' | 'particle' | 'other'
/** 글자 정렬(S/D/I)만으로 추정할 수 있는 유형 */
export type GuessCategory = 'acoustic' | 'hallucination' | 'omission'

/** S/D/I 비율로 자동 추정한 오류 유형 (사람이 붙인 태그와 별개, 저장하지 않음) */
export interface ErrorGuess {
  category: GuessCategory
  reason: string
  mixed: boolean  // 가장 많은 종류가 오류의 절반 미만 → 약한 추정
}

export interface ErrorTag {
  segment_id: string
  category: ErrorCategory
  note?: string | null
  updated_at: string
}

export interface WordAnalysis {
  word: string
  start: number
  end: number
  probability: number
  is_error: boolean | null
}

export interface SegmentAnalysis {
  id: string
  index: number
  start: number
  end: number
  duration: number
  text: string
  is_edited: boolean
  chars: number
  chars_per_sec: number | null
  gap_before: number
  word_confidence: number | null
  min_word_confidence: number | null
  low_words: number
  risk_words: number
  n_words: number
  compression_ratio: number | null
  is_suspicious: boolean
  flags: string[]
  snr_db: number | null
  level_dbfs: number | null
  hf_ratio: number | null
  reference_text: string | null
  substitutions: number | null
  deletions: number | null
  insertions: number | null
  ref_chars: number | null
  errors: number | null
  cer: number | null
  words: WordAnalysis[]
  tag: ErrorTag | null
  guess: ErrorGuess | null  // 정답이 없거나 오류가 2자 미만이면 null
  speaker: string | null  // 사용자가 고친 화자 우선
  mixed_speakers: boolean  // 다른 화자 단어가 25% 이상
}

export interface MissedGap {
  after_index: number
  start: number
  end: number
  reference_text: string
  chars: number
}

export interface OverallMetrics {
  cer: number
  swer: number
  substitutions: number
  deletions: number
  insertions: number
  ref_chars: number
  missed_chars: number
}

export interface FileProfile {
  duration: number
  speech_ratio: number | null
  noise_floor_dbfs: number | null
  snr_db: number | null
  quality_score: number | null
  low_freq_energy: number | null
  mid_freq_energy: number | null
  high_freq_energy: number | null
  clipping_ratio: number | null
  reverberation_level: string | null
  noise_level: string | null
}

export interface TranscriptAnalysis {
  transcript_id: string
  file_id: string
  filename: string
  model_version: string
  has_reference: boolean
  reference_source_transcript_id: string | null  // 전사 수정본으로 만든 정답이면 그 전사 id
  reference_updated_at: string | null
  overall: OverallMetrics | null
  profile: FileProfile
  segments: SegmentAnalysis[]
  missed_gaps: MissedGap[]
  diarized: boolean
}
