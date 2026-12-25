/**
 * 인터랙티브 전사 편집기
 * - 단어 신뢰도 히트맵: 낮은 단어에 점선 밑줄, 마우스를 올리면 신뢰도 표시
 * - 단어·시각 클릭: 그 시점부터 재생
 * - 정렬: 시간 순서 또는 신뢰도가 낮은 구간부터 (화면 순서만 바뀌고 내보내기는 항상 시간 순서)
 * - 맞음: 듣고 맞다고 확인한 구간. 끝까지 재생해야 체크할 수 있다. 구간 사이 빈 곳도 확인해야 검수가 끝난다
 * - 빠진 말 추가: AI가 인식하지 못한 말을 직접 넣는다 (시간 순서에서만 보인다)
 * - 더블클릭 또는 ✎: 바로 고치기 (Enter 저장, Esc 취소). 고친 구간은 경고가 풀린다
 * - 화자: 구간마다 화자 표시, 눌러서 고치기 (AI 결과는 그대로 두고 따로 저장). 화자로 거르기
 */

import { Fragment, memo, useEffect, useMemo, useRef, useState } from 'react'
import type { TranscriptionSegment } from '../../types'
import type { ReviewGap, ReviewState, Utterance, UtteranceInput } from '../../types/review'
import { formatTime } from '../../utils/format'
import {
  displayText, hasWordConfidence, isEdited, lowWordCount, meanWordConfidence, sortedIndices, SORT_OPTIONS, wordLevel,
  type Edits, type Reviewed, type SortMode,
} from '../../utils/quality'
import { MIXED_THRESHOLD, mixedShare, speakerColor, speakerName, speakerOf } from '../../utils/speakers'
import { UtteranceForm } from './UtteranceForm'

/** 화자 분리 결과가 있을 때만 */
export interface SpeakerContext {
  labels: string[]
  names: Record<string, string>
  /** 참여자 이름을 받았는데 아직 이 화자에 이름을 붙이지 않았으면 '이름 전'으로 보인다 */
  pending?: boolean
  onChange: (index: number, speaker: string | null) => Promise<void>
}

interface TranscriptEditorProps {
  segments: TranscriptionSegment[]
  edits: Edits
  selected: number | null
  currentTime: number
  playing: boolean
  showFiltered: boolean
  sortMode: SortMode
  onSortModeChange: (v: SortMode) => void
  onShowFilteredChange: (v: boolean) => void
  onSelect: (index: number) => void
  onSeek: (time: number) => void
  onSave: (index: number, text: string) => Promise<void>
  onNoSpeech: (index: number) => Promise<void>
  review: ReviewState | null
  reviewed: Reviewed
  onReviewed: (index: number, reviewed: boolean) => void
  onGapReviewed: (afterIndex: number, reviewed: boolean) => void
  played: ReadonlySet<string>  // 끝까지 재생한 곳 ('segment-3', 'gap-1')
  activeGap: number | null
  onGapPlay: (afterIndex: number) => void
  editRequest: { target: string; n: number } | null  // E 키로 요청한 편집
  getTime: () => number
  onAddUtterance: (value: UtteranceInput) => Promise<void>
  onUpdateUtterance: (id: string, value: UtteranceInput) => Promise<void>
  onDeleteUtterance: (id: string) => void
  speakers: SpeakerContext | null
}

