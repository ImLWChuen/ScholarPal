"""Internal scheduled job tick endpoint for Vercel Schedules.

Replaces the long-running `backend/app/jobs/runner.py` daemon when deployed on
Vercel Serverless / Fluid Compute. Protected strictly by `CRON_SECRET` via
`Authorization: Bearer <CRON_SECRET>` using constant-time byte comparison.
"""

from __future__ import annotations

import hmac
import logging
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.jobs.scheduler import audit_freshness_job, trigger_crawler_sync_job
from app.services.portal_registry import sync_portal_registry_to_db
from app.services.reassessment_service import reconcile_unreassessed_versions_job
from app.services.reminder_service import process_reminders_job

logger = logging.getLogger(__name__)

router = APIRouter()


def _resolve_cron_secret() -> str:
    return (os.getenv("CRON_SECRET") or settings.CRON_SECRET or "").strip()


def _verify_schedule_authorization(request: Request) -> None:
    expected = _resolve_cron_secret()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="CRON_SECRET is not configured for scheduled execution.",
        )

    auth_header = (request.headers.get("authorization") or "").strip()
    expected_header = f"Bearer {expected}"
    if not auth_header or not hmac.compare_digest(
        auth_header.encode("utf-8"), expected_header.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized schedule invocation.",
        )


@router.post("/tick")
async def run_scheduled_tick(
    request: Request,
    run_crawler: bool = Query(
        default=False,
        description="Also sync registry and trigger due automated portal crawls via CRAWLER_URL.",
    ),
) -> dict[str, Any]:
    """Execute one idempotent maintenance tick (freshness, reassessments, reminders, crawl)."""
    _verify_schedule_authorization(request)

    execution_id = request.headers.get("x-vercel-schedule-execution-id")
    schedule_name = request.headers.get("x-vercel-schedule-name")
    logger.info(
        "Running scheduled tick (schedule=%s execution_id=%s run_crawler=%s)",
        schedule_name or "manual",
        execution_id or "none",
        run_crawler,
    )

    errors: list[str] = []

    registry_sync: dict[str, int] | None = None
    try:
        async with AsyncSessionLocal() as db:
            registry_sync = await sync_portal_registry_to_db(db)
    except Exception as exc:
        logger.exception("Scheduled portal registry sync failed")
        errors.append(f"registry_sync: {type(exc).__name__}")

    try:
        await audit_freshness_job()
        freshness_ok = True
    except Exception as exc:
        freshness_ok = False
        logger.exception("Scheduled freshness audit failed")
        errors.append(f"freshness: {type(exc).__name__}")

    try:
        await reconcile_unreassessed_versions_job()
        reassessment_ok = True
    except Exception as exc:
        reassessment_ok = False
        logger.exception("Scheduled reassessment reconciliation failed")
        errors.append(f"reassessment: {type(exc).__name__}")

    try:
        await process_reminders_job()
        reminders_ok = True
    except Exception as exc:
        reminders_ok = False
        logger.exception("Scheduled reminder processing failed")
        errors.append(f"reminders: {type(exc).__name__}")

    crawled_sources: list[str] = []
    if run_crawler:
        try:
            crawled_sources = await trigger_crawler_sync_job()
        except Exception as exc:
            logger.exception("Scheduled crawler sync failed")
            errors.append(f"crawler: {type(exc).__name__}")

    return {
        "status": "ok" if not errors else "partial_error",
        "execution_id": execution_id,
        "schedule_name": schedule_name,
        "registry_sync": registry_sync,
        "freshness_ok": freshness_ok,
        "reassessment_ok": reassessment_ok,
        "reminders_ok": reminders_ok,
        "run_crawler": run_crawler,
        "crawled_sources": crawled_sources,
        "errors": errors,
    }
