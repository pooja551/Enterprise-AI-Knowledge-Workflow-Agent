import logging
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database.session import get_session_factory
from app.schemas.common import HealthResponse

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


def _database_available() -> bool:
    try:
        with get_session_factory()() as session:
            session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.warning(
            "database_readiness_probe_failed",
            extra={
                "event": "database_probe_failed",
                "exception_type": type(exc).__name__,
            },
        )
        return False
    return True


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(
        status="healthy",
        service="Enterprise AI Knowledge & Workflow Agent",
        timestamp=datetime.now(UTC),
    )


@router.get("/ready", response_model=HealthResponse)
async def readiness() -> HealthResponse:
    if not _database_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "not_ready",
                "database": "unavailable",
            },
        )
    return HealthResponse(
        status="ready",
        service="Enterprise AI Knowledge & Workflow Agent",
        timestamp=datetime.now(UTC),
        database="healthy",
    )
