import { useCallback, useEffect, useRef, useState } from 'react'
import './App.css'
import { LibraryPanel } from './components/LibraryPanel'
import { ProcessingView } from './components/ProcessingView'
import { ALL_PROJECTS, ProjectBar } from './components/ProjectBar'
import { StatusDot } from './components/StatusDot'
import { UploadPanel, type TranscribeOptions } from './components/UploadPanel'
import { Workspace } from './components/workspace/Workspace'
import { api } from './services/api'
import type { AudioUploadResponse, ProjectResponse, TranscriptionResult } from './types'

/** 주소의 #/t/<전사 id>: 새로고침이나 뒤로 가기로도 같은 전사가 열린다 */
const idFromHash = () => window.location.hash.match(/^#\/t\/([\w-]+)$/)?.[1] ?? null

type Phase = 'upload' | 'processing' | 'workspace'

/** 마지막으로 고른 프로젝트를 기억한다 */
const PROJECT_KEY = 'voxtrace.project'

function App() {
  const [phase, setPhase] = useState<Phase>('upload')
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [uploaded, setUploaded] = useState<AudioUploadResponse | null>(null)
  const [options, setOptions] = useState<TranscribeOptions | null>(null)
  const [step, setStep] = useState('loading')
  const [progress, setProgress] = useState(0)
  const [result, setResult] = useState<TranscriptionResult | null>(null)
  const sourceRef = useRef<EventSource | null>(null)

  const [opening, setOpening] = useState<string | null>(idFromHash)
  const [openError, setOpenError] = useState<string | null>(null)
  const openIdRef = useRef<string | null>(null)  // 지금 열려 있거나 여는 중인 전사

  const [projects, setProjects] = useState<ProjectResponse[] | null>(null)
  const [projectId, setProjectId] = useState<string>(() => localStorage.getItem(PROJECT_KEY) ?? ALL_PROJECTS)

  const selectProject = useCallback((id: string) => {
    setProjectId(id)
    localStorage.setItem(PROJECT_KEY, id)
  }, [])

  const loadProjects = useCallback(async () => {
    try {
      const list = await api.listProjects()
      setProjects(list)
      // 다른 곳에서 지워진 프로젝트를 고르고 있었다면 '모든 프로젝트'로
      setProjectId((cur) => (cur === ALL_PROJECTS || list.some((p) => p.id === cur) ? cur : ALL_PROJECTS))
    } catch {
      setProjects([])  // 서버가 꺼져 있으면 프로젝트 없이 쓴다 (업로드는 기본 프로젝트로)
    }
  }, [])

  useEffect(() => { void loadProjects() }, [loadProjects])

  useEffect(() => () => sourceRef.current?.close(), [])

  const goHome = useCallback(() => {
    sourceRef.current?.close()
    openIdRef.current = null
    setPhase('upload')
    setResult(null)
    setUploaded(null)
    setError(null)
    setOpening(null)
  }, [])

  // 주소가 바뀌면 그 전사를 열고, 비면 처음 화면으로 간다
  useEffect(() => {
    const sync = async () => {
      const id = idFromHash()
      if (id === openIdRef.current) return
      if (!id) { goHome(); return }
      sourceRef.current?.close()
      openIdRef.current = id
      setOpening(id)
      setOpenError(null)
      try {
        const saved = await api.getTranscriptResult(id)
        if (openIdRef.current !== id) return  // 그사이 다른 곳으로 이동
        setResult(saved)
        setPhase('workspace')
      } catch (e) {
        if (openIdRef.current !== id) return
        goHome()
        window.history.replaceState(null, '', window.location.pathname)
        setOpenError(e instanceof Error ? e.message : '전사를 열지 못했습니다')
      } finally {
        setOpening((cur) => (cur === id ? null : cur))
      }
    }
    void sync()
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [goHome])

  const transcribe = useCallback((file: AudioUploadResponse, opts: TranscribeOptions) => {
    sourceRef.current?.close()
    setPhase('processing')
    setError(null)
    setStep('loading')
    setProgress(0)

    const params = new URLSearchParams({
      file_id: file.file_id,
      language: 'ko',
      enable_vad: String(opts.enableVad),
      enable_diarization: String(!!opts.enableDiarization),
      enable_enhancement: String(opts.enableEnhancement),
      ...(opts.enableEnhancement ? { enhancement_method: opts.enhancementMethod ?? 'noisereduce' } : {}),
      enable_auto_filter: String(opts.enableAutoFilter),
      ...(opts.initialPrompt.trim() ? { initial_prompt: opts.initialPrompt.trim() } : {}),
      ...(opts.vadThreshold != null ? { vad_threshold: String(opts.vadThreshold) } : {}),
      ...(opts.hallucinationSilenceThreshold != null
        ? { hallucination_silence_threshold: String(opts.hallucinationSilenceThreshold) } : {}),
    })
    if (opts.enableDiarization) {
      if (opts.numSpeakers) params.set('num_speakers', String(opts.numSpeakers))
      for (const name of opts.participants ?? []) params.append('participants', name)
      if (opts.participantsOrdered && opts.participants?.length) params.set('participants_ordered', 'true')
    }
    const source = new EventSource(`/api/audio/transcribe/stream?${params}`)
    sourceRef.current = source
    let finished = false

    source.onmessage = (event) => {
      let data: { step?: string; progress?: number; message?: string; result?: TranscriptionResult }
      try {
        data = JSON.parse(event.data)
      } catch {
        return
      }
      if (data.step === 'error') {
        finished = true
        source.close()
        setError(data.message ?? '전사 중 오류가 발생했습니다')
        return
      }
      if (data.step) setStep(data.step)
      if (typeof data.progress === 'number') setProgress(data.progress)
      if (data.step === 'complete' && data.result) {
        finished = true
        source.close()
        setResult(data.result)
        if (data.result.transcript_id) {
          openIdRef.current = data.result.transcript_id  // 이미 받은 결과라 다시 불러오지 않는다
          window.location.hash = `/t/${data.result.transcript_id}`
        }
        setPhase('workspace')
      }
    }
    source.onerror = () => {
      source.close()
      if (!finished) setError('서버와 연결이 끊겼습니다. 서버가 켜져 있는지 확인해 주세요.')
    }
  }, [])

  const start = async (file: File, opts: TranscribeOptions) => {
    setUploading(true)
    setError(null)
    try {
      const res = await api.uploadAudio(file, projectId === ALL_PROJECTS ? null : projectId)
      void loadProjects()  // 프로젝트별 녹음 수
      setUploaded(res)
      setOptions(opts)
      transcribe(res, opts)
    } catch (e) {
      setError(e instanceof Error ? e.message : '업로드 실패')
    } finally {
      setUploading(false)
    }
  }

  /** 같은 녹음을 설정만 바꿔 다시 전사한다. 정답 텍스트는 녹음에 붙어 있어 새 전사에도 그대로 쓰인다 */
  const retranscribe = (base: TranscriptionResult, opts: TranscribeOptions) => {
    const file: AudioUploadResponse = {
      file_id: base.file_id, filename: base.filename ?? base.file_id, format: '', size_bytes: 0, uploaded_at: '',
    }
    setUploaded(file)
    setOptions(opts)
    transcribe(file, opts)
  }

  const reset = () => {
    goHome()
    setOpenError(null)
    if (window.location.hash) window.history.pushState(null, '', window.location.pathname)
  }

  if (phase === 'workspace' && result) {
    return (
      <Workspace
        key={result.transcript_id ?? result.file_id}
        result={result}
        onHome={reset}
        onRetranscribe={(opts) => retranscribe(result, opts)}
      />
    )
  }

  return (
    <div className="shell">
      <header className="shell-header">
        <div className="brand">VoxTrace</div>
        <StatusDot />
      </header>
      {phase === 'processing' && uploaded && options ? (
        <ProcessingView
          filename={uploaded.filename}
          notice={duplicateNotice(uploaded, projectId)}
          step={step}
          progress={progress}
          error={error}
          onRetry={() => transcribe(uploaded, options)}
          cancelLabel={result && openIdRef.current ? '보던 전사로 돌아가기' : undefined}
          onCancel={() => {
            // 다시 전사 중이면 보던 전사로 돌아간다 (서버에서 이미 시작한 전사는 끝까지 돌아 목록에 남을 수 있다)
            if (result && openIdRef.current) {
              sourceRef.current?.close()
              setPhase('workspace')
            } else {
              reset()
            }
          }}
        />
      ) : (
        <div className="home">
          <ProjectBar projects={projects} selected={projectId} onSelect={selectProject} onChanged={loadProjects} />
          <UploadPanel busy={uploading} error={error} onStart={start} />
          <LibraryPanel
            opening={opening}
            error={openError}
            onOpen={(id) => { window.location.hash = `/t/${id}` }}
            projectId={projectId}
            projects={projects}
            onMoved={loadProjects}
          />
        </div>
      )}
    </div>
  )
}

export default App


/** 같은 파일을 다시 올렸을 때 안내. 기존 녹음으로 전사하므로 결과는 그 녹음의 다른 실행으로 쌓인다 */
function duplicateNotice(file: AudioUploadResponse, currentProjectId: string): string | null {
  if (!file.duplicate) return null
  // macOS 파일 이름은 한글 자모가 분리된(NFD) 채로 올 수 있어 정규화해서 비교한다
  const renamed = file.uploaded_filename && file.uploaded_filename.normalize('NFC') !== file.filename.normalize('NFC')
    ? ` (올린 파일 이름: ${file.uploaded_filename})` : ''
  const elsewhere = file.project_id && currentProjectId !== ALL_PROJECTS && file.project_id !== currentProjectId
    ? ` 이 녹음은 '${file.project_name ?? '다른 프로젝트'}' 프로젝트에 있습니다.` : ''
  return `이미 올린 녹음과 내용이 같아 새로 저장하지 않고 기존 녹음으로 전사합니다${renamed}.${elsewhere}`
}
