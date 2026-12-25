/**
 * 화자 이름 맞추기: 전사가 끝나면 화자 분리가 찾은 화자마다 대표 구간을 들어 보고 참여자 이름을 고른다.
 *
 * - AI는 누가 누구인지 모른다. 이름은 사용자가 [확정]을 눌러야 저장된다
 * - '말한 순서대로 적었다'고 했으면 처음 말한 순서로 미리 골라 두지만, 확정 전이라고 표시한다
 * - 한 명을 빼고 모두 고르면 마지막 한 명은 남은 이름으로 채운다 ('남은 이름' 표시)
 * - 저장은 한 번에 (PUT /speakers), transcript_edits에 한 줄로 남는다
 */

import { useEffect, useRef, useState } from 'react'
import type { DiarizationInfo, TranscriptionSegment } from '../../types'
import { formatTime } from '../../utils/format'
import { initialMatch, pickName, speakerColor, speakerName, speakerStats } from '../../utils/speakers'

interface Props {
  info: DiarizationInfo
  labels: string[]
  segments: TranscriptionSegment[]
  names: Record<string, string>
  audioAvailable: boolean
  onPlay: (segmentIndex: number) => void
  onSave: (names: Record<string, string>) => Promise<void>
  /** 닫기 (저장하지 않음). '나중에'면 다시 묻지 않는다 */
  onClose: (later: boolean) => void
}

export function SpeakerMatchDialog({ info, labels, segments, names, audioAvailable, onPlay, onSave, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [state] = useState(() => initialMatch(labels, info.participants, names, info.participants_ordered))
  const [draft, setDraft] = useState<Record<string, string>>(state.draft)
  const [guessed, setGuessed] = useState<Set<string>>(state.guessed)
  const [filled, setFilled] = useState<string | null>(null)
  const [heard, setHeard] = useState<Set<string>>(new Set())
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => { ref.current?.showModal() }, [])

  const stats = speakerStats(segments, labels)
  const choices = [...new Set([...info.participants, ...Object.values(names)])]
  const missing = labels.filter((l) => !draft[l])

  const choose = (label: string, name: string) => {
    const r = pickName(labels, info.participants, draft, label, draft[label] === name ? '' : name)
    setDraft(r.draft)
    setFilled(r.filled)
    setGuessed((g) => {
      const next = new Set(g)
      next.delete(label)
      if (r.filled) next.delete(r.filled)
      return next
    })
  }

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      // 이름을 뗀 화자도 보내야 서버에서 지워진다
      await onSave(Object.fromEntries(labels.map((l) => [l, draft[l] ?? ''])))
      ref.current?.close()
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
    } finally {
      setSaving(false)
    }
  }

  return (
    <dialog ref={ref} className="dialog" onClose={() => onClose(false)} aria-labelledby="speaker-match-title">
      <div className="dialog-body">
      <h2 id="speaker-match-title">화자 이름 맞추기</h2>
      <p className="muted small">
        AI는 목소리가 다른 {labels.length}명을 찾았지만 누가 누구인지는 모릅니다.
        ▶로 들어 보고 이름을 고르세요. {labels.length > 1 && '한 명만 남으면 남은 이름이 자동으로 들어갑니다.'}
      </p>
      {info.participants_ordered && state.guessed.size > 0 && (
        <p className="dialog-diff warn">
          말한 순서대로 적었다고 하셔서 처음 말한 순서로 미리 골라 두었습니다. 들어 보고 맞는지 확인해 주세요.
        </p>
      )}

      <ul className="match-list">
        {stats.map((s) => {
          const idx = s.longest ? segments.indexOf(s.longest) : -1
          const current = draft[s.label] ?? ''
          return (
            <li key={s.label} className="match-item">
              <div className="match-head">
                <span className="speaker-dot" style={{ background: speakerColor(s.label) }} aria-hidden />
                <strong>{speakerName(s.label, {})}</strong>
                <span className="muted small">{s.segments}구간 · {formatTime(s.seconds)}</span>
                <button
                  className="btn btn-secondary btn-sm match-play"
                  disabled={idx < 0 || !audioAvailable}
                  title={!audioAvailable ? '원본 녹음이 없어 들을 수 없습니다' : s.longest ? `${formatTime(s.longest.start)}부터 ${(s.longest.end - s.longest.start).toFixed(0)}초` : undefined}
                  onClick={() => { onPlay(idx); setHeard((h) => new Set(h).add(s.label)) }}
                >
                  ▶ {heard.has(s.label) ? '다시 듣기' : '목소리 듣기'}
                </button>
              </div>
              {s.longest && <p className="match-sample muted small">“{s.longest.text.trim().slice(0, 60)}”</p>}
              <div className="match-choices" role="radiogroup" aria-label={`${speakerName(s.label, {})} 이름`}>
                {choices.map((name) => (
                  <button
                    key={name}
                    role="radio"
                    aria-checked={current === name}
                    className={`chip chip-person match-choice ${current === name ? 'on' : ''}`}
                    onClick={() => choose(s.label, name)}
                  >
                    {name}
                  </button>
                ))}
              </div>
              {current && guessed.has(s.label) && <span className="chip chip-muted small">순서로 미리 고름 · 확인 전</span>}
              {current && filled === s.label && <span className="chip chip-muted small">남은 이름</span>}
            </li>
          )
        })}
      </ul>

      {missing.length > 0 && (
        <p className="muted small">
          이름 없이 둔 화자는 전사에 “{speakerName(missing[0], {})}”처럼 번호로 보입니다. 나중에 왼쪽 화자 패널에서 붙일 수 있습니다.
        </p>
      )}
      {error && <div className="alert alert-error">{error}</div>}

      <div className="dialog-actions">
        <button className="btn btn-ghost" onClick={() => { onClose(true); ref.current?.close() }}>나중에</button>
        <button className="btn btn-primary" disabled={saving} onClick={() => void save()}>
          {saving ? '저장 중…' : '확정'}
        </button>
      </div>
      </div>
    </dialog>
  )
}
