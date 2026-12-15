/**
 * 엔진 상태 점: 초록 = API 연결됨, 빨강 = 연결 실패. 모델별 상태는 툴팁으로만 보여 준다.
 */

import { useEffect, useState } from 'react'
import { api } from '../services/api'
import type { HealthStatus } from '../types'

const MODEL_LABELS: Record<string, string> = {
  asr: '음성 인식',
  vad: '발화 구간 감지',
  enhancement: '잡음 제거',
  diarization: '화자 분리',
}

const STATE_LABELS: Record<string, string> = {
  loaded: '로드됨',
  not_loaded: '대기 (첫 전사 때 로드)',
  not_implemented: '미지원',
}

export function StatusDot() {
  const [health, setHealth] = useState<HealthStatus | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let alive = true
    const poll = () =>
      api.getHealth()
        .then((h) => { if (alive) { setHealth(h); setFailed(false) } })
        .catch(() => { if (alive) setFailed(true) })
    poll()
    const timer = setInterval(poll, 15000)
    return () => { alive = false; clearInterval(timer) }
  }, [])

  const state = failed ? 'down' : health ? 'up' : 'pending'
  const label = state === 'up' ? '엔진 준비됨' : state === 'down' ? '서버 연결 실패' : '확인 중'

  return (
    <div className={`status-dot status-${state}`} tabIndex={0} aria-label={label}>
      <span className="dot" />
      <div className="status-tooltip" role="tooltip">
        <div className="status-tooltip-title">{label}</div>
        {health && Object.entries(MODEL_LABELS).map(([key, name]) => {
          const value = (health.models as Record<string, string | undefined>)[key] ?? 'unknown'
          return (
            <div key={key} className="status-row">
              <span>{name}</span>
              <span className={`status-value-${value}`}>{STATE_LABELS[value] ?? value}</span>
            </div>
          )
        })}
        {health?.models.asr_name && (
          <div className="status-row muted"><span>ASR 모델</span><span>{health.models.asr_name}</span></div>
        )}
      </div>
    </div>
  )
}
