/** 좌측 검수 진행: 확인한 곳 세기, 다음 들을 곳으로 이동, 수정본을 정답 텍스트로 저장 */

import { useState } from 'react'
import type { ReviewState } from '../../types/review'

interface ReviewPanelProps {
  review: ReviewState | null
  error: string | null
  audioAvailable: boolean
  segmentCount: number
  editedCount: number
  onNext: () => void
  onMakeReference: (overwrite: boolean) => Promise<void>
}

export function ReviewPanel({ review, error, audioAvailable, segmentCount, editedCount, onNext, onMakeReference }: ReviewPanelProps) {
  const [confirming, setConfirming] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)

  const make = async (overwrite: boolean) => {
    setSaving(true)
    setSaveError(null)
    try {
      await onMakeReference(overwrite)
      setConfirming(false)
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : '저장 실패')
    } finally {
      setSaving(false)
    }
  }

  if (!review) {
    return (
      <section className="pane-section">
        <h2 className="pane-title">검수 진행</h2>
        <p className="muted small">{error ?? '불러오는 중…'}</p>
      </section>
    )
  }

  if (!audioAvailable) {
    return (
      <section className="pane-section">
        <h2 className="pane-title">검수 진행</h2>
        <p className="muted small">원본 녹음 파일이 없어 들으면서 검수할 수 없습니다. 글을 읽고 고치거나 내보낼 수는 있습니다.</p>
      </section>
    )
  }

  const foreignReference = review.has_reference && !review.reference_from_this

  return (
    <section className="pane-section review-panel">
      <h2 className="pane-title">검수 진행</h2>
      <div className="review-progress-num"><strong>{review.done}</strong> / {review.total}곳 확인</div>
      <div className="progress progress-thin">
        <div className="progress-fill" style={{ width: `${review.total ? (review.done / review.total) * 100 : 0}%` }} />
      </div>
      <p className="muted small">
        전사 구간 {segmentCount} · 빈 곳 {review.gaps.length}<br />
        수정 {editedCount} · 직접 추가 {review.added.length}
      </p>
      {!review.complete && (
        <>
          <button className="btn btn-secondary btn-sm btn-block" onClick={onNext}>다음 들을 곳 ▶</button>
          <dl className="shortcuts">
            <dt><kbd>Enter</kbd></dt><dd>맞음, 다음 곳 재생</dd>
            <dt><kbd>E</kbd></dt><dd>고치기 · 빠진 말 추가</dd>
            <dt><kbd>R</kbd></dt><dd>다시 듣기</dd>
            <dt><kbd>Space</kbd></dt><dd>재생 · 정지</dd>
          </dl>
        </>
      )}

      {confirming ? (
        <div className="reference-confirm">
          <p className="small">이 녹음에는 이미 저장된 정답이 있습니다. 바꾸면 이전 정답은 수정 이력에만 남습니다.</p>
          <div className="reference-confirm-actions">
            <button className="btn btn-ghost btn-sm" disabled={saving} onClick={() => setConfirming(false)}>취소</button>
            <button className="btn btn-primary btn-sm" disabled={saving} onClick={() => void make(true)}>정답 바꾸기</button>
          </div>
        </div>
      ) : (
        <button
          className="btn btn-primary btn-sm btn-block"
          disabled={!review.complete || saving}
          onClick={() => (foreignReference ? setConfirming(true) : void make(true))}
        >
          {saving ? '저장 중…' : review.reference_from_this ? '정답 텍스트 다시 저장' : '수정본을 정답 텍스트로 저장'}
        </button>
      )}
      <p className="muted small">
        {!review.complete
          ? '구간과 빈 곳을 모두 듣고 확인해야 정답으로 쓸 수 있습니다.'
          : review.reference_from_this
            ? '정답으로 저장했습니다. 그 뒤에 고친 내용은 다시 저장해야 반영됩니다.'
            : '모두 확인했습니다. 정답으로 저장하면 오류 분석에서 CER을 볼 수 있습니다.'}
      </p>
      {(saveError ?? error) && <div className="field-error">{saveError ?? error}</div>}
    </section>
  )
}
