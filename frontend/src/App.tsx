import { useCallback, useEffect, useRef, useState } from 'react'
import './App.css'
import { ProcessingView } from './components/ProcessingView'
import { StatusDot } from './components/StatusDot'
import { UploadPanel, type TranscribeOptions } from './components/UploadPanel'
import { Workspace } from './components/workspace/Workspace'
import { api } from './services/api'
import type { AudioUploadResponse, TranscriptionResult } from './types'

type Phase = 'upload' | 'processing' | 'workspace'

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

  useEffect(() => () => sourceRef.current?.close(), [])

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
      enable_diarization: 'false',
      enable_enhancement: String(opts.enableEnhancement),
      enable_auto_filter: String(opts.enableAutoFilter),
      ...(opts.initialPrompt.trim() ? { initial_prompt: opts.initialPrompt.trim() } : {}),
    })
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
      const res = await api.uploadAudio(file)
      setUploaded(res)
      setOptions(opts)
      transcribe(res, opts)
    } catch (e) {
      setError(e instanceof Error ? e.message : '업로드 실패')
    } finally {
      setUploading(false)
    }
  }

  const reset = () => {
    sourceRef.current?.close()
    setPhase('upload')
    setResult(null)
    setUploaded(null)
    setError(null)
  }

  if (phase === 'workspace' && result) {
    return <Workspace result={result} onNewFile={reset} />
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
          step={step}
          progress={progress}
          error={error}
          onRetry={() => transcribe(uploaded, options)}
          onCancel={reset}
        />
      ) : (
        <UploadPanel busy={uploading} error={error} onStart={start} />
      )}
    </div>
  )
}

export default App
