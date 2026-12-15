/**
 * 신뢰도·품질 지표 계산
 *
 * 화면의 숫자는 모두 백엔드가 준 실제 값에서 계산한다. 값이 없으면 지어내지 않고 비워 둔다.
 */

import type { TranscriptionResult, TranscriptionSegment, WordTiming } from '../types'

/** 이 값 미만이면 주황 점선 (확인 권장) */
export const WORD_WARN = 0.7
/** 이 값 미만이면 빨간 점선 (오인식 가능성 높음) */
export const WORD_RISK = 0.4
/** 백엔드 high_compression_ratio 플래그와 같은 기준 */
export const COMPRESSION_LIMIT = 2.4

export type WordLevel = 'ok' | 'warn' | 'risk'

export function wordLevel(probability: number): WordLevel {
  if (probability < WORD_RISK) return 'risk'
  if (probability < WORD_WARN) return 'warn'
  return 'ok'
}

/** 사용자가 수정한 텍스트 (세그먼트 id → 텍스트). 수정된 세그먼트는 경고에서 빠진다 */
export type Edits = Record<string, string>

export function isEdited(seg: TranscriptionSegment, edits: Edits): boolean {
  return !!seg.id && seg.id in edits
}

export function displayText(seg: TranscriptionSegment, edits: Edits): string {
  return seg.id && seg.id in edits ? edits[seg.id] : seg.text
}

export interface ReviewItem {
  key: string
  segmentIndex: number
  time: number
  kind: 'segment' | 'word'
  label: string
  detail: string
  level: 'warn' | 'risk'
}

/** 확인 필요 목록: 환각 의심 구간 + 신뢰도가 매우 낮은 단어 (수정한 구간 제외) */
export function reviewItems(segments: TranscriptionSegment[], edits: Edits): ReviewItem[] {
  const items: ReviewItem[] = []
  segments.forEach((seg, i) => {
    if (isEdited(seg, edits)) return
    if (seg.is_suspicious) {
      const reason = seg.quality_flags?.find((f) => f.severity === 'error')?.reason
        ?? seg.quality_flags?.[0]?.reason
        ?? '품질 의심'
      items.push({
        key: `s${i}`,
        segmentIndex: i,
        time: seg.start,
        kind: 'segment',
        label: seg.text.length > 24 ? `${seg.text.slice(0, 24)}…` : seg.text,
        detail: reason,
        level: 'risk',
      })
      return // 구간 전체가 의심이면 단어는 따로 나열하지 않음
    }
    seg.words?.forEach((w, j) => {
      if (w.probability < WORD_RISK) {
        items.push({
          key: `w${i}-${j}`,
          segmentIndex: i,
          time: w.start,
          kind: 'word',
          label: w.word.trim(),
          detail: `단어 신뢰도 ${Math.round(w.probability * 100)}%`,
          level: 'risk',
        })
      }
    })
  })
  return items.sort((a, b) => a.time - b.time)
}

export interface QualitySummary {
  avgWordConfidence: number | null
  warnWords: number
  riskWords: number
  suspiciousSegments: number
  speechRatio: number | null
  snrDb: number | null
  qualityScore: number | null
  enhancementApplied: boolean
  editedSegments: number
}

export function summarize(result: TranscriptionResult, edits: Edits): QualitySummary {
  const pending = result.segments.filter((s) => !isEdited(s, edits))
  const words: WordTiming[] = pending.flatMap((s) => s.words ?? [])
  const vad = result.vad_analysis
  return {
    avgWordConfidence: words.length
      ? words.reduce((a, w) => a + w.probability, 0) / words.length
      : null,
    warnWords: words.filter((w) => wordLevel(w.probability) === 'warn').length,
    riskWords: words.filter((w) => wordLevel(w.probability) === 'risk').length,
    suspiciousSegments: pending.filter((s) => s.is_suspicious).length,
    speechRatio: vad?.enabled && vad.original_duration && vad.processed_duration !== undefined
      ? vad.processed_duration / vad.original_duration
      : null,
    snrDb: result.signal_analysis?.snr_db ?? null,
    qualityScore: result.signal_analysis?.quality_score ?? null,
    enhancementApplied: !!result.enhanced_audio_available,
    editedSegments: result.segments.filter((s) => isEdited(s, edits)).length,
  }
}

/** 파형에 표시할 확인 필요 구간 (환각 의심 또는 위험 단어가 있는 세그먼트) */
export function reviewRegions(segments: TranscriptionSegment[], edits: Edits) {
  return segments
    .map((seg, i) => ({ seg, i }))
    .filter(({ seg }) => !isEdited(seg, edits)
      && (seg.is_suspicious || seg.words?.some((w) => w.probability < WORD_RISK)))
    .map(({ seg, i }) => ({
      start: seg.start,
      end: seg.end,
      index: i,
      level: (seg.is_suspicious ? 'risk' : 'warn') as 'risk' | 'warn',
    }))
}
