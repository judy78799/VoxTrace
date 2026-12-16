/** 빠진 말 입력: AI가 인식하지 못한 말을 사용자가 듣고 직접 넣는다 */

import { useEffect, useRef, useState } from 'react'
import type { UtteranceInput } from '../../types/review'
import { formatTime } from '../../utils/format'

interface UtteranceFormProps {
  initial: UtteranceInput
  getTime: () => number
  onSave: (value: UtteranceInput) => Promise<void>
  onCancel: () => void
}

export function UtteranceForm({ initial, getTime, onSave, onCancel }: UtteranceFormProps) {
  const [value, setValue] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const textRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => { textRef.current?.focus() }, [])

  const save = async () => {
    if (!value.text.trim()) { setError('빠진 말을 입력해 주세요'); return }
    if (value.end <= value.start) { setError('끝 시각이 시작 시각보다 뒤여야 합니다'); return }
    setSaving(true)
    setError(null)
    try {
      await onSave({ ...value, text: value.text.trim() })
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
      setSaving(false)
    }
  }

  return (
    <div className="utterance-form" onClick={(e) => e.stopPropagation()}>
      <textarea
        ref={textRef}
        rows={2}
        value={value.text}
        disabled={saving}
        placeholder="들은 그대로 적어 주세요"
        onChange={(e) => setValue({ ...value, text: e.target.value })}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void save() }
          if (e.key === 'Escape') onCancel()
        }}
      />
      <div className="utterance-times">
        <span className="mono small">{formatTime(value.start, true)} – {formatTime(value.end, true)}</span>
        <button className="link-button small" onClick={() => {
          const start = getTime()
          setValue({ ...value, start, end: Math.max(value.end, start + 0.5) })
        }}>재생 위치를 시작으로</button>
        <button className="link-button small" onClick={() => setValue({ ...value, end: getTime() })}>재생 위치를 끝으로</button>
      </div>
      <div className="segment-edit-actions">
        <span className="muted small">Enter 저장 · Esc 취소</span>
        <button className="btn btn-ghost btn-sm" disabled={saving} onClick={onCancel}>취소</button>
        <button className="btn btn-primary btn-sm" disabled={saving} onClick={() => void save()}>
          {saving ? '저장 중…' : '저장'}
        </button>
      </div>
      {error && <div className="field-error">{error}</div>}
    </div>
  )
}
