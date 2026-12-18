/**
 * 첫 화면 위쪽의 프로젝트 고르기: 고른 프로젝트로 녹음을 올리고, 저장된 전사 목록도 그 프로젝트만 보여 준다.
 * 프로젝트는 같은 사건·같은 사람들의 녹음 묶음이다 (검수 후보 제안이 프로젝트 안에서만 공유됨).
 */

import { useState } from 'react'
import { api } from '../services/api'
import type { ProjectResponse } from '../types'

/** 목록에서 '모든 프로젝트'를 고른 상태 */
export const ALL_PROJECTS = ''

/** 기본 프로젝트의 화면 이름 (DB 이름은 'Default Project') */
export const projectLabel = (p: Pick<ProjectResponse, 'name' | 'is_default'>) => (p.is_default ? '기본 프로젝트' : p.name)

interface ProjectBarProps {
  projects: ProjectResponse[] | null
  selected: string
  onSelect: (projectId: string) => void
  /** 만들기·이름 바꾸기·지우기 후 목록 다시 불러오기 */
  onChanged: () => Promise<void>
}

type Mode = { kind: 'idle' } | { kind: 'create' } | { kind: 'rename'; project: ProjectResponse }

export function ProjectBar({ projects, selected, onSelect, onChanged }: ProjectBarProps) {
  const [mode, setMode] = useState<Mode>({ kind: 'idle' })
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const current = projects?.find((p) => p.id === selected) ?? null
  const total = projects?.reduce((n, p) => n + p.file_count, 0) ?? 0

  const open = (next: Mode) => {
    setMode(next)
    setName(next.kind === 'rename' ? next.project.name : '')
    setError(null)
  }

  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await action()
      setMode({ kind: 'idle' })
    } catch (e) {
      setError(e instanceof Error ? e.message : '요청이 실패했습니다')
    } finally {
      setBusy(false)
    }
  }

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = name.trim()
    if (!trimmed) return
    void run(async () => {
      if (mode.kind === 'create') {
        const created = await api.createProject(trimmed)
        await onChanged()
        onSelect(created.id)
      } else if (mode.kind === 'rename') {
        await api.updateProject(mode.project.id, { name: trimmed })
        await onChanged()
      }
    })
  }

  const remove = (project: ProjectResponse) => {
    if (!window.confirm(`'${project.name}' 프로젝트를 지울까요? 녹음이 없는 빈 프로젝트만 지울 수 있습니다.`)) return
    void run(async () => {
      await api.deleteProject(project.id)
      onSelect(ALL_PROJECTS)
      await onChanged()
    })
  }

  return (
    <section className="project-bar" aria-label="프로젝트">
      <div className="project-bar-row">
        <label className="project-select">
          <span className="muted small">프로젝트</span>
          <select value={selected} onChange={(e) => { onSelect(e.target.value); setMode({ kind: 'idle' }) }} disabled={!projects}>
            <option value={ALL_PROJECTS}>모든 프로젝트 ({total})</option>
            {projects?.map((p) => (
              <option key={p.id} value={p.id}>{projectLabel(p)} ({p.file_count})</option>
            ))}
          </select>
        </label>

        {mode.kind === 'idle' ? (
          <div className="project-actions">
            <button className="btn btn-secondary btn-sm" onClick={() => open({ kind: 'create' })} disabled={!projects}>새 프로젝트</button>
            {current && !current.is_default && (
              <>
                <button className="btn btn-ghost btn-sm" onClick={() => open({ kind: 'rename', project: current })}>이름 바꾸기</button>
                <button
                  className="btn btn-ghost btn-sm"
                  onClick={() => remove(current)}
                  disabled={busy || current.file_count > 0}
                  title={current.file_count > 0 ? '녹음을 모두 다른 프로젝트로 옮겨야 지울 수 있습니다' : undefined}
                >
                  지우기
                </button>
              </>
            )}
          </div>
        ) : (
          <form className="project-form" onSubmit={submit}>
            <input
              autoFocus
              value={name}
              maxLength={200}
              placeholder={mode.kind === 'create' ? '예: 3월 팀 회의' : '새 이름'}
              aria-label={mode.kind === 'create' ? '새 프로젝트 이름' : '프로젝트 새 이름'}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Escape') setMode({ kind: 'idle' }) }}
            />
            <button className="btn btn-primary btn-sm" type="submit" disabled={busy || !name.trim()}>
              {mode.kind === 'create' ? '만들기' : '바꾸기'}
            </button>
            <button className="btn btn-ghost btn-sm" type="button" onClick={() => setMode({ kind: 'idle' })}>취소</button>
          </form>
        )}
      </div>
      {error && <div className="alert alert-error">{error}</div>}
      <p className="muted small">
        같은 사건·같은 사람들의 녹음을 한 프로젝트에 모으세요.
        {selected === ALL_PROJECTS ? ' 지금 올리는 녹음은 기본 프로젝트에 들어갑니다.' : ''}
      </p>
    </section>
  )
}
