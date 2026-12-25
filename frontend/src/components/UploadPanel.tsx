/**
 * 업로드 화면: 파일 선택 → (선택) 전사 옵션 → 전사 시작
 */

import { useRef, useState } from 'react'
import { formatFileSize } from '../utils/format'
import type { EnhancementMethod } from '../types'
import { ParticipantsInput } from './ParticipantsInput'

export interface TranscribeOptions {
  enableEnhancement: boolean
  /** 기본 noisereduce. 두 엔진 모두 비교 실험에서 원본보다 나빴다 (docs/2026-12-23-noisereduce-experiment.md). 실패하면 다른 엔진으로 바꾸지 않고 원본으로 전사한다 */
  enhancementMethod?: EnhancementMethod
  enableVad: boolean
  enableAutoFilter: boolean
  initialPrompt: string
  /** 통제 실험용. 비우면 서버 기본값 (VAD 0.2, 환각 침묵 2.0초) */
  vadThreshold?: number | null
  hallucinationSilenceThreshold?: number | null
  /** 화자 분리 (2026-12-19). 화자 수 null = 모름 → 자동 추정 */
  enableDiarization?: boolean
  numSpeakers?: number | null
  participants?: string[]
  /** 참여자를 말을 먼저 시작한 순서로 적었음 */
  participantsOrdered?: boolean
}

/** 참여자 이름을 인식 힌트(initial_prompt) 앞에 붙인다. 이미 들어 있는 이름은 다시 넣지 않는다 */
export function promptWithNames(prompt: string, names: string[]): string {
  const missing = names.filter((n) => !prompt.includes(n))
  if (!missing.length) return prompt.trim()
  return [missing.join(', '), prompt.trim()].filter(Boolean).join('. ')
}

interface UploadPanelProps {
  busy: boolean
  error: string | null
  onStart: (file: File, options: TranscribeOptions) => void
}

const MAX_SIZE = 500 * 1024 * 1024

export function UploadPanel({ busy, error, onStart }: UploadPanelProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [options, setOptions] = useState<TranscribeOptions>({
    enableEnhancement: false,
    enhancementMethod: 'noisereduce',
    enableVad: true,
    enableAutoFilter: false,
    initialPrompt: '',
    enableDiarization: true,
    numSpeakers: null,
    participants: [],
    participantsOrdered: false,
  })
  const [namesAsHint, setNamesAsHint] = useState(false)

  const pick = (f: File | null | undefined) => {
    if (!f) return
    if (!f.type.startsWith('audio/') && !/\.(aiff?|wav|mp3|m4a|flac|ogg|webm)$/i.test(f.name)) {
      setLocalError('오디오 파일만 올릴 수 있습니다')
      return
    }
    if (f.size > MAX_SIZE) {
      setLocalError(`파일이 너무 큽니다 (최대 500MB, 현재 ${formatFileSize(f.size)})`)
      return
    }
    setLocalError(null)
    setFile(f)
  }

  const set = <K extends keyof TranscribeOptions>(key: K, value: TranscribeOptions[K]) =>
    setOptions((o) => ({ ...o, [key]: value }))

  const shownError = localError ?? error

  return (
    <div className="upload-card">
      <div className="upload-heading">
        <h1>새 전사</h1>
        <p>잡음이 많거나 작게 녹음된 음성도 신뢰도와 함께 받아 적습니다.</p>
      </div>

      <div
        className={`dropzone ${dragging ? 'dragging' : ''} ${file ? 'has-file' : ''}`}
        onClick={() => inputRef.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); pick(e.dataTransfer.files[0]) }}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') inputRef.current?.click() }}
      >
        {file ? (
          <div className="dropzone-file">
            <WaveIcon />
            <div>
              <div className="dropzone-file-name">{file.name}</div>
              <div className="dropzone-file-meta">{formatFileSize(file.size)} · 다른 파일을 고르려면 클릭</div>
            </div>
          </div>
        ) : (
          <>
            <WaveIcon />
            <div className="dropzone-title">오디오 파일을 끌어다 놓거나 클릭해서 고르세요</div>
            <div className="dropzone-hint">WAV · AIFF · MP3 · M4A · FLAC, 최대 500MB</div>
          </>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept="audio/*,.aif,.aiff"
        hidden
        onChange={(e) => pick(e.target.files?.[0])}
      />

      <section className="upload-speakers" aria-label="화자">
        <Toggle
          checked={!!options.enableDiarization}
          onChange={(v) => set('enableDiarization', v)}
          title="화자 나누기"
          hint="누가 말했는지 구간마다 화자를 붙입니다. 7분 녹음에 20초 정도 더 걸립니다."
        />
        {options.enableDiarization && (
          <ParticipantsInput
            numSpeakers={options.numSpeakers ?? null}
            participants={options.participants ?? []}
            participantsOrdered={!!options.participantsOrdered}
            onChange={({ numSpeakers, participants, participantsOrdered }) => setOptions((o) => ({ ...o, numSpeakers, participants, participantsOrdered }))}
          />
        )}
        {options.enableDiarization && (options.participants?.length ?? 0) > 0 && (
          <label className="check">
            <input type="checkbox" checked={namesAsHint} onChange={(e) => setNamesAsHint(e.target.checked)} />
            이름을 인식 힌트에도 넣기 <span className="muted small">— 이름을 더 정확히 받아 적지만, 조용한 구간에 이름이 지어내져 나올 수 있습니다</span>
          </label>
        )}
      </section>

      <label className="field">
        <span className="field-label">인식 힌트 · 전문 용어 <em>선택</em></span>
        <textarea
          value={options.initialPrompt}
          onChange={(e) => set('initialPrompt', e.target.value)}
          maxLength={1000}
          rows={2}
          placeholder="예: 회의록. 연차, 결재, 정산"
        />
        <span className="field-hint">
          인식률을 높여 주지만, 소리가 거의 없는 구간에 이 문구가 그대로 나올 수 있습니다. 그런 구간은 낮은 신뢰도로 표시됩니다.
        </span>
      </label>

      <button className="link-button" onClick={() => setShowAdvanced((v) => !v)} aria-expanded={showAdvanced}>
        {showAdvanced ? '▾' : '▸'} 고급 설정
      </button>
      {showAdvanced && (
        <div className="advanced">
          <Toggle
            checked={options.enableVad}
            onChange={(v) => set('enableVad', v)}
            title="발화 구간별로 나눠 전사"
            hint="끄면 파일 전체를 한 번에 전사합니다. 같은 말이 반복되는 오류가 생기기 쉽습니다."
          />
          <Toggle
            checked={options.enableEnhancement}
            onChange={(v) => set('enableEnhancement', v)}
            title="배경 잡음 제거"
            hint="별도 파일로 만들어 인식에 쓰고, 결과 화면에서 원본과 바꿔 들어 볼 수 있습니다. 원본은 바뀌지 않습니다."
          />
          {options.enableEnhancement && (
            <EnhancementMethodSelect value={options.enhancementMethod ?? 'noisereduce'} onChange={(v) => set('enhancementMethod', v)} />
          )}
          <Toggle
            checked={options.enableAutoFilter}
            onChange={(v) => set('enableAutoFilter', v)}
            title="환각 의심 구간 숨기기"
            hint="지우지 않고 접어 둡니다. 결과 화면에서 다시 펼칠 수 있습니다."
          />
        </div>
      )}

      {shownError && <div className="alert alert-error">{shownError}</div>}

      <button
        className="btn btn-primary btn-block"
        disabled={!file || busy}
        onClick={() => {
          if (!file) return
          const names = options.enableDiarization ? options.participants ?? [] : []
          onStart(file, {
            ...options,
            participants: names,
            numSpeakers: options.enableDiarization ? options.numSpeakers : null,
            initialPrompt: namesAsHint && names.length ? promptWithNames(options.initialPrompt, names) : options.initialPrompt,
          })
        }}
      >
        {busy ? '업로드 중…' : '전사 시작'}
      </button>
    </div>
  )
}

