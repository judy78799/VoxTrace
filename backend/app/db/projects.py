"""
프로젝트 소속 계산

audio_files.project_id는 업로드한 프로젝트로 고정되고(불변),
옮긴 기록은 project_moves에 추가만 한다. 녹음의 현재 프로젝트는 여기서 계산한다.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AudioFile, Project, ProjectMove

DEFAULT_PROJECT_NAME = "Default Project"


async def get_or_create_default_project(db: AsyncSession) -> str:
    """기본 프로젝트 id (없으면 만든다). 프로젝트를 고르지 않고 올린 녹음이 들어간다"""
    project = (await db.execute(
        select(Project).where(Project.name == DEFAULT_PROJECT_NAME)
    )).scalar_one_or_none()
    if not project:
        project = Project(
            id=str(uuid.uuid4()),
            name=DEFAULT_PROJECT_NAME,
            description="자동 생성된 기본 프로젝트",
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        db.add(project)
        await db.commit()
        await db.refresh(project)
    return project.id


async def current_project_ids(db: AsyncSession, file_ids: Optional[list[str]] = None) -> dict[str, str]:
    """녹음 id → 현재 프로젝트 id (가장 최근에 옮긴 곳, 옮긴 적 없으면 업로드한 곳)"""
    files = select(AudioFile.id, AudioFile.project_id)
    if file_ids is not None:
        files = files.where(AudioFile.id.in_(file_ids))
    current = {fid: pid for fid, pid in (await db.execute(files)).all()}

    latest = (
        select(ProjectMove.audio_file_id, func.max(ProjectMove.moved_at).label("at"))
        .group_by(ProjectMove.audio_file_id)
        .subquery()
    )
    moves = select(ProjectMove.audio_file_id, ProjectMove.to_project_id).join(
        latest,
        (ProjectMove.audio_file_id == latest.c.audio_file_id) & (ProjectMove.moved_at == latest.c.at),
    )
    for fid, to_pid in (await db.execute(moves)).all():
        if fid in current:
            current[fid] = to_pid
    return current
