/** 첫 화면의 저장된 전사 목록: 다시 전사하지 않고 열어서 검수·분석을 이어 간다 */

import { useEffect, useState } from 'react'
import { api } from '../services/api'
import type { ProjectResponse, TranscriptSummary } from '../types'
import { formatPercent, formatTime } from '../utils/format'
import { ALL_PROJECTS, projectLabel } from './ProjectBar'

interface LibraryPanelProps {
  opening: string | null
  error: string | null
  onOpen: (transcriptId: string) => void
  /** 고른 프로젝트 (ALL_PROJECTS = 모두) */
  projectId: string
  projects: ProjectResponse[] | null
  /** 녹음을 옮긴 뒤 프로젝트별 개수 다시 불러오기 */
  onMoved: () => Promise<void>
}

const PAGE = 12

/** macOS에서 올린 파일 이름은 한글이 자모로 풀려 있어 합친 뒤 비교한다 */
const normalize = (s: string) => s.normalize('NFC').toLowerCase()

export function LibraryPanel({ opening, error, onOpen, projectId, projects, onMoved }: LibraryPanelProps) {
  const [items, setItems] = useState<TranscriptSummary[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [moveError, setMoveError] = useState<string | null>(null)
  const [moving, setMoving] = useState<string | null>(null)  // 옮기는 중인 녹음 id
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)

  useEffect(() => {
    api.listTranscripts().then(setItems).catch((e) => setLoadError(e instanceof Error ? e.message : '목록을 불러오지 못했습니다'))
  }, [])

  useEffect(() => { setLimit(PAGE) }, [projectId])

  /** 녹음 하나를 옮기면 그 녹음의 전사(다시 전사한 것 포함)가 모두 함께 옮겨진다 */
  const move = async (fileId: string, target: string) => {
    setMoving(fileId)
    setMoveError(null)
    try {
      await api.moveFile(target, fileId)
      const name = projects?.find((p) => p.id === target)?.name ?? null
      setItems((cur) => cur?.map((t) => (t.file_id === fileId ? { ...t, project_id: target, project_name: name } : t)) ?? cur)
      await onMoved()
    } catch (e) {
      setMoveError(e instanceof Error ? e.message : '옮기지 못했습니다')
    } finally {
      setMoving(null)
    }
  }

  const inProject = items?.filter((t) => projectId === ALL_PROJECTS || t.project_id === projectId) ?? []
  const q = normalize(query.trim())
  const found = inProject.filter((t) => !q || normalize(t.filename).includes(q))
  const shown = found.slice(0, limit)

  return (
    <section className="library" aria-label="저장된 전사">
      <div className="library-head">
        <h2>저장된 전사 {items && <span className="muted">{inProject.length}</span>}</h2>
        {inProject.length > 0 && (
          <input
            type="search"
            value={query}
            placeholder="파일 이름으로 찾기"
            aria-label="파일 이름으로 찾기"
            onChange={(e) => { setQuery(e.target.value); setLimit(PAGE) }}
          />
        )}
      </div>

      {(error ?? loadError ?? moveError) && <div className="alert alert-error">{error ?? loadError ?? moveError}</div>}
      {!items && !loadError && <p className="muted">불러오는 중…</p>}
      {items?.length === 0 && <p className="muted">아직 전사한 녹음이 없습니다. 파일을 올려 첫 전사를 시작하세요.</p>}
      {items && items.length > 0 && inProject.length === 0 && <p className="muted">이 프로젝트에는 아직 전사한 녹음이 없습니다.</p>}
      {inProject.length > 0 && found.length === 0 && <p className="muted">이름이 맞는 파일이 없습니다.</p>}

      {shown.length > 0 && (
        <ul className="library-list">
          {shown.map((t) => (
            <li key={t.transcript_id} className="library-row">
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
              {projects && projects.length > 1 && t.project_id && (
                <select
                  className="library-move"
                  value={t.project_id}
                  disabled={moving !== null || opening !== null}
                  aria-label={`${t.filename.normalize('NFC')} 프로젝트 옮기기`}
                  title="녹음을 다른 프로젝트로 옮기기 (이 녹음의 전사가 모두 함께 옮겨집니다)"
                  onChange={(e) => void move(t.file_id, e.target.value)}
                >
                  {projects.map((p) => <option key={p.id} value={p.id}>{projectLabel(p)}</option>)}
                </select>
              )}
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
