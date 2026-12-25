/**
 * 전사 결과 워크스페이스: 좌측 파일·요약 / 중앙 전사 편집기 / 우측 근거 검증 / 하단 플레이어
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../services/api'
import type { TranscriptionResult } from '../../types'
import type { TranscribeOptions } from '../UploadPanel'
import type { ExportFormat, ReviewState, UtteranceInput } from '../../types/review'
import { formatTime } from '../../utils/format'
import { usePlayed, type PlayItem } from '../../utils/usePlayed'
import { enhancementText, isEdited, reviewRegions, savedEdits, sortedIndices, type Edits, type SortMode } from '../../utils/quality'
import { StatusDot } from '../StatusDot'
import { AnalysisView } from './AnalysisView'
import { HistoryDialog } from './HistoryDialog'
import { Inspector } from './Inspector'
import { PlayerBar } from './PlayerBar'
import { RetranscribeDialog } from './RetranscribeDialog'
import { ReviewPanel } from './ReviewPanel'
import { SpeakerMatchDialog } from './SpeakerMatchDialog'
import { SpeakerPanel } from './SpeakerPanel'
import { speakerLabels, needsMatching } from '../../utils/speakers'
import { TranscriptEditor, type SpeakerContext } from './TranscriptEditor'

interface WorkspaceProps {
  result: TranscriptionResult
  onHome: () => void
  onRetranscribe: (options: TranscribeOptions) => void
}

/** 검수 중인 곳: 전사 구간(index) 또는 빈 곳(after_index) */
type Target = { kind: 'segment' | 'gap'; index: number }

const targetKey = (t: Target) => `${t.kind}-${t.index}`
/** 구간 끝 소리가 잘리지 않게 조금 더 재생하고 멈춘다 */
const STOP_PAD_SEC = 0.15

export type Variant = 'original' | 'enhanced'

