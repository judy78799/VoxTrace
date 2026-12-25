"""
Database Initialization

첫 실행 시 데이터베이스 테이블 자동 생성
"""

import asyncio
from pathlib import Path

from sqlalchemy import text

from app.db.base import engine, Base
from app.utils.audio import sha256_file
from app.db.models import (
    Project,
    AudioFile,
    ProjectMove,
    ProcessedAudio,
    Transcript,
    TranscriptSegment,
    TranscriptEdit,
    AddedUtterance,
    ReviewedGap,
    ReferenceText,
    SegmentErrorTag,
    AudioQualityAnalysis,
    EvaluationDataset,
    ExperimentConfig,
    Evaluation,
    ModelBenchmark,
)


# create_all()은 기존 테이블에 컬럼을 추가하지 않으므로, 나중에 추가된
# nullable 컬럼은 여기서 ALTER TABLE ADD COLUMN으로 보충한다 (기존 행은 NULL).
ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "transcripts": [
        ("initial_prompt", "TEXT"),    # 2026-12-14
        ("decode_options", "JSON"),    # 2026-12-14
        ("participants", "JSON"),      # 2026-12-19
        ("num_speakers", "INTEGER"),   # 2026-12-19
        ("speaker_names", "JSON"),     # 2026-12-19
        ("participants_ordered", "BOOLEAN"),  # 2026-12-25
    ],
    "transcript_segments": [
        ("words", "JSON"),             # 2026-12-15
        ("compression_ratio", "FLOAT"),  # 2026-12-15
        ("reviewed_at", "DATETIME"),   # 2026-12-17
        ("edited_speaker", "VARCHAR(50)"),  # 2026-12-19
    ],
    "reference_texts": [
        ("source_transcript_id", "VARCHAR(36)"),  # 2026-12-17
    ],
    "transcript_edits": [
        ("transcript_id", "VARCHAR(36)"),  # 2026-12-23
    ],
    "audio_files": [
        ("sha256", "VARCHAR(64)"),         # 2026-12-23
        ("sha256_source", "VARCHAR(10)"),  # 2026-12-23
    ],
}

# transcript_id 칸이 생기기 전 편집 기록을 대상 id로 되짚어 채운다. 정답 텍스트 교체 기록은
# 녹음 단위라 어느 전사에서 했는지 알 수 없어 비워 둔다 (지운 말도 원래 행이 없으면 비워 둔다)
BACKFILL_EDIT_TRANSCRIPT = """
UPDATE transcript_edits SET transcript_id = COALESCE(
    (SELECT s.transcript_id FROM transcript_segments s WHERE s.id = transcript_edits.segment_id),
    (SELECT u.transcript_id FROM added_utterances u WHERE u.id = transcript_edits.segment_id),
    (SELECT t.id FROM transcripts t WHERE t.id = transcript_edits.segment_id)
) WHERE transcript_id IS NULL AND edit_type != 'reference'
"""


def _backfill_audio_hashes(conn) -> int:
    """해시가 없는 녹음의 원본을 읽어 채운다 (원본은 읽기만 한다). 원본이 없는 녹음은 비워 둔다"""
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audio_files_sha256 ON audio_files (sha256)"))
    rows = conn.execute(text("SELECT id, original_path FROM audio_files WHERE sha256 IS NULL")).all()
    filled = 0
    for file_id, path in rows:
        if not Path(path).is_file():
            continue
        conn.execute(text("UPDATE audio_files SET sha256 = :h, sha256_source = 'backfill' WHERE id = :id"),
                     {"h": sha256_file(path), "id": file_id})
        filled += 1
    return filled


def _backfill_edit_transcripts(conn) -> int:
    # 예전 DB에는 create_all이 색인을 만들지 않으므로 직접 만든다 (새 DB에서는 이미 있음)
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_transcript_edits_transcript_id ON transcript_edits (transcript_id)"))
    return conn.execute(text(BACKFILL_EDIT_TRANSCRIPT)).rowcount


def _add_missing_columns(conn) -> list[str]:
    added = []
    for table, columns in ADDED_COLUMNS.items():
        existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
        if not existing:
            continue  # 테이블이 없으면 create_all이 새 스키마로 만든다
        for name, col_type in columns:
            if name not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}"))
                added.append(f"{table}.{name}")
    return added


async def init_db():
    """
    데이터베이스 준비 (기존 데이터 보존)

    Phase 1에서 정의한 모든 테이블 생성:
    - 기본 테이블: 7개
    - 평가 시스템: 4개
    총 11개 테이블

    주의: create_all()은 존재하지 않는 테이블만 생성하며,
         기존 테이블과 데이터는 절대 삭제하지 않습니다.
    """
    # 데이터 디렉토리 생성
    data_dir = Path("./data")
    db_dir = data_dir / "db"
    uploads_dir = data_dir / "uploads"
    processed_dir = data_dir / "processed"

    db_dir.mkdir(parents=True, exist_ok=True)
    uploads_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    print("📁 데이터 디렉토리 생성 완료")
    print(f"   - Database: {db_dir}")
    print(f"   - Uploads: {uploads_dir}")
    print(f"   - Processed: {processed_dir}")

    # 테이블 생성 (IF NOT EXISTS)
    async with engine.begin() as conn:
        # 존재하지 않는 테이블만 생성 (기존 데이터 보존)
        await conn.run_sync(Base.metadata.create_all)
        added = await conn.run_sync(_add_missing_columns)
        backfilled = await conn.run_sync(_backfill_edit_transcripts)
        hashed = await conn.run_sync(_backfill_audio_hashes)

    if added:
        print(f"🔧 컬럼 추가: {', '.join(added)}")
    if backfilled:
        print(f"🔧 편집 기록 {backfilled}건에 전사 id 채움")
    if hashed:
        print(f"🔧 녹음 {hashed}개의 원본 해시 계산")
    print("\n✅ 데이터베이스 준비 완료! (기존 데이터 보존됨)")
    print(f"   SQLite DB: {db_dir / 'voxtrace.db'}")
    print("\n확인된 테이블:")
    print("   기본 테이블:")
    print("   - projects")
    print("   - audio_files")
    print("   - processed_audio")
    print("   - transcripts")
    print("   - transcript_segments")
    print("   - transcript_edits")
    print("   - audio_quality_analysis (NEW)")
    print("\n   평가 시스템:")
    print("   - evaluation_datasets")
    print("   - experiment_configs")
    print("   - evaluations")
    print("   - model_benchmarks")


async def reset_db():
    """
    데이터베이스 초기화 (모든 테이블 삭제 후 재생성)

    ⚠️ 주의: 모든 데이터가 삭제됩니다!
    """
    print("⚠️  데이터베이스 리셋 중...")

    async with engine.begin() as conn:
        # 모든 테이블 삭제
        await conn.run_sync(Base.metadata.drop_all)
        print("   - 기존 테이블 삭제 완료")

        # 테이블 재생성
        await conn.run_sync(Base.metadata.create_all)
        print("   - 테이블 재생성 완료")

    print("✅ 데이터베이스 리셋 완료!")


if __name__ == "__main__":
    # 직접 실행 시 초기화
    print("VoxTrace Database Initialization")
    print("=" * 50)

    asyncio.run(init_db())
