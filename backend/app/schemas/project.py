"""
Project Management Schemas
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ProjectCreate(BaseModel):
    """Create new project"""

    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None


class ProjectResponse(BaseModel):
    """Project information"""

    id: str
    name: str
    description: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    file_count: int = 0  # 지금 이 프로젝트에 있는 녹음 수 (옮긴 것 반영)
    is_default: bool = False  # 프로젝트를 고르지 않고 올린 녹음이 들어가는 곳. 이름 바꾸기·삭제 불가


class ProjectUpdate(BaseModel):
    """Update project"""

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None


class ProjectMoveResponse(BaseModel):
    """녹음을 옮긴 결과"""

    file_id: str
    from_project_id: str
    project_id: str
    moved: bool  # False = 이미 그 프로젝트에 있어 기록하지 않음
