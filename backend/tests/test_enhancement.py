"""잡음 제거: 엔진을 몰래 바꾸지 않고, 엔진·파라미터를 기록하고, 그 전사가 쓴 파일을 정확히 찾는다"""

from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import audio as audio_api
from app.db.base import Base
from app.db.models import AudioFile, ProcessedAudio, Transcript
from app.models.enhancement import EnhancementResult


def test_compat_makes_deepfilternet_importable():
    from app.models._deepfilternet_compat import install

    install()
    import df.io  # noqa: F401  (torchaudio 2.9+에서 torchaudio.backend가 없어 실패하던 import)


def make_transcript(**kw):
    return Transcript(id="t", audio_file_id="f", model_name="m", model_version="v", language="ko",
                      processing_time=1.0, created_at=datetime(2026, 12, 19), **kw)


@pytest.mark.asyncio
async def test_failure_is_recorded_not_replaced(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(audio_api.settings, "PROCESSED_DIR", str(tmp_path / "processed"))
    audio = AudioFile(id="f", project_id="p", filename="a.wav", original_path=str(tmp_path / "a.wav"),
                      duration=1.0, format="wav", size_bytes=1)

    calls = []

    async def broken(path, out, method):
        calls.append(method)
        raise RuntimeError("model missing")

    monkeypatch.setattr(audio_api.enhancement_model, "enhance_audio", broken)
    async with maker() as db:
        result, record = await audio_api.run_enhancement(db, audio, "deepfilternet")
    assert result is None and calls == ["deepfilternet"]  # noisereduce로 다시 시도하지 않음
    assert record == {"method": "deepfilternet", "error": "RuntimeError: model missing"}

    async def ok(path, out, method):
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"RIFF")
        return EnhancementResult(enhanced_path=out, method=method, model_name="noisereduce", model_version="3.0.3",
                                 params={"stationary": True}, sample_rate=48000, processing_time=1.234)

    monkeypatch.setattr(audio_api.enhancement_model, "enhance_audio", ok)
    async with maker() as db:
        result, record = await audio_api.run_enhancement(db, audio, "noisereduce")
        await db.commit()
        row = (await db.execute(select(ProcessedAudio))).scalar_one()
    assert record["file"] == "f_enhanced_nr.wav" and record["method"] == "noisereduce"
    assert record["processed_audio_id"] == row.id and row.model_version == "3.0.3"
    assert row.parameters["method"] == "noisereduce" and row.process_type == "noise_reduction"

    # 이 전사가 쓴 파일을 정확히 찾는다 (더 최근 다른 엔진 파일이 있어도)
    (tmp_path / "processed" / "f_enhanced_df.wav").write_bytes(b"RIFF")
    t = make_transcript(enhancement_enabled=True, decode_options={"enhancement": record})
    assert audio_api.enhanced_audio_for(t, audio).name == "f_enhanced_nr.wav"
    info = audio_api.enhancement_info(t)
    assert info.recorded and info.method == "noisereduce" and info.version == "3.0.3" and info.error is None

    failed = make_transcript(enhancement_enabled=True, decode_options={"enhancement": {"method": "deepfilternet", "error": "x"}})
    assert audio_api.enhanced_audio_for(failed, audio) is None
    assert audio_api.enhancement_info(failed).error == "x"
    old = make_transcript(enhancement_enabled=True, decode_options=None)
    assert not audio_api.enhancement_info(old).recorded
    off = make_transcript(enhancement_enabled=False, decode_options={})
    assert audio_api.enhanced_audio_for(off, audio) is None and not audio_api.enhancement_info(off).requested
    await engine.dispose()


def test_default_engine_is_noisereduce():
    # DeepFilterNet은 전처리 비교 실험(2026-12-19)에서 CER을 29~60%p 올려 기본값에서 뺐다
    from app.schemas.audio import TranscriptionRequest

    assert TranscriptionRequest(file_id="f").enhancement_method == "noisereduce"
