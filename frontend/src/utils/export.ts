/**
 * 전사 결과 내보내기 (txt, srt, vtt, json)
 *
 * txt/srt/vtt는 사용자가 수정한 텍스트를 우선 쓰고, 자동 필터로 숨긴 구간은 뺀다.
 * json은 AI 원문과 사용자 수정본을 구분해 모든 구간을 담는다.
 */

import type { TranscriptionResult } from '../types'
import { displayText, isEdited, type Edits } from './quality'

export type ExportFormat = 'txt' | 'srt' | 'vtt' | 'json'

function stamp(seconds: number, sep: ',' | '.'): string {
  const ms = Math.round(seconds * 1000)
  const h = Math.floor(ms / 3600000)
  const m = Math.floor((ms % 3600000) / 60000)
  const s = Math.floor((ms % 60000) / 1000)
  const rest = ms % 1000
  const pad = (n: number, w = 2) => String(n).padStart(w, '0')
  return `${pad(h)}:${pad(m)}:${pad(s)}${sep}${pad(rest, 3)}`
}

export function buildExport(result: TranscriptionResult, edits: Edits, format: ExportFormat): string {
  const visible = result.segments.filter((s) => !s.is_filtered)

  switch (format) {
    case 'txt':
      return visible
        .map((s) => `[${stamp(s.start, '.').slice(0, 8)}] ${displayText(s, edits)}`)
        .join('\n') + '\n'
    case 'srt':
      return visible
        .map((s, i) => `${i + 1}\n${stamp(s.start, ',')} --> ${stamp(s.end, ',')}\n${displayText(s, edits)}\n`)
        .join('\n')
    case 'vtt':
      return 'WEBVTT\n\n' + visible
        .map((s) => `${stamp(s.start, '.')} --> ${stamp(s.end, '.')}\n${displayText(s, edits)}\n`)
        .join('\n')
    case 'json':
      return JSON.stringify({
        file_id: result.file_id,
        transcript_id: result.transcript_id,
        filename: result.filename,
        model_version: result.model_version,
        language: result.language,
        created_at: result.created_at,
        segments: result.segments.map((s) => ({
          id: s.id,
          start: s.start,
          end: s.end,
          original_text: s.text,
          edited_text: isEdited(s, edits) ? edits[s.id!] : null,
          confidence: s.confidence,
          word_confidence: s.word_confidence,
          compression_ratio: s.compression_ratio,
          is_suspicious: s.is_suspicious,
          is_filtered: s.is_filtered,
          quality_flags: s.quality_flags,
          words: s.words,
        })),
      }, null, 2)
  }
}

export function downloadExport(result: TranscriptionResult, edits: Edits, format: ExportFormat) {
  const mime = format === 'json' ? 'application/json' : format === 'vtt' ? 'text/vtt' : 'text/plain'
  const blob = new Blob([buildExport(result, edits, format)], { type: `${mime};charset=utf-8` })
  const base = (result.filename ?? 'transcript').replace(/\.[^.]+$/, '')
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${base}.${format}`
  a.click()
  URL.revokeObjectURL(a.href)
}
