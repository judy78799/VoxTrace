/**
 * Slice-based Error Analysis: 구간을 조건별로 나눠 어디서 오류가 몰리는지 계산한다.
 *
 * 정답이 있으면 CER(구간 합: 오류 글자 / 정답 글자), 없으면 신뢰도 70% 미만 단어 비율을 쓴다.
 */

import type { ErrorCategory, SegmentAnalysis, TranscriptAnalysis } from '../types/analysis'

export type SliceMetric = 'cer' | 'lowconf'

export interface Bin {
  label: string
  test: (s: SegmentAnalysis) => boolean
}

export interface SliceRow {
  label: string
  n: number
  seconds: number
  value: number | null  // 0-1
  insertionOnly: boolean  // 정답 글자 없이 삽입만 있음 (CER 정의 불가)
}

export interface SliceDef {
  key: string
  title: string
  question: string  // 이 slice로 답하려는 질문
  action: string  // 특정 칸에서 급락할 때의 개선 방향
  bins: Bin[]
}

const between = (get: (s: SegmentAnalysis) => number | null, lo: number, hi: number) =>
  (s: SegmentAnalysis) => { const v = get(s); return v !== null && v >= lo && v < hi }

function terciles(segments: SegmentAnalysis[], get: (s: SegmentAnalysis) => number | null, fmt: (v: number) => string): Bin[] {
  const values = segments.map(get).filter((v): v is number => v !== null).sort((a, b) => a - b)
  if (values.length < 6) return []
  const q1 = values[Math.floor(values.length / 3)]
  const q2 = values[Math.floor((values.length * 2) / 3)]
  return [
    { label: `하위 (< ${fmt(q1)})`, test: between(get, -Infinity, q1) },
    { label: `중간 (${fmt(q1)}–${fmt(q2)})`, test: between(get, q1, q2) },
    { label: `상위 (≥ ${fmt(q2)})`, test: between(get, q2, Infinity) },
  ]
}

export function sliceDefs(segments: SegmentAnalysis[]): SliceDef[] {
  return [
    {
      key: 'snr',
      title: '추정 SNR',
      question: '잡음이 큰 구간에서만 급락하는가?',
      action: '저SNR 칸만 높으면 잡음 제거(전처리) 교체·노이즈 증강을 먼저 검토',
      bins: [
        { label: '< 5 dB', test: between((s) => s.snr_db, -Infinity, 5) },
        { label: '5–10 dB', test: between((s) => s.snr_db, 5, 10) },
        { label: '10–15 dB', test: between((s) => s.snr_db, 10, 15) },
        { label: '15–20 dB', test: between((s) => s.snr_db, 15, 20) },
        { label: '≥ 20 dB', test: between((s) => s.snr_db, 20, Infinity) },
      ],
    },
    {
      key: 'level',
      title: '음량 (dBFS, 작게 녹음된 정도)',
      question: '목소리가 작은 구간이 더 틀리는가?',
      action: '하위 칸만 높으면 음량 평준화·게인 조정 실험',
      bins: terciles(segments, (s) => s.level_dbfs, (v) => v.toFixed(0)),
    },
    {
      key: 'hf',
      title: '고주파(4kHz 이상) 비율',
      question: '자음 대역이 깎인 구간이 더 틀리는가?',
      action: '하위 칸만 높으면 대역 손실 — 자음 혼동(음향적 혼동) 태그와 같이 확인',
      bins: terciles(segments, (s) => s.hf_ratio, (v) => `${(v * 100).toFixed(1)}%`),
    },
    {
      key: 'duration',
      title: '구간 길이',
      question: '짧은 단발화나 긴 구간에서 무너지는가?',
      action: '짧은 칸이 높으면 앞뒤 패딩, 긴 칸이 높으면 VAD 조각 최대 길이 조정',
      bins: [
        { label: '< 3초', test: between((s) => s.duration, 0, 3) },
        { label: '3–10초', test: between((s) => s.duration, 3, 10) },
        { label: '10–20초', test: between((s) => s.duration, 10, 20) },
        { label: '≥ 20초', test: between((s) => s.duration, 20, Infinity) },
      ],
    },
    {
      key: 'speed',
      title: '말 속도 (글자/초)',
      question: '빠르게 말한 구간이 더 틀리는가?',
      action: '빠른 칸이 높으면 조각을 더 잘게 나누거나 재생 속도 실험',
      bins: [
        { label: '< 5', test: between((s) => s.chars_per_sec, 0, 5) },
        { label: '5–7', test: between((s) => s.chars_per_sec, 5, 7) },
        { label: '7–9', test: between((s) => s.chars_per_sec, 7, 9) },
        { label: '≥ 9', test: between((s) => s.chars_per_sec, 9, Infinity) },
      ],
    },
    {
      key: 'gap',
      title: '앞 무음 길이',
      question: '긴 침묵 직후 구간에서 지어낸 말이 나오는가?',
      action: '긴 무음 칸이 높으면 VAD 임계값·hallucination_silence_threshold 조정',
      bins: [
        { label: '< 0.5초', test: between((s) => s.gap_before, 0, 0.5) },
        { label: '0.5–2초', test: between((s) => s.gap_before, 0.5, 2) },
        { label: '2–5초', test: between((s) => s.gap_before, 2, 5) },
        { label: '≥ 5초', test: between((s) => s.gap_before, 5, Infinity) },
      ],
    },
  ].filter((d) => d.bins.length > 0)
}

