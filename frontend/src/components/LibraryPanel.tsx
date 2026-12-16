/** 첫 화면의 저장된 전사 목록: 다시 전사하지 않고 열어서 검수·분석을 이어 간다 */

import { useEffect, useState } from 'react'
import { api } from '../services/api'
import type { TranscriptSummary } from '../types'
import { formatPercent, formatTime } from '../utils/format'

interface LibraryPanelProps {
  opening: string | null
  error: string | null
  onOpen: (transcriptId: string) => void
}

const PAGE = 12

/** macOS에서 올린 파일 이름은 한글이 자모로 풀려 있어 합친 뒤 비교한다 */
const normalize = (s: string) => s.normalize('NFC').toLowerCase()

export function LibraryPanel({ opening, error, onOpen }: LibraryPanelProps) {
  const [items, setItems] = useState<TranscriptSummary[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)

  useEffect(() => {
    api.listTranscripts().then(setItems).catch((e) => setLoadError(e instanceof Error ? e.message : '목록을 불러오지 못했습니다'))
  }, [])

  const q = normalize(query.trim())
  const found = items?.filter((t) => !q || normalize(t.filename).includes(q)) ?? []
  const shown = found.slice(0, limit)

  return (
    <section className="library" aria-label="저장된 전사">
      <div className="library-head">
        <h2>저장된 전사 {items && <span className="muted">{items.length}</span>}</h2>
        {items && items.length > 0 && (
          <input
            type="search"
            value={query}
            placeholder="파일 이름으로 찾기"
            aria-label="파일 이름으로 찾기"
            onChange={(e) => { setQuery(e.target.value); setLimit(PAGE) }}
          />
        )}
      </div>

      {(error ?? loadError) && <div className="alert alert-error">{error ?? loadError}</div>}
      {!items && !loadError && <p className="muted">불러오는 중…</p>}
      {items?.length === 0 && <p className="muted">아직 전사한 녹음이 없습니다. 파일을 올려 첫 전사를 시작하세요.</p>}
      {items && items.length > 0 && found.length === 0 && <p className="muted">이름이 맞는 파일이 없습니다.</p>}

      {shown.length > 0 && (
        <ul className="library-list">
          {shown.map((t) => (
            <li key={t.transcript_id}>
              <button className="library-item" disabled={opening !== null} onClick={() => onOpen(t.transcript_id)}>
                <span className="library-main">
                  <span className="library-name" title={t.filename}>{t.filename.normalize('NFC')}</span>
                  <span className="muted small">
                    {new Date(t.created_at).toLocaleString('ko-KR', { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}
                    {t.duration !== null && ` · ${formatTime(t.duration)}`} · {t.model_version}
                  </span>
                  {(!t.audio_available || !t.has_word_confidence) && (
                    <span className="library-notes">
                      {!t.audio_available && (
                        <span className="chip chip-muted" title="원본 녹음 파일이 없어 듣기·검수·오류 분석은 할 수 없습니다">녹음 없음 · 글만</span>
                      )}
                      {!t.has_word_confidence && t.segment_count > 0 && (
                        <span className="chip chip-muted" title="단어 신뢰도를 저장하기 전의 전사라 70%·40% 표시가 나오지 않습니다">신뢰도 없음</span>
                      )}
                    </span>
                  )}
                </span>
                <span className="library-stat">
                  <span className="library-value">{formatPercent(t.cer, 1)}</span>
                  <span className="muted small">CER</span>
                </span>
                <span className="library-stat library-review">
                  <span className="library-value">{t.review_done} / {t.review_total}</span>
                  <span className="muted small">{t.review_total > 0 && t.review_done === t.review_total ? '검수 완료' : '검수'}</span>
                </span>
                <span className="library-open">{opening === t.transcript_id ? '여는 중…' : '열기'}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {found.length > limit && (
        <button className="link-button" onClick={() => setLimit((n) => n + PAGE * 2)}>{found.length - limit}개 더 보기</button>
      )}
      {items && items.some((t) => t.cer !== null) && (
        <p className="muted small">CER은 사용자 수정 전 AI 원문 기준이고, 정답 텍스트가 있는 녹음만 나옵니다.</p>
      )}
    </section>
  )
}
