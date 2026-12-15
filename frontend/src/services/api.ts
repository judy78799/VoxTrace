/**
 * API Service
 * Centralized API calls to VoxTrace backend
 */

import type {
  AudioUploadResponse,
  TranscriptionResult,
  ProjectResponse,
  HealthStatus,
  SegmentEditResponse,
} from '../types'

const API_BASE = '/api'

export const api = {
  // Health check
  async getHealth(): Promise<HealthStatus> {
    const res = await fetch(`${API_BASE}/health`)
    return res.json()
  },

  // Audio operations
  async uploadAudio(file: File): Promise<AudioUploadResponse> {
    const formData = new FormData()
    formData.append('file', file)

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

  /** 재생용 오디오 URL (Range 요청 지원, AIFF 등은 서버가 WAV로 변환) */
  audioUrl(fileId: string, variant: 'original' | 'enhanced' = 'original'): string {
    return `${API_BASE}/audio/file/${fileId}/audio?variant=${variant}`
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

  // Project operations
  async listProjects(): Promise<ProjectResponse[]> {
    const res = await fetch(`${API_BASE}/projects/`)
    return res.json()
  },

  async createProject(name: string, description?: string): Promise<ProjectResponse> {
    const res = await fetch(`${API_BASE}/projects/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, description }),
    })
    return res.json()
  },

  async getProject(projectId: string): Promise<ProjectResponse> {
    const res = await fetch(`${API_BASE}/projects/${projectId}`)
    return res.json()
  },
}
