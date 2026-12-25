/**
 * 화자 정보 입력: 화자 수와 참여자 이름.
 * 이름은 화자 분리 결과(화자 1, 화자 2 …)에 사람 이름을 붙일 때 고를 목록이다.
 * 누가 어느 화자인지는 AI가 모르므로 전사 후 '화자 이름 맞추기' 창에서 들어 보고 정한다.
 * 말을 먼저 시작한 사람부터 적었다고 표시하면 그 창에서 그 순서대로 미리 골라 둔다 (확정은 사용자가 한다).
 */

import { useState } from 'react'

export const MAX_SPEAKERS = 10

interface Next { numSpeakers: number | null; participants: string[]; participantsOrdered: boolean }

interface Props {
  numSpeakers: number | null
  participants: string[]
  participantsOrdered: boolean
  onChange: (next: Next) => void
  disabled?: boolean
}

export function ParticipantsInput({ numSpeakers, participants, participantsOrdered, onChange: emit, disabled }: Props) {
  const [draft, setDraft] = useState('')
  const onChange = (next: Omit<Next, 'participantsOrdered'> & { participantsOrdered?: boolean }) =>
    emit({ participantsOrdered, ...next })

  const add = (raw: string) => {
    const names = raw.split(/[,\n]/).map((n) => n.trim().replace(/\s+/g, ' ').slice(0, 50)).filter(Boolean)
    const next = [...participants]
    for (const n of names) if (!next.includes(n) && next.length < MAX_SPEAKERS) next.push(n)
    if (next.length !== participants.length) onChange({ numSpeakers, participants: next })
    setDraft('')
  }
  const remove = (name: string) => onChange({ numSpeakers, participants: participants.filter((p) => p !== name) })

  const mismatch = numSpeakers !== null && participants.length > 0 && participants.length !== numSpeakers

  return (
    <div className="participants">
      <label className="field">
        <span className="field-label">화자 수</span>
        <select
          value={numSpeakers ?? ''}
          disabled={disabled}
          onChange={(e) => onChange({ numSpeakers: e.target.value ? Number(e.target.value) : null, participants })}
        >
          <option value="">모름 (자동으로 추정)</option>
          {Array.from({ length: MAX_SPEAKERS }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{n}명</option>)}
        </select>
        <span className="field-hint">알면 넣어 주세요. 자동 추정은 화자를 더 많이 나눌 수 있습니다.</span>
      </label>

      <div className="field">
        <span className="field-label">참여자 이름 <em>선택</em></span>
        <div className={`chip-input ${disabled ? 'is-disabled' : ''}`}>
          {participants.map((p) => (
            <span key={p} className="chip chip-person">
              {p}
              <button type="button" aria-label={`${p} 빼기`} disabled={disabled} onClick={() => remove(p)}>×</button>
            </span>
          ))}
          <input
            value={draft}
            disabled={disabled || participants.length >= MAX_SPEAKERS}
            placeholder={participants.length ? '' : '이름을 쓰고 Enter (쉼표로 여러 명)'}
            aria-label="참여자 이름"
            onChange={(e) => { if (e.target.value.includes(',')) add(e.target.value); else setDraft(e.target.value) }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return
              if (e.key === 'Enter') { e.preventDefault(); add(draft) }
              if (e.key === 'Backspace' && !draft && participants.length) remove(participants[participants.length - 1])
            }}
            onBlur={() => draft.trim() && add(draft)}
          />
        </div>
        <span className="field-hint">
          <strong>말을 먼저 시작한 사람부터</strong> 적어 주세요. 전사가 끝나면 화자마다 목소리를 들어 보고 이름을 맞춥니다.
          이름은 이 컴퓨터의 DB에만 저장됩니다.
        </span>
        {participants.length > 1 && (
          <label className="check-inline">
            <input
              type="checkbox"
              checked={participantsOrdered}
              disabled={disabled}
              onChange={(e) => onChange({ numSpeakers, participants, participantsOrdered: e.target.checked })}
            />
            <span>말을 먼저 시작한 순서대로 적었어요 <span className="muted">(맞추기 창에서 이 순서로 미리 골라 둡니다)</span></span>
          </label>
        )}
        {participants.length > 0 && numSpeakers === null && (
          <button type="button" className="link-button small" disabled={disabled}
            onClick={() => onChange({ numSpeakers: participants.length, participants })}>
            화자 수를 {participants.length}명으로 정하기
          </button>
        )}
        {mismatch && (
          <span className="field-hint warn">
            화자 수({numSpeakers}명)와 이름 수({participants.length}명)가 다릅니다. 말하지 않은 사람이 있거나 이름을 모르는 사람이 있으면 괜찮습니다.
          </span>
        )}
      </div>
    </div>
  )
}
