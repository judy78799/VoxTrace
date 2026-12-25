/**
 * 다시 전사: 같은 녹음을 설정만 바꿔 새 전사로 만든다 (통제 실험 4단계).
 * 지금 전사의 설정으로 채워 두고, 바꾼 항목을 보여 준다. 정답 텍스트는 녹음에 붙어 있어 새 전사에도 쓰인다.
 */

import { useEffect, useRef, useState } from 'react'
import { api } from '../../services/api'
import type { EnhancementMethod, RunSettings } from '../../types'
import { ParticipantsInput } from '../ParticipantsInput'
import { ENHANCEMENT_LABELS, EnhancementMethodSelect, Toggle, type TranscribeOptions } from '../UploadPanel'

/** 서버 기본값 (backend: vad.detect_speech_chunks, asr.DECODE_OPTIONS) */
export const DEFAULT_VAD_THRESHOLD = 0.2
export const DEFAULT_SILENCE_THRESHOLD = 2.0

interface Form {
  enableVad: boolean
  vadThreshold: string
  silenceThreshold: string
  enableEnhancement: boolean
  enhancementMethod: EnhancementMethod
  initialPrompt: string
  enableDiarization: boolean
  numSpeakers: number | null
  participants: string[]
  participantsOrdered: boolean
}

const fromSettings = (s: RunSettings): Form => ({
  enableVad: s.enable_vad ?? true,
  vadThreshold: String(s.vad_threshold ?? DEFAULT_VAD_THRESHOLD),
  silenceThreshold: String(s.hallucination_silence_threshold ?? DEFAULT_SILENCE_THRESHOLD),
  enableEnhancement: s.enable_enhancement,
  enhancementMethod: s.enhancement_method ?? 'noisereduce',
  initialPrompt: s.initial_prompt ?? '',
  enableDiarization: s.enable_diarization,
  numSpeakers: s.num_speakers,
  participants: s.participants,
  participantsOrdered: s.participants_ordered,
})

const onOff = (v: boolean) => (v ? '켬' : '끔')

/** 기준 설정과 다른 항목 (사람이 읽는 문장) */
function changes(base: Form, f: Form): string[] {
  const out: string[] = []
  if (base.enableVad !== f.enableVad) out.push(`구간 나눠 전사 ${onOff(base.enableVad)} → ${onOff(f.enableVad)}`)
  if (f.enableVad && Number(base.vadThreshold) !== Number(f.vadThreshold)) out.push(`VAD 기준 ${base.vadThreshold} → ${f.vadThreshold}`)
  if (Number(base.silenceThreshold) !== Number(f.silenceThreshold)) out.push(`환각 침묵 기준 ${base.silenceThreshold}초 → ${f.silenceThreshold}초`)
  const enh = (x: Form) => (x.enableEnhancement ? ENHANCEMENT_LABELS[x.enhancementMethod] : '끔')
  if (base.enableEnhancement !== f.enableEnhancement) out.push(`잡음 제거 ${enh(base)} → ${enh(f)}`)
  else if (f.enableEnhancement && base.enhancementMethod !== f.enhancementMethod) {
    out.push(`잡음 제거 엔진 ${enh(base)} → ${enh(f)}`)
  }
  if (base.initialPrompt.trim() !== f.initialPrompt.trim()) {
    out.push(!base.initialPrompt.trim() ? '용어 목록 추가' : !f.initialPrompt.trim() ? '용어 목록 뺌' : '용어 목록 바꿈')
  }
  if (base.enableDiarization !== f.enableDiarization) out.push(`화자 나누기 ${onOff(base.enableDiarization)} → ${onOff(f.enableDiarization)}`)
  if (f.enableDiarization && base.numSpeakers !== f.numSpeakers) {
    out.push(`화자 수 ${base.numSpeakers ?? '자동'} → ${f.numSpeakers ?? '자동'}`)
  }
  return out
}

const inRange = (v: string, lo: number, hi: number) => v.trim() !== '' && Number(v) >= lo && Number(v) <= hi

interface Props {
  transcriptId: string
  onStart: (options: TranscribeOptions) => void
  onClose: () => void
}

