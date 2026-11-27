import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import app.core.models_registry
from app.core.config import settings
from app.core.database import ensure_roadmap_exam_schema
from app.modules.admin import admin_router
from app.modules.analytics.router import router as analytics_router
from app.modules.analytics.service import DailyQuotaExceededError
from app.modules.auth import auth_router
from app.modules.chat import chat_router
from app.modules.documents import documents_router, ingestion_service, subjects_router
from app.modules.flashcards import flashcards_router
from app.modules.quizzes import quizzes_router
from app.modules.roadmaps import roadmaps_router
from app.modules.study_sessions import study_sessions_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure Roadmap Exam & Remediation schema columns exist
    try:
        await ensure_roadmap_exam_schema()
    except Exception:
        logger.exception("Failed to ensure roadmap exam schema on startup")

    # Startup: recover any interrupted document ingestion tasks
    try:
        recovered = await ingestion_service.recover_interrupted_documents()
        if recovered:
            logger.info(
                "Successfully triggered recovery for %d interrupted document(s): %s",
                len(recovered),
                recovered,
            )
    except Exception:
        logger.exception("Failed to recover interrupted documents on startup")
    yield
    # Shutdown


app = FastAPI(
    title="AI Learning Platform API",
    version="0.1.0",
    description="Backend Modular Monolith for AI Learning Platform",
    debug=settings.DEBUG,
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
app.include_router(auth_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(admin_router, prefix="/api/v1")
app.include_router(subjects_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(chat_router, prefix="/api/v1")
app.include_router(roadmaps_router, prefix="/api/v1")
app.include_router(study_sessions_router, prefix="/api/v1")
app.include_router(quizzes_router, prefix="/api/v1")
app.include_router(flashcards_router, prefix="/api/v1")


@app.exception_handler(DailyQuotaExceededError)
async def daily_quota_exceeded_handler(
    _request: Request, exc: DailyQuotaExceededError
) -> JSONResponse:
    return JSONResponse(status_code=429, content={"detail": str(exc)})


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "ok",
        "env": settings.APP_ENV,
        "database_configured": bool(settings.DATABASE_URL),
        "qdrant_url": settings.QDRANT_URL,
        "redis_url": settings.REDIS_URL,
    }


@app.get("/", tags=["Root"])
async def root():
    return {"message": "Welcome to AI Learning Platform API"}
