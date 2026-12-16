/**
 * 전사 결과 워크스페이스: 좌측 파일·요약 / 중앙 전사 편집기 / 우측 근거 검증 / 하단 플레이어
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../services/api'
import type { TranscriptionResult } from '../../types'
import { downloadExport, type ExportFormat } from '../../utils/export'
import { formatTime } from '../../utils/format'
import { isEdited, reviewRegions, type Edits, type SortMode } from '../../utils/quality'
import { StatusDot } from '../StatusDot'
import { AnalysisView } from './AnalysisView'
import { Inspector } from './Inspector'
import { PlayerBar } from './PlayerBar'
import { TranscriptEditor } from './TranscriptEditor'

interface WorkspaceProps {
  result: TranscriptionResult
  onNewFile: () => void
}

export type Variant = 'original' | 'enhanced'

export function Workspace({ result, onNewFile }: WorkspaceProps) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const resumeRef = useRef<{ time: number; play: boolean } | null>(null)
  const [edits, setEdits] = useState<Edits>({})
  const [selected, setSelected] = useState<number | null>(null)
  const [currentTime, setCurrentTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [variant, setVariant] = useState<Variant>('original')
  const [showFiltered, setShowFiltered] = useState(false)
  const [sortMode, setSortMode] = useState<SortMode>('time')
  const [tab, setTab] = useState<'transcript' | 'analysis'>('transcript')

  const segments = result.segments
  const regions = useMemo(() => reviewRegions(segments, edits), [segments, edits])
  const duration = result.audio_quality?.duration ?? segments[segments.length - 1]?.end ?? 0

  const seek = useCallback((time: number, play = true) => {
    const audio = audioRef.current
    if (!audio) return
    audio.currentTime = Math.max(0, time)
    setCurrentTime(audio.currentTime)
    if (play) void audio.play()
  }, [])

  const selectSegment = useCallback((index: number, play = true) => {
    setSelected(index)
    seek(segments[index].start, play)
  }, [segments, seek])

  const saveEdit = useCallback(async (index: number, text: string) => {
    const seg = segments[index]
    if (!seg.id) throw new Error('이 구간은 저장할 수 없습니다 (구간 id 없음)')
    const res = await api.editSegment(seg.id, text)
    setEdits((prev) => {
      const next = { ...prev }
      if (res.is_edited && res.edited_text !== null) next[seg.id!] = res.edited_text
      else delete next[seg.id!]
      return next
    })
  }, [segments])

  // 스페이스: 재생/일시정지 (입력 중이 아닐 때)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement
      if (target.closest('input, textarea, select, [contenteditable="true"]')) return
      if (e.code === 'Space') {
        e.preventDefault()
        const audio = audioRef.current
        if (!audio) return
        if (audio.paused) void audio.play()
        else audio.pause()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const editedCount = segments.filter((s) => isEdited(s, edits)).length
  const vad = result.vad_analysis

  return (
    <div className="workspace">
      <header className="ws-header">
        <div className="brand">VoxTrace</div>
        <div className="ws-title" title={result.filename}>{result.filename ?? result.file_id}</div>
        <nav className="ws-tabs" role="tablist">
          <button role="tab" aria-selected={tab === 'transcript'} className={tab === 'transcript' ? 'on' : ''} onClick={() => setTab('transcript')}>전사</button>
          <button
            role="tab"
            aria-selected={tab === 'analysis'}
            className={tab === 'analysis' ? 'on' : ''}
            disabled={!result.transcript_id}
            onClick={() => setTab('analysis')}
          >
            오류 분석
          </button>
        </nav>
        <div className="ws-header-actions">
          <VariantSwitch
            variant={variant}
            available={!!result.enhanced_audio_available}
            onChange={(v) => {
              if (v === variant) return
              const audio = audioRef.current
              if (audio) resumeRef.current = { time: audio.currentTime, play: !audio.paused }
              setVariant(v)
            }}
          />
          <ExportMenu onExport={(f) => downloadExport(result, edits, f)} />
          <button className="btn btn-ghost btn-sm" onClick={onNewFile}>새 파일</button>
          <StatusDot />
        </div>
      </header>

      <aside className="ws-left pane">
        <section className="pane-section">
          <h2 className="pane-title">파일</h2>
          <dl className="kv">
            <dt>길이</dt><dd>{formatTime(duration)}</dd>
            {result.audio_quality && (
              <>
                <dt>샘플레이트</dt><dd>{(result.audio_quality.sample_rate / 1000).toFixed(1)} kHz</dd>
                <dt>채널</dt><dd>{result.audio_quality.channels === 1 ? '모노' : `${result.audio_quality.channels}채널`}</dd>
                <dt>크기</dt><dd>{result.audio_quality.file_size_mb.toFixed(1)} MB</dd>
              </>
            )}
          </dl>
        </section>

        <section className="pane-section">
          <h2 className="pane-title">검수 진행</h2>
          <div className="review-progress">
            <div className="review-progress-num">
              <strong>{editedCount}</strong> / {segments.length} 구간 수정
            </div>
            <div className="progress progress-thin">
              <div className="progress-fill" style={{ width: `${segments.length ? (editedCount / segments.length) * 100 : 0}%` }} />
            </div>
            <p className="muted small">수정한 구간은 사용자 확인 텍스트로 저장되고, AI 원문도 함께 보관됩니다.</p>
          </div>
        </section>

        <section className="pane-section">
          <h2 className="pane-title">전사 설정</h2>
          <dl className="kv">
            <dt>모델</dt><dd className="mono">{result.model_version.replace('mlx-whisper-', '')}</dd>
            <dt>처리 시간</dt><dd>{result.processing_time.toFixed(1)}초{result.rtf ? ` (실시간의 ${result.rtf.toFixed(2)}배)` : ''}</dd>
            <dt>구간 분할</dt><dd>{vad?.enabled ? `발화 조각 ${vad.speech_segments_count ?? '–'}개` : '파일 전체'}</dd>
            <dt>용어 목록</dt><dd>{result.initial_prompt_used ? '사용' : '사용 안 함'}</dd>
            <dt>잡음 제거</dt><dd>{result.enhanced_audio_available ? '적용' : '사용 안 함'}</dd>
            <dt>화자 분리</dt><dd className="muted">아직 지원 안 함</dd>
          </dl>
        </section>
      </aside>

      {tab === 'analysis' && result.transcript_id ? (
        <main className="ws-analysis pane">
          <AnalysisView
            transcriptId={result.transcript_id}
            fileId={result.file_id}
            spectrogram={result.signal_analysis?.spectrogram_base64}
            onJump={(index, time) => {
              if (index !== null) setSelected(index)
              seek(time)
            }}
          />
        </main>
      ) : (
      <>
      <main className="ws-center pane">
        <TranscriptEditor
          segments={segments}
          edits={edits}
          selected={selected}
          currentTime={currentTime}
          playing={playing}
          showFiltered={showFiltered}
          onShowFilteredChange={setShowFiltered}
          sortMode={sortMode}
          onSortModeChange={setSortMode}
          onSelect={(i) => setSelected(i)}
          onSeek={seek}
          onSave={saveEdit}
        />
      </main>

      <aside className="ws-right pane">
        <Inspector
          result={result}
          edits={edits}
          selected={selected}
          onJump={(index, time) => { setSelected(index); seek(time) }}
        />
      </aside>
      </>
      )}

      <PlayerBar
        audioRef={audioRef}
        resumeRef={resumeRef}
        src={api.audioUrl(result.file_id, variant)}
        variant={variant}
        duration={duration}
        currentTime={currentTime}
        playing={playing}
        regions={regions}
        selectedRange={selected !== null ? { start: segments[selected].start, end: segments[selected].end } : null}
        onTime={setCurrentTime}
        onPlayingChange={setPlaying}
        onSeek={(t) => seek(t, false)}
        onRegionClick={(i) => selectSegment(i)}
      />
    </div>
  )
}

function VariantSwitch({ variant, available, onChange }: {
  variant: Variant
  available: boolean
  onChange: (v: Variant) => void
}) {
  return (
    <div
      className={`segmented ${available ? '' : 'disabled'}`}
      title={available ? '원본과 잡음 제거 오디오를 바꿔 들어 봅니다' : '잡음 제거를 켜고 전사하면 비교할 수 있습니다'}
    >
      <button className={variant === 'original' ? 'on' : ''} onClick={() => onChange('original')}>원본</button>
      <button
        className={variant === 'enhanced' ? 'on' : ''}
        disabled={!available}
        onClick={() => onChange('enhanced')}
      >
        잡음 제거
      </button>
    </div>
  )
}

function ExportMenu({ onExport }: { onExport: (f: ExportFormat) => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [open])

  const items: { format: ExportFormat; label: string; hint: string }[] = [
    { format: 'txt', label: '텍스트 (.txt)', hint: '시각 + 문장' },
    { format: 'srt', label: '자막 (.srt)', hint: '영상 편집기용' },
    { format: 'vtt', label: '웹 자막 (.vtt)', hint: '브라우저 플레이어용' },
    { format: 'json', label: '전체 데이터 (.json)', hint: 'AI 원문·수정본·신뢰도 포함' },
  ]

  return (
    <div className="menu" ref={ref}>
      <button className="btn btn-secondary btn-sm" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        내보내기 ▾
      </button>
      {open && (
        <div className="menu-list" role="menu">
          {items.map((it) => (
            <button key={it.format} role="menuitem" onClick={() => { onExport(it.format); setOpen(false) }}>
              <span>{it.label}</span>
              <span className="muted small">{it.hint}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
