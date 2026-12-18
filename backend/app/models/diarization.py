"""
화자 분리 (sherpa-onnx)

엔진 선택 근거: docs/2026-12-18-diarization-experiment.md
- pyannote community-1과 정확도가 같고 (96.6% vs 95.3%, 98.0% vs 98.5%), 2배 빠르고 메모리가 적다
- 구간 분할은 pyannote segmentation-3.0(ONNX), 화자 임베딩은 WeSpeaker ResNet34
- 화자 수를 모르면 군집 임계값 1.0으로 추정한다 (기본값 0.5는 16~24명으로 쪼갬)

녹음은 이 컴퓨터에서만 처리한다. 네트워크는 처음 한 번 모델 파일을 받을 때만 쓴다.
"""

import asyncio
import importlib.metadata
import tarfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from app.models.base import BaseModel, ModelInfo

SAMPLE_RATE = 16000
MODEL_DIR = Path(__file__).resolve().parents[2] / "data" / "models" / "diarization"
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTATION_DIR = "sherpa-onnx-pyannote-segmentation-3-0"
SEGMENTATION_URL = f"{RELEASES}/speaker-segmentation-models/{SEGMENTATION_DIR}.tar.bz2"
EMBEDDING_FILE = "wespeaker_en_voxceleb_resnet34_LM.onnx"
EMBEDDING_URL = f"{RELEASES}/speaker-recongition-models/{EMBEDDING_FILE}"  # 릴리스 태그 철자 그대로

AUTO_THRESHOLD = 1.0
MIN_DURATION_ON = 0.3
MIN_DURATION_OFF = 0.5
MAX_SPEAKERS = 10


@dataclass
class SpeakerSegment:
    start: float
    end: float
    speaker: str  # 'SPEAKER_00', 'SPEAKER_01' … (누가 누구인지는 모름)


@dataclass
class DiarizationResult:
    segments: list[SpeakerSegment]
    num_speakers: int
    processing_time: float
    params: dict = field(default_factory=dict)


class DiarizationModel(BaseModel):
    def __init__(self):
        super().__init__()
        self._threads = 4

    @staticmethod
    def models_ready() -> bool:
        return (MODEL_DIR / SEGMENTATION_DIR / "model.onnx").is_file() and (MODEL_DIR / EMBEDDING_FILE).is_file()

    @staticmethod
    def _download() -> None:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        if not (MODEL_DIR / SEGMENTATION_DIR / "model.onnx").is_file():
            archive = MODEL_DIR / f"{SEGMENTATION_DIR}.tar.bz2"
            print(f"⬇️  Downloading speaker segmentation model …")
            urllib.request.urlretrieve(SEGMENTATION_URL, archive)
            with tarfile.open(archive) as tar:
                tar.extractall(MODEL_DIR, filter="data")
            archive.unlink()
        if not (MODEL_DIR / EMBEDDING_FILE).is_file():
            print(f"⬇️  Downloading speaker embedding model …")
            tmp = MODEL_DIR / f"{EMBEDDING_FILE}.part"
            urllib.request.urlretrieve(EMBEDDING_URL, tmp)
            tmp.rename(MODEL_DIR / EMBEDDING_FILE)

    async def load(self) -> None:
        """모델 파일이 없으면 받는다. 군집 설정이 실행마다 달라 엔진 객체는 diarize에서 만든다"""
        if not self.models_ready():
            await asyncio.to_thread(self._download)
        import sherpa_onnx  # noqa: F401 (설치 확인)

        self._loaded = True

    async def unload(self) -> None:
        self._loaded = False
        self._model = None

    def _build(self, num_speakers: Optional[int]):
        import sherpa_onnx

        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(MODEL_DIR / SEGMENTATION_DIR / "model.onnx")),
                num_threads=self._threads,
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(MODEL_DIR / EMBEDDING_FILE), num_threads=self._threads),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=num_speakers if num_speakers else -1, threshold=AUTO_THRESHOLD),
            min_duration_on=MIN_DURATION_ON,
            min_duration_off=MIN_DURATION_OFF,
        )
        if not config.validate():
            raise RuntimeError("화자 분리 모델 파일이 올바르지 않습니다")
        return sherpa_onnx.OfflineSpeakerDiarization(config)

    async def diarize(self, audio: np.ndarray, num_speakers: Optional[int] = None) -> DiarizationResult:
        """
        Args:
            audio: 16kHz 모노 float32
            num_speakers: 알면 그 수로 나눈다. None이면 임계값으로 추정
        """
        if num_speakers is not None and not 1 <= num_speakers <= MAX_SPEAKERS:
            raise ValueError(f"화자 수는 1~{MAX_SPEAKERS}명이어야 합니다")
        if not self._loaded:
            await self.load()
        start = time.time()

        def run():
            sd = self._build(num_speakers)
            return sd.process(np.ascontiguousarray(audio, dtype=np.float32)).sort_by_start_time()

        raw = await asyncio.to_thread(run)
        segments = [SpeakerSegment(r.start, r.end, f"SPEAKER_{r.speaker:02d}") for r in raw]
        elapsed = time.time() - start
        found = len({s.speaker for s in segments})
        print(f"🗣️  Diarization: {found} speakers, {len(segments)} turns in {elapsed:.1f}s")
        return DiarizationResult(
            segments=segments, num_speakers=found, processing_time=elapsed,
            params=self.params(num_speakers) | {"found_speakers": found, "processing_time": round(elapsed, 2)},
        )

    @staticmethod
    def params(num_speakers: Optional[int]) -> dict:
        """transcripts.decode_options["diarization"]: 재현에 필요한 설정"""
        try:
            version = importlib.metadata.version("sherpa-onnx")
        except importlib.metadata.PackageNotFoundError:
            version = None
        return {
            "engine": "sherpa-onnx", "version": version,
            "segmentation": SEGMENTATION_DIR, "embedding": EMBEDDING_FILE,
            "num_speakers": num_speakers, "threshold": None if num_speakers else AUTO_THRESHOLD,
            "min_duration_on": MIN_DURATION_ON, "min_duration_off": MIN_DURATION_OFF,
        }

    def get_info(self) -> ModelInfo:
        return ModelInfo(
            name="sherpa-onnx-diarization",
            version=f"pyannote-seg-3.0+wespeaker-resnet34",
            loaded=self._loaded,
            device="cpu",
        )
