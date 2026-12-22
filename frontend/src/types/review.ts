/** 검수 API 타입 (backend/app/schemas/transcript.py와 같은 계약) */

export interface ReviewGap {
  after_index: number  // 직전 구간 번호, 맨 앞은 -1
  start: number
  end: number
  reviewed: boolean
}

/** AI가 빠뜨려 사용자가 직접 넣은 말 */
export interface Utterance {
  id: string
  start: number
  end: number
  text: string
}

export type UtteranceInput = Omit<Utterance, 'id'>

export interface ReviewState {
  transcript_id: string
  reviewed_segment_ids: string[]
  gaps: ReviewGap[]
  added: Utterance[]
  done: number
  total: number
  complete: boolean
  has_reference: boolean
  reference_from_this: boolean
}

/** 편집 기록 한 건 (GET /transcripts/{id}/history) */
export interface EditHistoryEntry {
  id: string
  edited_at: string
  edit_type: 'text' | 'speaker' | 'timing' | 'add' | 'delete' | 'reference' | string
  target: 'segment' | 'utterance' | 'speakers' | 'reference'
  target_id: string
  segment_index: number | null
  start: number | null  // 대상의 지금 시각 (지운 말은 null)
  end: number | null
  before: string
  after: string
  edited_by: string
  notes: string | null
}

export type ExportFormat = 'txt' | 'srt' | 'vtt' | 'json'

export interface ExportOptions {
  format: ExportFormat
  include_timestamps?: boolean
  include_speakers?: boolean
  include_confidence?: boolean
  mark_status?: boolean
}