export function TranscriptEditor({
  segments, edits, selected, currentTime, playing, showFiltered, sortMode, onSortModeChange,
  onShowFilteredChange, onSelect, onSeek, onSave, onNoSpeech,
  review, reviewed, onReviewed, onGapReviewed, played, activeGap, onGapPlay, editRequest, getTime, onAddUtterance, onUpdateUtterance, onDeleteUtterance,
  speakers,
}: TranscriptEditorProps) {
  const [speakerFilter, setSpeakerFilter] = useState<string>('all')
  const activeIndex = segments.findIndex((s) => currentTime >= s.start && currentTime < s.end)
  const filteredCount = segments.filter((s) => s.is_filtered).length
  const listRef = useRef<HTMLDivElement>(null)

  const sortable = useMemo(() => hasWordConfidence(segments), [segments])
  const sorted = sortMode !== 'time'
  const filtering = speakers !== null && speakerFilter !== 'all'
  const order = useMemo(() => {
    const all = sortedIndices(segments, edits, sortMode, reviewed)
    return filtering ? all.filter((i) => speakerOf(segments[i]) === speakerFilter) : all
  }, [segments, edits, sortMode, reviewed, filtering, speakerFilter])
  // 열려 있는 빠진 말 입력창: 빈 곳 번호 또는 'toolbar'
  const [adding, setAdding] = useState<{ where: number | 'toolbar'; initial: UtteranceInput } | null>(null)

  const openForm = (where: number | 'toolbar', from: number, to: number) => {
    const now = getTime()
    const start = now >= from && now < to ? now : from
    setAdding({ where, initial: { start, end: Math.min(start + 2, to), text: '' } })
  }
  // E 키: 빈 곳이면 입력창을 연다 (구간은 SegmentRow가 처리)
  const handledEdit = useRef(editRequest?.n)  // 탭을 오가며 다시 그려질 때 지난 요청을 또 실행하지 않는다
  useEffect(() => {
    if (!editRequest || handledEdit.current === editRequest.n) return
    handledEdit.current = editRequest.n
    const gap = review?.gaps.find((g) => editRequest.target === `gap-${g.after_index}`)
    if (gap) openForm(gap.after_index, gap.start, gap.end)
    // 요청이 새로 왔을 때만 연다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editRequest])
  const submitAdd = async (value: UtteranceInput) => {
    await onAddUtterance(value)
    setAdding(null)
  }

  // 시간 순서에서는 빈 곳과 직접 추가한 말을 구간 사이에 끼워 넣는다 (번호 = 바로 앞 구간, 맨 앞은 -1)
  const between = useMemo(() => {
    const map = new Map<number, (ReviewGap | Utterance)[]>()
    if (sorted || !review || filtering) return map
    const put = (key: number, item: ReviewGap | Utterance) => map.set(key, [...(map.get(key) ?? []), item])
    review.gaps.forEach((g) => put(g.after_index, g))
    review.added.forEach((u) => {
      let after = -1
      segments.forEach((s, i) => { if (s.start <= u.start) after = i })
      put(after, u)
    })
    map.forEach((items) => items.sort((a, b) => a.start - b.start))
    return map
  }, [review, segments, sorted])

  const renderBetween = (after: number) => between.get(after)?.map((item) =>
    'id' in item ? (
      <AddedRow key={item.id} item={item} getTime={getTime} onSeek={onSeek}
        onUpdate={onUpdateUtterance} onDelete={onDeleteUtterance} />
    ) : (
      <div key={`gap-${item.after_index}`} data-gap={item.after_index} className={`gap-row ${item.reviewed ? 'is-reviewed' : ''} ${activeGap === item.after_index ? 'is-selected' : ''}`}>
        <button className="time-link" onClick={() => onGapPlay(item.after_index)}>
          ▶ {formatTime(item.start)}–{formatTime(item.end)}
        </button>
        <span className="muted small">인식된 말 없음 · {(item.end - item.start).toFixed(1)}초</span>
        <span className="row-actions">
          <button className="link-button small" onClick={() => openForm(item.after_index, item.start, item.end)}>빠진 말 추가</button>
          <ReviewCheck
            label={review?.added.some((u) => u.start >= item.start && u.start < item.end) ? '다 넣음' : '말 없음'}
            checked={item.reviewed}
            played={played.has(`gap-${item.after_index}`)}
            onChange={(v) => onGapReviewed(item.after_index, v)}
          />
        </span>
        {adding?.where === item.after_index && (
          <UtteranceForm initial={adding.initial} getTime={getTime} onSave={submitAdd} onCancel={() => setAdding(null)} />
        )}
      </div>
    ))

  // 재생 중이면 현재 구간이 보이도록 따라간다 (정렬 중에는 다음 구간이 목록의 먼 곳에 있으므로 따라가지 않는다)
  useEffect(() => {
    if (sorted || !playing || activeIndex < 0) return
    const el = listRef.current?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`)
    el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [activeIndex, playing, sorted])

  return (
    <div className="editor">
      <div className="editor-toolbar">
        <h2 className="pane-title">전사</h2>
        <div className="legend">
          <span className="legend-item"><span className="swatch swatch-warn" />신뢰도 70% 미만</span>
          <span className="legend-item"><span className="swatch swatch-risk" />40% 미만</span>
          <span className="legend-item muted">더블클릭해서 수정</span>
        </div>
        {review && !sorted && (
          <button
            className="link-button small"
            title="지금 재생 위치에 AI가 빠뜨린 말을 넣습니다"
            onClick={() => openForm('toolbar', 0, Infinity)}
          >
            + 빠진 말 추가
          </button>
        )}
        <label className="sort-control">
          <span className="muted">정렬</span>
          <select
            value={sortMode}
            disabled={!sortable}
            title={!sortable ? '단어 신뢰도가 저장되지 않은 전사라 정렬할 수 없습니다' : SORT_OPTIONS.find((o) => o.value === sortMode)?.hint}
            onChange={(e) => {
              onSortModeChange(e.target.value as SortMode)
              e.target.blur()  // 이어서 단축키를 쓸 수 있게
              listRef.current?.closest('.pane')?.scrollTo({ top: 0 })
            }}
          >
            {SORT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        {speakers && (
          <label className="sort-control">
            <span className="muted">화자</span>
            <select value={speakerFilter} onChange={(e) => { setSpeakerFilter(e.target.value); e.target.blur() }}>
              <option value="all">전체</option>
              {speakers.labels.map((l) => <option key={l} value={l}>{speakerName(l, speakers.names)}</option>)}
            </select>
          </label>
        )}
        {filteredCount > 0 && (
          <label className="check">
            <input type="checkbox" checked={showFiltered} onChange={(e) => onShowFilteredChange(e.target.checked)} />
            숨긴 구간 {filteredCount}개 보기
          </label>
        )}
        {sorted && (
          <p className="sort-note muted small">
            확인했거나 수정한 구간은 맨 뒤로 갑니다. 신뢰도가 높아도 틀린 구간이 있습니다. 빈 곳과 직접 추가한 말은 시간 순서에서 보입니다.
          </p>
        )}
        {adding?.where === 'toolbar' && (
          <UtteranceForm initial={adding.initial} getTime={getTime} onSave={submitAdd} onCancel={() => setAdding(null)} />
        )}
      </div>

      <div className="segment-list" ref={listRef}>
        {renderBetween(-1)}
        {order.map((i) => {
          const seg = segments[i]
          return (
            <Fragment key={seg.id ?? i}>
            {(!seg.is_filtered || showFiltered) && <SegmentRow
              index={i}
              segment={seg}
              editedText={seg.id && isEdited(seg, edits) ? edits[seg.id] : null}
              selected={selected === i}
              showConfidence={sorted}
              activeTime={activeIndex === i ? currentTime : null}
              onSelect={onSelect}
              onSeek={onSeek}
              onSave={onSave}
              reviewed={!!seg.id && reviewed.has(seg.id)}
              canReview={!!review}
              played={played.has(`segment-${i}`)}
              editRequest={editRequest?.target === `segment-${i}` ? editRequest.n : 0}
              onReviewed={onReviewed}
              onNoSpeech={onNoSpeech}
              speakers={speakers}
            />}
            {renderBetween(i)}
            </Fragment>
          )
        })}
        {segments.length === 0 && <div className="empty">인식된 말소리가 없습니다.</div>}
      </div>
    </div>
  )
}

function ReviewCheck({ label, checked, played, onChange }: {
  label: string
  checked: boolean
  played: boolean
  onChange: (v: boolean) => void
}) {
  const locked = !checked && !played
  return (
    <span className="review-state">
      {played && !checked && <span className="muted small">재생됨</span>}
      <label
        className={`review-check ${checked ? 'on' : ''} ${locked ? 'locked' : ''}`}
        title={locked ? '끝까지 재생하면 체크할 수 있습니다' : undefined}
      >
        <input type="checkbox" checked={checked} disabled={locked} onChange={(e) => onChange(e.target.checked)} />
        {label}
      </label>
    </span>
  )
}

function AddedRow({ item, getTime, onSeek, onUpdate, onDelete }: {
  item: Utterance
  getTime: () => number
  onSeek: (time: number) => void
  onUpdate: (id: string, value: UtteranceInput) => Promise<void>
  onDelete: (id: string) => void
}) {
  const [editing, setEditing] = useState(false)
  return (
    <div className="segment is-added" data-added={item.id}>
      <div className="segment-meta">
        <button className="time-link" onClick={() => onSeek(item.start)}>{formatTime(item.start)}</button>
        <span className="chip chip-added">직접 추가</span>
        {!editing && (
          <span className="row-actions">
            <button className="link-button small" onClick={() => setEditing(true)}>수정</button>
            <button className="link-button small" onClick={() => onDelete(item.id)}>삭제</button>
          </span>
        )}
      </div>
      {editing ? (
        <UtteranceForm
          initial={item}
          getTime={getTime}
          onSave={async (v) => { await onUpdate(item.id, { start: v.start, end: v.end, text: v.text }); setEditing(false) }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <p className="segment-text" onDoubleClick={() => setEditing(true)}>{item.text}</p>
      )}
    </div>
  )
}

interface SegmentRowProps {
  index: number
  segment: TranscriptionSegment
  editedText: string | null
  selected: boolean
  showConfidence: boolean  // 정렬 중이면 순서의 근거가 되는 숫자를 보여 준다
  activeTime: number | null  // 재생 중인 구간이면 현재 시각, 아니면 null (다시 그리기 최소화)
  onSelect: (index: number) => void
  onSeek: (time: number) => void
  onSave: (index: number, text: string) => Promise<void>
  reviewed: boolean
  canReview: boolean
  played: boolean
  editRequest: number  // 0이 아니고 값이 바뀌면 편집을 연다
  onReviewed: (index: number, reviewed: boolean) => void
  onNoSpeech: (index: number) => Promise<void>
  speakers: SpeakerContext | null
}

const SegmentRow = memo(function SegmentRow({
  index, segment, editedText, selected, showConfidence, activeTime, onSelect, onSeek, onSave,
  reviewed, canReview, played, editRequest, onReviewed, onNoSpeech, speakers,
}: SegmentRowProps) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const edited = editedText !== null
  const current = displayText(segment, edited && segment.id ? { [segment.id]: editedText! } : {})

  const startEdit = () => {
    if (!segment.id) return
    setDraft(current)
    setError(null)
    setEditing(true)
    onSelect(index)
  }

  const handledEdit = useRef(editRequest)
  useEffect(() => {
    if (!editRequest || handledEdit.current === editRequest) return
    handledEdit.current = editRequest
    startEdit()
    // 요청이 새로 왔을 때만 연다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editRequest])

  useEffect(() => {
    if (!editing) return
    const ta = textareaRef.current
    if (!ta) return
    ta.focus()
    ta.setSelectionRange(ta.value.length, ta.value.length)
  }, [editing])

  // 내용에 맞춰 높이 조절
  useEffect(() => {
    const ta = textareaRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${ta.scrollHeight}px`
  }, [draft, editing])

  const run = async (action: () => Promise<void>) => {
    setSaving(true)
    setError(null)
    try {
      await action()
      setEditing(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
    } finally {
      setSaving(false)
    }
  }

  const commit = async (text: string) => {
    const trimmed = text.trim()
    if (!trimmed) { setError('빈 텍스트로는 저장할 수 없습니다. 말소리가 없으면 [말소리 없음]을 눌러 주세요'); return }
    if (trimmed === current) { setEditing(false); return }
    await run(() => onSave(index, trimmed))
  }

  const noSpeech = editedText === ''
  const meanConfidence = showConfidence && !edited ? meanWordConfidence(segment) : null
  const flagged = !edited && !reviewed && segment.is_suspicious
  const classes = [
    'segment',
    selected && 'is-selected',
    activeTime !== null && 'is-active',
    flagged && 'is-flagged',
    edited && 'is-edited',
    reviewed && 'is-reviewed',
    segment.is_filtered && 'is-filtered',
  ].filter(Boolean).join(' ')

  return (
    <div className={classes} data-index={index} onClick={() => onSelect(index)}>
      <div className="segment-meta">
        <button className="time-link" onClick={(e) => { e.stopPropagation(); onSelect(index); onSeek(segment.start) }}>
          {formatTime(segment.start)}
        </button>
        {speakers && segment.id && (
          <SpeakerSelect segment={segment} speakers={speakers} onChange={(v) => run(() => speakers.onChange(index, v))} disabled={saving} />
        )}
        {speakers && mixedShare(segment) >= MIXED_THRESHOLD && (
          <span className="chip chip-muted" title={`이 구간 단어의 ${Math.round(mixedShare(segment) * 100)}%는 다른 화자가 말하는 시각입니다. 두 사람 말이 섞였을 수 있습니다`}>
            화자 섞임?
          </span>
        )}
        {meanConfidence !== null && (
          <span className="muted small">평균 {Math.round(meanConfidence * 100)}% · 70% 미만 {lowWordCount(segment)}단어</span>
        )}
        {flagged && <span className="chip chip-risk" title={segment.quality_flags?.map((f) => f.reason).join('\n')}>환각 의심</span>}
        {segment.is_filtered && <span className="chip chip-muted">숨김</span>}
        {edited && <span className="chip chip-ok">{noSpeech ? '말소리 없음' : '수정됨'}</span>}
        <span className="row-actions">
          {!editing && segment.id && (
            <button className="icon-button" title="수정" onClick={(e) => { e.stopPropagation(); startEdit() }}>✎</button>
          )}
          {canReview && segment.id && (
            <ReviewCheck label="맞음" checked={reviewed} played={played} onChange={(v) => onReviewed(index, v)} />
          )}
        </span>
      </div>

      {editing ? (
        <div className="segment-edit" onClick={(e) => e.stopPropagation()}>
          <textarea
            ref={textareaRef}
            value={draft}
            disabled={saving}
            rows={1}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void commit(draft) }
              if (e.key === 'Escape') { setEditing(false); setError(null) }
            }}
          />
          <div className="segment-edit-actions">
            <span className="muted small">Enter 저장 · Esc 취소 · Shift+Enter 줄바꿈</span>
            {!noSpeech && (
              <button
                className="link-button small"
                disabled={saving}
                title="말소리가 없는데 AI가 지어낸 구간. 내보내기와 정답에서 빠집니다"
                onClick={() => void run(() => onNoSpeech(index))}
              >
                말소리 없음
              </button>
            )}
            {edited && (
              <button className="link-button small" disabled={saving} onClick={() => void commit(segment.text)}>
                AI 원문으로 되돌리기
              </button>
            )}
            <button className="btn btn-primary btn-sm" disabled={saving} onClick={() => void commit(draft)}>
              {saving ? '저장 중…' : '저장'}
            </button>
          </div>
          {error && <div className="field-error">{error}</div>}
        </div>
      ) : (
        <p className="segment-text" onDoubleClick={startEdit}>
          {noSpeech ? <s className="muted">{segment.text}</s> : edited || !segment.words?.length
            ? current
            : segment.words.map((w, j) => {
              const lead = w.word.match(/^\s*/)?.[0] ?? ''
              const level = wordLevel(w.probability)
              const isNow = activeTime !== null && activeTime >= w.start && activeTime < w.end
              const otherSpeaker = speakers && w.speaker && segment.speaker && w.speaker !== segment.speaker && !segment.edited_speaker
                ? speakerName(w.speaker, speakers.names) : null
              return (
                <span key={j}>
                  {lead}
                  <span
                    className={`word word-${level}${isNow ? ' is-now' : ''}${otherSpeaker ? ' word-other-speaker' : ''}`}
                    style={otherSpeaker ? { '--speaker-color': speakerColor(w.speaker) } as React.CSSProperties : undefined}
                    data-tip={`신뢰도 ${Math.round(w.probability * 100)}% · ${formatTime(w.start, true)}${otherSpeaker ? ` · ${otherSpeaker} 시각` : ''}`}
                    onClick={(e) => { e.stopPropagation(); onSelect(index); onSeek(w.start) }}
                  >
                    {w.word.slice(lead.length)}
                  </span>
                </span>
              )
            })}
        </p>
      )}
      {!editing && error && <div className="field-error">{error}</div>}
    </div>
  )
})

