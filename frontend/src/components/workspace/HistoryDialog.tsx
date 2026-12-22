/**
 * 편집 기록: 이 전사에서 사람이 고친 것을 최근 것부터 보여 준다 (transcript_edits).
 * AI 원문은 바뀌지 않고, 고친 내용과 되돌린 내용이 모두 여기에 남는다.
 */

import { useEffect, useRef, useState } from 'react'
import { api } from '../../services/api'
import type { EditHistoryEntry } from '../../types/review'
import { formatTime } from '../../utils/format'
import { speakerName } from '../../utils/speakers'

interface Props {
  transcriptId: string
  speakerNames: Record<string, string>
  onJump: (segmentIndex: number | null, time: number) => void
  onClose: () => void
}

const TYPE_LABELS: Record<string, string> = {
  text: '글 수정', speaker: '화자', timing: '시각', add: '추가', delete: '삭제', reference: '정답 교체',
}

function targetLabel(e: EditHistoryEntry): string {
  switch (e.target) {
    case 'segment': return `구간 ${(e.segment_index ?? 0) + 1}`
    case 'utterance': return e.start === null ? '직접 넣은 말 (지금은 지움)' : '직접 넣은 말'
    case 'speakers': return '화자 이름'
    case 'reference': return '정답 텍스트'
  }
}

/** 화자 이름 기록은 {"SPEAKER_00": "홍길동"} JSON으로 남아 있다 */
function namesText(raw: string): string {
  try {
    const names = JSON.parse(raw) as Record<string, string>
    const parts = Object.entries(names).map(([label, name]) => `${speakerName(label, {})} = ${name}`)
    return parts.length ? parts.join(', ') : '(이름 없음)'
  } catch {
    return raw
  }
}

function valueText(e: EditHistoryEntry, raw: string, names: Record<string, string>): string {
  if (e.target === 'speakers') return namesText(raw)
  if (e.edit_type === 'speaker') return raw ? speakerName(raw, names) : '화자 모름'
  if (e.edit_type === 'timing') {
    const [a, b] = raw.split('-').map(Number)
    return Number.isFinite(a) && Number.isFinite(b) ? `${formatTime(a)} – ${formatTime(b)}` : raw
  }
  return raw === '' ? '(빈 글)' : raw
}

const when = (iso: string) => new Date(iso).toLocaleString('ko-KR', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
})

export function HistoryDialog({ transcriptId, speakerNames, onJump, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [entries, setEntries] = useState<EditHistoryEntry[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    ref.current?.showModal()
    api.getEditHistory(transcriptId)
      .then((list) => setEntries([...list].reverse()))  // 최근 것부터
      .catch((e) => setError(e instanceof Error ? e.message : '편집 기록을 불러오지 못했습니다'))
  }, [transcriptId])

  return (
    <dialog ref={ref} className="dialog dialog-wide" onClose={onClose} onClick={(e) => { if (e.target === ref.current) ref.current?.close() }}>
      <div className="dialog-body">
        <h2>편집 기록</h2>
        <p className="muted small">
          이 전사에서 사람이 고친 것을 최근 것부터 보여 줍니다. AI 원문은 바뀌지 않고, 되돌린 것도 기록에 남습니다.
          구간을 누르면 그 자리로 갑니다.
        </p>
        {error && <div className="alert alert-error">{error}</div>}
        {!entries && !error && <p className="muted">불러오는 중…</p>}
        {entries?.length === 0 && <p className="muted">아직 고친 기록이 없습니다.</p>}
        {entries && entries.length > 0 && (
          <ol className="history-list">
            {entries.map((e) => {
              const jumpable = e.start !== null
              return (
                <li key={e.id}>
                  <button
                    className="history-item"
                    disabled={!jumpable}
                    title={jumpable ? '이 자리로 가기' : undefined}
                    onClick={() => {
                      if (e.start === null) return
                      onJump(e.target === 'segment' ? e.segment_index : null, e.start)
                      ref.current?.close()
                    }}
                  >
                    <span className="history-meta">
                      <span className="history-type">{TYPE_LABELS[e.edit_type] ?? e.edit_type}</span>
                      <span>{targetLabel(e)}{e.start !== null ? ` · ${formatTime(e.start)}` : ''}</span>
                      <span className="muted">{when(e.edited_at)}</span>
                    </span>
                    <span className="history-change">
                      <span className="history-before">{valueText(e, e.before, speakerNames)}</span>
                      <span className="history-arrow" aria-label="에서">→</span>
                      <span className="history-after">{valueText(e, e.after, speakerNames)}</span>
                    </span>
                    {e.notes && <span className="muted small">{e.notes}</span>}
                  </button>
                </li>
              )
            })}
          </ol>
        )}
        <div className="dialog-actions">
          <button className="btn btn-ghost btn-sm" onClick={() => ref.current?.close()}>닫기</button>
        </div>
      </div>
    </dialog>
  )
}
