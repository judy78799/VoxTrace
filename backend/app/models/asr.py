"""
ASR (Automatic Speech Recognition) Model Interface

Phase 3: MLX Whisper implementation for Apple Silicon
Optimized for M4 Mac with Neural Engine acceleration
"""

import importlib.metadata
import time
from typing import Optional
from dataclasses import dataclass, field

import mlx_whisper

from app.models.base import BaseModel, ModelInfo
from app.utils.audio import load_audio_16k_mono

SAMPLE_RATE = 16000
DEFAULT_MODEL = "large-v3-turbo"

# 2026-12-13 ASR 설정 비교 실험 결과 (docs/2026-12-13-asr-settings-experiment.md)
# - condition_on_previous_text=True: 한 번 놓치면 이후를 건너뛰어 CER 47~56%
# - word_timestamps + hallucination_silence_threshold: 침묵 구간 환각 억제,
#   세그먼트별 단어 신뢰도 계산에도 필요
DECODE_OPTIONS = dict(
    condition_on_previous_text=False,
    word_timestamps=True,
    hallucination_silence_threshold=2.0,
    verbose=None,
)


def _word_confidence(seg: dict) -> Optional[float]:
    """세그먼트 단어 확률 평균 (30초 창 단위 avg_logprob와 달리 세그먼트마다 다름)"""
    words = seg.get("words") or []
    if not words:
        return None
    return sum(w["probability"] for w in words) / len(words)


@dataclass
class ASRSegment:
    """Single ASR output segment"""

    start: float
    end: float
    text: str
    confidence: Optional[float] = None
    # 환각 판단용 원시 지표
    word_confidence: Optional[float] = None
    avg_logprob: Optional[float] = None
    no_speech_prob: Optional[float] = None
    compression_ratio: Optional[float] = None
    # 단어별 시각(원본 기준 초)과 확률: [{"word", "start", "end", "probability"}]
    words: list[dict] = field(default_factory=list)


@dataclass
class ASRResult:
    """Complete ASR transcription result"""

    segments: list[ASRSegment]
    language: str
    processing_time: float
    # 재현용 전사 설정 (DB transcripts.decode_options에 저장)
    decode_config: dict = field(default_factory=dict)


