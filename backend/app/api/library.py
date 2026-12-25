"""
저장된 전사 목록과 다시 열기

전사 직후 응답(TranscriptionResult)과 같은 모양으로 돌려준다.
DB에 남아 있지 않은 값은 추측하지 않고 None으로 둔다.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.audio import build_response_segments, diarization_info, enhanced_audio_for, enhancement_info
from app.db.base import get_db
from app.db.projects import current_project_ids
from app.db.models import (
    AddedUtterance,
    AudioFile,
    AudioQualityAnalysis,
    Project,
    ReferenceText,
    ReviewedGap,
    Transcript,
    TranscriptSegment,
)
from app.evaluation.error_analysis import align_reference
from app.evaluation.metrics import calculate_cer, calculate_swer, clean_reference
from app.schemas.audio import (
    AudioQualityMetrics,
    FrequencyAnalysis,
    SignalAnalysis,
    TranscriptionResult,
    VADAnalysis,
)
from app.schemas.transcript import RunSettings, RunSummary, TranscriptSummary
from app.utils.post_processing import filter_suspicious_segments
from app.utils.review import silent_gaps

router = APIRouter()


@router.get("", response_model=list[TranscriptSummary])
async def list_transcripts(db: AsyncSession = Depends(get_db)):
    """저장된 전사 목록 (최근 순). CER은 AI 원문 기준이며 정답이 있을 때만 계산한다"""
    rows = (await db.execute(
        select(Transcript, AudioFile)
        .join(AudioFile, AudioFile.id == Transcript.audio_file_id)
        .order_by(Transcript.created_at.desc())
    )).all()

    segments: dict[str, list] = {}
    for s in await db.execute(
        select(
            TranscriptSegment.transcript_id, TranscriptSegment.start_time, TranscriptSegment.end_time,
            TranscriptSegment.original_text, TranscriptSegment.is_edited, TranscriptSegment.reviewed_at,
            (func.json_type(TranscriptSegment.words) == "array").label("has_words"),
        ).order_by(TranscriptSegment.transcript_id, TranscriptSegment.segment_index)
    ):
        segments.setdefault(s.transcript_id, []).append(s)

    reviewed_gaps: dict[str, set[int]] = {}
    for tid, after in await db.execute(select(ReviewedGap.transcript_id, ReviewedGap.after_index)):
        reviewed_gaps.setdefault(tid, set()).add(after)
    added = dict((await db.execute(
        select(AddedUtterance.transcript_id, func.count()).group_by(AddedUtterance.transcript_id)
    )).all())
    references = {r.audio_file_id: r.text for r in (await db.execute(select(ReferenceText))).scalars()}
    project_of = await current_project_ids(db)
    project_names = dict((await db.execute(select(Project.id, Project.name))).all())

    def build() -> list[TranscriptSummary]:
        cleaned = {k: clean_reference(v) for k, v in references.items()}
        out = []
        for t, audio in rows:
            segs = segments.get(t.id, [])
            gaps = silent_gaps([(s.start_time, s.end_time) for s in segs], audio.duration or 0.0)
            done_gaps = reviewed_gaps.get(t.id, set())
            cer = None
            if audio.id in cleaned:
                cer = calculate_cer(cleaned[audio.id], " ".join(s.original_text for s in segs))["cer"]
            out.append(TranscriptSummary(
                transcript_id=t.id, file_id=audio.id, filename=audio.filename, created_at=t.created_at,
                duration=audio.duration, model_version=t.model_version,
                segment_count=len(segs), edited_count=sum(bool(s.is_edited) for s in segs),
                added_count=added.get(t.id, 0),
                review_done=sum(s.reviewed_at is not None for s in segs) + sum(g[0] in done_gaps for g in gaps),
                review_total=len(segs) + len(gaps),
                cer=cer,
                has_word_confidence=any(s.has_words for s in segs),
                audio_available=Path(audio.original_path).is_file(),
                project_id=project_of.get(audio.id),
                project_name=project_names.get(project_of.get(audio.id)),
            ))
        return out

    return await asyncio.to_thread(build)


@router.get("/{transcript_id}/result", response_model=TranscriptionResult)
async def get_transcript_result(transcript_id: str, db: AsyncSession = Depends(get_db)):
    """저장된 전사를 다시 연다 (재전사하지 않음). 사용자 수정은 edited_text로 함께 준다"""
    transcript = await db.get(Transcript, transcript_id)
    audio = await db.get(AudioFile, transcript.audio_file_id) if transcript else None
    if not transcript or not audio:
        raise HTTPException(status_code=404, detail="저장된 전사를 찾을 수 없습니다")
    segs = (await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.transcript_id == transcript_id)
        .order_by(TranscriptSegment.segment_index)
    )).scalars().all()
    quality = (await db.execute(
        select(AudioQualityAnalysis).where(AudioQualityAnalysis.audio_file_id == audio.id)
    )).scalar_one_or_none()

    def word_confidence(words):
        return sum(w["probability"] for w in words) / len(words) if words else None

    # '환각 의심 구간 숨기기' 선택은 저장되지 않으므로 모두 보여 준다
    processed = filter_suspicious_segments([
        {
            "id": s.id, "start": s.start_time, "end": s.end_time, "text": s.original_text,
            "confidence": s.confidence if s.confidence is not None else 1.0,
            "compression_ratio": s.compression_ratio,
            "words": s.words or [], "word_confidence": word_confidence(s.words),
            "speaker": s.speaker,
        }
        for s in segs
    ], auto_filter=False)
    response_segments = build_response_segments(processed)
    for out, s in zip(response_segments, segs):
        out.confidence = s.confidence
        out.edited_text = (s.edited_text or "") if s.is_edited else None
        out.edited_speaker = s.edited_speaker

    options = transcript.decode_options
    vad = None
    if options is not None:
        speech = options.get("vad_speech_s")
        vad = VADAnalysis(
            enabled=options.get("vad") is not None,
            original_duration=audio.duration,
            processed_duration=speech,
            silence_removed=audio.duration - speech if speech is not None and audio.duration else None,
            speech_segments_count=options.get("chunk_count"),
        )

    signal = None
    if quality:
        bands = [quality.low_freq_energy, quality.mid_freq_energy, quality.high_freq_energy,
                 quality.spectral_centroid, quality.spectral_rolloff, quality.spectral_bandwidth]
        signal = SignalAnalysis(
            snr_db=quality.snr_db,
            frequency_analysis=FrequencyAnalysis(
                low_freq_energy=bands[0], mid_freq_energy=bands[1], high_freq_energy=bands[2],
                spectral_centroid=bands[3], spectral_rolloff=bands[4], spectral_bandwidth=bands[5],
            ) if all(b is not None for b in bands) else None,
            clipping_detected=quality.clipping_detected,
            clipping_percentage=quality.clipping_ratio * 100,
            rms_energy=quality.rms_energy,
            zero_crossing_rate=quality.zero_crossing_rate,
            quality_score=quality.quality_score,
            quality_issues=(quality.quality_issues or {}).get("issues", []),
        )

    return TranscriptionResult(
        file_id=audio.id, transcript_id=transcript.id, filename=audio.filename,
        segments=response_segments, language=transcript.language,
        processing_time=transcript.processing_time,
        model_version=f"{transcript.model_name}-{transcript.model_version}",
        created_at=transcript.created_at,
        vad_analysis=vad,
        audio_quality=AudioQualityMetrics(
            sample_rate=audio.sample_rate or 0, channels=audio.channels or 0,
            duration=audio.duration or 0.0, file_size_mb=audio.size_bytes / 1024 / 1024,
        ),
        signal_analysis=signal,
        rtf=transcript.processing_time / audio.duration if audio.duration else None,
        # 프롬프트와 디코딩 설정은 2026-12-14부터 저장했다. 그 전 전사는 썼는지 알 수 없다
        initial_prompt_used=bool(transcript.initial_prompt) if options is not None else None,
        enhancement_requested=transcript.enhancement_enabled,
        enhanced_audio_available=enhanced_audio_for(transcript, audio) is not None,
        audio_available=Path(audio.original_path).is_file(),
        diarization=diarization_info(transcript),
        enhancement=enhancement_info(transcript),
    )


def run_settings(t: Transcript) -> RunSettings:
    options = t.decode_options
    if options is None:
        return RunSettings(known=False, enable_enhancement=bool(t.enhancement_enabled))
    vad = options.get("vad")
    return RunSettings(
        known=True,
        enable_vad=vad is not None,
        vad_threshold=vad.get("threshold") if vad else None,
        hallucination_silence_threshold=options.get("hallucination_silence_threshold"),
        enable_enhancement=bool(t.enhancement_enabled),
        enhancement_method=((options.get("enhancement") or {}).get("method") if t.enhancement_enabled else None),
        initial_prompt=t.initial_prompt,
        enable_diarization=bool(options.get("diarization")),
        num_speakers=t.num_speakers,
        participants=t.participants or [],
        participants_ordered=bool(t.participants_ordered),
    )


@router.get("/{transcript_id}/settings", response_model=RunSettings)
async def get_run_settings(transcript_id: str, db: AsyncSession = Depends(get_db)):
    """다시 전사 창을 이 전사의 설정으로 채우기 위한 값"""
    t = await db.get(Transcript, transcript_id)
    if not t:
        raise HTTPException(status_code=404, detail=f"Transcript not found: {transcript_id}")
    return run_settings(t)


@router.get("/{transcript_id}/runs", response_model=list[RunSummary])
async def list_runs(transcript_id: str, db: AsyncSession = Depends(get_db)):
    """같은 녹음의 모든 전사를 오래된 순으로. 정답이 있으면 같은 정답으로 지표를 계산한다"""
    t = await db.get(Transcript, transcript_id)
    if not t:
        raise HTTPException(status_code=404, detail=f"Transcript not found: {transcript_id}")
    runs = (await db.execute(
        select(Transcript).where(Transcript.audio_file_id == t.audio_file_id).order_by(Transcript.created_at)
    )).scalars().all()
    texts: dict[str, list[str]] = {}
    for tid, text in await db.execute(
        select(TranscriptSegment.transcript_id, TranscriptSegment.original_text)
        .where(TranscriptSegment.transcript_id.in_([r.id for r in runs]))
        .order_by(TranscriptSegment.transcript_id, TranscriptSegment.segment_index)
    ):
        texts.setdefault(tid, []).append(text)
    reference = await db.get(ReferenceText, t.audio_file_id)

    def build() -> list[RunSummary]:
        cleaned = clean_reference(reference.text) if reference else None
        out = []
        for r in runs:
            segs = texts.get(r.id, [])
            row = RunSummary(transcript_id=r.id, created_at=r.created_at, model_version=r.model_version,
                             settings=run_settings(r), segment_count=len(segs), processing_time=r.processing_time)
            if cleaned:
                hyp = " ".join(segs)
                c, w = calculate_cer(cleaned, hyp), calculate_swer(cleaned, hyp)
                gaps = align_reference(reference.text, segs, [None] * len(segs)).gaps
                row.cer, row.swer = c["cer"], w["swer"]
                row.substitutions, row.deletions, row.insertions = c["substitutions"], c["deletions"], c["insertions"]
                row.missed_chars = sum(len(v) for v in gaps.values())
            out.append(row)
        return out

    return await asyncio.to_thread(build)
