/**
 * 전사 결과 내보내기 (txt, srt, vtt, json)
 *
 * txt/srt/vtt는 사용자가 수정한 텍스트를 우선 쓰고, 자동 필터로 숨긴 구간은 뺀다.
 * 사용자가 직접 넣은 빠진 말을 시간 순서에 끼워 넣고, 말소리 없음으로 표시한 구간은 뺀다.
 * json은 AI 원문과 사용자 수정본을 구분해 모든 구간을 담는다.
 * 화자 분리를 했으면 줄 앞에 화자 이름(없으면 "화자 1")을 붙인다. 고친 화자가 있으면 그것을 쓴다.
 */

import type { TranscriptionResult } from '../types'
import type { Utterance } from '../types/review'
import { displayText, isEdited, isNoSpeech, type Edits, type Reviewed } from './quality'
import { speakerName, speakerOf } from './speakers'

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
  speakerNames?: Record<string, string> | null  // null·없음 = 화자 분리 안 함
}

export function buildExport(
  result: TranscriptionResult, edits: Edits, review: ReviewExport, format: ExportFormat,
): string {
  const visible = [
    ...result.segments
      .filter((s) => !s.is_filtered && !isNoSpeech(s, edits))
      .map((s) => ({
        start: s.start, end: s.end, text: displayText(s, edits),
        speaker: review.speakerNames ? speakerName(speakerOf(s), review.speakerNames) : null,
      })),
    ...review.added.map((u) => ({ ...u, speaker: null as string | null })),
  ].sort((a, b) => a.start - b.start)
  const line = (s: { text: string; speaker: string | null }) => (s.speaker ? `${s.speaker}: ${s.text}` : s.text)

  switch (format) {
    case 'txt':
      return visible
        .map((s) => `[${stamp(s.start, '.').slice(0, 8)}] ${line(s)}`)
        .join('\n') + '\n'
    case 'srt':
      return visible
        .map((s, i) => `${i + 1}\n${stamp(s.start, ',')} --> ${stamp(s.end, ',')}\n${line(s)}\n`)
        .join('\n')
    case 'vtt':
      return 'WEBVTT\n\n' + visible
        .map((s) => `${stamp(s.start, '.')} --> ${stamp(s.end, '.')}\n${s.speaker ? `<v ${s.speaker}>` : ''}${s.text}\n`)
        .join('\n')
    case 'json':
      return JSON.stringify({
        file_id: result.file_id,
        transcript_id: result.transcript_id,
        filename: result.filename,
        model_version: result.model_version,
        language: result.language,
        created_at: result.created_at,
        speakers: review.speakerNames ? {
          names: review.speakerNames,
          participants: result.diarization?.participants ?? [],
          found: result.diarization?.found_speakers ?? null,
        } : null,
        segments: result.segments.map((s) => ({
          id: s.id,
          start: s.start,
          end: s.end,
          original_text: s.text,
          edited_text: isEdited(s, edits) ? edits[s.id!] : null,
          no_speech: isNoSpeech(s, edits),
          speaker: s.speaker ?? null,  // 화자 분리 결과 (AI)
          edited_speaker: s.edited_speaker ?? null,  // 사용자가 고친 화자
          speaker_name: review.speakerNames ? speakerName(speakerOf(s), review.speakerNames) : null,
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
