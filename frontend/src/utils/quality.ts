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

/** 사용자가 듣고 확인한 구간 id. 수정한 구간과 마찬가지로 경고에서 빠진다 */
export type Reviewed = ReadonlySet<string>

const NONE: Reviewed = new Set()

function isResolved(seg: TranscriptionSegment, edits: Edits, reviewed: Reviewed): boolean {
  return isEdited(seg, edits) || (!!seg.id && reviewed.has(seg.id))
}

/** 말소리가 없다고 표시한 구간 (AI가 지어낸 말) */
export function isNoSpeech(seg: TranscriptionSegment, edits: Edits): boolean {
  return isEdited(seg, edits) && edits[seg.id!] === ''
}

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

/** 확인 필요 목록: 환각 의심 구간 + 신뢰도가 매우 낮은 단어 (수정하거나 확인한 구간 제외) */
export function reviewItems(segments: TranscriptionSegment[], edits: Edits, reviewed: Reviewed = NONE): ReviewItem[] {
  const items: ReviewItem[] = []
  segments.forEach((seg, i) => {
    if (isResolved(seg, edits, reviewed)) return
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

/** 단어 신뢰도가 저장된 전사인지 (2026-12-15 이전 전사는 없다) */
export function hasWordConfidence(segments: TranscriptionSegment[]): boolean {
  return segments.some((s) => !!s.words?.length)
}

/** DB에 저장돼 있던 사용자 수정 */
export function savedEdits(segments: TranscriptionSegment[]): Edits {
  return Object.fromEntries(
    segments.filter((s) => s.id && s.edited_text != null).map((s) => [s.id!, s.edited_text!]),
  )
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
    speechRatio: vad?.enabled && vad.original_duration && vad.processed_duration != null
      ? vad.processed_duration / vad.original_duration
      : null,
    snrDb: result.signal_analysis?.snr_db ?? null,
    qualityScore: result.signal_analysis?.quality_score ?? null,
    enhancementApplied: !!(result.enhanced_audio_available || result.enhancement_requested),
    editedSegments: result.segments.filter((s) => isEdited(s, edits)).length,
  }
}

/** 파형에 표시할 확인 필요 구간 (환각 의심 또는 위험 단어가 있는 세그먼트) */
export function reviewRegions(segments: TranscriptionSegment[], edits: Edits, reviewed: Reviewed = NONE) {
  return segments
    .map((seg, i) => ({ seg, i }))
    .filter(({ seg }) => !isResolved(seg, edits, reviewed)
      && (seg.is_suspicious || seg.words?.some((w) => w.probability < WORD_RISK)))
    .map(({ seg, i }) => ({
      start: seg.start,
      end: seg.end,
      index: i,
      level: (seg.is_suspicious ? 'risk' : 'warn') as 'risk' | 'warn',
    }))
}

export type SortMode = 'time' | 'confidence' | 'lowWords'

export const SORT_OPTIONS: { value: SortMode; label: string; hint: string }[] = [
  { value: 'time', label: '시간 순서', hint: '녹음 순서대로' },
  { value: 'confidence', label: '신뢰도 낮은 순', hint: '환각 의심 구간을 맨 앞에 두고, 평균 단어 신뢰도가 낮은 구간부터' },
  { value: 'lowWords', label: '70% 미만 단어 많은 순', hint: '환각 의심 구간을 맨 앞에 두고, 신뢰도 70% 미만 단어가 많은 구간부터' },
]

export function meanWordConfidence(seg: TranscriptionSegment): number | null {
  const words = seg.words
  return words?.length ? words.reduce((a, w) => a + w.probability, 0) / words.length : null
}

export function lowWordCount(seg: TranscriptionSegment): number {
  return seg.words?.filter((w) => w.probability < WORD_WARN).length ?? 0
}

/**
 * 들어볼 순서대로 정렬한 세그먼트 번호 목록 (원래 배열은 그대로 둔다).
 * 시간 순서가 아니면 이미 확인했거나 수정한 구간과 단어 신뢰도가 없는 구간은 뒤로 보낸다.
 */
export function sortedIndices(
  segments: TranscriptionSegment[], edits: Edits, mode: SortMode, reviewed: Reviewed = NONE,
): number[] {
  const indices = segments.map((_, i) => i)
  if (mode === 'time') return indices
  const group = (s: TranscriptionSegment) => {
    if (isResolved(s, edits, reviewed)) return 3
    if (s.is_suspicious) return 0
    return s.words?.length ? 1 : 2
  }
  return indices.sort((a, b) => {
    const x = segments[a]
    const y = segments[b]
    const byGroup = group(x) - group(y)
    if (byGroup) return byGroup
    if (mode === 'lowWords') {
      const byCount = lowWordCount(y) - lowWordCount(x)
      if (byCount) return byCount
    }
    return (meanWordConfidence(x) ?? 1) - (meanWordConfidence(y) ?? 1) || a - b
  })
}

const ENGINE_NAMES: Record<string, string> = { deepfilternet: 'DeepFilterNet', noisereduce: 'noisereduce' }

/** 잡음 제거에 실제로 쓴 엔진 (실패·예전 전사는 그렇다고 말한다) */
export function enhancementText(result: TranscriptionResult): string {
  const e = result.enhancement
  if (!e) return result.enhanced_audio_available ? '적용' : result.enhancement_requested ? '적용 (파일 없음)' : '사용 안 함'
  if (!e.requested) return '사용 안 함'
  if (!e.recorded) return '적용 · 엔진 기록 없음 (예전 전사)'
  if (e.error) return `실패 → 원본으로 전사 (${ENGINE_NAMES[e.method ?? ''] ?? e.method})`
  const name = e.model && e.model !== e.method ? e.model : ENGINE_NAMES[e.method ?? ''] ?? e.method
  return `${name}${e.version ? ` ${e.version}` : ''}${e.processing_time != null ? ` · ${e.processing_time.toFixed(0)}초` : ''}`
}
