/**
 * 실제로 재생한 부분을 0.1초 칸으로 기록해, 끝까지 들은 구간을 찾는다.
 * 건너뛴 부분은 재생으로 치지 않는다. 이 화면을 여는 동안만 기억한다.
 */

import { useCallback, useRef, useState } from 'react'

export interface PlayItem {
  key: string
  start: number
  end: number
}

const BINS_PER_SEC = 10
/** 시작·끝을 조금 놓쳐도 들은 것으로 본다 */
const HEARD_RATIO = 0.9
/** 이보다 크게 뛰면 재생이 아니라 이동이다 */
const MAX_STEP_SEC = 2

export function usePlayed(items: PlayItem[]) {
  const heardRef = useRef(new Set<number>())
  const lastRef = useRef<number | null>(null)
  const [played, setPlayed] = useState<ReadonlySet<string>>(new Set())

  const breakTrack = useCallback(() => { lastRef.current = null }, [])

  const track = useCallback((audio: HTMLAudioElement) => {
    if (audio.seeking) { lastRef.current = null; return }
    const now = audio.currentTime
    const last = lastRef.current
    lastRef.current = now
    if (last === null || now <= last || now - last > MAX_STEP_SEC) return

    for (let b = Math.floor(last * BINS_PER_SEC); b <= Math.floor(now * BINS_PER_SEC); b++) heardRef.current.add(b)

    const done = items.filter((it) => {
      if (it.start > now || it.end < last - 1) return false
      const from = Math.floor(it.start * BINS_PER_SEC)
      const to = Math.max(from + 1, Math.ceil(it.end * BINS_PER_SEC))
      let heard = 0
      for (let b = from; b < to; b++) if (heardRef.current.has(b)) heard++
      return heard / (to - from) >= HEARD_RATIO
    })
    if (done.length) {
      setPlayed((prev) => (done.every((it) => prev.has(it.key)) ? prev : new Set([...prev, ...done.map((it) => it.key)])))
    }
  }, [items])

  return { played, track, breakTrack }
}
