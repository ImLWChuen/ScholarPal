"""Internal scheduled job tick endpoint for Vercel Schedules & external schedulers.

Replaces the long-running `backend/app/jobs/runner.py` daemon when deployed on
Vercel Serverless / Fluid Compute. Protected strictly by `CRON_SECRET` (full
access including crawls) or optional `LIGHTWEIGHT_CRON_SECRET` (restricted to
`run_crawler=false` maintenance/outbox ticks) via `Authorization: Bearer <secret>`
using constant-time byte comparison.

Vercel Hobby deployment notes:
- `vercel.json` schedules a once-daily MYT tick (`0 10 * * *` at 10:00 MYT, after
  all configured 02:00–09:00 MYT portal schedules) with `run_crawler=true`
  (Vercel Hobby supports up to 300s maxDuration with Fluid Compute).
- All work shares one overall runtime deadline (`SCHEDULER_TICK_BUDGET_SECONDS`,
  default 260s): Pass 1 flushes time-sensitive student emails before crawling,
  crawling receives only the remaining budget after reserving time for cleanup
  and Pass 2, and Pass 2 flushes post-crawl digests/alerts cleanly.
- An external scheduler (`.github/workflows/scheduler-tick.yml`) can safely call
  `POST /api/v1/internal/scheduler/tick?run_crawler=false` (using least-privilege
  `LIGHTWEIGHT_CRON_SECRET` when set) every 2 hours for timely reminders/retries.
"""

from __future__ import annotations

import hmac
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.jobs.scheduler import audit_freshness_job, trigger_crawler_sync_job
from app.services.email_notification_service import (
    enqueue_admin_crawl_digest,
    process_email_outbox_job,
)
from app.services.portal_registry import sync_portal_registry_to_db
from app.services.reassessment_service import reconcile_unreassessed_versions_job
from app.services.reminder_service import process_reminders_job

logger = logging.getLogger(__name__)

router = APIRouter()

_PASS1_WITH_CRAWL_MAX_SECONDS = 45.0
_POST_CRAWL_RESERVE_SECONDS = 35.0
_MIN_CRAWL_BUDGET_SECONDS = 15.0


def _resolve_cron_secret() -> str:
    return (os.getenv("CRON_SECRET") or settings.CRON_SECRET or "").strip()


def _resolve_lightweight_cron_secret() -> str:
    return (os.getenv("LIGHTWEIGHT_CRON_SECRET") or settings.LIGHTWEIGHT_CRON_SECRET or "").strip()


def _bearer_matches(auth_header: str, secret: str) -> bool:
    if not auth_header or not secret:
        return False
    expected_header = f"Bearer {secret}"
    return hmac.compare_digest(auth_header.encode("utf-8"), expected_header.encode("utf-8"))


def _verify_schedule_authorization(request: Request, *, run_crawler: bool) -> None:
    primary_secret = _resolve_cron_secret()
    lightweight_secret = _resolve_lightweight_cron_secret()
    if not primary_secret and not lightweight_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="CRON_SECRET is not configured for scheduled execution.",
        )

    auth_header = (request.headers.get("authorization") or "").strip()
    if _bearer_matches(auth_header, primary_secret):
        return
    if _bearer_matches(auth_header, lightweight_secret):
        if run_crawler:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Lightweight scheduler token is not authorized to invoke crawlers.",
            )
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized schedule invocation.",
    )


def _merge_email_summaries(
    first: dict[str, int],
    second: dict[str, int] | None,
) -> dict[str, int]:
    if not second:
        return dict(first)
    return {
        "emails_sent": int(first.get("emails_sent", 0)) + int(second.get("emails_sent", 0)),
        "emails_failed": int(first.get("emails_failed", 0)) + int(second.get("emails_failed", 0)),
        "emails_skipped": (
            int(first.get("emails_skipped", 0)) + int(second.get("emails_skipped", 0))
        ),
        "outbox_pending": int(second.get("outbox_pending", 0)),
    }


