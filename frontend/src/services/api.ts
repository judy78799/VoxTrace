/**
 * API Service
 * Centralized API calls to VoxTrace backend
 */

import type {
  AudioUploadResponse,
  TranscriptionResult,
  ProjectResponse,
  ProjectMoveResponse,
  HealthStatus,
  SegmentEditResponse,
  TranscriptSummary,
  RunSettings,
  RunSummary,
} from '../types'
import type { EditHistoryEntry, ExportOptions, ReviewState, UtteranceInput } from '../types/review'
import type { ErrorCategory, ErrorTag, TranscriptAnalysis } from '../types/analysis'

const API_BASE = '/api'

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const detail = body?.detail
    throw new Error(typeof detail === 'string' ? detail : `요청 실패 (${res.status})`)
  }
  return res.json()
}

export const api = {
  // Health check
  async getHealth(): Promise<HealthStatus> {
    const res = await fetch(`${API_BASE}/health`)
    return res.json()
  },

  // Audio operations
  /** projectId가 없으면 기본 프로젝트에 들어간다 */
  async uploadAudio(file: File, projectId?: string | null): Promise<AudioUploadResponse> {
    const formData = new FormData()
    formData.append('file', file)
    if (projectId) formData.append('project_id', projectId)

    const res = await fetch(`${API_BASE}/audio/upload`, {
      method: 'POST',
      body: formData,
    })
    if (!res.ok) {
      const body = await res.json().catch(() => null)
      throw new Error(body?.detail ?? `업로드 실패 (${res.status})`)
    }
    return res.json()
  },

  async listTranscripts(): Promise<TranscriptSummary[]> {
    return request(`${API_BASE}/transcripts`)
  },

  /** 저장된 전사를 다시 연다 (전사 직후 결과와 같은 모양) */
  async getTranscriptResult(transcriptId: string): Promise<TranscriptionResult> {
    return request(`${API_BASE}/transcripts/${transcriptId}/result`)
  },

  /** 화자 분리 이름표(SPEAKER_00 …)에 사람 이름 붙이기. 빈 문자열이면 뗀다 */
  async putSpeakerNames(transcriptId: string, names: Record<string, string>): Promise<{ speaker_names: Record<string, string> }> {
    return request(`${API_BASE}/transcripts/${transcriptId}/speakers`, json('PUT', { names }))
  },

  /** 구간 화자 고치기. null이면 AI 결과로 되돌림 */
  async putSegmentSpeaker(segmentId: string, speaker: string | null): Promise<{ segment_id: string; speaker: string | null; edited_speaker: string | null }> {
    return request(`${API_BASE}/transcripts/segments/${segmentId}/speaker`, json('PUT', { speaker }))
  },

  /** 이 전사를 만들 때 쓴 설정 (다시 전사 창의 기본값) */
  async getRunSettings(transcriptId: string): Promise<RunSettings> {
    return request(`${API_BASE}/transcripts/${transcriptId}/settings`)
  },

  /** 같은 녹음의 모든 전사를 같은 정답으로 비교 (오래된 순) */
  async listRuns(transcriptId: string): Promise<RunSummary[]> {
    return request(`${API_BASE}/transcripts/${transcriptId}/runs`)
  },

  spectrogramUrl(fileId: string): string {
    return `${API_BASE}/audio/file/${fileId}/spectrogram`
  },

  /** 재생용 오디오 URL (Range 요청 지원, AIFF 등은 서버가 WAV로 변환) */
  audioUrl(fileId: string, variant: 'original' | 'enhanced' = 'original', transcriptId?: string): string {
    // 잡음 제거본은 전사마다 엔진이 다를 수 있어 그 전사가 실제로 쓴 파일을 받는다
    const t = variant === 'enhanced' && transcriptId ? `&transcript_id=${transcriptId}` : ''
    return `${API_BASE}/audio/file/${fileId}/audio?variant=${variant}${t}`
  },

  /** 사용자 검증 텍스트 저장. AI 원문(original_text)은 서버에서 보존된다 */
  async editSegment(segmentId: string, editedText: string): Promise<SegmentEditResponse> {
    const res = await fetch(`${API_BASE}/transcripts/segments/${segmentId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ edited_text: editedText }),
    })
    if (!res.ok) {
      const body = await res.json().catch(() => null)
      throw new Error(body?.detail ?? `저장 실패 (${res.status})`)
    }
    return res.json()
  },

  /** 말소리가 없는데 AI가 지어낸 구간으로 표시 (AI 원문은 보존) */
  async markNoSpeech(segmentId: string): Promise<SegmentEditResponse> {
    return request(`${API_BASE}/transcripts/segments/${segmentId}`, json('PATCH', { no_speech: true }))
  },

  // Review: 응답은 언제나 갱신된 전체 검수 상태
  async getReview(transcriptId: string): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/${transcriptId}/review`)
  },

  async setSegmentReviewed(segmentId: string, reviewed: boolean): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/segments/${segmentId}/reviewed`, json('PUT', { reviewed }))
  },

  async setGapReviewed(transcriptId: string, afterIndex: number, reviewed: boolean): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/${transcriptId}/gaps/${afterIndex}/reviewed`, json('PUT', { reviewed }))
  },

  async addUtterance(transcriptId: string, value: UtteranceInput): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/${transcriptId}/utterances`, json('POST', value))
  },

  async updateUtterance(id: string, value: UtteranceInput): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/utterances/${id}`, json('PUT', value))
  },

  async deleteUtterance(id: string): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/utterances/${id}`, { method: 'DELETE' })
  },

  async referenceFromReview(transcriptId: string, overwrite: boolean): Promise<ReviewState> {
    return request(`${API_BASE}/transcripts/${transcriptId}/reference`, json('POST', { overwrite }))
  },

  async transcribeAudio(
    fileId: string,
    options: {
      enable_vad?: boolean
      enable_diarization?: boolean
      enable_enhancement?: boolean
      enable_auto_filter?: boolean
      language?: string
      initial_prompt?: string
    } = {}
  ): Promise<TranscriptionResult> {
    const res = await fetch(`${API_BASE}/audio/transcribe`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        file_id: fileId,
        enable_vad: options.enable_vad ?? true,
        enable_diarization: options.enable_diarization ?? true,
        enable_enhancement: options.enable_enhancement ?? false,
        enable_auto_filter: options.enable_auto_filter ?? false,
        language: options.language ?? 'ko',
        initial_prompt: options.initial_prompt?.trim() || null,
      }),
    })
    return res.json()
  },

  // Error analysis
  async getAnalysis(transcriptId: string): Promise<TranscriptAnalysis> {
    return request(`${API_BASE}/analysis/transcripts/${transcriptId}`)
  },

  async getReference(fileId: string): Promise<{ text: string; updated_at: string } | null> {
    const res = await fetch(`${API_BASE}/analysis/reference/${fileId}`)
    if (res.status === 404) return null
    if (!res.ok) throw new Error(`정답 텍스트를 불러오지 못했습니다 (${res.status})`)
    return res.json()
  },

  async putReference(fileId: string, text: string): Promise<{ text: string; updated_at: string }> {
    return request(`${API_BASE}/analysis/reference/${fileId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    })
  },

  async putTag(segmentId: string, category: ErrorCategory, note?: string | null): Promise<ErrorTag> {
    return request(`${API_BASE}/analysis/tags/${segmentId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category, note: note ?? null }),
    })
  },

  async deleteTag(segmentId: string): Promise<void> {
    await request(`${API_BASE}/analysis/tags/${segmentId}`, { method: 'DELETE' })
  },

  // Project operations
  async listProjects(): Promise<ProjectResponse[]> {
    return request(`${API_BASE}/projects/`)
  },

  async createProject(name: string, description?: string): Promise<ProjectResponse> {
    return request(`${API_BASE}/projects/`, json('POST', { name, description }))
  },

  async updateProject(projectId: string, update: { name?: string; description?: string }): Promise<ProjectResponse> {
    return request(`${API_BASE}/projects/${projectId}`, json('PATCH', update))
  },

  /** 빈 프로젝트만 지울 수 있다 */
  async deleteProject(projectId: string): Promise<void> {
    await request(`${API_BASE}/projects/${projectId}`, { method: 'DELETE' })
  },

  /** 녹음을 다른 프로젝트로 옮긴다 */
  async moveFile(projectId: string, fileId: string): Promise<ProjectMoveResponse> {
    return request(`${API_BASE}/projects/${projectId}/files/${fileId}`, { method: 'PUT' })
  },

  /** 이 전사에서 고친 기록 (오래된 것부터) */
  async getEditHistory(transcriptId: string): Promise<EditHistoryEntry[]> {
    return request(`${API_BASE}/transcripts/${transcriptId}/history`)
  },

  /** 서버에서 내보내기 파일을 만들어 받는다. 파일 이름은 서버가 정한다 (녹음 이름 + 확장자) */
  async exportTranscript(transcriptId: string, options: ExportOptions): Promise<{ blob: Blob; filename: string }> {
    const res = await fetch(`${API_BASE}/transcripts/${transcriptId}/export`, json('POST', options))
    if (!res.ok) {
      const body = await res.json().catch(() => null)
      throw new Error(typeof body?.detail === 'string' ? body.detail : `내보내기 실패 (${res.status})`)
    }
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/)?.[1]
    return { blob: await res.blob(), filename: encoded ? decodeURIComponent(encoded) : `transcript.${options.format}` }
  },
}
