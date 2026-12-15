"""
Audio Upload and Processing API

Handles audio file uploads, preprocessing, and transcription requests
"""

import uuid
import json
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Annotated, Optional

from fastapi import APIRouter, File, UploadFile, HTTPException, Depends, Form, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import AudioFile, Project
from app.schemas.audio import (
    AudioUploadResponse,
    TranscriptionRequest,
    TranscriptionResult,
    TranscriptionSegment,
    QualityFlag,
    VADAnalysis,
    AudioQualityMetrics,
    SignalAnalysis,
    FrequencyAnalysis,
)
from app.utils.audio import extract_metadata_ffmpeg, load_audio_16k_mono, validate_audio_file
from app.utils.post_processing import filter_suspicious_segments
from app.core.config import settings

router = APIRouter()


async def get_or_create_default_project(db: AsyncSession) -> str:
    """기본 프로젝트 가져오기 또는 생성"""
    # Check if default project exists
    result = await db.execute(
        select(Project).where(Project.name == "Default Project")
    )
    project = result.scalar_one_or_none()

    if not project:
        # Create default project
        project = Project(
            id=str(uuid.uuid4()),
            name="Default Project",
            description="자동 생성된 기본 프로젝트",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        db.add(project)
        await db.commit()
        await db.refresh(project)

    return project.id


@router.post("/upload", response_model=AudioUploadResponse)
async def upload_audio(
    file: Annotated[UploadFile, File(description="Audio file to upload")],
    project_id: Annotated[Optional[str], Form(description="Project ID (optional)")] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Upload an audio file for processing

    Phase 2: 실제 파일 저장 및 메타데이터 추출
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    # 파일 크기 체크
    file_content = await file.read()
    file_size = len(file_content)

    if file_size > settings.MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"File too large: {file_size / 1024 / 1024:.1f}MB "
                   f"(max: {settings.MAX_UPLOAD_SIZE / 1024 / 1024:.0f}MB)"
        )

    # 고유 ID 생성
    file_id = str(uuid.uuid4())

    # 프로젝트 ID 확인 또는 기본 프로젝트 사용
    if not project_id:
        project_id = await get_or_create_default_project(db)
    else:
        # 프로젝트 존재 여부 확인
        result = await db.execute(select(Project).where(Project.id == project_id))
        project = result.scalar_one_or_none()
        if not project:
            raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    # 파일 저장 경로 생성
    upload_dir = Path(settings.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)

    # 안전한 파일명 생성 (UUID_원본파일명)
    safe_filename = f"{file_id}_{file.filename}"
    file_path = upload_dir / safe_filename

    # 파일 저장
    try:
        with open(file_path, "wb") as f:
            f.write(file_content)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save file: {str(e)}"
        )

    # 메타데이터 추출
    try:
        metadata = extract_metadata_ffmpeg(str(file_path))
    except Exception as e:
        # 파일 저장은 성공했지만 메타데이터 추출 실패
        file_path.unlink()  # 파일 삭제
        raise HTTPException(
            status_code=400,
            detail=f"Invalid audio file: {str(e)}"
        )

    # 데이터베이스에 기록
    audio_file = AudioFile(
        id=file_id,
        project_id=project_id,
        filename=file.filename,
        original_path=str(file_path),
        duration=metadata['duration'],
        sample_rate=metadata['sample_rate'],
        channels=metadata['channels'],
        format=metadata['format'],
        size_bytes=file_size,
        uploaded_at=datetime.now(),
    )

    db.add(audio_file)
    await db.commit()
    await db.refresh(audio_file)

    return AudioUploadResponse(
        file_id=audio_file.id,
        filename=audio_file.filename,
        duration=audio_file.duration,
        sample_rate=audio_file.sample_rate,
        channels=audio_file.channels,
        format=audio_file.format,
        size_bytes=audio_file.size_bytes,
        uploaded_at=audio_file.uploaded_at,
    )


# Global model instances (lazy loading)
from app.models.asr import ASRModel
from app.models.vad import VADModel
from app.models.audio_analysis import AudioAnalysisModel
from app.models.enhancement import EnhancementModel

