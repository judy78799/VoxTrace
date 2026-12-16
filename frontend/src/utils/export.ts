/**
 * 전사 결과 내보내기 (txt, srt, vtt, json)
 *
 * txt/srt/vtt는 사용자가 수정한 텍스트를 우선 쓰고, 자동 필터로 숨긴 구간은 뺀다.
 * 사용자가 직접 넣은 빠진 말을 시간 순서에 끼워 넣고, 말소리 없음으로 표시한 구간은 뺀다.
 * json은 AI 원문과 사용자 수정본을 구분해 모든 구간을 담는다.
 */

import type { TranscriptionResult } from '../types'
import type { Utterance } from '../types/review'
import { displayText, isEdited, isNoSpeech, type Edits, type Reviewed } from './quality'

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

export interface ReviewExport {
  reviewed: Reviewed
  added: Utterance[]
}

export function buildExport(
  result: TranscriptionResult, edits: Edits, review: ReviewExport, format: ExportFormat,
): string {
  const visible = [
    ...result.segments
      .filter((s) => !s.is_filtered && !isNoSpeech(s, edits))
      .map((s) => ({ start: s.start, end: s.end, text: displayText(s, edits) })),
    ...review.added,
  ].sort((a, b) => a.start - b.start)

  switch (format) {
    case 'txt':
      return visible
        .map((s) => `[${stamp(s.start, '.').slice(0, 8)}] ${s.text}`)
        .join('\n') + '\n'
    case 'srt':
      return visible
        .map((s, i) => `${i + 1}\n${stamp(s.start, ',')} --> ${stamp(s.end, ',')}\n${s.text}\n`)
        .join('\n')
    case 'vtt':
      return 'WEBVTT\n\n' + visible
        .map((s) => `${stamp(s.start, '.')} --> ${stamp(s.end, '.')}\n${s.text}\n`)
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
          no_speech: isNoSpeech(s, edits),
          reviewed: !!s.id && review.reviewed.has(s.id),
          confidence: s.confidence,
          word_confidence: s.word_confidence,
          compression_ratio: s.compression_ratio,
          is_suspicious: s.is_suspicious,
          is_filtered: s.is_filtered,
          quality_flags: s.quality_flags,
          words: s.words,
        })),
        added_utterances: review.added.map(({ id, start, end, text }) => ({ id, start, end, text })),
      }, null, 2)
  }
}

export function downloadExport(
  result: TranscriptionResult, edits: Edits, review: ReviewExport, format: ExportFormat,
) {
  const mime = format === 'json' ? 'application/json' : format === 'vtt' ? 'text/vtt' : 'text/plain'
  const blob = new Blob([buildExport(result, edits, review, format)], { type: `${mime};charset=utf-8` })
  const base = (result.filename ?? 'transcript').replace(/\.[^.]+$/, '')
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${base}.${format}`
  a.click()
  URL.revokeObjectURL(a.href)
}
