/**
 * 좌측 화자 패널: 화자 분리가 찾은 화자마다 대표 구간을 들어 보고 이름을 붙인다.
 * AI는 누가 누구인지 모르므로 이름은 사용자가 고른다 (업로드 때 넣은 참여자 목록 또는 직접 입력).
 */

import { useState } from 'react'
import type { DiarizationInfo, TranscriptionSegment } from '../../types'
import { formatTime } from '../../utils/format'
import { speakerColor, speakerName, speakerStats } from '../../utils/speakers'

interface Props {
  info: DiarizationInfo
  labels: string[]
  segments: TranscriptionSegment[]
  names: Record<string, string>
  onRename: (label: string, name: string) => Promise<void>
  onPlay: (segmentIndex: number) => void
  /** 화자 이름 맞추기 창 열기 (참여자 이름이 있을 때만) */
  onMatch?: () => void
}

const CUSTOM = '__custom__'

export function SpeakerPanel({ info, labels, segments, names, onRename, onPlay, onMatch }: Props) {
  const [error, setError] = useState<string | null>(null)
  const [typing, setTyping] = useState<string | null>(null)  // 직접 입력 중인 화자
  const [draft, setDraft] = useState('')
  const stats = speakerStats(segments, labels)
  const used = new Set(Object.values(names))
  const unnamed = info.participants.filter((p) => !used.has(p))

  const rename = async (label: string, name: string) => {
    setError(null)
    try {
      await onRename(label, name)
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
    }
  }

  if (!info.enabled) {
    return (
      <section className="pane-section">
        <h2 className="pane-title">화자</h2>
        <p className="muted small">{info.error ? `화자 분리 실패: ${info.error}` : '화자 분리를 하지 않은 전사입니다. [다시 전사]에서 켤 수 있습니다.'}</p>
      </section>
    )
  }

  return (
    <section className="pane-section">
      <h2 className="pane-title">
        화자 <span className="muted">{labels.length}명{info.num_speakers_requested ? ` · 알려 준 수 ${info.num_speakers_requested}명` : ' · 자동 추정'}</span>
      </h2>
      <ul className="speaker-list">
        {stats.map((s) => {
          const idx = s.longest ? segments.indexOf(s.longest) : -1
          const name = names[s.label] ?? ''
          const options = [...new Set([...(name ? [name] : []), ...unnamed])]
          return (
            <li key={s.label} className="speaker-item">
              <span className="speaker-dot" style={{ background: speakerColor(s.label) }} aria-hidden />
              <div className="speaker-main">
                <div className="speaker-row">
                  {typing === s.label ? (
                    <input
                      autoFocus
                      className="speaker-name-input"
                      value={draft}
                      maxLength={50}
                      placeholder="이름"
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.nativeEvent.isComposing) return
                        if (e.key === 'Enter') { void rename(s.label, draft); setTyping(null) }
                        if (e.key === 'Escape') setTyping(null)
                      }}
                      onBlur={() => { if (draft.trim()) void rename(s.label, draft); setTyping(null) }}
                    />
                  ) : (
                    <select
                      className="speaker-name-select"
                      value={name}
                      aria-label={`${speakerName(s.label, {})} 이름`}
                      onChange={(e) => {
                        if (e.target.value === CUSTOM) { setDraft(name); setTyping(s.label); return }
                        void rename(s.label, e.target.value)
                      }}
                    >
                      <option value="">{speakerName(s.label, {})} (이름 없음)</option>
                      {options.map((o) => <option key={o} value={o}>{o}</option>)}
                      <option value={CUSTOM}>직접 입력…</option>
                    </select>
                  )}
                </div>
                <div className="muted small">
                  {s.segments}구간 · {formatTime(s.seconds)}
                  {name && ` · ${speakerName(s.label, {})}`}
                </div>
              </div>
              <button
                className="icon-button"
                disabled={idx < 0}
                title={s.longest ? `가장 긴 구간 듣기 (${formatTime(s.longest.start)}, ${(s.longest.end - s.longest.start).toFixed(0)}초)` : '구간 없음'}
                onClick={() => onPlay(idx)}
              >
                ▶
              </button>
            </li>
          )
        })}
      </ul>
      {unnamed.length > 0 && <p className="muted small">아직 안 붙인 이름: {unnamed.join(', ')}</p>}
      {onMatch && (
        <button className="btn btn-secondary btn-sm btn-block" onClick={onMatch}>
          {labels.some((l) => !names[l]) ? '화자 이름 맞추기' : '화자 이름 다시 맞추기'}
        </button>
      )}
      {info.num_speakers_requested && labels.length !== info.num_speakers_requested && (
        <p className="muted small">알려 준 수와 다르게 나뉘었습니다. 말이 거의 없는 사람은 다른 화자로 합쳐질 수 있습니다.</p>
      )}
      <p className="muted small">▶로 목소리를 들어 보고 이름을 고르세요. 구간마다 화자가 틀리면 전사에서 화자를 눌러 고칠 수 있습니다.</p>
      {error && <div className="field-error">{error}</div>}
    </section>
  )
}
