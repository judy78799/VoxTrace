/**
 * 하단 고정 플레이어: 재생 제어 + 파형 (확인 필요 구간 표시, 클릭해서 이동)
 */

import { useEffect, useRef, useState, type MutableRefObject, type RefObject } from 'react'
import { formatTime } from '../../utils/format'
import type { Variant } from './Workspace'

interface Region {
  start: number
  end: number
  index: number
  level: 'warn' | 'risk'
}

interface PlayerBarProps {
  audioRef: RefObject<HTMLAudioElement>
  /** 오디오 전환 직전 위치·재생 상태 (Workspace가 src를 바꾸기 전에 채움) */
  resumeRef: MutableRefObject<{ time: number; play: boolean } | null>
  src: string
  variant: Variant
  duration: number
  currentTime: number
  playing: boolean
  regions: Region[]
  selectedRange: { start: number; end: number } | null
  onTime: (t: number) => void
  onPlayingChange: (p: boolean) => void
  onSeek: (t: number) => void
  onRegionClick: (segmentIndex: number) => void
}

const RATES = [0.75, 1, 1.25, 1.5]

export function PlayerBar({
  audioRef, resumeRef, src, variant, duration: durationHint, currentTime, playing, regions, selectedRange,
  onTime, onPlayingChange, onSeek, onRegionClick,
}: PlayerBarProps) {
  const [duration, setDuration] = useState(durationHint)
  const [rate, setRate] = useState(1)
  const [peaks, setPeaks] = useState<Float32Array | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  // 재생 중에는 프레임마다 시각을 올려 단어 강조가 부드럽게 따라가게 한다
  useEffect(() => {
    if (!playing) return
    let raf = 0
    const tick = () => {
      const audio = audioRef.current
      if (audio) onTime(audio.currentTime)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing, audioRef, onTime])

  // 파형 계산 (오디오를 내려받아 디코드)
  useEffect(() => {
    let cancelled = false
    setPeaks(null)
    setLoadError(null)
    ;(async () => {
      try {
        const res = await fetch(src)
        if (!res.ok) throw new Error(res.status === 404 ? '녹음 파일이 없습니다' : `오디오를 불러오지 못했습니다 (${res.status})`)
        const buf = await res.arrayBuffer()
        const ctx = new AudioContext()
        const audio = await ctx.decodeAudioData(buf)
        void ctx.close()
        if (!cancelled) setPeaks(computePeaks(audio, 1600))
      } catch (e) {
        if (!cancelled) setLoadError(e instanceof Error ? e.message : '파형을 그리지 못했습니다')
      }
    })()
    return () => { cancelled = true }
  }, [src])

  const toggle = () => {
    const audio = audioRef.current
    if (!audio) return
    if (audio.paused) void audio.play()
    else audio.pause()
  }
  const skip = (delta: number) => {
    const audio = audioRef.current
    if (audio) onSeek(Math.min(duration, Math.max(0, audio.currentTime + delta)))
  }

  return (
    <footer className="player">
      <audio
        ref={audioRef}
        src={src}
        preload="auto"
        onLoadedMetadata={(e) => {
          const el = e.currentTarget
          if (Number.isFinite(el.duration)) setDuration(el.duration)
          el.playbackRate = rate
          const resume = resumeRef.current
          if (resume) {
            el.currentTime = resume.time
            if (resume.play) void el.play()
            resumeRef.current = null
          }
        }}
        onPlay={() => onPlayingChange(true)}
        onPause={() => onPlayingChange(false)}
        onEnded={() => onPlayingChange(false)}
        onSeeked={(e) => onTime(e.currentTarget.currentTime)}
        onError={() => setLoadError((prev) => prev ?? '이 녹음을 재생할 수 없습니다')}
      />

      <div className="player-controls">
        <button className="icon-button" onClick={() => skip(-5)} title="5초 뒤로">↺5</button>
        <button className="play-button" onClick={toggle} aria-label={playing ? '일시정지' : '재생'} title="재생/일시정지 (Space)">
          {playing ? <PauseIcon /> : <PlayIcon />}
        </button>
        <button className="icon-button" onClick={() => skip(5)} title="5초 앞으로">5↻</button>
        <div className="player-time mono">
          {formatTime(currentTime)} <span className="muted">/ {formatTime(duration)}</span>
        </div>
      </div>

      <div className="player-wave">
        <Waveform
          peaks={peaks}
          duration={duration}
          currentTime={currentTime}
          regions={regions}
          selectedRange={selectedRange}
          onSeek={onSeek}
          onRegionClick={onRegionClick}
        />
        {!peaks && (
          <div className="wave-overlay">{loadError ?? '파형 불러오는 중…'}</div>
        )}
      </div>

      <div className="player-side">
        <span className={`variant-tag variant-${variant}`}>{variant === 'original' ? '원본' : '잡음 제거'}</span>
        <select
          value={rate}
          onChange={(e) => {
            const r = Number(e.target.value)
            setRate(r)
            if (audioRef.current) audioRef.current.playbackRate = r
          }}
          title="재생 속도"
        >
          {RATES.map((r) => <option key={r} value={r}>{r}×</option>)}
        </select>
        <span className="legend-item small"><span className="swatch swatch-region" />확인 필요</span>
      </div>
    </footer>
  )
}

function computePeaks(buffer: AudioBuffer, buckets: number): Float32Array {
  const data = buffer.getChannelData(0)
  const size = Math.max(1, Math.floor(data.length / buckets))
  const peaks = new Float32Array(buckets)
  let max = 0
  for (let b = 0; b < buckets; b++) {
    let sum = 0
    const from = b * size
    const to = Math.min(data.length, from + size)
    for (let i = from; i < to; i++) sum += data[i] * data[i]
    const rms = Math.sqrt(sum / Math.max(1, to - from))
    peaks[b] = rms
    if (rms > max) max = rms
  }
  // 작게 녹음된 파일도 보이도록 최댓값 기준으로 정규화
  if (max > 0) for (let b = 0; b < buckets; b++) peaks[b] /= max
  return peaks
}

function Waveform({ peaks, duration, currentTime, regions, selectedRange, onSeek, onRegionClick }: {
  peaks: Float32Array | null
  duration: number
  currentTime: number
  regions: Region[]
  selectedRange: { start: number; end: number } | null
  onSeek: (t: number) => void
  onRegionClick: (segmentIndex: number) => void
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [width, setWidth] = useState(0)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ro = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    ro.observe(canvas)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || !width) return
    const dpr = window.devicePixelRatio || 1
    const height = canvas.clientHeight
    canvas.width = width * dpr
    canvas.height = height * dpr
    const ctx = canvas.getContext('2d')!
    ctx.scale(dpr, dpr)
    ctx.clearRect(0, 0, width, height)
    if (!duration) return

    const x = (t: number) => (t / duration) * width

    for (const r of regions) {
      ctx.fillStyle = r.level === 'risk' ? 'rgba(248, 113, 113, 0.22)' : 'rgba(251, 146, 60, 0.16)'
      ctx.fillRect(x(r.start), 0, Math.max(2, x(r.end) - x(r.start)), height)
    }
    if (selectedRange) {
      ctx.strokeStyle = 'rgba(165, 180, 252, 0.8)'
      ctx.lineWidth = 1
      ctx.strokeRect(x(selectedRange.start) + 0.5, 0.5, Math.max(2, x(selectedRange.end) - x(selectedRange.start)) - 1, height - 1)
    }

    if (peaks) {
      const bar = 2
      const gap = 1
      const count = Math.floor(width / (bar + gap))
      const playedX = x(currentTime)
      for (let i = 0; i < count; i++) {
        const p = peaks[Math.floor((i / count) * peaks.length)]
        const h = Math.max(2, p * (height - 6))
        const bx = i * (bar + gap)
        ctx.fillStyle = bx < playedX ? '#818cf8' : '#475569'
        ctx.fillRect(bx, (height - h) / 2, bar, h)
      }
    }

    ctx.fillStyle = '#e0e7ff'
    ctx.fillRect(x(currentTime) - 0.5, 0, 1.5, height)
  }, [peaks, duration, currentTime, regions, selectedRange, width])

  return (
    <canvas
      ref={canvasRef}
      className="waveform"
      onClick={(e) => {
        if (!duration) return
        const rect = e.currentTarget.getBoundingClientRect()
        const t = ((e.clientX - rect.left) / rect.width) * duration
        const hit = regions.find((r) => t >= r.start && t <= r.end)
        if (hit) onRegionClick(hit.index)
        else onSeek(t)
      }}
    />
  )
}

function PlayIcon() {
  return <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden><path d="M7 4.5v15l13-7.5z" fill="currentColor" /></svg>
}

function PauseIcon() {
  return <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden><path d="M6 4h4v16H6zM14 4h4v16h-4z" fill="currentColor" /></svg>
}
