"""
오류 분석 API

- 정답 텍스트 저장/조회 (오디오 파일당 하나)
- 전사 결과의 세그먼트별 특징·오류 (Slice / Worst-K 분석 입력)
- 연구자가 붙이는 오류 유형 태그
"""

import asyncio
from datetime import datetime
from pathlib import Path

import numpy as np

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import (
    AudioFile,
    AudioQualityAnalysis,
    ReferenceText,
    SegmentErrorTag,
    Transcript,
    TranscriptSegment,
)
from app.evaluation import error_analysis as ea
from app.evaluation.metrics import calculate_cer, calculate_swer, clean_reference, normalize_for_cer
from app.schemas.analysis import (
    ErrorTagIn,
    ErrorGuess,
    ErrorTagOut,
    FileProfile,
    MissedGap,
    OverallMetrics,
    ReferenceIn,
    ReferenceOut,
    SegmentAnalysis,
    TranscriptAnalysis,
    WordAnalysis,
)
from app.utils.audio import load_audio_16k_mono
from app.utils.post_processing import analyze_segment_quality

router = APIRouter()

MIXED_SPEAKER_SHARE = 0.25


def mixed_speaker_share(s: TranscriptSegment) -> float:
    """구간 화자(AI)와 다른 화자가 말하는 시각의 단어 비율 (단어 길이 가중). 사용자가 화자를 고쳤으면 0"""
    if s.edited_speaker or not s.speaker or not s.words:
        return 0.0
    total = other = 0.0
    for w in s.words:
        d = max(w["end"] - w["start"], 0.01)
        total += d
        if w.get("speaker") and w["speaker"] != s.speaker:
            other += d
    return other / total if total else 0.0


WORD_WARN = 0.7
WORD_RISK = 0.4


@router.get("/reference/{file_id}", response_model=ReferenceOut)
async def get_reference(file_id: str, db: AsyncSession = Depends(get_db)):
    ref = await db.get(ReferenceText, file_id)
    if not ref:
        raise HTTPException(status_code=404, detail="정답 텍스트가 없습니다")
    return ReferenceOut(audio_file_id=ref.audio_file_id, text=ref.text, updated_at=ref.updated_at,
                        source_transcript_id=ref.source_transcript_id)


@router.put("/reference/{file_id}", response_model=ReferenceOut)
async def put_reference(file_id: str, body: ReferenceIn, db: AsyncSession = Depends(get_db)):
    if not await db.get(AudioFile, file_id):
        raise HTTPException(status_code=404, detail=f"Audio file not found: {file_id}")
    if not normalize_for_cer(clean_reference(body.text)):
        raise HTTPException(status_code=422, detail="화자 이름·괄호 메모를 빼면 남는 글자가 없습니다")
    ref = await db.get(ReferenceText, file_id)
    now = datetime.now()
    if ref:
        ref.text, ref.updated_at, ref.source_transcript_id = body.text, now, None
    else:
        ref = ReferenceText(audio_file_id=file_id, text=body.text, updated_at=now)
        db.add(ref)
    await db.commit()
    return ReferenceOut(audio_file_id=file_id, text=ref.text, updated_at=ref.updated_at)


@router.delete("/reference/{file_id}")
async def delete_reference(file_id: str, db: AsyncSession = Depends(get_db)):
    await db.execute(delete(ReferenceText).where(ReferenceText.audio_file_id == file_id))
    await db.commit()
    return {"deleted": True}


@router.put("/tags/{segment_id}", response_model=ErrorTagOut)
async def put_tag(segment_id: str, body: ErrorTagIn, db: AsyncSession = Depends(get_db)):
    seg = await db.get(TranscriptSegment, segment_id)
    if not seg:
        raise HTTPException(status_code=404, detail=f"Segment not found: {segment_id}")
    tag = await db.get(SegmentErrorTag, segment_id)
    now = datetime.now()
    note = (body.note or "").strip() or None
    if tag:
        tag.category, tag.note, tag.updated_at = body.category, note, now
    else:
        tag = SegmentErrorTag(segment_id=segment_id, transcript_id=seg.transcript_id,
                              category=body.category, note=note, updated_at=now)
        db.add(tag)
    await db.commit()
    return ErrorTagOut(segment_id=segment_id, category=tag.category, note=tag.note, updated_at=tag.updated_at)