export function Workspace({ result, onHome, onRetranscribe }: WorkspaceProps) {
  const [retranscribing, setRetranscribing] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const audioRef = useRef<HTMLAudioElement>(null)
  const resumeRef = useRef<{ time: number; play: boolean } | null>(null)
  const [edits, setEdits] = useState<Edits>(() => savedEdits(result.segments))
  const [selected, setSelected] = useState<number | null>(null)
  const [currentTime, setCurrentTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [variant, setVariant] = useState<Variant>('original')
  const [showFiltered, setShowFiltered] = useState(false)
  const [sortMode, setSortMode] = useState<SortMode>('time')
  const [tab, setTab] = useState<'transcript' | 'analysis'>('transcript')

  // 화자 수정·이름은 저장 후 화면에 바로 반영 (AI 결과인 segment.speaker는 그대로)
  const [speakerEdits, setSpeakerEdits] = useState<Record<string, string | null>>({})
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>(() => result.diarization?.speaker_names ?? {})
  const segments = useMemo(
    () => result.segments.map((s) => (s.id && s.id in speakerEdits ? { ...s, edited_speaker: speakerEdits[s.id] } : s)),
    [result.segments, speakerEdits],
  )
  const diarization = result.diarization ?? null
  const enhancement = result.enhancement ?? null
  const labels = useMemo(() => speakerLabels(segments, diarization), [segments, diarization])
  // 화자 이름 맞추기 창: 이름 없는 화자가 있으면 처음 열 때 띄운다. '나중에'를 누르면 이 전사에서는 다시 묻지 않는다
  const matchLaterKey = `voxtrace.speakerMatchLater.${result.transcript_id ?? result.file_id}`
  const [matchOpen, setMatchOpen] = useState(
    () => !!result.transcript_id && needsMatching(diarization, labels, speakerNames) && !localStorage.getItem(matchLaterKey),
  )
  const audioAvailable = result.audio_available !== false
  const transcriptId = result.transcript_id
  const [review, setReview] = useState<ReviewState | null>(null)
  const [reviewError, setReviewError] = useState<string | null>(null)
  const [referenceVersion, setReferenceVersion] = useState(0)
  const queueRef = useRef<Promise<unknown>>(Promise.resolve())

  // 응답이 전체 상태이므로, 빠르게 여러 번 눌러도 순서가 뒤바뀌지 않게 하나씩 보낸다
  const mutateReview = useCallback((action: () => Promise<ReviewState>): Promise<void> => {
    const next = queueRef.current.then(action).then((state) => {
      setReview(state)
      setReviewError(null)
    })
    queueRef.current = next.catch(() => {})
    return next
  }, [])
  const mutateQuietly = useCallback((action: () => Promise<ReviewState>) => {
    mutateReview(action).catch((e) => setReviewError(e instanceof Error ? e.message : '저장 실패'))
  }, [mutateReview])

  useEffect(() => {
    if (transcriptId) mutateQuietly(() => api.getReview(transcriptId))
    else setReviewError('이 결과는 DB에 저장되지 않아 검수할 수 없습니다')
  }, [transcriptId, mutateQuietly])

  const reviewed = useMemo(() => new Set(review?.reviewed_segment_ids), [review])
  const regions = useMemo(() => reviewRegions(segments, edits, reviewed), [segments, edits, reviewed])
  const duration = result.audio_quality?.duration ?? segments[segments.length - 1]?.end ?? 0

  const items = useMemo<PlayItem[]>(() => [
    ...segments.map((s, i) => ({ key: targetKey({ kind: 'segment', index: i }), start: s.start, end: s.end })),
    ...(review?.gaps ?? []).map((g) => ({ key: targetKey({ kind: 'gap', index: g.after_index }), start: g.start, end: g.end })),
  ], [segments, review?.gaps])
  const { played, track, breakTrack } = usePlayed(items)
  const stopAtRef = useRef<number | null>(null)
  const [activeGap, setActiveGap] = useState<number | null>(null)
  const [editRequest, setEditRequest] = useState<{ target: string; n: number } | null>(null)

  const handleTime = useCallback((time: number) => {
    setCurrentTime(time)
    const audio = audioRef.current
    if (!audio) return
    track(audio)
    if (stopAtRef.current !== null && !audio.seeking && audio.currentTime >= stopAtRef.current) {
      stopAtRef.current = null
      audio.pause()
    }
  }, [track])

  // 다른 탭을 보고 있으면 화면 프레임이 멈추므로 timeupdate로도 따라간다
  useEffect(() => {
    const audio = audioRef.current
    if (!audio) return
    const onUpdate = () => { if (!audio.paused) handleTime(audio.currentTime) }
    audio.addEventListener('timeupdate', onUpdate)
    audio.addEventListener('seeking', breakTrack)
    audio.addEventListener('emptied', breakTrack)
    return () => {
      audio.removeEventListener('timeupdate', onUpdate)
      audio.removeEventListener('seeking', breakTrack)
      audio.removeEventListener('emptied', breakTrack)
    }
  }, [handleTime, breakTrack])

  const seek = useCallback((time: number, play = true) => {
    const audio = audioRef.current
    if (!audio) return
    stopAtRef.current = null
    breakTrack()
    audio.currentTime = Math.max(0, time)
    setCurrentTime(audio.currentTime)
    if (play) void audio.play()
  }, [breakTrack])

  const select = useCallback((index: number | null) => {
    setSelected(index)
    setActiveGap(null)
  }, [])

  const selectSegment = useCallback((index: number, play = true) => {
    select(index)
    seek(segments[index].start, play)
  }, [segments, seek, select])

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
    // 서버가 수정한 구간을 '확인함'으로 표시한다
    if (transcriptId) mutateQuietly(() => api.getReview(transcriptId))
  }, [segments, transcriptId, mutateQuietly])

  const markNoSpeech = useCallback(async (index: number) => {
    const id = segments[index].id
    if (!id) return
    await api.markNoSpeech(id)
    setEdits((prev) => ({ ...prev, [id]: '' }))
    if (transcriptId) mutateQuietly(() => api.getReview(transcriptId))
  }, [segments, transcriptId, mutateQuietly])

  const setReviewed = useCallback((index: number, value: boolean) => {
    const id = segments[index].id
    if (id) mutateQuietly(() => api.setSegmentReviewed(id, value))
  }, [segments, mutateQuietly])

  const getTime = useCallback(() => audioRef.current?.currentTime ?? 0, [])

  const target: Target | null = activeGap !== null
    ? { kind: 'gap', index: activeGap }
    : selected !== null ? { kind: 'segment', index: selected } : null

  const isDone = (t: Target): boolean => {
    if (t.kind === 'gap') return !!review?.gaps.find((g) => g.after_index === t.index)?.reviewed
    const id = segments[t.index].id
    return !!id && reviewed.has(id)
  }
  const spanOf = (t: Target) =>
    t.kind === 'segment' ? segments[t.index] : review!.gaps.find((g) => g.after_index === t.index)!

  /** 그곳만 재생하고 끝에서 멈춘다 */
  const playTarget = (t: Target) => {
    const span = spanOf(t)
    setTab('transcript')
    if (t.kind === 'gap') {
      setSortMode('time')  // 빈 곳은 시간 순서에서만 보인다
      setSelected(null)
      setActiveGap(t.index)
    } else {
      if (segments[t.index].is_filtered) setShowFiltered(true)
      select(t.index)
    }
    seek(span.start)
    stopAtRef.current = span.end + STOP_PAD_SEC
    const selector = t.kind === 'gap' ? `[data-gap="${t.index}"]` : `.segment[data-index="${t.index}"]`
    setTimeout(() => document.querySelector(selector)?.scrollIntoView({ block: 'center' }), 50)
  }

  /** 아직 확인하지 않은 다음 곳. 시간 순서면 지금 위치 다음부터 찾고, 없으면 처음으로 돌아간다 */
  const playNext = (justDone?: Target) => {
    if (!review) return
    const gaps: Target[] = review.gaps.map((g) => ({ kind: 'gap', index: g.after_index }))
    let queue: Target[] = [
      ...sortedIndices(segments, edits, sortMode, reviewed).map((index): Target => ({ kind: 'segment', index })),
      ...gaps,
    ]
    if (sortMode === 'time') queue.sort((a, b) => spanOf(a).start - spanOf(b).start)
    queue = queue.filter((t) => !isDone(t) && !(justDone && targetKey(t) === targetKey(justDone))
      && (t.kind === 'gap' || !!segments[t.index].id))
    const from = sortMode === 'time' && target ? spanOf(target).start : -1
    const next = queue.find((t) => spanOf(t).start > from) ?? queue[0]
    if (next) playTarget(next)
    else audioRef.current?.pause()
  }

  const confirmTarget = (t: Target, value: boolean) => {
    if (t.kind === 'segment') setReviewed(t.index, value)
    else mutateQuietly(() => api.setGapReviewed(transcriptId!, t.index, value))
  }

  // 단축키 (입력 중이 아닐 때)
  // Space 재생/정지 · Enter 맞음 → 다음 · E 고치기 · R 다시 듣기
  const onKeyRef = useRef<(e: KeyboardEvent) => void>(() => {})
  onKeyRef.current = (e) => {
    const el = e.target as HTMLElement
    if (el.closest('input, textarea, select, [contenteditable="true"], dialog')) return
    if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return
    const audio = audioRef.current
    if (!audio) return
    if (e.code === 'Space') {
      e.preventDefault()
      if (audio.paused) void audio.play()
      else audio.pause()
      return
    }
    if (tab !== 'transcript' || !review || !audioAvailable || e.repeat) return
    if (e.code === 'Enter' || e.code === 'NumpadEnter') {
      if (el.closest('button, a')) return  // 키보드로 고른 버튼은 원래대로 동작
      e.preventDefault()
      if (!target || isDone(target)) playNext()
      else if (played.has(targetKey(target))) {
        confirmTarget(target, true)
        playNext(target)
      } else if (audio.paused) playTarget(target)
    } else if (e.code === 'KeyR' && target) {
      e.preventDefault()
      playTarget(target)
    } else if (e.code === 'KeyE' && target) {
      e.preventDefault()
      audio.pause()
      setEditRequest((prev) => ({ target: targetKey(target), n: (prev?.n ?? 0) + 1 }))
    }
  }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => onKeyRef.current(e)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // 마우스로 누른 버튼에 포커스가 남으면 Enter가 그 버튼을 다시 누르므로 포커스를 푼다
  const releaseFocus = (e: React.MouseEvent) => {
    if (e.detail === 0) return
    setTimeout(() => {
      const el = document.activeElement
      if (el instanceof HTMLElement && el.matches('button, input[type="checkbox"]') && !el.closest('dialog')) el.blur()
    }, 0)
  }

  const speakerContext = useMemo<SpeakerContext | null>(() => (diarization?.enabled ? {
    labels,
    names: speakerNames,
    pending: diarization.participants.length > 0,
    onChange: async (index: number, speaker: string | null) => {
      const seg = segments[index]
      if (!seg.id) return
      const res = await api.putSegmentSpeaker(seg.id, speaker)
      setSpeakerEdits((m) => ({ ...m, [res.segment_id]: res.edited_speaker }))
    },
  } : null), [diarization, labels, speakerNames, segments])

  const editedCount = segments.filter((s) => isEdited(s, edits)).length
  const vad = result.vad_analysis

  return (
    <div className="workspace" onClick={releaseFocus}>
      <header className="ws-header">
        <div className="brand">VoxTrace</div>
        <div className="ws-title" title={result.filename}>{result.filename ?? result.file_id}</div>
        <nav className="ws-tabs" role="tablist">
          <button role="tab" aria-selected={tab === 'transcript'} className={tab === 'transcript' ? 'on' : ''} onClick={() => setTab('transcript')}>전사</button>
          <button
            role="tab"
            aria-selected={tab === 'analysis'}
            className={tab === 'analysis' ? 'on' : ''}
            disabled={!result.transcript_id || !audioAvailable}
            title={audioAvailable ? undefined : '원본 녹음 파일이 없어 분석할 수 없습니다'}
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
          <button
            className="btn btn-secondary btn-sm"
            disabled={!result.transcript_id}
            title="이 전사에서 고친 글·화자·시각과 직접 넣은 말의 기록"
            onClick={() => setHistoryOpen(true)}
          >
            편집 기록
          </button>
          <ExportMenu transcriptId={result.transcript_id ?? null} />
          <button
            className="btn btn-secondary btn-sm"
            disabled={!result.transcript_id || !audioAvailable}
            title={audioAvailable ? '같은 녹음을 설정만 바꿔 다시 전사합니다' : '원본 녹음 파일이 없어 다시 전사할 수 없습니다'}
            onClick={() => setRetranscribing(true)}
          >
            다시 전사
          </button>
          <button className="btn btn-ghost btn-sm" onClick={onHome}>처음 화면</button>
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

        <ReviewPanel
          review={review}
          error={reviewError}
          audioAvailable={audioAvailable}
          segmentCount={segments.length}
          editedCount={editedCount}
          onNext={() => playNext()}
          onMakeReference={async (overwrite) => {
            await mutateReview(() => api.referenceFromReview(transcriptId!, overwrite))
            setReferenceVersion((v) => v + 1)
          }}
        />

        {diarization && transcriptId && (
          <SpeakerPanel
            info={diarization}
            labels={labels}
            segments={segments}
            names={speakerNames}
            onRename={async (label, name) => {
              const res = await api.putSpeakerNames(transcriptId, { [label]: name })
              setSpeakerNames(res.speaker_names)
            }}
            onPlay={(index) => playTarget({ kind: 'segment', index })}
            onMatch={diarization.participants.length > 0 ? () => setMatchOpen(true) : undefined}
          />
        )}

        <section className="pane-section">
          <h2 className="pane-title">전사 설정</h2>
          <dl className="kv">
            <dt>모델</dt><dd className="mono">{result.model_version.replace('mlx-whisper-', '')}</dd>
            <dt>처리 시간</dt><dd>{result.processing_time.toFixed(1)}초{result.rtf ? ` (실시간의 ${result.rtf.toFixed(2)}배)` : ''}</dd>
            <dt>구간 분할</dt><dd>{!vad ? '기록 없음' : vad.enabled ? `발화 조각 ${vad.speech_segments_count ?? '–'}개` : '파일 전체'}</dd>
            <dt>용어 목록</dt><dd>{result.initial_prompt_used === null ? '기록 없음' : result.initial_prompt_used ? '사용' : '사용 안 함'}</dd>
            <dt>잡음 제거</dt><dd title={enhancement?.error ?? undefined}>{enhancementText(result)}</dd>
            <dt>화자 분리</dt><dd>{!diarization?.enabled ? (diarization?.error ? '실패' : '사용 안 함') : `${diarization.found_speakers}명${diarization.processing_time ? ` · ${diarization.processing_time.toFixed(0)}초` : ''}`}</dd>
          </dl>
        </section>
      </aside>

      {tab === 'analysis' && result.transcript_id ? (
        <main className="ws-analysis pane">
          <AnalysisView
            key={referenceVersion}
            transcriptId={result.transcript_id}
            fileId={result.file_id}
            spectrogram={result.signal_analysis?.spectrogram_base64}
            onRetranscribe={() => setRetranscribing(true)}
            speakerNames={diarization?.enabled ? speakerNames : {}}
            onJump={(index, time) => {
              if (index !== null) select(index)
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
          onSelect={select}
          onSeek={seek}
          onSave={saveEdit}
          onNoSpeech={markNoSpeech}
          review={review}
          reviewed={reviewed}
          onReviewed={setReviewed}
          onGapReviewed={(index, v) => confirmTarget({ kind: 'gap', index }, v)}
          played={played}
          activeGap={activeGap}
          onGapPlay={(index) => {
            setSelected(null)
            setActiveGap(index)
            seek(spanOf({ kind: 'gap', index }).start)
          }}
          editRequest={editRequest}
          getTime={getTime}
          onAddUtterance={(v: UtteranceInput) => mutateReview(() => api.addUtterance(transcriptId!, v))}
          onUpdateUtterance={(id, v) => mutateReview(() => api.updateUtterance(id, v))}
          onDeleteUtterance={(id) => mutateQuietly(() => api.deleteUtterance(id))}
          speakers={speakerContext}
        />
      </main>

      <aside className="ws-right pane">
        <Inspector
          result={result}
          edits={edits}
          reviewed={reviewed}
          selected={selected}
          onJump={(index, time) => { select(index); seek(time) }}
        />
      </aside>
      </>
      )}

      <PlayerBar
        audioRef={audioRef}
        resumeRef={resumeRef}
        src={api.audioUrl(result.file_id, variant, result.transcript_id)}
        variant={variant}
        duration={duration}
        currentTime={currentTime}
        playing={playing}
        regions={regions}
        selectedRange={selected !== null ? { start: segments[selected].start, end: segments[selected].end } : null}
        onTime={handleTime}
        onPlayingChange={setPlaying}
        onSeek={(t) => seek(t, false)}
        onRegionClick={(i) => selectSegment(i)}
      />
      {historyOpen && result.transcript_id && (
        <HistoryDialog
          transcriptId={result.transcript_id}
          speakerNames={diarization?.enabled ? speakerNames : {}}
          onClose={() => setHistoryOpen(false)}
          onJump={(index, time) => {
            setTab('transcript')
            if (index !== null) select(index)
            seek(time)
          }}
        />
      )}
      {matchOpen && diarization && transcriptId && (
        <SpeakerMatchDialog
          info={diarization}
          labels={labels}
          segments={segments}
          names={speakerNames}
          audioAvailable={audioAvailable}
          onPlay={(index) => playTarget({ kind: 'segment', index })}
          onSave={async (names) => {
            const res = await api.putSpeakerNames(transcriptId, names)
            setSpeakerNames(res.speaker_names)
          }}
          onClose={(later) => {
            if (later) localStorage.setItem(matchLaterKey, '1')
            setMatchOpen(false)
          }}
        />
      )}
      {retranscribing && result.transcript_id && (
        <RetranscribeDialog
          transcriptId={result.transcript_id}
          onClose={() => setRetranscribing(false)}
          onStart={(opts) => {
            audioRef.current?.pause()
            onRetranscribe(opts)
          }}
        />
      )}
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

/**
 * 내보내기는 서버가 만든다 (POST /transcripts/{id}/export). 저장된 수정본을 쓰고,
 * 사람이 확인하지 않은 AI 문장은 [미확인], 고친 문장은 [수정됨], 직접 넣은 말은 [직접 추가]로 표시한다.
 */
function ExportMenu({ transcriptId }: { transcriptId: string | null }) {
  const [open, setOpen] = useState(false)
  const [markStatus, setMarkStatus] = useState(true)
  const [withConfidence, setWithConfidence] = useState(false)
  const [busy, setBusy] = useState<ExportFormat | null>(null)
  const [error, setError] = useState<string | null>(null)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [open])

  const items: { format: ExportFormat; label: string; hint: string }[] = [
    { format: 'txt', label: '텍스트 (.txt)', hint: '시각 + 화자 + 문장' },
    { format: 'srt', label: '자막 (.srt)', hint: '영상 편집기용' },
    { format: 'vtt', label: '웹 자막 (.vtt)', hint: '브라우저 플레이어용' },
    { format: 'json', label: '전체 데이터 (.json)', hint: 'AI 원문·수정본·상태·신뢰도 모두 (아래 설정과 무관)' },
  ]

  const download = async (format: ExportFormat) => {
    if (!transcriptId) return
    setBusy(format)
    setError(null)
    try {
      const { blob, filename } = await api.exportTranscript(transcriptId, {
        format, mark_status: markStatus, include_confidence: withConfidence,
      })
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = filename
      a.click()
      URL.revokeObjectURL(a.href)
      setOpen(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : '내보내기 실패')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="menu" ref={ref}>
      <button
        className="btn btn-secondary btn-sm"
        disabled={!transcriptId}
        title={transcriptId ? undefined : '저장된 전사만 내보낼 수 있습니다'}
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        내보내기 ▾
      </button>
      {open && (
        <div className="menu-list" role="menu">
          {items.map((it) => (
            <button key={it.format} role="menuitem" disabled={busy !== null} onClick={() => download(it.format)}>
              <span>{busy === it.format ? '만드는 중…' : it.label}</span>
              <span className="muted small">{it.hint}</span>
            </button>
          ))}
          <div className="menu-options">
            <label>
              <input type="checkbox" checked={markStatus} onChange={(e) => setMarkStatus(e.target.checked)} />
              <span>확인 상태 표시 <span className="muted">[미확인] [수정됨] [직접 추가]</span></span>
            </label>
            <label>
              <input type="checkbox" checked={withConfidence} onChange={(e) => setWithConfidence(e.target.checked)} />
              <span>신뢰도 붙이기 <span className="muted">(AI 원문만)</span></span>
            </label>
            {!markStatus && <p className="small warn-text">표시를 끄면 AI 추정과 사람이 확인한 글이 파일에서 구분되지 않습니다.</p>}
          </div>
          {error && <p className="alert alert-error small">{error}</p>}
        </div>
      )}
    </div>
  )
}