@router.post("/tick")
async def run_scheduled_tick(
    request: Request,
    run_crawler: bool = Query(
        default=False,
        description="Trigger due automated portal crawls via CRAWLER_URL after flushing emails.",
    ),
    run_outbox_only: bool = Query(
        default=False,
        description="Skip registry/freshness/reassessment/reminders/crawler and only flush outbox.",
    ),
) -> dict[str, Any]:
    """Execute one idempotent maintenance tick within a shared runtime deadline."""
    effective_run_crawler = run_crawler and not run_outbox_only
    _verify_schedule_authorization(request, run_crawler=effective_run_crawler)

    tick_started_at = datetime.now(UTC)
    invocation_deadline = tick_started_at + timedelta(
        seconds=float(settings.SCHEDULER_TICK_BUDGET_SECONDS)
    )
    execution_id = request.headers.get("x-vercel-schedule-execution-id")
    schedule_name = request.headers.get("x-vercel-schedule-name")
    logger.info(
        "Running scheduled tick (schedule=%s execution_id=%s run_crawler=%s run_outbox_only=%s)",
        schedule_name or "manual",
        execution_id or "none",
        effective_run_crawler,
        run_outbox_only,
    )

    errors: list[str] = []
    registry_sync: dict[str, int] | None = None
    freshness_ok = True
    reassessment_ok = True
    reminders_ok = True
    crawled_sources: list[str] = []

    if not run_outbox_only:
        try:
            async with AsyncSessionLocal() as db:
                registry_sync = await sync_portal_registry_to_db(db)
        except Exception as exc:
            logger.exception("Scheduled portal registry sync failed")
            errors.append(f"registry_sync: {type(exc).__name__}")

        try:
            await audit_freshness_job()
        except Exception as exc:
            freshness_ok = False
            logger.exception("Scheduled freshness audit failed")
            errors.append(f"freshness: {type(exc).__name__}")

        try:
            await reconcile_unreassessed_versions_job()
        except Exception as exc:
            reassessment_ok = False
            logger.exception("Scheduled reassessment reconciliation failed")
            errors.append(f"reassessment: {type(exc).__name__}")

        try:
            await process_reminders_job()
        except Exception as exc:
            reminders_ok = False
            logger.exception("Scheduled reminder processing failed")
            errors.append(f"reminders: {type(exc).__name__}")

    # Pass 1: Flush time-sensitive student/reminder/reassessment/security emails BEFORE crawling
    pass1_deadline = (
        min(
            invocation_deadline,
            datetime.now(UTC) + timedelta(seconds=_PASS1_WITH_CRAWL_MAX_SECONDS),
        )
        if effective_run_crawler
        else invocation_deadline
    )
    pass1_summary = {
        "emails_sent": 0,
        "emails_failed": 0,
        "emails_skipped": 0,
        "outbox_pending": 0,
    }
    try:
        pass1_summary = await process_email_outbox_job(
            session_factory=AsyncSessionLocal,
            deadline=pass1_deadline,
        )
    except Exception as exc:
        logger.exception("Scheduled email outbox pass 1 failed")
        errors.append(f"email_outbox: {type(exc).__name__}")

    pass2_summary: dict[str, int] | None = None
    if effective_run_crawler:
        crawl_budget = (
            invocation_deadline - datetime.now(UTC)
        ).total_seconds() - _POST_CRAWL_RESERVE_SECONDS
        if crawl_budget < _MIN_CRAWL_BUDGET_SECONDS:
            logger.warning(
                "Skipping scheduled crawl: only %.1fs remaining before post-crawl reserve.",
                crawl_budget,
            )
            errors.append("crawler: insufficient_runtime_budget")
        else:
            effective_crawl_timeout = min(
                float(settings.CRAWLER_REQUEST_TIMEOUT_SECONDS),
                crawl_budget,
            )
            try:
                crawled_sources = await trigger_crawler_sync_job(
                    crawl_timeout_seconds=effective_crawl_timeout
                )
                if crawled_sources:
                    batch_id = execution_id or f"tick_{tick_started_at.strftime('%Y%m%d%H')}"
                    try:
                        async with AsyncSessionLocal() as db:
                            await enqueue_admin_crawl_digest(
                                db,
                                run_batch_id=batch_id,
                                crawled_source_ids=crawled_sources,
                                since=tick_started_at,
                                trigger_label="Scheduled crawler sync",
                            )
                    except Exception as exc:
                        logger.exception("Scheduled admin crawl digest enqueue failed")
                        errors.append(f"crawl_digest: {type(exc).__name__}")
            except Exception as exc:
                logger.exception("Scheduled crawler sync failed")
                errors.append(f"crawler: {type(exc).__name__}")

        # Pass 2: Flush any admin crawl digest / source health alerts within remaining budget
        try:
            pass2_summary = await process_email_outbox_job(
                session_factory=AsyncSessionLocal,
                deadline=invocation_deadline,
            )
        except Exception as exc:
            logger.exception("Scheduled email outbox pass 2 failed")
            errors.append(f"email_outbox_post_crawl: {type(exc).__name__}")

    email_summary = _merge_email_summaries(pass1_summary, pass2_summary)
    if email_summary["emails_failed"] > 0:
        errors.append(f"email_outbox: {email_summary['emails_failed']} terminal failure(s)")

    return {
        "status": "ok" if not errors else "partial_error",
        "execution_id": execution_id,
        "schedule_name": schedule_name,
        "registry_sync": registry_sync,
        "freshness_ok": freshness_ok,
        "reassessment_ok": reassessment_ok,
        "reminders_ok": reminders_ok,
        "run_crawler": effective_run_crawler,
        "run_outbox_only": run_outbox_only,
        "crawled_sources": crawled_sources,
        **email_summary,
        "errors": errors,
    }
