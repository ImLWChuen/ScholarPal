from __future__ import annotations

from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db

router = APIRouter()

_DB_HEALTH_ERRORS: tuple[type[BaseException], ...] = (
    SQLAlchemyError,
    OSError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
)


@router.get("/health", tags=["Health"])
async def health_check() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/db", tags=["Health"])
async def database_health_check(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Verify active connectivity to the configured centralized database."""
    try:
        await db.execute(text("SELECT 1"))
        bind = db.get_bind()
        dialect = bind.dialect.name if bind is not None else "unknown"
        return {"status": "ok", "database": "connected", "dialect": dialect}
    except _DB_HEALTH_ERRORS as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection failed.",
        ) from exc