export function metricOf(segments: SegmentAnalysis[], metric: SliceMetric): { value: number | null; insertionOnly: boolean } {
  if (metric === 'cer') {
    const ref = segments.reduce((a, s) => a + (s.ref_chars ?? 0), 0)
    const err = segments.reduce((a, s) => a + (s.errors ?? 0), 0)
    if (ref === 0) return { value: null, insertionOnly: err > 0 }
    return { value: err / ref, insertionOnly: false }
  }
  const words = segments.reduce((a, s) => a + s.n_words, 0)
  const low = segments.reduce((a, s) => a + s.low_words, 0)
  return { value: words ? low / words : null, insertionOnly: false }
}

export function computeSlice(def: SliceDef, segments: SegmentAnalysis[], metric: SliceMetric): SliceRow[] {
  return def.bins.map((bin) => {
    const members = segments.filter(bin.test)
    const m = metricOf(members, metric)
    return {
      label: bin.label,
      n: members.length,
      seconds: members.reduce((a, s) => a + s.duration, 0),
      value: m.value,
      insertionOnly: m.insertionOnly,
    }
  })
}

/** 신뢰도 보정: 단어 확률 구간별 실제 오류 비율 (정답 대조된 단어만) */
export const CONFIDENCE_BINS = [0, 0.2, 0.4, 0.6, 0.7, 0.8, 0.9, 1.0001]

export interface CalibrationRow {
  label: string
  lo: number
  hi: number
  n: number
  errors: number
  rate: number | null
}

export function calibration(segments: SegmentAnalysis[]): CalibrationRow[] {
  const words = segments.flatMap((s) => s.words).filter((w) => w.is_error !== null)
  return CONFIDENCE_BINS.slice(0, -1).map((lo, i) => {
    const hi = CONFIDENCE_BINS[i + 1]
    const inBin = words.filter((w) => w.probability >= lo && w.probability < hi)
    const errors = inBin.filter((w) => w.is_error).length
    return {
      label: `${Math.round(lo * 100)}–${Math.min(100, Math.round(hi * 100))}%`,
      lo, hi, n: inBin.length, errors,
      rate: inBin.length ? errors / inBin.length : null,
    }
  })
}

/** 기준(threshold) 미만으로 표시한 단어가 실제 오류를 얼마나 맞히는지 */
export function thresholdStats(segments: SegmentAnalysis[], threshold: number) {
  const words = segments.flatMap((s) => s.words).filter((w) => w.is_error !== null)
  const flagged = words.filter((w) => w.probability < threshold)
  const unflagged = words.filter((w) => w.probability >= threshold)
  const wrong = words.filter((w) => w.is_error)
  const caught = flagged.filter((w) => w.is_error).length
  return {
    flagged: flagged.length,
    flaggedErrorRate: flagged.length ? caught / flagged.length : null,  // 표시한 것 중 실제 오류 (정밀도)
    unflaggedErrorRate: unflagged.length ? unflagged.filter((w) => w.is_error).length / unflagged.length : null,
    recall: wrong.length ? caught / wrong.length : null,  // 실제 오류 중 표시된 비율 (재현율)
    totalWords: words.length,
    totalErrors: wrong.length,
  }
}

