"""
Project Management API

프로젝트는 같은 사건·같은 사람들의 녹음 묶음이다. 검수 중 후보 제안(배운 단어, 프로젝트 단어)이
프로젝트 안에서만 공유된다 (docs/2026-12-19-transcript-suggestions-design.md).

- 녹음을 옮겨도 audio_files는 고치지 않고 project_moves에 기록을 추가한다
- 기본 프로젝트는 이름 바꾸기·삭제 불가. 녹음이 남은 프로젝트는 삭제 불가
"""

import uuid
from collections import Counter
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import AudioFile, Project, ProjectMove
from app.db.projects import DEFAULT_PROJECT_NAME, current_project_ids, get_or_create_default_project
from app.schemas.project import ProjectCreate, ProjectMoveResponse, ProjectResponse, ProjectUpdate

router = APIRouter()


def _response(project: Project, file_count: int) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        name=project.name,
        description=project.description,
        created_at=project.created_at,
        updated_at=project.updated_at,
        file_count=file_count,
        is_default=project.name == DEFAULT_PROJECT_NAME,
    )


async def _get(db: AsyncSession, project_id: str) -> Project:
    project = await db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="프로젝트를 찾을 수 없습니다")
    return project


async def _check_name(db: AsyncSession, name: str, exclude_id: str | None = None) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="프로젝트 이름을 입력해 주세요")
    if name == DEFAULT_PROJECT_NAME:
        raise HTTPException(status_code=409, detail="기본 프로젝트와 같은 이름은 쓸 수 없습니다")
    query = select(Project.id).where(func.lower(Project.name) == name.lower())
    if exclude_id:
        query = query.where(Project.id != exclude_id)
    if (await db.execute(query)).first():
        raise HTTPException(status_code=409, detail=f"같은 이름의 프로젝트가 있습니다: {name}")
    return name


async def _counts(db: AsyncSession) -> Counter:
    return Counter((await current_project_ids(db)).values())


@router.get("/", response_model=list[ProjectResponse])
async def list_projects(db: AsyncSession = Depends(get_db)):
    """프로젝트 목록. 기본 프로젝트가 맨 앞, 나머지는 만든 순서"""
    await get_or_create_default_project(db)
    projects = (await db.execute(select(Project).order_by(Project.created_at))).scalars().all()
    counts = await _counts(db)
    out = [_response(p, counts.get(p.id, 0)) for p in projects]
    return sorted(out, key=lambda p: not p.is_default)


@router.post("/", response_model=ProjectResponse, status_code=201)
async def create_project(body: ProjectCreate, db: AsyncSession = Depends(get_db)):
    name = await _check_name(db, body.name)
    now = datetime.now()
    project = Project(id=str(uuid.uuid4()), name=name, description=body.description,
                      created_at=now, updated_at=now)
    db.add(project)
    await db.commit()
    return _response(project, 0)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(project_id: str, db: AsyncSession = Depends(get_db)):
    project = await _get(db, project_id)
    return _response(project, (await _counts(db)).get(project.id, 0))


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(project_id: str, body: ProjectUpdate, db: AsyncSession = Depends(get_db)):
    project = await _get(db, project_id)
    if body.name is not None and body.name.strip() != project.name:
        if project.name == DEFAULT_PROJECT_NAME:
            raise HTTPException(status_code=409, detail="기본 프로젝트 이름은 바꿀 수 없습니다")
        project.name = await _check_name(db, body.name, exclude_id=project.id)
    if body.description is not None:
        project.description = body.description.strip() or None
    project.updated_at = datetime.now()
    await db.commit()
    return _response(project, (await _counts(db)).get(project.id, 0))


@router.delete("/{project_id}")
async def delete_project(project_id: str, db: AsyncSession = Depends(get_db)):
    """빈 프로젝트만 지운다. 녹음을 옮긴 기록(project_moves)은 남는다"""
    project = await _get(db, project_id)
    if project.name == DEFAULT_PROJECT_NAME:
        raise HTTPException(status_code=409, detail="기본 프로젝트는 지울 수 없습니다")
    count = (await _counts(db)).get(project.id, 0)
    if count:
        raise HTTPException(status_code=409, detail=f"녹음 {count}개가 남아 있어 지울 수 없습니다. 먼저 다른 프로젝트로 옮겨 주세요")
    await db.delete(project)
    await db.commit()
    return {"status": "deleted", "project_id": project_id}


@router.put("/{project_id}/files/{file_id}", response_model=ProjectMoveResponse)
async def move_file(project_id: str, file_id: str, db: AsyncSession = Depends(get_db)):
    """녹음을 이 프로젝트로 옮긴다 (audio_files는 그대로, project_moves에 기록 추가)"""
    project = await _get(db, project_id)
    if not await db.get(AudioFile, file_id):
        raise HTTPException(status_code=404, detail="녹음을 찾을 수 없습니다")
    current = (await current_project_ids(db, [file_id]))[file_id]
    moved = current != project.id
    if moved:
        db.add(ProjectMove(id=str(uuid.uuid4()), audio_file_id=file_id, from_project_id=current,
                           to_project_id=project.id, moved_at=datetime.now()))
        project.updated_at = datetime.now()
        await db.commit()
    return ProjectMoveResponse(file_id=file_id, from_project_id=current, project_id=project.id, moved=moved)
