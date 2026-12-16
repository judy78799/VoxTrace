/**
 * 인터랙티브 전사 편집기
 * - 단어 신뢰도 히트맵: 낮은 단어에 점선 밑줄, 마우스를 올리면 신뢰도 표시
 * - 단어·시각 클릭: 그 시점부터 재생
 * - 정렬: 시간 순서 또는 신뢰도가 낮은 구간부터 (화면 순서만 바뀌고 내보내기는 항상 시간 순서)
 * - 더블클릭 또는 ✎: 바로 고치기 (Enter 저장, Esc 취소). 고친 구간은 경고가 풀린다
 */

import { memo, useEffect, useMemo, useRef, useState } from 'react'
import type { TranscriptionSegment } from '../../types'
import { formatTime } from '../../utils/format'
import {
  displayText, isEdited, lowWordCount, meanWordConfidence, sortedIndices, SORT_OPTIONS, wordLevel,
  type Edits, type SortMode,
} from '../../utils/quality'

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
}

export function TranscriptEditor({
  segments, edits, selected, currentTime, playing, showFiltered, sortMode, onSortModeChange,
  onShowFilteredChange, onSelect, onSeek, onSave,
}: TranscriptEditorProps) {
  const activeIndex = segments.findIndex((s) => currentTime >= s.start && currentTime < s.end)
  const filteredCount = segments.filter((s) => s.is_filtered).length
  const listRef = useRef<HTMLDivElement>(null)

  const sorted = sortMode !== 'time'
  const order = useMemo(() => sortedIndices(segments, edits, sortMode), [segments, edits, sortMode])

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
        <label className="sort-control">
          <span className="muted">정렬</span>
          <select
            value={sortMode}
            title={SORT_OPTIONS.find((o) => o.value === sortMode)?.hint}
            onChange={(e) => {
              onSortModeChange(e.target.value as SortMode)
              listRef.current?.closest('.pane')?.scrollTo({ top: 0 })
            }}
          >
            {SORT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        {filteredCount > 0 && (
          <label className="check">
            <input type="checkbox" checked={showFiltered} onChange={(e) => onShowFilteredChange(e.target.checked)} />
            숨긴 구간 {filteredCount}개 보기
          </label>
        )}
        {sorted && (
          <p className="sort-note muted small">
            수정한 구간은 맨 뒤로 갑니다. 신뢰도가 높아도 틀린 구간이 있고, 통째로 빠진 말은 이 목록에 나오지 않습니다.
          </p>
        )}
      </div>

      <div className="segment-list" ref={listRef}>
        {order.map((i) => {
          const seg = segments[i]
          if (seg.is_filtered && !showFiltered) return null
          return (
            <SegmentRow
              key={seg.id ?? i}
              index={i}
              segment={seg}
              editedText={seg.id && isEdited(seg, edits) ? edits[seg.id] : null}
              selected={selected === i}
              showConfidence={sorted}
              activeTime={activeIndex === i ? currentTime : null}
              onSelect={onSelect}
              onSeek={onSeek}
              onSave={onSave}
            />
          )
        })}
        {segments.length === 0 && <div className="empty">인식된 말소리가 없습니다.</div>}
      </div>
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
}

const SegmentRow = memo(function SegmentRow({
  index, segment, editedText, selected, showConfidence, activeTime, onSelect, onSeek, onSave,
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

  const commit = async (text: string) => {
    const trimmed = text.trim()
    if (!trimmed) { setError('빈 텍스트로는 저장할 수 없습니다'); return }
    if (trimmed === current) { setEditing(false); return }
    setSaving(true)
    setError(null)
    try {
      await onSave(index, trimmed)
      setEditing(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : '저장 실패')
    } finally {
      setSaving(false)
    }
  }

  const meanConfidence = showConfidence && !edited ? meanWordConfidence(segment) : null
  const flagged = !edited && segment.is_suspicious
  const classes = [
    'segment',
    selected && 'is-selected',
    activeTime !== null && 'is-active',
    flagged && 'is-flagged',
    edited && 'is-edited',
    segment.is_filtered && 'is-filtered',
  ].filter(Boolean).join(' ')

  return (
    <div className={classes} data-index={index} onClick={() => onSelect(index)}>
      <div className="segment-meta">
        <button className="time-link" onClick={(e) => { e.stopPropagation(); onSelect(index); onSeek(segment.start) }}>
          {formatTime(segment.start)}
        </button>
        {meanConfidence !== null && (
          <span className="muted small">평균 {Math.round(meanConfidence * 100)}% · 70% 미만 {lowWordCount(segment)}단어</span>
        )}
        {flagged && <span className="chip chip-risk" title={segment.quality_flags?.map((f) => f.reason).join('\n')}>환각 의심</span>}
        {segment.is_filtered && <span className="chip chip-muted">숨김</span>}
        {edited && <span className="chip chip-ok">수정됨</span>}
        {!editing && segment.id && (
          <button className="icon-button" title="수정" onClick={(e) => { e.stopPropagation(); startEdit() }}>✎</button>
        )}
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
          {edited || !segment.words?.length
            ? current
            : segment.words.map((w, j) => {
              const lead = w.word.match(/^\s*/)?.[0] ?? ''
              const level = wordLevel(w.probability)
              const isNow = activeTime !== null && activeTime >= w.start && activeTime < w.end
              return (
                <span key={j}>
                  {lead}
                  <span
                    className={`word word-${level}${isNow ? ' is-now' : ''}`}
                    data-tip={`신뢰도 ${Math.round(w.probability * 100)}% · ${formatTime(w.start, true)}`}
                    onClick={(e) => { e.stopPropagation(); onSelect(index); onSeek(w.start) }}
                  >
                    {w.word.slice(lead.length)}
                  </span>
                </span>
              )
            })}
        </p>
      )}
    </div>
  )
})