export const CATEGORY_META: Record<ErrorCategory, { label: string; color: string; action: string }> = {
  acoustic: { label: '음향적 혼동', color: '#338ced', action: '전처리 강화 또는 음향 모델 미세조정' },
  hallucination: { label: '환각·반복', color: '#e76624', action: 'VAD 임계값, no_speech·반복 억제 디코딩 옵션 조정' },
  oov: { label: '고유명사·용어', color: '#00a888', action: 'initial_prompt에 용어 추가 또는 후처리 교정' },
  particle: { label: '조사·어미 탈락', color: '#d28e05', action: '후처리 맞춤법·문맥 보정' },
  other: { label: '기타', color: '#64748b', action: '메모를 모아 새 유형으로 나눌지 검토' },
}
export const CATEGORY_ORDER: ErrorCategory[] = ['acoustic', 'hallucination', 'oov', 'particle', 'other']

const pct = (v: number | null, d = 1) => (v === null ? '–' : `${(v * 100).toFixed(d)}%`)

/**
 * 실험노트에 붙일 요약 (Markdown). 공개 저장소에 올라갈 수 있으므로 숫자만 담고
 * 파일명·전사 문장·정답 문장은 넣지 않는다.
 */
export function analysisMarkdown(a: TranscriptAnalysis, metric: SliceMetric): string {
  const segs = a.segments
  const lines: string[] = []
  const today = new Date().toISOString().slice(0, 10)
  lines.push(`<!-- VoxTrace 오류 분석 요약 (${today} 생성, transcript ${a.transcript_id.slice(0, 8)}) -->`)
  lines.push('')
  lines.push(`- 모델: \`${a.model_version}\``)
  lines.push(`- 길이 ${(a.profile.duration / 60).toFixed(1)}분, 전사 구간 ${segs.length}개, 전사 구간 비율 ${pct(a.profile.speech_ratio, 0)}`)
  lines.push(`- 파일 SNR ${a.profile.snr_db?.toFixed(1) ?? '–'} dB, 잡음 바닥 ${a.profile.noise_floor_dbfs?.toFixed(1) ?? '–'} dBFS`)
  if (a.overall) {
    const o = a.overall
    lines.push(`- 정답: ${a.reference_source_transcript_id ? '전사 수정본으로 만듦 (AI 결과를 보고 고쳐서 CER이 낮게 나올 수 있음)' : '따로 받아 적음'}`)
    lines.push('')
    lines.push('| CER | sWER | S / D / I | 구간 사이 누락 |')
    lines.push('|---|---|---|---|')
    lines.push(`| ${pct(o.cer, 2)} | ${pct(o.swer, 2)} | ${o.substitutions} / ${o.deletions} / ${o.insertions} | ${o.missed_chars}자 |`)
    const t = thresholdStats(segs, 0.7)
    lines.push('')
    lines.push(`신뢰도 70% 미만 단어 ${t.flagged}개 중 실제 오류 ${pct(t.flaggedErrorRate, 0)}, 70% 이상 단어의 오류 ${pct(t.unflaggedErrorRate, 0)}, 실제 오류 단어 중 표시된 비율 ${pct(t.recall, 0)}`)
  }
  const metricName = metric === 'cer' ? 'CER' : '저신뢰 단어 비율'
  for (const def of sliceDefs(segs)) {
    lines.push('')
    lines.push(`**${def.title}** (${metricName})`)
    lines.push('')
    lines.push('| 구간 | 개수 | 시간(초) | 값 |')
    lines.push('|---|---|---|---|')
    for (const r of computeSlice(def, segs, metric)) {
      lines.push(`| ${r.label} | ${r.n} | ${r.seconds.toFixed(0)} | ${r.insertionOnly ? '삽입만' : pct(r.value)} |`)
    }
  }
  const tagged = segs.filter((s) => s.tag)
  if (tagged.length) {
    lines.push('')
    lines.push(`**오류 유형** (태그 ${tagged.length}개 구간)`)
    lines.push('')
    lines.push('| 유형 | 구간 수 | 비율 |')
    lines.push('|---|---|---|')
    for (const c of CATEGORY_ORDER) {
      const n = tagged.filter((s) => s.tag!.category === c).length
      if (n) lines.push(`| ${CATEGORY_META[c].label} | ${n} | ${pct(n / tagged.length, 0)} |`)
    }
  }
  return lines.join('\n') + '\n'
}
