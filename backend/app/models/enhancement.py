"""
음성 개선 (잡음 제거)

- noisereduce: 스펙트럼 감산 (정상 잡음용, 원본 샘플레이트). 기본 엔진이지만 비교 실험에서 말소리까지 깎아
  CER을 크게 올림 (docs/2026-12-23-noisereduce-experiment.md). 잡음 제거 기능 자체가 기본 꺼짐
- deepfilternet: DeepFilterNet3 (딥러닝, 48kHz). 비교 실험에서 CER을 크게 올림
  (docs/2026-12-19-preprocessing-ab-experiment.md)

원칙
- 원본은 읽기만 하고, 결과는 별도 파일로 저장한다 (data/processed/)
- 요청한 엔진이 실패하면 다른 엔진으로 몰래 바꾸지 않는다. 예외를 올려 호출한 쪽이 기록·표시한다
- 결과에 엔진·버전·파라미터를 담아 전사 기록(decode_options)과 processed_audio 테이블에 남긴다
"""

import asyncio
import importlib.metadata
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import soundfile as sf

from app.models.base import BaseModel, ModelInfo
from app.utils.audio import load_audio_mono

EnhancementMethod = Literal["deepfilternet", "noisereduce"]
METHODS: tuple[str, ...] = ("deepfilternet", "noisereduce")
SUFFIX = {"deepfilternet": "df", "noisereduce": "nr"}

DF_SAMPLE_RATE = 48000
# 파일 전체를 한 번에 넣으면 7분에 4.6GB를 쓴다 → 30초씩, 앞뒤 2초 여유를 붙여 처리하고 가운데만 이어 붙인다
DF_CHUNK_S = 30.0
DF_CONTEXT_S = 2.0
DF_PARAMS = {"model": "DeepFilterNet3", "post_filter": False, "atten_lim_db": None, "sample_rate": DF_SAMPLE_RATE,
             "chunk_s": DF_CHUNK_S, "context_s": DF_CONTEXT_S}
NR_PARAMS = {"stationary": True, "prop_decrease": 1.0}


def _version(pkg: str) -> Optional[str]:
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return None


@dataclass
class EnhancementResult:
    enhanced_path: str
    method: str
    model_name: str  # processed_audio.model_name
    model_version: Optional[str]
    params: dict = field(default_factory=dict)
    original_duration: float = 0.0
    sample_rate: int = 0
    processing_time: float = 0.0

    def record(self) -> dict:
        """transcripts.decode_options["enhancement"]"""
        return {
            "method": self.method, "model": self.model_name, "version": self.model_version,
            "params": self.params, "file": Path(self.enhanced_path).name,
            "sample_rate": self.sample_rate, "processing_time": round(self.processing_time, 2),
        }


class EnhancementModel(BaseModel):
    """DeepFilterNet은 처음 쓸 때 불러오고 (약 2초, 모델은 ~/.cache/DeepFilterNet), unload로 내린다"""

    def __init__(self):
        super().__init__()
        self._df_state = None
        self._lock = asyncio.Lock()

    async def load(self) -> None:
        """DeepFilterNet 모델을 불러온다. 실패하면 예외 (noisereduce로 바꾸지 않음)"""
        if self._model is not None:
            return

        def init():
            from app.models._deepfilternet_compat import install
            install()  # torchaudio 2.9+ 호환
            from df.enhance import init_df
            return init_df(log_file=None, log_level="WARNING", post_filter=DF_PARAMS["post_filter"])

        self._model, self._df_state, _ = await asyncio.to_thread(init)
        self._loaded = True
        print("✅ DeepFilterNet loaded")

    async def unload(self) -> None:
        self._model = None
        self._df_state = None
        self._loaded = False

    async def enhance_audio(self, audio_path: str, output_path: str, method: str = "deepfilternet") -> EnhancementResult:
        """
        Args:
            audio_path: 원본 (읽기만 함)
            output_path: 결과 wav 경로 (원본과 다른 곳)
            method: "deepfilternet" | "noisereduce"
        """
        if method not in METHODS:
            raise ValueError(f"알 수 없는 잡음 제거 방식: {method}")
        if Path(output_path).resolve() == Path(audio_path).resolve():
            raise ValueError("원본 파일에 덮어쓸 수 없습니다")
        start = time.time()

        async with self._lock:  # 같은 모델 상태를 동시에 쓰지 않는다
            if method == "deepfilternet":
                await self.load()
                audio = await asyncio.to_thread(load_audio_mono, audio_path, DF_SAMPLE_RATE)
                enhanced = await asyncio.to_thread(self._run_deepfilternet, audio)
                sr, name, version, params = DF_SAMPLE_RATE, DF_PARAMS["model"], _version("deepfilternet"), dict(DF_PARAMS)
            else:
                sr = await asyncio.to_thread(self._native_rate, audio_path)
                audio = await asyncio.to_thread(load_audio_mono, audio_path, sr)
                enhanced = await asyncio.to_thread(self._run_noisereduce, audio, sr)
                name, version, params = "noisereduce", _version("noisereduce"), dict(NR_PARAMS)

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(sf.write, output_path, enhanced, sr, subtype="PCM_16")
        elapsed = time.time() - start
        duration = len(audio) / sr
        print(f"✅ Enhancement ({method}) {duration:.1f}s audio in {elapsed:.1f}s → {Path(output_path).name}")
        return EnhancementResult(
            enhanced_path=output_path, method=method, model_name=name, model_version=version, params=params,
            original_duration=duration, sample_rate=sr, processing_time=elapsed,
        )

    def _run_deepfilternet(self, audio: np.ndarray, chunk_s: Optional[float] = DF_CHUNK_S) -> np.ndarray:
        import torch
        from df.enhance import enhance

        def run(x: np.ndarray) -> np.ndarray:
            # 모노 [1, T] 그대로 넣는다 (채널마다 따로 처리하므로 스테레오로 복제할 필요 없음)
            out = enhance(self._model, self._df_state, torch.from_numpy(np.ascontiguousarray(x))[None],
                          atten_lim_db=DF_PARAMS["atten_lim_db"])
            return out[0].numpy()

        if chunk_s is None or len(audio) <= chunk_s * DF_SAMPLE_RATE:
            return np.clip(run(audio), -1.0, 1.0)
        step = int(chunk_s * DF_SAMPLE_RATE)
        ctx = int(DF_CONTEXT_S * DF_SAMPLE_RATE)
        out = np.empty_like(audio)
        for start in range(0, len(audio), step):
            end = min(start + step, len(audio))
            lo, hi = max(0, start - ctx), min(len(audio), end + ctx)
            piece = run(audio[lo:hi])
            out[start:end] = piece[start - lo: start - lo + (end - start)]
        return np.clip(out, -1.0, 1.0)

    @staticmethod
    def _run_noisereduce(audio: np.ndarray, sr: int) -> np.ndarray:
        import noisereduce as nr

        return np.clip(nr.reduce_noise(y=audio, sr=sr, **NR_PARAMS), -1.0, 1.0)

    @staticmethod
    def _native_rate(audio_path: str) -> int:
        from app.utils.audio import extract_metadata_ffmpeg

        try:
            return int(extract_metadata_ffmpeg(audio_path).get("sample_rate") or 16000)
        except Exception:
            return 16000

    def get_info(self) -> ModelInfo:
        return ModelInfo(
            name="enhancement-deepfilternet+noisereduce",
            version=f"df {_version('deepfilternet')}, nr {_version('noisereduce')}",
            loaded=self._loaded,
            device="cpu",
        )