@router.delete("/tags/{segment_id}")
async def delete_tag(segment_id: str, db: AsyncSession = Depends(get_db)):
    await db.execute(delete(SegmentErrorTag).where(SegmentErrorTag.segment_id == segment_id))
    await db.commit()
    return {"deleted": True}


@router.get("/transcripts/{transcript_id}", response_model=TranscriptAnalysis)
async def analyze_transcript(transcript_id: str, db: AsyncSession = Depends(get_db)):
    """
    세그먼트별 특징과 (정답이 있으면) 오류를 계산한다.
    분석 대상은 언제나 AI 원문(original_text)이다. 사용자 수정은 모델 성능과 무관하다.
    """
    transcript = await db.get(Transcript, transcript_id)
    if not transcript:
        raise HTTPException(status_code=404, detail=f"Transcript not found: {transcript_id}")
    audio_file = await db.get(AudioFile, transcript.audio_file_id)
    segs = (await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.transcript_id == transcript_id)
        .order_by(TranscriptSegment.segment_index)
    )).scalars().all()
    tags = {t.segment_id: t for t in (await db.execute(
        select(SegmentErrorTag).where(SegmentErrorTag.transcript_id == transcript_id)
    )).scalars().all()}
    reference = await db.get(ReferenceText, audio_file.id)
    quality = (await db.execute(
        select(AudioQualityAnalysis).where(AudioQualityAnalysis.audio_file_id == audio_file.id)
    )).scalar_one_or_none()

    if not Path(audio_file.original_path).is_file():
        raise HTTPException(status_code=409, detail="원본 오디오 파일이 없어 분석할 수 없습니다")

    # 음향 특징 (CPU 작업이라 스레드에서)
    audio = await asyncio.to_thread(load_audio_16k_mono, audio_file.original_path)
    duration = len(audio) / ea.SAMPLE_RATE

    def compute_acoustics():
        power = ea.frame_power(audio)
        mask = np.zeros(len(power), dtype=bool)
        for s in segs:
            mask[int(s.start_time * ea.SAMPLE_RATE) // ea.FRAME: int(s.end_time * ea.SAMPLE_RATE) // ea.FRAME + 1] = True
        noise = ea.noise_floor_power(power, mask)
        feats = [ea.acoustic_features(audio, s.start_time, s.end_time, noise) for s in segs]
        return noise, feats

    noise_power, feats = await asyncio.to_thread(compute_acoustics)

    alignment = None
    if reference:
        alignment = await asyncio.to_thread(
            ea.align_reference, reference.text, [s.original_text for s in segs], [s.words for s in segs]
        )

    out_segments: list[SegmentAnalysis] = []
    prev_end = 0.0
    for i, (s, f) in enumerate(zip(segs, feats)):
        words = s.words or []
        probs = [w["probability"] for w in words]
        dur = max(s.end_time - s.start_time, 1e-6)
        chars = len(normalize_for_cer(s.original_text))
        flags, suspicious = analyze_segment_quality(
            text=s.original_text, confidence=s.confidence if s.confidence is not None else 1.0,
            start_time=s.start_time, end_time=s.end_time,
            compression_ratio=s.compression_ratio,
            word_confidence=(sum(probs) / len(probs)) if probs else None,
        )
        err = alignment.segments[i] if alignment else None
        word_errors = err.word_errors if err else None
        tag = tags.get(s.id)
        guess = ea.guess_error_type(err, chars) if err else None
        out_segments.append(SegmentAnalysis(
            id=s.id, index=i, start=s.start_time, end=s.end_time, duration=dur,
            text=s.original_text, is_edited=bool(s.is_edited),
            chars=chars, chars_per_sec=chars / dur if dur > 0.2 else None,
            gap_before=max(0.0, s.start_time - prev_end),
            word_confidence=(sum(probs) / len(probs)) if probs else s.confidence,
            min_word_confidence=min(probs) if probs else None,
            low_words=sum(p < WORD_WARN for p in probs), risk_words=sum(p < WORD_RISK for p in probs),
            n_words=len(words), compression_ratio=s.compression_ratio,
            is_suspicious=suspicious, flags=[fl.reason for fl in flags],
            snr_db=f.snr_db, level_dbfs=f.level_dbfs, hf_ratio=f.hf_ratio,
            reference_text=ea.span_text(alignment.cleaned_reference, err.ref_positions) if err else None,
            substitutions=err.substitutions if err else None, deletions=err.deletions if err else None,
            insertions=err.insertions if err else None, ref_chars=err.ref_chars if err else None,
            errors=err.errors if err else None, cer=err.cer if err else None,
            words=[WordAnalysis(word=w["word"], start=w["start"], end=w["end"], probability=w["probability"],
                                is_error=word_errors[j] if word_errors is not None else None)
                   for j, w in enumerate(words)],
            tag=ErrorTagOut(segment_id=s.id, category=tag.category, note=tag.note, updated_at=tag.updated_at) if tag else None,
            guess=ErrorGuess(category=guess.category, reason=guess.reason, mixed=guess.mixed) if guess else None,
            speaker=s.edited_speaker or s.speaker,
            mixed_speakers=mixed_speaker_share(s) >= MIXED_SPEAKER_SHARE,
        ))
        prev_end = s.end_time

    gaps: list[MissedGap] = []
    overall = None
    if alignment:
        for after, positions in sorted(alignment.gaps.items()):
            start = segs[after].end_time if after >= 0 and segs else 0.0
            end = segs[after + 1].start_time if after + 1 < len(segs) else duration
            gaps.append(MissedGap(after_index=after, start=start, end=end,
                                  reference_text=ea.span_text(alignment.cleaned_reference, positions),
                                  chars=len(positions)))
        hyp = " ".join(s.original_text for s in segs)
        cleaned = alignment.cleaned_reference
        c, w = calculate_cer(cleaned, hyp), calculate_swer(cleaned, hyp)
        overall = OverallMetrics(cer=c["cer"], swer=w["swer"], substitutions=c["substitutions"],
                                 deletions=c["deletions"], insertions=c["insertions"],
                                 ref_chars=c["total_chars"], missed_chars=sum(g.chars for g in gaps))

    speech = sum(s.end_time - s.start_time for s in segs)
    return TranscriptAnalysis(
        transcript_id=transcript.id, file_id=audio_file.id, filename=audio_file.filename,
        model_version=f"{transcript.model_name}-{transcript.model_version}",
        has_reference=reference is not None,
        reference_source_transcript_id=reference.source_transcript_id if reference else None,
        reference_updated_at=reference.updated_at if reference else None,
        overall=overall,
        profile=FileProfile(
            duration=duration,
            speech_ratio=speech / duration if duration else None,
            noise_floor_dbfs=float(10 * np.log10(noise_power)),
            snr_db=quality.snr_db if quality else None,
            quality_score=quality.quality_score if quality else None,
            low_freq_energy=quality.low_freq_energy if quality else None,
            mid_freq_energy=quality.mid_freq_energy if quality else None,
            high_freq_energy=quality.high_freq_energy if quality else None,
            clipping_ratio=quality.clipping_ratio if quality else None,
            reverberation_level=quality.reverberation_level if quality else None,
            noise_level=quality.noise_level if quality else None,
        ),
        segments=out_segments,
        missed_gaps=gaps,
        diarized=bool((transcript.decode_options or {}).get("diarization")) and any(seg.speaker for seg in segs),
    )
