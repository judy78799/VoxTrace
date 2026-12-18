/**
 * 우측 근거 검증 패널: 품질 요약 → 확인 필요 목록 → 선택 구간 분석
 */

import { useState } from 'react'
import type { TranscriptionResult } from '../../types'
import { formatPercent, formatTime } from '../../utils/format'
import {
  COMPRESSION_LIMIT, WORD_RISK, WORD_WARN, hasWordConfidence,
  isEdited, reviewItems, summarize, wordLevel, type Edits, type Reviewed,
} from '../../utils/quality'

interface InspectorProps {
  result: TranscriptionResult
  edits: Edits
  reviewed: Reviewed
  selected: number | null
  onJump: (segmentIndex: number, time: number) => void
}

const LIST_LIMIT = 30

export function Inspector({ result, edits, reviewed, selected, onJump }: InspectorProps) {
  const [expanded, setExpanded] = useState(false)
  const summary = summarize(result, edits)
  const measured = hasWordConfidence(result.segments)
  const items = reviewItems(result.segments, edits, reviewed)
  const shown = expanded ? items : items.slice(0, LIST_LIMIT)
  const seg = selected !== null ? result.segments[selected] : null

  return (
    <div className="inspector">
      <section className="pane-section">
        <h2 className="pane-title">품질 요약</h2>
        <div className="audit-grid">
          <Metric
            label="평균 단어 신뢰도"
            value={formatPercent(summary.avgWordConfidence, 1)}
            tone={summary.avgWordConfidence === null ? 'muted' : summary.avgWordConfidence >= WORD_WARN ? 'ok' : 'warn'}
            hint="Whisper가 단어마다 낸 확률의 평균 (수정한 구간 제외)"
          />
          <Metric
            label="환각 의심"
            value={`${summary.suspiciousSegments}건`}
            tone={summary.suspiciousSegments ? 'risk' : 'ok'}
            hint={`같은 말 반복(압축률 > ${COMPRESSION_LIMIT}) 또는 단어 신뢰도가 아주 낮은 구간`}
          />
          <Metric
            label="확인 필요 단어"
            value={measured ? `${summary.riskWords + summary.warnWords}개` : '–'}
            tone={!measured ? 'muted' : summary.riskWords ? 'risk' : summary.warnWords ? 'warn' : 'ok'}
            hint={`신뢰도 ${WORD_WARN * 100}% 미만. 그중 ${WORD_RISK * 100}% 미만 ${summary.riskWords}개`}
          />
          <Metric
            label="발화 구간 비율"
            value={formatPercent(summary.speechRatio)}
            tone="muted"
            hint="전체 길이 중 말소리로 감지돼 인식에 쓰인 비율. 나머지 무음은 인식하지 않아 지어낸 말이 생기지 않음"
          />
          <Metric
            label="입력 SNR"
            value={summary.snrDb !== null ? `${summary.snrDb.toFixed(1)} dB` : '–'}
            tone={summary.snrDb === null ? 'muted' : summary.snrDb >= 20 ? 'ok' : summary.snrDb >= 10 ? 'warn' : 'risk'}
            hint="원본 녹음의 신호 대 잡음비 추정값. 높을수록 깨끗함 (20 dB 이상 양호)"
          />
          <Metric
            label="잡음 제거"
            value={summary.enhancementApplied ? (result.enhancement?.error ? '실패' : '적용') : '사용 안 함'}
            tone={result.enhancement?.error ? 'warn' : 'muted'}
            hint={result.enhancement?.error
              ? `잡음 제거가 실패해 원본으로 전사했습니다: ${result.enhancement.error}`
              : summary.enhancementApplied && !result.enhanced_audio_available
              ? '잡음 제거를 켜고 전사했지만 비교해 들을 파일이 없습니다'
              : summary.enhancementApplied
              ? '상단 스위치로 원본과 바꿔 들어 볼 수 있습니다. 개선량(dB)은 아직 측정하지 않습니다'
              : '업로드 화면의 고급 설정에서 켤 수 있습니다'}
          />
        </div>
      </section>

      <section className="pane-section">
        <h2 className="pane-title">
          확인 필요 <span className="count">{items.length}</span>
        </h2>
        {items.length === 0 ? (
          <p className="muted small">
            {measured ? '확인이 필요한 구간이 없습니다.' : '단어 신뢰도를 저장하기 전의 전사라, 의심 단어를 골라낼 수 없습니다.'}
          </p>
        ) : (
          <ol className="review-list">
            {shown.map((it) => (
              <li key={it.key}>
                <button className={`review-item review-${it.level}`} onClick={() => onJump(it.segmentIndex, it.time)}>
                  <span className="review-time">{formatTime(it.time)}</span>
                  <span className="review-body">
                    <span className="review-label">{it.kind === 'segment' ? '구간' : '단어'} “{it.label}”</span>
                    <span className="review-detail">{it.detail}</span>
                  </span>
                </button>
              </li>
            ))}
          </ol>
        )}
        {items.length > LIST_LIMIT && (
          <button className="link-button small" onClick={() => setExpanded((v) => !v)}>
            {expanded ? '접기' : `${items.length - LIST_LIMIT}개 더 보기`}
          </button>
        )}
      </section>

      <section className="pane-section">
        <h2 className="pane-title">선택 구간 분석</h2>
        {!seg ? (
          <p className="muted small">전사에서 구간을 고르면 근거 데이터가 여기 나옵니다.</p>
        ) : (
          <>
            <dl className="kv">
              <dt>시각</dt><dd>{formatTime(seg.start, true)} – {formatTime(seg.end, true)}</dd>
              <dt>단어 신뢰도</dt>
              <dd>{formatPercent(seg.word_confidence ?? seg.confidence, 1)}</dd>
              {seg.words && seg.words.length > 0 && (
                <>
                  <dt>가장 낮은 단어</dt>
                  <dd>
                    {(() => {
                      const low = seg.words.reduce((a, b) => (b.probability < a.probability ? b : a))
                      return `“${low.word.trim()}” ${formatPercent(low.probability)}`
                    })()}
                  </dd>
                </>
              )}
              <dt>압축률</dt>
              <dd className={seg.compression_ratio && seg.compression_ratio > COMPRESSION_LIMIT ? 'text-risk' : ''}>
                {seg.compression_ratio?.toFixed(2) ?? '–'}
                <span className="muted small"> (기준 {COMPRESSION_LIMIT}, 높으면 반복)</span>
              </dd>
            </dl>

            {seg.words && seg.words.length > 0 && (
              <div className="word-bars" aria-label="단어별 신뢰도">
                {seg.words.map((w, i) => (
                  <span
                    key={i}
                    className={`word-bar word-bar-${wordLevel(w.probability)}`}
                    style={{ height: `${Math.max(6, w.probability * 100)}%` }}
                    title={`${w.word.trim()} ${Math.round(w.probability * 100)}%`}
                  />
                ))}
              </div>
            )}

            {seg.quality_flags && seg.quality_flags.length > 0 && !isEdited(seg, edits) && (
              <ul className="flag-list">
                {seg.quality_flags.map((f, i) => (
                  <li key={i} className={`flag flag-${f.severity}`}>{f.reason}</li>
                ))}
              </ul>
            )}

            {isEdited(seg, edits) && (
              <div className="original-box">
                <div className="muted small">AI 원문 (보관됨)</div>
                <p>{seg.text}</p>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  )
}

function Metric({ label, value, tone, hint }: {
  label: string
  value: string
  tone: 'ok' | 'warn' | 'risk' | 'muted'
  hint: string
}) {
  return (
    <div className={`metric metric-${tone}`} title={hint}>
      <div className="metric-value">{value}</div>
      <div className="metric-label">{label}</div>
    </div>
  )
}
