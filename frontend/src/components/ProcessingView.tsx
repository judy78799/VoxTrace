/**
 * 전사 진행 화면: 내부 파이프라인 단계를 사용자용 3단계로 묶어 보여 준다.
 */

export const STAGES = [
  { label: '오디오 전처리', steps: ['loading', 'analyzing', 'enhancing', 'vad'] },
  { label: 'AI 음성 인식', steps: ['transcribing', 'diarizing'] },
  { label: '텍스트 정제', steps: ['saving', 'post_processing', 'complete'] },
] as const

export function stageOf(step: string): number {
  const i = STAGES.findIndex((s) => (s.steps as readonly string[]).includes(step))
  return i === -1 ? 0 : i
}

const STAGE_MESSAGES = [
  '음질을 살펴보고 말소리가 있는 구간을 찾고 있습니다',
  '말소리를 글자로 옮기고 있습니다. 가장 오래 걸리는 단계입니다',
  '결과를 저장하고 확인이 필요한 구간을 표시하고 있습니다',
]

interface ProcessingViewProps {
  filename: string
  step: string
  progress: number
  error: string | null
  onRetry: () => void
  onCancel: () => void
  cancelLabel?: string
  notice?: string | null
}

const BARS = 48

export function ProcessingView({ filename, step, progress, error, onRetry, onCancel, cancelLabel = '다른 파일 고르기', notice }: ProcessingViewProps) {
  const stage = stageOf(step)

  return (
    <div className="processing-screen">
      <div className="processing-card">
        <div className="processing-file">{filename}</div>
        {notice && <p className="processing-notice">{notice}</p>}

        <ol className="stage-list">
          {STAGES.map((s, i) => {
            const state = error && i === stage ? 'error' : i < stage ? 'done' : i === stage ? 'active' : 'pending'
            return (
              <li key={s.label} className={`stage stage-${state}`}>
                <span className="stage-marker">{state === 'done' ? '✓' : i + 1}</span>
                <span className="stage-label">{s.label}</span>
              </li>
            )
          })}
        </ol>

        {error ? (
          <>
            <div className="alert alert-error">{error}</div>
            <div className="processing-actions">
              <button className="btn btn-primary" onClick={onRetry}>다시 시도</button>
              <button className="btn btn-ghost" onClick={onCancel}>{cancelLabel}</button>
            </div>
          </>
        ) : (
          <>
            <p className="processing-message">{step === 'diarizing' ? '누가 말했는지 화자를 나누고 있습니다' : STAGE_MESSAGES[stage]}</p>
            <div className="progress">
              <div className="progress-fill" style={{ width: `${Math.min(progress, 100)}%` }} />
            </div>
            <div className="progress-meta">
              <span>{Math.floor(progress)}%</span>
              <span>첫 실행은 모델을 내려받느라 더 걸릴 수 있습니다</span>
            </div>
            <div className={`live-wave stage-wave-${stage}`} aria-hidden>
              {Array.from({ length: BARS }, (_, i) => (
                <span key={i} style={{ animationDelay: `${((i * 37) % 23) * -0.07}s` }} />
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