export const ENHANCEMENT_LABELS: Record<EnhancementMethod, string> = {
  deepfilternet: 'DeepFilterNet',
  noisereduce: 'noisereduce',
}

export function EnhancementMethodSelect({ value, onChange }: { value: EnhancementMethod; onChange: (v: EnhancementMethod) => void }) {
  return (
    <label className="field field-inline enhancement-method">
      <span className="field-label">잡음 제거 엔진</span>
      <select value={value} onChange={(e) => onChange(e.target.value as EnhancementMethod)}>
        <option value="noisereduce">noisereduce (스펙트럼 차감, 빠름, 실험에서 원본보다 나빴음)</option>
        <option value="deepfilternet">DeepFilterNet3 (신경망, 실험에서 원본보다 나빴음)</option>
      </select>
      <span className="field-hint">정답이 있는 녹음 2개에서 두 엔진 모두 원본보다 나빴습니다. 파일 전체 CER이 noisereduce는 +20~48%p, DeepFilterNet은 +4~23%p 올랐습니다 (말소리까지 깎아 작은 발화가 사라지고 그 자리에 말을 지어냄). 끄는 것을 권합니다. 실패하면 다른 엔진으로 바꾸지 않고 원본으로 전사합니다.</span>
    </label>
  )
}

export function Toggle({ checked, onChange, title, hint }: {
  checked: boolean
  onChange: (v: boolean) => void
  title: string
  hint: string
}) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="toggle-track" aria-hidden />
      <span className="toggle-text">
        <span className="toggle-title">{title}</span>
        <span className="toggle-hint">{hint}</span>
      </span>
    </label>
  )
}

function WaveIcon() {
  return (
    <svg className="wave-icon" viewBox="0 0 48 32" aria-hidden>
      {[6, 14, 22, 10, 26, 16, 8, 20, 12].map((h, i) => (
        <rect key={i} x={2 + i * 5} y={16 - h / 2} width="3" height={h} rx="1.5" />
      ))}
    </svg>
  )
}
