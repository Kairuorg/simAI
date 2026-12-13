"""Liveness and readiness probes. They expose no configuration or version details."""

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from simai.api.deps import DbDep

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def readiness(db: DbDep) -> dict[str, str]:
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail={"error": "not_ready", "message": "Database unavailable"}
        ) from exc
    return {"status": "ready"}