asr_model = ASRModel()  # 기본: large-v3-turbo
vad_model = VADModel()
audio_analysis_model = AudioAnalysisModel(vad_model=vad_model)  # VAD 모델 전달
enhancement_model = EnhancementModel()


@router.post("/transcribe", response_model=TranscriptionResult)
async def transcribe_audio(
    request: TranscriptionRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Transcribe uploaded audio file using MLX Whisper

    Phase 3: 실제 음성 인식 수행
    """
    # 1. 오디오 파일 조회
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == request.file_id)
    )
    audio_file = result.scalar_one_or_none()

    if not audio_file:
        raise HTTPException(
            status_code=404,
            detail=f"Audio file not found: {request.file_id}"
        )

    # 2. 오디오 신호 분석 (원본 파일)
    signal_analysis_result = None
    analysis_result = None
    try:
        print(f"🔬 Analyzing audio signal quality...")
        analysis_result = await audio_analysis_model.analyze(
            audio_path=audio_file.original_path,
            generate_spectrogram=True,
            enable_vad_analysis=request.enable_vad,  # VAD 요청 여부에 따라
            enable_reverberation=True,
            enable_overlap_detection=False,  # 느려서 기본적으로 비활성화
        )

        # 스키마로 변환
        signal_analysis_result = SignalAnalysis(
            snr_db=analysis_result.snr_db,
            frequency_analysis=FrequencyAnalysis(
                low_freq_energy=analysis_result.frequency_analysis.low_freq_energy,
                mid_freq_energy=analysis_result.frequency_analysis.mid_freq_energy,
                high_freq_energy=analysis_result.frequency_analysis.high_freq_energy,
                spectral_centroid=analysis_result.frequency_analysis.spectral_centroid,
                spectral_rolloff=analysis_result.frequency_analysis.spectral_rolloff,
                spectral_bandwidth=analysis_result.frequency_analysis.spectral_bandwidth,
            ) if analysis_result.frequency_analysis else None,
            clipping_detected=analysis_result.clipping_detected,
            clipping_percentage=analysis_result.clipping_percentage,
            rms_energy=analysis_result.rms_energy,
            zero_crossing_rate=analysis_result.zero_crossing_rate,
            spectrogram_base64=analysis_result.spectrogram_base64,
            quality_score=analysis_result.quality_score,
            quality_issues=analysis_result.quality_issues,
        )
        print(f"✅ Signal analysis complete: Quality score = {analysis_result.quality_score:.1f}/100")

        # 분석 결과를 DB에 저장
        from app.db.models import AudioQualityAnalysis

        quality_analysis = AudioQualityAnalysis(
            id=str(uuid.uuid4()),
            audio_file_id=audio_file.id,
            duration=analysis_result.duration,
            sample_rate=analysis_result.sample_rate,
            channels=audio_file.channels or 1,
            snr_db=analysis_result.snr_db,
            low_freq_energy=analysis_result.frequency_analysis.low_freq_energy if analysis_result.frequency_analysis else None,
            mid_freq_energy=analysis_result.frequency_analysis.mid_freq_energy if analysis_result.frequency_analysis else None,
            high_freq_energy=analysis_result.frequency_analysis.high_freq_energy if analysis_result.frequency_analysis else None,
            spectral_centroid=analysis_result.frequency_analysis.spectral_centroid if analysis_result.frequency_analysis else None,
            spectral_rolloff=analysis_result.frequency_analysis.spectral_rolloff if analysis_result.frequency_analysis else None,
            spectral_bandwidth=analysis_result.frequency_analysis.spectral_bandwidth if analysis_result.frequency_analysis else None,
            clipping_detected=analysis_result.clipping_detected,
            clipping_ratio=analysis_result.clipping_percentage / 100.0 if analysis_result.clipping_percentage else 0.0,
            rms_energy=analysis_result.rms_energy,
            zero_crossing_rate=analysis_result.zero_crossing_rate,
            speech_ratio=analysis_result.speech_ratio,
            speech_segments_count=analysis_result.speech_segments_count,
            reverberation_level=analysis_result.reverberation_level,
            reverberation_time_ms=analysis_result.reverberation_time_ms,
            overlapping_speech_detected=analysis_result.overlapping_speech_detected,
            overlapping_speech_ratio=analysis_result.overlapping_speech_ratio,
            quality_score=analysis_result.quality_score,
            quality_issues={"issues": analysis_result.quality_issues} if analysis_result.quality_issues else None,
            noise_level=analysis_result.noise_level,
            speech_quality=analysis_result.speech_quality,
            analyzed_at=datetime.now(),
            analysis_version="1.0.0",
        )
        db.add(quality_analysis)
        await db.commit()
        print(f"✅ Quality analysis saved to database")

    except Exception as e:
        print(f"⚠️  Signal analysis failed: {e}")
        # 분석 실패해도 전사는 계속 진행

    # 3. Speech Enhancement (옵션)
    audio_path_for_processing = audio_file.original_path
    enhancement_result = None

    if request.enable_enhancement:
        try:
            print(f"🎵 Applying Speech Enhancement (noisereduce)...")
            enhancement_result = await enhancement_model.enhance_audio(
                audio_path=audio_file.original_path,
                output_path=None,  # 자동 생성 (_enhanced suffix)
            )
            # Enhancement 처리된 파일 사용
            audio_path_for_processing = enhancement_result.enhanced_path
            print(f"✅ Enhancement complete: {enhancement_result.processing_time:.2f}s processing time")
        except Exception as e:
            print(f"⚠️  Enhancement failed, using original audio: {e}")
            # Enhancement 실패 시 원본 사용

    # 4. VAD 음성 조각 감지 (옵션) - 오디오를 자르거나 저장하지 않고 조각 타임스탬프만 만든다
    audio_path_for_asr = audio_path_for_processing
    vad_result = None
    asr_chunks = None

    if request.enable_vad:
        try:
            print(f"🎙️  Detecting speech chunks (VAD)...")
            vad_result = await vad_model.detect_speech_chunks(
                load_audio_16k_mono(audio_path_for_processing)  # Enhancement 적용된 오디오 사용
            )
            asr_chunks = [(seg.start, seg.end) for seg in vad_result.segments]
            print(f"✅ VAD complete: {len(asr_chunks)} chunks")
        except Exception as e:
            print(f"⚠️  VAD failed, transcribing whole file: {e}")
            # VAD 실패 시 파일 전체 전사

    # 5. ASR 모델로 전사 수행
    try:
        asr_result = await asr_model.transcribe(
            audio_path=audio_path_for_asr,
            language=request.language,
            initial_prompt=request.initial_prompt,
            chunks=asr_chunks,
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Transcription failed: {str(e)}"
        )

    # 3. 데이터베이스에 저장
    from app.db.models import Transcript, TranscriptSegment as DBTranscriptSegment

    transcript = Transcript(
        id=str(uuid.uuid4()),
        audio_file_id=audio_file.id,
        model_name="mlx-whisper",
        model_version=asr_model.model_name,
        language=request.language,
        diarization_enabled=request.enable_diarization,
        initial_prompt=(request.initial_prompt or "").strip() or None,
        decode_options=build_decode_options(asr_result, vad_result),
        enhancement_enabled=request.enable_enhancement,
        processing_time=asr_result.processing_time,
        created_at=datetime.now(),
    )
    db.add(transcript)

    # 세그먼트 저장
    for idx, seg in enumerate(asr_result.segments):
        db_segment = DBTranscriptSegment(
            id=str(uuid.uuid4()),
            transcript_id=transcript.id,
            start_time=seg.start,
            end_time=seg.end,
            original_text=seg.text,
            confidence=seg.confidence,
            speaker=None,  # Diarization Phase 4에서 구현
            edited_text=None,
            is_edited=False,
            segment_index=idx,
        )
        db.add(db_segment)

    await db.commit()
    await db.refresh(transcript)

    # 4. Post-processing: 품질 플래그 및 의심 세그먼트 필터링
    print(f"\n🔍 Running post-processing quality analysis...")

    # 세그먼트를 딕셔너리 형태로 변환
    segments_dict = [
        {
            "start": seg.start,
            "end": seg.end,
            "text": seg.text,
            "confidence": seg.confidence if seg.confidence is not None else 1.0,
            "compression_ratio": seg.compression_ratio,
            "word_confidence": seg.word_confidence,
        }
        for seg in asr_result.segments
    ]

    # 품질 분석 및 필터링
    processed_segments = filter_suspicious_segments(
        segments_dict,
        auto_filter=request.enable_auto_filter
    )

    # 통계 출력
    suspicious_count = sum(1 for seg in processed_segments if seg["is_suspicious"])
    filtered_count = sum(1 for seg in processed_segments if seg["is_filtered"])
    print(f"   Total segments: {len(processed_segments)}")
    print(f"   Suspicious segments: {suspicious_count}")
    if request.enable_auto_filter:
        print(f"   Auto-filtered: {filtered_count}")
    print(f"✅ Post-processing complete\n")

    # 5. 응답 반환
    response_segments = [
        TranscriptionSegment(
            start=seg["start"],
            end=seg["end"],
            text=seg["text"],
            speaker=None,
            confidence=seg["confidence"],
            quality_flags=[
                QualityFlag(
                    type=flag["type"],
                    severity=flag["severity"],
                    reason=flag["reason"]
                )
                for flag in seg["quality_flags"]
            ],
            is_suspicious=seg["is_suspicious"],
            is_filtered=seg["is_filtered"],
        )
        for seg in processed_segments
    ]

    # VAD 분석 정보
    vad_analysis = None
    if vad_result:
        vad_analysis = VADAnalysis(
            enabled=True,
            original_duration=vad_result.original_duration,
            processed_duration=vad_result.processed_duration,
            silence_removed=vad_result.silence_removed,
            speech_segments_count=len(vad_result.segments),
        )
    else:
        vad_analysis = VADAnalysis(enabled=False)

    # 오디오 품질 지표
    audio_quality = AudioQualityMetrics(
        sample_rate=audio_file.sample_rate or 0,
        channels=audio_file.channels or 0,
        duration=audio_file.duration or 0.0,
        file_size_mb=audio_file.size_bytes / 1024 / 1024,
    )

    # RTF (Real-Time Factor) 계산
    rtf = asr_result.processing_time / audio_file.duration if audio_file.duration else None

    return TranscriptionResult(
        file_id=audio_file.id,
        segments=response_segments,
        language=asr_result.language,
        processing_time=asr_result.processing_time,
        model_version=f"mlx-whisper-{asr_model.model_name}",
        created_at=transcript.created_at,
        vad_analysis=vad_analysis,
        audio_quality=audio_quality,
        signal_analysis=signal_analysis_result,
        rtf=rtf,
    )


def build_decode_options(asr_result, vad_result) -> dict:
    """DB transcripts.decode_options: 전사 재현에 필요한 ASR 디코딩 + VAD 설정"""
    return {
        **asr_result.decode_config,
        # VAD를 쓰지 않았거나 실패해 파일 전체를 전사했으면 None
        "vad": vad_result.params if vad_result is not None and asr_result.decode_config.get("chunked") else None,
    }


@router.get("/transcribe/stream")
async def transcribe_audio_stream(
    file_id: str,
    language: str = "ko",
    enable_vad: bool = True,
    enable_diarization: bool = False,
    enable_enhancement: bool = False,
    enable_auto_filter: bool = False,
    initial_prompt: Optional[str] = Query(None, max_length=1000),
    db: AsyncSession = Depends(get_db),
):
    """
    Transcribe audio with real-time progress updates via SSE

    Returns Server-Sent Events stream with progress updates
    """
    async def generate_progress():
        """Generate SSE progress events"""
        try:
            # 1. 오디오 파일 조회
            yield f"data: {json.dumps({'step': 'loading', 'message': '오디오 파일 로딩 중...', 'progress': 0})}\n\n"

            result = await db.execute(
                select(AudioFile).where(AudioFile.id == file_id)
            )
            audio_file = result.scalar_one_or_none()

            if not audio_file:
                yield f"data: {json.dumps({'step': 'error', 'message': f'Audio file not found: {file_id}'})}\n\n"
                return

            # 2. 오디오 신호 분석
            yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'start', 'message': '🔬 오디오 신호 분석 중...', 'progress': 10})}\n\n"
            await asyncio.sleep(0.05)

            signal_analysis_result = None
            try:
                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'loading', 'substep_message': '오디오 데이터 로딩 중...', 'progress': 11})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'fft', 'substep_message': 'FFT 변환 및 주파수 분석 중...', 'progress': 13})}\n\n"
                await asyncio.sleep(0.05)

                analysis_result = await audio_analysis_model.analyze(
                    audio_path=audio_file.original_path,
                    generate_spectrogram=True,
                )

                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'snr', 'substep_message': 'SNR 및 노이즈 레벨 계산 완료', 'progress': 15})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'clipping', 'substep_message': '클리핑 감지 및 RMS 에너지 계산 완료', 'progress': 17})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'spectrogram', 'substep_message': 'Mel Spectrogram 생성 중...', 'progress': 18})}\n\n"
                await asyncio.sleep(0.05)

                signal_analysis_result = SignalAnalysis(
                    snr_db=analysis_result.snr_db,
                    frequency_analysis=FrequencyAnalysis(
                        low_freq_energy=analysis_result.frequency_analysis.low_freq_energy,
                        mid_freq_energy=analysis_result.frequency_analysis.mid_freq_energy,
                        high_freq_energy=analysis_result.frequency_analysis.high_freq_energy,
                        spectral_centroid=analysis_result.frequency_analysis.spectral_centroid,
                        spectral_rolloff=analysis_result.frequency_analysis.spectral_rolloff,
                        spectral_bandwidth=analysis_result.frequency_analysis.spectral_bandwidth,
                    ) if analysis_result.frequency_analysis else None,
                    clipping_detected=analysis_result.clipping_detected,
                    clipping_percentage=analysis_result.clipping_percentage,
                    rms_energy=analysis_result.rms_energy,
                    zero_crossing_rate=analysis_result.zero_crossing_rate,
                    spectrogram_base64=analysis_result.spectrogram_base64,
                    quality_score=analysis_result.quality_score,
                    quality_issues=analysis_result.quality_issues,
                )

                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'complete', 'message': f'✅ 신호 분석 완료 (품질: {analysis_result.quality_score:.1f}/100)', 'progress': 20})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'step': 'analyzing', 'substep': 'error', 'message': f'⚠️ 신호 분석 실패, 계속 진행합니다', 'progress': 20})}\n\n"

            # 3. Enhancement (옵션)
            audio_path_for_processing = audio_file.original_path
            enhancement_result = None

            if enable_enhancement:
                yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'start', 'message': '🎵 배경음 제거 중 (DeepFilterNet)...', 'progress': 25})}\n\n"
                await asyncio.sleep(0.05)
                try:
                    yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'model_loading', 'substep_message': 'DeepFilterNet 모델 로딩 중...', 'progress': 26})}\n\n"
                    await asyncio.sleep(0.1)

                    yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'resampling', 'substep_message': '오디오 리샘플링 (48kHz)...', 'progress': 28})}\n\n"
                    await asyncio.sleep(0.05)

                    yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'processing', 'substep_message': '노이즈 프로파일 분석 및 필터링 중...', 'progress': 30})}\n\n"

                    enhancement_result = await enhancement_model.enhance_audio(
                        audio_path=audio_file.original_path,
                        output_path=None,
                    )
                    audio_path_for_processing = enhancement_result.enhanced_path

                    yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'saving', 'substep_message': '개선된 오디오 저장 중...', 'progress': 33})}\n\n"
                    await asyncio.sleep(0.05)

                    yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'complete', 'message': f'✅ 배경음 제거 완료 ({enhancement_result.method})', 'progress': 35})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'error', 'message': '⚠️ 배경음 제거 실패, 원본 사용', 'progress': 35})}\n\n"
            else:
                yield f"data: {json.dumps({'step': 'enhancing', 'substep': 'skipped', 'message': '⏭️ 배경음 제거 생략', 'progress': 35})}\n\n"

            # 4. VAD (옵션)
            audio_path_for_asr = audio_path_for_processing
            vad_result = None
            asr_chunks = None

            if enable_vad:
                yield f"data: {json.dumps({'step': 'vad', 'substep': 'start', 'message': '🎙️ VAD 음성 구간 감지 중...', 'progress': 40})}\n\n"
                await asyncio.sleep(0.05)
                try:
                    yield f"data: {json.dumps({'step': 'vad', 'substep': 'model_loading', 'substep_message': 'Silero VAD 모델 로딩 중...', 'progress': 41})}\n\n"
                    await asyncio.sleep(0.1)

                    yield f"data: {json.dumps({'step': 'vad', 'substep': 'detecting', 'substep_message': '음성 구간 감지 중...', 'progress': 43})}\n\n"
                    await asyncio.sleep(0.05)

                    vad_result = await vad_model.detect_speech_chunks(
                        load_audio_16k_mono(audio_path_for_processing)
                    )
                    asr_chunks = [(seg.start, seg.end) for seg in vad_result.segments]

                    yield f"data: {json.dumps({'step': 'vad', 'substep': 'merging', 'substep_message': '짧은 쉼 병합 및 조각 생성 중...', 'progress': 47})}\n\n"
                    await asyncio.sleep(0.05)

                    yield f"data: {json.dumps({'step': 'vad', 'substep': 'complete', 'message': f'✅ VAD 완료 (음성 조각 {len(asr_chunks)}개, 무음 {vad_result.silence_removed:.1f}초 건너뜀)', 'progress': 50})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'step': 'vad', 'substep': 'error', 'message': '⚠️ VAD 실패, 파일 전체 전사', 'progress': 50})}\n\n"
            else:
                yield f"data: {json.dumps({'step': 'vad', 'substep': 'skipped', 'message': '⏭️ VAD 생략', 'progress': 50})}\n\n"

            # 5. ASR 전사
            yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'start', 'message': '🎤 음성 인식 중... (시간이 걸릴 수 있습니다)', 'progress': 55})}\n\n"
            await asyncio.sleep(0.05)

            try:
                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'model_loading', 'substep_message': 'Whisper 모델 로딩 중...', 'progress': 57})}\n\n"
                await asyncio.sleep(0.1)

                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'decoding', 'substep_message': '오디오 디코딩 및 전처리 중...', 'progress': 60})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'mel_spectrogram', 'substep_message': 'Mel Spectrogram 추출 중...', 'progress': 63})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'language_detection', 'substep_message': '언어 감지 중...', 'progress': 65})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'processing', 'substep_message': '음성 토큰 디코딩 중... (가장 오래 걸립니다)', 'progress': 68})}\n\n"

                asr_result = await asr_model.transcribe(
                    audio_path=audio_path_for_asr,
                    language=language,
                    initial_prompt=initial_prompt,
                    chunks=asr_chunks,
                )

                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'segmenting', 'substep_message': '세그먼트 생성 및 타임스탬프 정렬 중...', 'progress': 82})}\n\n"
                await asyncio.sleep(0.05)

                yield f"data: {json.dumps({'step': 'transcribing', 'substep': 'complete', 'message': f'✅ 전사 완료 ({len(asr_result.segments)}개 세그먼트)', 'progress': 85})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'step': 'error', 'message': f'전사 실패: {str(e)}'})}\n\n"
                return

            # 6. 데이터베이스 저장
            yield f"data: {json.dumps({'step': 'saving', 'substep': 'start', 'message': '💾 결과 저장 중...', 'progress': 90})}\n\n"
            await asyncio.sleep(0.05)

            from app.db.models import Transcript, TranscriptSegment as DBTranscriptSegment

            yield f"data: {json.dumps({'step': 'saving', 'substep': 'transcript', 'substep_message': '트랜스크립트 메타데이터 생성 중...', 'progress': 91})}\n\n"
            await asyncio.sleep(0.05)

            transcript = Transcript(
                id=str(uuid.uuid4()),
                audio_file_id=audio_file.id,
                model_name="mlx-whisper",
                model_version=asr_model.model_name,
                language=language,
                diarization_enabled=enable_diarization,
                initial_prompt=(initial_prompt or "").strip() or None,
                decode_options=build_decode_options(asr_result, vad_result),
                enhancement_enabled=enable_enhancement,
                processing_time=asr_result.processing_time,
                created_at=datetime.now(),
            )
            db.add(transcript)

            yield f"data: {json.dumps({'step': 'saving', 'substep': 'segments', 'substep_message': f'{len(asr_result.segments)}개 세그먼트 저장 중...', 'progress': 92})}\n\n"
            await asyncio.sleep(0.05)

            for idx, seg in enumerate(asr_result.segments):
                db_segment = DBTranscriptSegment(
                    id=str(uuid.uuid4()),
                    transcript_id=transcript.id,
                    start_time=seg.start,
                    end_time=seg.end,
                    original_text=seg.text,
                    confidence=seg.confidence,
                    speaker=None,
                    edited_text=None,
                    is_edited=False,
                    segment_index=idx,
                )
                db.add(db_segment)

            yield f"data: {json.dumps({'step': 'saving', 'substep': 'committing', 'substep_message': '데이터베이스 커밋 중...', 'progress': 93})}\n\n"
            await asyncio.sleep(0.05)

            await db.commit()
            await db.refresh(transcript)

            yield f"data: {json.dumps({'step': 'saving', 'substep': 'complete', 'message': '✅ 저장 완료', 'progress': 94})}\n\n"

            # 7. Post-processing
            yield f"data: {json.dumps({'step': 'post_processing', 'substep': 'start', 'message': '🔍 품질 분석 중...', 'progress': 95})}\n\n"
            await asyncio.sleep(0.05)

            yield f"data: {json.dumps({'step': 'post_processing', 'substep': 'filtering', 'substep_message': '의심 세그먼트 필터링 중...', 'progress': 96})}\n\n"
            await asyncio.sleep(0.05)

            segments_dict = [
                {
                    "start": seg.start,
                    "end": seg.end,
                    "text": seg.text,
                    "confidence": seg.confidence if seg.confidence is not None else 1.0,
                    "compression_ratio": seg.compression_ratio,
                    "word_confidence": seg.word_confidence,
                }
                for seg in asr_result.segments
            ]

            processed_segments = filter_suspicious_segments(
                segments_dict,
                auto_filter=enable_auto_filter
            )

            yield f"data: {json.dumps({'step': 'post_processing', 'substep': 'quality_flags', 'substep_message': '품질 플래그 생성 중...', 'progress': 97})}\n\n"
            await asyncio.sleep(0.05)

            # 8. 최종 결과 생성
            response_segments = [
                TranscriptionSegment(
                    start=seg["start"],
                    end=seg["end"],
                    text=seg["text"],
                    speaker=None,
                    confidence=seg["confidence"],
                    quality_flags=[
                        QualityFlag(
                            type=flag["type"],
                            severity=flag["severity"],
                            reason=flag["reason"]
                        )
                        for flag in seg["quality_flags"]
                    ],
                    is_suspicious=seg["is_suspicious"],
                    is_filtered=seg["is_filtered"],
                )
                for seg in processed_segments
            ]

            vad_analysis = None
            if vad_result:
                vad_analysis = VADAnalysis(
                    enabled=True,
                    original_duration=vad_result.original_duration,
                    processed_duration=vad_result.processed_duration,
                    silence_removed=vad_result.silence_removed,
                    speech_segments_count=len(vad_result.segments),
                )
            else:
                vad_analysis = VADAnalysis(enabled=False)

            audio_quality = AudioQualityMetrics(
                sample_rate=audio_file.sample_rate or 0,
                channels=audio_file.channels or 0,
                duration=audio_file.duration or 0.0,
                file_size_mb=audio_file.size_bytes / 1024 / 1024,
            )

            rtf = asr_result.processing_time / audio_file.duration if audio_file.duration else None

            yield f"data: {json.dumps({'step': 'post_processing', 'substep': 'complete', 'message': '✅ 품질 분석 완료', 'progress': 98})}\n\n"

            final_result = TranscriptionResult(
                file_id=audio_file.id,
                segments=response_segments,
                language=asr_result.language,
                processing_time=asr_result.processing_time,
                model_version=f"mlx-whisper-{asr_model.model_name}",
                created_at=transcript.created_at,
                vad_analysis=vad_analysis,
                audio_quality=audio_quality,
                signal_analysis=signal_analysis_result,
                rtf=rtf,
            )

            # 9. 완료
            yield f"data: {json.dumps({'step': 'complete', 'substep': 'done', 'message': '✅ 모든 작업 완료!', 'progress': 100, 'result': final_result.model_dump(mode='json')})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'step': 'error', 'message': f'오류 발생: {str(e)}'})}\n\n"

    return StreamingResponse(
        generate_progress(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        }
    )


@router.get("/file/{file_id}")
async def get_audio_info(file_id: str, db: AsyncSession = Depends(get_db)):
    """Get audio file metadata"""
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id)
    )
    audio_file = result.scalar_one_or_none()

    if not audio_file:
        raise HTTPException(status_code=404, detail=f"Audio file not found: {file_id}")

    return {
        "file_id": audio_file.id,
        "filename": audio_file.filename,
        "status": "ready",
        "metadata": {
            "duration": audio_file.duration,
            "sample_rate": audio_file.sample_rate,
            "channels": audio_file.channels,
            "format": audio_file.format,
            "size_mb": audio_file.size_bytes / 1024 / 1024,
        },
    }


@router.get("/file/{file_id}/quality-analysis")
async def get_quality_analysis(file_id: str, db: AsyncSession = Depends(get_db)):
    """
    Get audio quality analysis for a file

    Returns detailed quality metrics in JSON format
    """
    from app.db.models import AudioQualityAnalysis

    # 오디오 파일 확인
    audio_result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id)
    )
    audio_file = audio_result.scalar_one_or_none()

    if not audio_file:
        raise HTTPException(status_code=404, detail=f"Audio file not found: {file_id}")

    # 품질 분석 결과 조회
    analysis_result = await db.execute(
        select(AudioQualityAnalysis).where(AudioQualityAnalysis.audio_file_id == file_id)
    )
    analysis = analysis_result.scalar_one_or_none()

    if not analysis:
        raise HTTPException(
            status_code=404,
            detail=f"Quality analysis not found for file: {file_id}. Please transcribe the file first."
        )

    # JSON 형식으로 반환
    return {
        "file_name": audio_file.filename,
        "file_id": audio_file.id,
        "duration": analysis.duration,
        "sample_rate": analysis.sample_rate,
        "channels": analysis.channels,

        # 음성 분석
        "speech_ratio": analysis.speech_ratio,
        "speech_segments_count": analysis.speech_segments_count,

        # 노이즈 분석
        "estimated_snr_db": analysis.snr_db,
        "noise_level": analysis.noise_level,

        # 왜곡/클리핑
        "clipping_detected": analysis.clipping_detected,
        "clipping_ratio": analysis.clipping_ratio,

        # 잔향
        "reverberation_level": analysis.reverberation_level,
        "reverberation_time_ms": analysis.reverberation_time_ms,

        # 화자 중첩
        "overlapping_speech": analysis.overlapping_speech_detected,
        "overlapping_speech_ratio": analysis.overlapping_speech_ratio,

        # 품질 평가
        "quality_score": analysis.quality_score,
        "speech_quality": analysis.speech_quality,
        "quality_issues": analysis.quality_issues,

        # 주파수 분석
        "frequency_analysis": {
            "low_freq_energy": analysis.low_freq_energy,
            "mid_freq_energy": analysis.mid_freq_energy,
            "high_freq_energy": analysis.high_freq_energy,
            "spectral_centroid": analysis.spectral_centroid,
            "spectral_rolloff": analysis.spectral_rolloff,
            "spectral_bandwidth": analysis.spectral_bandwidth,
        } if analysis.low_freq_energy is not None else None,

        # 에너지 지표
        "rms_energy": analysis.rms_energy,
        "zero_crossing_rate": analysis.zero_crossing_rate,

        # 메타데이터
        "analyzed_at": analysis.analyzed_at.isoformat(),
        "analysis_version": analysis.analysis_version,
    }
