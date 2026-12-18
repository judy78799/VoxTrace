/**
 * 화자 표시: 화자 분리 이름표(SPEAKER_00 …)는 처음 말한 순서라 "화자 1, 화자 2"로 보이고,
 * 사용자가 붙인 이름이 있으면 그 이름을 쓴다. 누가 누구인지는 AI가 모르므로 자동으로 이름을 붙이지 않는다.
 */

import type { DiarizationInfo, TranscriptionSegment } from '../types'

/** 화자 색 (dataviz 기준 팔레트 dark, 앞 3개는 어느 두 색끼리도 구분됨). 항상 이름 글자와 함께 쓴다 */
const COLORS = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']
const OTHER = '#64748b'

export const speakerIndex = (label: string) => Number(label.match(/^SPEAKER_(\d+)$/)?.[1] ?? NaN)

export function speakerColor(label: string | null | undefined): string {
  if (!label) return OTHER
  const i = speakerIndex(label)
  return Number.isFinite(i) && i < COLORS.length ? COLORS[i] : OTHER
}

export function speakerName(label: string | null | undefined, names: Record<string, string>): string {
  if (!label) return '화자 모름'
  if (names[label]) return names[label]
  const i = speakerIndex(label)
  return Number.isFinite(i) ? `화자 ${i + 1}` : label
}

/** 화면에 쓰는 화자: 사용자가 고친 화자가 있으면 그것 */
export const speakerOf = (s: TranscriptionSegment) => s.edited_speaker ?? s.speaker ?? null

/** 이 전사에 나오는 화자 이름표 (번호 순) */
export function speakerLabels(segments: TranscriptionSegment[], info?: DiarizationInfo | null): string[] {
  const set = new Set<string>()
  for (const s of segments) {
    if (s.speaker) set.add(s.speaker)
    if (s.edited_speaker) set.add(s.edited_speaker)
  }
  const n = info?.found_speakers ?? 0
  for (let i = 0; i < n; i++) set.add(`SPEAKER_${String(i).padStart(2, '0')}`)
  return [...set].sort((a, b) => speakerIndex(a) - speakerIndex(b))
}

/**
 * 한 구간 안에 다른 화자의 말이 섞였을 수 있는지 (AI 구간 화자가 아닌 단어가 단어 시간의 25% 이상).
 * 사용자가 화자를 고친 구간은 판단하지 않는다.
 */
export function mixedShare(s: TranscriptionSegment): number {
  if (s.edited_speaker || !s.speaker || !s.words?.length) return 0
  let total = 0
  let other = 0
  for (const w of s.words) {
    const d = Math.max(w.end - w.start, 0.01)
    total += d
    if (w.speaker && w.speaker !== s.speaker) other += d
  }
  return total ? other / total : 0
}
export const MIXED_THRESHOLD = 0.25

export interface SpeakerStat {
  label: string
  segments: number
  seconds: number
  longest: TranscriptionSegment | null  // 누구인지 들어 볼 대표 구간
}

export function speakerStats(segments: TranscriptionSegment[], labels: string[]): SpeakerStat[] {
  return labels.map((label) => {
    const mine = segments.filter((s) => speakerOf(s) === label)
    const longest = mine.reduce<TranscriptionSegment | null>((a, s) => (!a || s.end - s.start > a.end - a.start ? s : a), null)
    return { label, segments: mine.length, seconds: mine.reduce((a, s) => a + (s.end - s.start), 0), longest }
  })
}