export function RetranscribeDialog({ transcriptId, onStart, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [settings, setSettings] = useState<RunSettings | null>(null)
  const [base, setBase] = useState<Form | null>(null)
  const [form, setForm] = useState<Form | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    ref.current?.showModal()
    api.getRunSettings(transcriptId)
      .then((s) => { setSettings(s); setBase(fromSettings(s)); setForm(fromSettings(s)) })
      .catch((e) => setError(e instanceof Error ? e.message : '설정을 불러오지 못했습니다'))
  }, [transcriptId])

  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => f && { ...f, [k]: v })
  const diff = base && form ? changes(base, form) : []
  const vadOk = !form || !form.enableVad || inRange(form.vadThreshold, 0.05, 0.95)
  const silenceOk = !form || inRange(form.silenceThreshold, 0.5, 10)

  const start = () => {
    if (!form) return
    onStart({
      enableVad: form.enableVad,
      enableEnhancement: form.enableEnhancement,
      enhancementMethod: form.enhancementMethod,
      enableAutoFilter: false,
      initialPrompt: form.initialPrompt,
      enableDiarization: form.enableDiarization,
      numSpeakers: form.enableDiarization ? form.numSpeakers : null,
      participants: form.enableDiarization ? form.participants : [],
      participantsOrdered: form.enableDiarization && form.participantsOrdered,
      vadThreshold: form.enableVad ? Number(form.vadThreshold) : null,
      hallucinationSilenceThreshold: Number(form.silenceThreshold),
    })
  }

  return (
    <dialog ref={ref} className="dialog" onClose={onClose} onClick={(e) => { if (e.target === ref.current) ref.current?.close() }}>
      <div className="dialog-body">
        <h2>같은 녹음 다시 전사</h2>
        <p className="muted small">
          새 전사로 저장되고, 지금 전사와 검수 기록은 그대로 남습니다. 정답 텍스트는 녹음에 붙어 있어 새 전사에도 그대로 쓰이므로
          오류 분석 탭의 <strong>실행 비교</strong>에서 CER을 나란히 볼 수 있습니다.
        </p>

        {error && <div className="alert alert-error">{error}</div>}
        {!form && !error && <p className="muted">설정을 불러오는 중…</p>}
        {settings && !settings.known && (
          <p className="alert">이 전사는 설정 기록이 없는 예전 전사라 기본값으로 채웠습니다. 비교 기준으로 쓰려면 먼저 그대로 한 번 다시 전사하세요.</p>
        )}

        {form && (
          <div className="dialog-fields">
            <Toggle
              checked={form.enableVad}
              onChange={(v) => set('enableVad', v)}
              title="발화 구간별로 나눠 전사 (VAD)"
              hint="끄면 파일 전체를 한 번에 전사합니다. 같은 말이 반복되는 오류가 생기기 쉽습니다."
            />
            <label className="field field-inline">
              <span className="field-label">VAD 기준 <em>0.05–0.95, 기본 {DEFAULT_VAD_THRESHOLD}</em></span>
              <input type="number" step={0.05} min={0.05} max={0.95} value={form.vadThreshold} disabled={!form.enableVad}
                onChange={(e) => set('vadThreshold', e.target.value)} />
              <span className="field-hint">낮추면 작은 소리도 말로 보고 전사합니다 → 빠뜨림은 줄고 지어냄은 늘 수 있습니다. 높이면 반대입니다.</span>
            </label>
            <label className="field field-inline">
              <span className="field-label">환각 침묵 기준 (초) <em>0.5–10, 기본 {DEFAULT_SILENCE_THRESHOLD}</em></span>
              <input type="number" step={0.5} min={0.5} max={10} value={form.silenceThreshold}
                onChange={(e) => set('silenceThreshold', e.target.value)} />
              <span className="field-hint">이보다 긴 침묵 옆에서 미심쩍은 말이 나오면 버립니다. 낮출수록 엄격해 지어냄은 줄고 빠뜨림은 늘 수 있습니다.</span>
            </label>
            <Toggle
              checked={form.enableEnhancement}
              onChange={(v) => set('enableEnhancement', v)}
              title="배경 잡음 제거"
              hint="별도 파일로 만들어 인식에 씁니다. 원본은 바뀌지 않습니다."
            />
            {form.enableEnhancement && (
              <EnhancementMethodSelect value={form.enhancementMethod} onChange={(v) => set('enhancementMethod', v)} />
            )}
            {form.enableEnhancement && settings?.enable_enhancement && !settings.enhancement_method && (
              <p className="field-hint enhancement-method">지금 전사는 엔진 기록이 없는 예전 전사입니다 (당시엔 대부분 noisereduce로 대신 돌았습니다).</p>
            )}
            <Toggle
              checked={form.enableDiarization}
              onChange={(v) => set('enableDiarization', v)}
              title="화자 나누기"
              hint="화자 이름은 새 전사에서 다시 붙여야 합니다 (화자 번호가 달라질 수 있음)."
            />
            {form.enableDiarization && (
              <ParticipantsInput
                numSpeakers={form.numSpeakers}
                participants={form.participants}
                participantsOrdered={form.participantsOrdered}
                onChange={({ numSpeakers, participants, participantsOrdered }) => setForm((f) => f && { ...f, numSpeakers, participants, participantsOrdered })}
              />
            )}
            <label className="field">
              <span className="field-label">인식 힌트 · 전문 용어 <em>선택</em></span>
              <textarea value={form.initialPrompt} onChange={(e) => set('initialPrompt', e.target.value)} maxLength={1000} rows={2} />
            </label>
          </div>
        )}

        {form && (
          <div className={`dialog-diff ${diff.length > 1 ? 'warn' : ''}`}>
            {diff.length === 0 ? (
              <span>바꾼 설정이 없습니다. 같은 설정을 다시 돌리면 실행마다 결과가 얼마나 흔들리는지 잴 수 있습니다.</span>
            ) : (
              <>
                <span>바꾼 설정 {diff.length}개: {diff.join(', ')}</span>
                {diff.length > 1 && <span className="small">두 개 이상 바꾸면 어느 쪽 때문에 CER이 변했는지 알 수 없습니다. 통제 실험은 하나만 바꾸세요.</span>}
              </>
            )}
          </div>
        )}

        <div className="dialog-actions">
          <button className="btn btn-ghost btn-sm" onClick={() => ref.current?.close()}>취소</button>
          <button className="btn btn-primary btn-sm" disabled={!form || !vadOk || !silenceOk} onClick={start}>
            {!vadOk || !silenceOk ? '범위 밖 값이 있습니다' : '다시 전사'}
          </button>
        </div>
      </div>
    </dialog>
  )
}