class ASRModel(BaseModel):
    """
    ASR Model with MLX Whisper

    Apple Silicon optimized with Metal acceleration
    Supports models: tiny, base, small, medium, large-v3, large-v3-turbo
    """

    def __init__(self, model_name: str = DEFAULT_MODEL):
        """
        Initialize ASR model

        Args:
            model_name: Whisper model (tiny/base/small/medium/large-v3/large-v3-turbo)
        """
        super().__init__()
        self.model_name = model_name
        self.hf_repo = f"mlx-community/whisper-{model_name}"
        self._model = None

    async def load(self) -> None:
        """
        Load MLX Whisper model

        첫 실행 시 Hugging Face에서 모델 다운로드 (~1-2분)
        """
        if self._loaded:
            return

        print(f"🔄 Loading MLX Whisper ({self.model_name})...")
        print(f"   Repository: {self.hf_repo}")

        try:
            # MLX Whisper는 lazy loading - transcribe 시 자동 로드됨
            # 여기서는 모델이 존재하는지만 확인
            self._loaded = True

            print(f"✅ MLX Whisper {self.model_name} ready")
            print(f"   Device: Apple Silicon (Metal)")
            print(f"   Note: Model will be downloaded on first transcribe")

        except Exception as e:
            print(f"❌ Failed to initialize model: {e}")
            raise

    async def unload(self) -> None:
        """메모리에서 모델 언로드"""
        if self._loaded:
            self._model = None
            self._loaded = False
            print(f"🗑️  MLX Whisper {self.model_name} unloaded")

    async def transcribe(
        self,
        audio_path: str,
        language: str = "ko",
        task: str = "transcribe",
        initial_prompt: Optional[str] = None,
        chunks: Optional[list[tuple[float, float]]] = None,
        hallucination_silence_threshold: Optional[float] = None,
    ) -> ASRResult:
        """
        음성 파일을 텍스트로 변환

        chunks가 주어지면 조각마다 transcribe()를 독립적으로 호출한다.
        앞 조각의 출력이 다음 조각에 전달되지 않으므로 반복 환각이 번지지 않고,
        initial_prompt가 모든 조각에 적용된다
        (condition_on_previous_text=False에서는 첫 30초 창에만 적용됨).
        근거: docs/2026-12-13-asr-settings-experiment.md

        Args:
            audio_path: 오디오 파일 경로 (읽기만 함)
            language: 언어 코드 (ko, en, etc.)
            task: "transcribe" (전사) 또는 "translate" (번역)
            initial_prompt: 참석자 이름, 전문 용어 등 (선택)
            chunks: 원본 기준 (start, end) 초 단위 음성 조각. None이면 파일 전체
            hallucination_silence_threshold: 실험용으로 기본값(2.0초)을 바꿀 때만 준다

        Returns:
            ASRResult with segments and metadata
        """
        if not self._loaded:
            await self.load()

        start_time = time.time()
        prompt = initial_prompt.strip() if initial_prompt and initial_prompt.strip() else None
        options = dict(DECODE_OPTIONS)
        if hallucination_silence_threshold is not None:
            options["hallucination_silence_threshold"] = hallucination_silence_threshold

        print(f"\n{'='*60}")
        print(f"🎤 ASR Transcription Started")
        print(f"{'='*60}")
        print(f"📁 Audio Path: {audio_path}")
        print(f"🌐 Language: {language}")
        print(f"📦 Model: {self.hf_repo}")
        print(f"🧩 Chunks: {len(chunks) if chunks is not None else 'whole file'}")
        print(f"💬 Initial prompt: {'yes' if prompt else 'no'}")
        print(f"{'='*60}\n")

        try:
            audio = load_audio_16k_mono(audio_path)
            windows = chunks if chunks is not None else [(0.0, len(audio) / SAMPLE_RATE)]

            segments: list[ASRSegment] = []
            detected_language = language
            for chunk_start, chunk_end in windows:
                piece = audio[int(chunk_start * SAMPLE_RATE):int(chunk_end * SAMPLE_RATE)]
                if len(piece) == 0:
                    continue
                result = mlx_whisper.transcribe(
                    piece,
                    path_or_hf_repo=self.hf_repo,
                    language=language,
                    task=task,
                    initial_prompt=prompt,
                    **options,
                )
                detected_language = result.get("language", detected_language)
                for seg in result["segments"]:
                    text = seg["text"].strip()
                    if not text:
                        continue
                    word_conf = _word_confidence(seg)
                    segments.append(
                        ASRSegment(
                            start=seg["start"] + chunk_start,
                            end=seg["end"] + chunk_start,
                            text=text,
                            confidence=word_conf if word_conf is not None
                            else max(0.0, min(1.0, seg.get("avg_logprob", -0.5) + 1.0)),
                            word_confidence=word_conf,
                            avg_logprob=seg.get("avg_logprob"),
                            no_speech_prob=seg.get("no_speech_prob"),
                            compression_ratio=seg.get("compression_ratio"),
                            words=[
                                {
                                    "word": w["word"],
                                    "start": w["start"] + chunk_start,
                                    "end": w["end"] + chunk_start,
                                    "probability": w["probability"],
                                }
                                for w in seg.get("words") or []
                            ],
                        )
                    )

            processing_time = time.time() - start_time
            print(f"✅ ASR done: {len(segments)} segments from {len(windows)} window(s) "
                  f"in {processing_time:.2f}s")
            for i, seg in enumerate(segments[:3]):
                print(f"  [{i+1}] {seg.start:.2f}s - {seg.end:.2f}s: {seg.text[:50]}")

            return ASRResult(
                segments=segments,
                language=detected_language,
                processing_time=processing_time,
                decode_config=self.decode_config(language, task, windows if chunks is not None else None, options),
            )

        except Exception as e:
            print(f"❌ Transcription failed: {e}")
            raise

    def decode_config(
        self,
        language: str,
        task: str,
        chunks: Optional[list[tuple[float, float]]],
        options: Optional[dict] = None,
    ) -> dict:
        """전사를 재현하는 데 필요한 설정 (프롬프트 본문은 별도 컬럼에 저장)"""
        try:
            mlx_version = importlib.metadata.version("mlx-whisper")
        except importlib.metadata.PackageNotFoundError:
            mlx_version = None
        return {
            "hf_repo": self.hf_repo,
            "mlx_whisper_version": mlx_version,
            "language": language,
            "task": task,
            **{k: v for k, v in (options or DECODE_OPTIONS).items() if k != "verbose"},
            "chunked": chunks is not None,
            "chunk_count": len(chunks) if chunks is not None else 1,
        }

    def get_info(self) -> ModelInfo:
        """모델 정보 반환"""
        return ModelInfo(
            name=f"mlx-whisper-{self.model_name}",
            version="0.4.3",
            loaded=self._loaded,
            device="Apple Silicon (Metal)" if self._loaded else "not_loaded",
        )
