/** 같은 녹음의 전사(실행)끼리 설정과 지표를 비교한다 (통제 실험 4단계) */

import type { RunSettings, RunSummary } from '../types'

const DEFAULT_VAD = 0.2
const DEFAULT_SILENCE = 2.0
const onOff = (v: boolean) => (v ? '켬' : '끔')

/** base와 다른 설정 (사람이 읽는 짧은 문장). 기록이 없으면 null */
export function settingsDiff(base: RunSettings, run: RunSettings): string[] | null {
  if (!base.known || !run.known) return null
  const out: string[] = []
  if (base.enable_vad !== run.enable_vad) out.push(`구간 나눔 ${onOff(!!run.enable_vad)}`)
  else if (run.enable_vad && (base.vad_threshold ?? DEFAULT_VAD) !== (run.vad_threshold ?? DEFAULT_VAD)) {
    out.push(`VAD ${base.vad_threshold ?? DEFAULT_VAD}→${run.vad_threshold ?? DEFAULT_VAD}`)
  }
  const bs = base.hallucination_silence_threshold ?? DEFAULT_SILENCE
  const rs = run.hallucination_silence_threshold ?? DEFAULT_SILENCE
  if (bs !== rs) out.push(`환각 침묵 ${bs}→${rs}초`)
  if (base.enable_enhancement !== run.enable_enhancement) {
    out.push(`잡음 제거 ${run.enable_enhancement ? run.enhancement_method ?? '켬 (엔진 기록 없음)' : '끔'}`)
  } else if (run.enable_enhancement && base.enhancement_method !== run.enhancement_method) {
    out.push(`잡음 제거 엔진 ${base.enhancement_method ?? '기록 없음'}→${run.enhancement_method ?? '기록 없음'}`)
  }
  const bp = (base.initial_prompt ?? '').trim()
  const rp = (run.initial_prompt ?? '').trim()
  if (bp !== rp) out.push(!bp ? '용어 목록 추가' : !rp ? '용어 목록 뺌' : '용어 목록 바꿈')
  if (base.enable_diarization !== run.enable_diarization) out.push(`화자 나누기 ${onOff(run.enable_diarization)}`)
  else if (run.enable_diarization && base.num_speakers !== run.num_speakers) out.push(`화자 수 ${run.num_speakers ?? '자동'}`)
  return out
}

const pct = (v: number | null, d = 1) => (v === null ? '–' : `${(v * 100).toFixed(d)}%`)

/**
 * 실험노트 5절에 붙일 표. 공개 저장소에 올라갈 수 있으므로 용어 목록 내용은 넣지 않는다.
 */
export function runsMarkdown(runs: RunSummary[], baseId: string): string {
  const base = runs.find((r) => r.transcript_id === baseId)
  const lines = [
    `<!-- 기준 = transcript ${baseId.slice(0, 8)}, 지표는 AI 원문 기준 -->`,
    '',
    '| 실행 (transcript) | 기준 대비 바뀐 설정 | CER | sWER | S / D / I | 구간 사이 누락 | 처리 시간 |',
    '|---|---|---|---|---|---|---|',
  ]
  for (const r of runs) {
    const diff = r.transcript_id === baseId ? '기준' : base ? settingsDiff(base.settings, r.settings) : null
    const diffText = typeof diff === 'string' ? diff : diff === null ? '설정 기록 없음' : diff.length ? diff.join(', ') : '같음'
    const sdi = r.substitutions === null ? '–' : `${r.substitutions} / ${r.deletions} / ${r.insertions}`
    lines.push(`| \`${r.transcript_id.slice(0, 8)}\` | ${diffText} | ${pct(r.cer, 2)} | ${pct(r.swer, 2)} | ${sdi} | ${r.missed_chars ?? '–'}자 | ${r.processing_time?.toFixed(0) ?? '–'}초 |`)
  }
  return lines.join('\n') + '\n'
}
