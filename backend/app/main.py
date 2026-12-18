"""
VoxTrace Backend - Main Application Entry Point

Low-quality Audio Robust Speech Recognition System
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import analysis, audio, projects, transcripts, library
from app.core.config import settings
from app.db.init_db import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    애플리케이션 생명주기 관리

    시작 시: 데이터베이스 초기화
    종료 시: 정리 작업
    """
    # Startup
    print("🚀 VoxTrace Backend Starting...")
    await init_db()
    print("✅ Database ready")

    yield

    # Shutdown
    print("👋 VoxTrace Backend Shutting down...")


app = FastAPI(
    title="VoxTrace API",
    description="Local-first Speech Recognition & Audio Enhancement System",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS middleware for frontend communication
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(audio.router, prefix="/api/audio", tags=["audio"])
app.include_router(projects.router, prefix="/api/projects", tags=["projects"])
app.include_router(transcripts.router, prefix="/api/transcripts", tags=["transcripts"])
app.include_router(library.router, prefix="/api/transcripts", tags=["transcripts"])
app.include_router(analysis.router, prefix="/api/analysis", tags=["analysis"])


@app.get("/")
async def root():
    """Health check endpoint"""
    return {
        "status": "ok",
        "service": "VoxTrace API",
        "version": "0.1.0",
    }


@app.get("/api/health")
async def health():
    """Detailed health check"""
    from app.api import audio as audio_api

    def state(model) -> str:
        return "loaded" if getattr(model, "_loaded", False) else "not_loaded"

    return {
        "status": "healthy",
        "models": {
            "asr": state(audio_api.asr_model),
            "asr_name": audio_api.asr_model.model_name,
            "diarization": state(audio_api.diarization_model),
            "vad": state(audio_api.vad_model),
            "enhancement": state(audio_api.enhancement_model),
        },
    }