/** 구간 화자: 색 점 + 이름. 고르면 사용자 수정으로 저장 (AI 결과는 따로 남음) */
function SpeakerSelect({ segment, speakers, onChange, disabled }: {
  segment: TranscriptionSegment
  speakers: SpeakerContext
  onChange: (speaker: string | null) => void
  disabled: boolean
}) {
  const current = speakerOf(segment)
  const edited = !!segment.edited_speaker
  return (
    <label
      className={`speaker-chip ${edited ? 'is-edited' : ''}`}
      style={{ '--speaker-color': speakerColor(current) } as React.CSSProperties}
      title={edited ? `직접 고침 (AI: ${speakerName(segment.speaker, speakers.names)})` : '화자 분리 결과 (AI). 눌러서 고칠 수 있습니다'}
      onClick={(e) => e.stopPropagation()}
    >
      <select
        value={current ?? ''}
        disabled={disabled}
        aria-label="화자"
        onChange={(e) => {
          const v = e.target.value || null
          onChange(v === segment.speaker ? null : v)
          e.target.blur()
        }}
      >
        {!current && <option value="">화자 모름</option>}
        {speakers.labels.map((l) => (
          <option key={l} value={l}>{speakerName(l, speakers.names, speakers.pending)}{l === segment.speaker && edited ? ' (AI 결과)' : ''}</option>
        ))}
      </select>
      {edited && <span className="speaker-edited">고침</span>}
    </label>
  )
}
