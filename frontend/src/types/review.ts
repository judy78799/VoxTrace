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
