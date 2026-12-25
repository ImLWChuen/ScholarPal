"""
Scheduled jobs and background change orchestration.
Includes crawler synchronization, MYT-aligned cron evaluation, single-run DB locking,
manual single-source crawl execution, and freshness audits.
Note: In accordance with Non-negotiable Rule 4, failed retrieval retains the last known record
and flags uncertain freshness; it NEVER marks a scholarship closed.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import sys
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.domain.scholarship_discovery.models import Source
from app.domain.scholarship_discovery.schemas import (
    AdminCrawlRunStatusRead,
    RetrievalIngestRequest,
    RetrievalStatus,
)
from app.domain.shared_enums import CrawlMode, CrawlOutcome
from app.repositories.retrieval_repository import (
    _to_utc,
    classify_retrieval_outcome,
    retrieval_repository,
)
from app.services.ingestion import ingestion_service

logger = logging.getLogger(__name__)

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")
DEFAULT_SOURCE_LOCK_LEASE_SECONDS = 900

_CRON_ALIASES: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_in_flight_sources: set[str] = set()
_in_flight_lock = asyncio.Lock()
_crawl_runs: dict[str, AdminCrawlRunStatusRead] = {}
_crawl_tasks: dict[str, asyncio.Task[None]] = {}


class CrawlAlreadyRunningError(RuntimeError):
    """Raised when a crawl lock is already held for the requested source."""


class CrawlNotAllowedError(ValueError):
    """Raised when a source cannot be crawled automatically (e.g., manual_import_only)."""


@dataclass(frozen=True)
class CrawlLaunchResult:
    """Outcome from launching a Scrapy spider run for a single Source."""

    exit_code: int
    error: str | None = None


SpiderLauncher = Callable[[Source], Awaitable[CrawlLaunchResult]]


def _parse_cron_field(
    expr: str, minimum: int, maximum: int, *, allow_seven_as_zero: bool = False
) -> set[int]:
    """Parse a single 5-field cron component into matching integer values."""
    values: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty cron segment in '{expr}'")

        if "/" in part:
            base_expr, step_str = part.split("/", 1)
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Invalid cron step '{step}' in '{expr}'")
        else:
            base_expr = part
            step = 1

        if base_expr == "*":
            start, end = minimum, maximum
        elif "-" in base_expr:
            start_str, end_str = base_expr.split("-", 1)
            start, end = int(start_str), int(end_str)
        else:
            start = end = int(base_expr)

        if start < minimum or end > maximum or start > end:
            raise ValueError(f"Cron value out of range [{minimum}, {maximum}] in '{expr}'")

        for val in range(start, end + 1, step):
            values.add(0 if (allow_seven_as_zero and val == 7) else val)

    return values


def _parse_cron_expression(
    schedule: str,
) -> tuple[set[int], set[int], set[int], set[int], set[int], bool, bool]:
    """Return parsed (minutes, hours, doms, months, dows, dom_wildcard, dow_wildcard)."""
    normalized = _CRON_ALIASES.get(schedule.strip().lower(), schedule.strip())
    fields = normalized.split()
    if len(fields) != 5:
        raise ValueError(f"Expected 5-field cron expression, got '{schedule}'")

    min_f, hour_f, dom_f, month_f, dow_f = fields
    minutes = _parse_cron_field(min_f, 0, 59)
    hours = _parse_cron_field(hour_f, 0, 23)
    doms = _parse_cron_field(dom_f, 1, 31)
    months = _parse_cron_field(month_f, 1, 12)
    dows = _parse_cron_field(dow_f, 0, 7, allow_seven_as_zero=True)
    return minutes, hours, doms, months, dows, dom_f.strip() == "*", dow_f.strip() == "*"


def validate_cron_expression(schedule: str) -> str:
    """Validate a 5-field cron expression (or standard alias) and return stripped string."""
    cleaned = (schedule or "").strip()
    _parse_cron_expression(cleaned)
    return cleaned


def _day_matches(
    dt: datetime,
    doms: set[int],
    months: set[int],
    dows: set[int],
    dom_wildcard: bool,
    dow_wildcard: bool,
) -> bool:
    if dt.month not in months:
        return False
    # Python weekday(): Monday=0..Sunday=6 -> cron: Sunday=0, Monday=1..Saturday=6
    cron_dow = (dt.weekday() + 1) % 7
    dom_match = dt.day in doms
    dow_match = cron_dow in dows
    if not dom_wildcard and not dow_wildcard:
        return dom_match or dow_match
    return dom_match and dow_match


def latest_scheduled_slot(
    schedule: str, now: datetime, *, max_lookback_days: int = 366
) -> datetime | None:
    """
    Find the most recent minute <= `now` matching the 5-field cron schedule evaluated
    in Malaysia Time (`Asia/Kuala_Lumpur`, UTC+8), returning the matched instant in UTC.
    """
    minutes, hours, doms, months, dows, dom_wildcard, dow_wildcard = _parse_cron_expression(
        schedule
    )
    now_myt = _to_utc(now).astimezone(MYT_ZONE)
    cursor = now_myt.replace(second=0, microsecond=0)
    earliest = cursor - timedelta(days=max_lookback_days)

    sorted_hours = sorted(hours, reverse=True)
    sorted_minutes = sorted(minutes, reverse=True)

    while cursor >= earliest:
        if not _day_matches(cursor, doms, months, dows, dom_wildcard, dow_wildcard):
            cursor = (cursor - timedelta(days=1)).replace(hour=23, minute=59)
            continue

        for hr in sorted_hours:
            if hr > cursor.hour:
                continue
            max_min = cursor.minute if hr == cursor.hour else 59
            for mn in sorted_minutes:
                if mn <= max_min:
                    matched_myt = cursor.replace(hour=hr, minute=mn)
                    return matched_myt.astimezone(UTC)

        cursor = (cursor - timedelta(days=1)).replace(hour=23, minute=59)

    return None


def is_source_due(source: Source, now: datetime | None = None) -> bool:
    """
    Determine whether an active automated Source is due to crawl at `now` (evaluated in MYT).
    Pure due-time decision separated from the runner heartbeat.
    """
    if not source.is_active:
        return False
    if (
        getattr(source, "crawl_mode", CrawlMode.AUTOMATED.value)
        == CrawlMode.MANUAL_IMPORT_ONLY.value
    ):
        return False

    current_time = now or datetime.now(UTC)
    now_utc = _to_utc(current_time)

    if source.last_retrieved_at is None:
        return True

    last_utc = _to_utc(source.last_retrieved_at)
    if last_utc >= now_utc:
        return False

    try:
        latest_slot = latest_scheduled_slot(source.schedule, now_utc)
    except ValueError as exc:
        logger.warning(f"Invalid cron schedule '{source.schedule}' for source {source.id}: {exc}")
        return False

    if latest_slot is None:
        return False

    return last_utc < latest_slot


def stale_verification_cutoff(
    schedule: str,
    now: datetime,
    *,
    missed_slots: int = 2,
) -> datetime | None:
    """
    Return the cutoff slot before which a scholarship has missed at least
    `missed_slots` scheduled runs in MYT (returned in UTC).
    """
    if missed_slots < 1:
        return None

    cursor = _to_utc(now)
    cutoff: datetime | None = None
    try:
        for _ in range(missed_slots):
            slot = latest_scheduled_slot(schedule, cursor)
            if slot is None:
                return None
            cutoff = slot
            cursor = slot - timedelta(minutes=1)
    except ValueError as exc:
        logger.warning(f"Invalid cron schedule '{schedule}' during freshness audit: {exc}")
        return None
    return cutoff


def discover_registered_spiders(crawler_dir: Path | None = None) -> set[str] | None:
    """
    Inspect the crawler spiders package via AST to list available spider names.
    Returns None if the spiders directory does not exist.
    """
    base_dir = crawler_dir or Path(settings.CRAWLER_WORKDIR)
    spiders_dir = base_dir / "crawler" / "spiders"
    if not spiders_dir.is_dir():
        return None

    spider_names: set[str] = set()
    for py_file in spiders_dir.glob("*.py"):
        if py_file.name.startswith("__"):
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and stmt.targets[0].id == "name"
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    spider_names.add(stmt.value.value)
    return spider_names


def build_scrapy_argv(source: Source, *, allowed_spiders: set[str] | None = None) -> list[str]:
    """
    Build a safe structured argv list for Scrapy (`shell=False`, never string-interpolated).
    Validates spider_name against discovered spiders when available.
    """
    config: dict[str, Any] = source.config or {}
    spider_name = str(source.spider_name or config.get("spider_name") or "").strip()
    if not spider_name:
        raise CrawlNotAllowedError(f"Missing spider_name for source '{source.id}'.")
    if allowed_spiders is not None and spider_name not in allowed_spiders:
        raise CrawlNotAllowedError(
            f"Spider '{spider_name}' is not in the registered spider allowlist."
        )

    cmd = [
        sys.executable,
        "-m",
        "scrapy",
        "crawl",
        spider_name,
        "-a",
        f"source_id={source.id}",
    ]
    seed_urls = source.seed_urls or []
    listing_url = (seed_urls[0] if seed_urls else None) or config.get("listing_url")
    if listing_url:
        cmd.extend(["-a", f"listing_url={listing_url}"])
    portal_key = source.portal_key or config.get("portal_key")
    if portal_key and spider_name == "generic_malaysia":
        cmd.extend(["-a", f"portal_key={portal_key}"])
    return cmd


def _resolve_crawler_service_url() -> str | None:
    """Resolve Vercel-injected `CRAWLER_URL` service binding at runtime (never build time)."""
    raw = os.getenv("CRAWLER_URL") or settings.CRAWLER_URL or ""
    cleaned = raw.strip()
    return cleaned or None


async def _ingest_remote_retrieval_item(
    raw_item: Any,
    source_id: str,
) -> tuple[bool, str | None]:
    """Validate and persist one remote crawler retrieval via `ingest_and_process_retrieval`."""
    if not isinstance(raw_item, dict):
        return False, "Non-object retrieval payload returned by crawler service"
    try:
        ingest_req = RetrievalIngestRequest.model_validate(raw_item)
        async with AsyncSessionLocal() as db:
            await ingestion_service.ingest_and_process_retrieval(db, ingest_req)
        return True, None
    except Exception as exc:
        logger.exception(
            "Failed to ingest retrieval returned by crawler service for source %s",
            source_id,
        )
        return False, f"{type(exc).__name__}: {exc}"


async def _launch_remote_crawler_service(
    source: Source,
    crawler_url: str,
) -> CrawlLaunchResult:
    """Invoke the internal Vercel `crawler` service via its bound `CRAWLER_URL`."""
    config: dict[str, Any] = source.config or {}
    spider_name = str(source.spider_name or config.get("spider_name") or "").strip()
    if not spider_name:
        return CrawlLaunchResult(
            exit_code=1,
            error=f"Missing spider_name for source '{source.id}'.",
        )

    seed_urls = source.seed_urls or []
    listing_url = (seed_urls[0] if seed_urls else None) or config.get("listing_url")
    portal_key = source.portal_key or config.get("portal_key")
    max_runtime_seconds = max(
        10,
        min(240, int(settings.CRAWLER_REQUEST_TIMEOUT_SECONDS) - 30),
    )
    payload: dict[str, Any] = {
        "source_id": source.id,
        "spider_name": spider_name,
        "stream": True,
        "max_runtime_seconds": max_runtime_seconds,
    }
    if listing_url:
        payload["listing_url"] = listing_url
    if portal_key and spider_name == "generic_malaysia":
        payload["portal_key"] = portal_key

    crawl_endpoint = urljoin(crawler_url.rstrip("/") + "/", "crawl")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/x-ndjson, application/json",
    }
    if settings.INGESTION_API_KEY:
        headers["X-Ingestion-Token"] = settings.INGESTION_API_KEY

    ingested_count = 0
    ingestion_errors: list[str] = []
    exit_code: int | None = None
    crawler_error: str | None = None

    try:
        async with httpx.AsyncClient(timeout=settings.CRAWLER_REQUEST_TIMEOUT_SECONDS) as client:
            async with client.stream("POST", crawl_endpoint, json=payload, headers=headers) as resp:
                content_type = (resp.headers.get("content-type") or "").lower()
                if "application/x-ndjson" in content_type:
                    async for line in resp.aiter_lines():
                        stripped = line.strip()
                        if not stripped:
                            continue
                        try:
                            event = json.loads(stripped)
                        except ValueError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        ev_type = event.get("type")
                        if ev_type == "retrieval":
                            ok, err = await _ingest_remote_retrieval_item(
                                event.get("payload"), source.id
                            )
                            if ok:
                                ingested_count += 1
                            elif err:
                                ingestion_errors.append(err)
                        elif ev_type == "done":
                            exit_code = int(event.get("exit_code", 0))
                            if event.get("error"):
                                crawler_error = str(event["error"])
                    if resp.status_code >= 400 and (exit_code is None or exit_code == 0):
                        exit_code = 1
                        crawler_error = (
                            crawler_error or f"Crawler service returned HTTP {resp.status_code}"
                        )
                    elif exit_code is None:
                        exit_code = 1
                        crawler_error = "Crawler stream terminated before completion event"
                else:
                    raw_bytes = await resp.aread()
                    try:
                        body = json.loads(raw_bytes.decode("utf-8") or "{}")
                    except (UnicodeDecodeError, ValueError):
                        body = {}
                    if not isinstance(body, dict):
                        body = {}

                    # Always ingest any captured retrievals BEFORE returning an error result
                    raw_retrievals = body.get("retrievals")
                    if isinstance(raw_retrievals, list):
                        for raw_item in raw_retrievals:
                            ok, err = await _ingest_remote_retrieval_item(raw_item, source.id)
                            if ok:
                                ingested_count += 1
                            elif err:
                                ingestion_errors.append(err)

                    if resp.status_code >= 400:
                        detail = (
                            body.get("error")
                            or body.get("detail")
                            or raw_bytes.decode("utf-8", errors="replace")[:500]
                        )
                        exit_code = int(body.get("exit_code") or 1)
                        crawler_error = (
                            f"Crawler service returned HTTP {resp.status_code}: {detail}"
                        )
                    else:
                        exit_code = int(body.get("exit_code", 0))
                        crawler_error = str(body["error"]) if body.get("error") else None
    except httpx.HTTPError as exc:
        err_msg = f"Remote crawler service request failed: {exc}"
        if ingested_count:
            err_msg += f" ({ingested_count} captured retrieval(s) already persisted)"
        return CrawlLaunchResult(exit_code=1, error=err_msg)

    if ingestion_errors:
        ingest_summary = (
            f"Failed to persist {len(ingestion_errors)} retrieval(s) "
            f"(persisted={ingested_count}): {ingestion_errors[0]}"
        )
        combined_error = f"{crawler_error}; {ingest_summary}" if crawler_error else ingest_summary
        return CrawlLaunchResult(exit_code=exit_code if exit_code else 1, error=combined_error)

    return CrawlLaunchResult(exit_code=int(exit_code or 0), error=crawler_error)


async def launch_scrapy_spider(source: Source) -> CrawlLaunchResult:
    """Launch the configured Scrapy spider via Vercel `CRAWLER_URL` binding or local subprocess."""
    remote_crawler_url = _resolve_crawler_service_url()
    if remote_crawler_url:
        return await _launch_remote_crawler_service(source, remote_crawler_url)

    registered = discover_registered_spiders()
    try:
        cmd = build_scrapy_argv(source, allowed_spiders=registered)
    except CrawlNotAllowedError as exc:
        return CrawlLaunchResult(exit_code=1, error=str(exc))

    crawler_dir = Path(settings.CRAWLER_WORKDIR)
    if not crawler_dir.exists():
        return CrawlLaunchResult(
            exit_code=1,
            error=f"Crawler working directory does not exist: {crawler_dir}",
        )

    env = os.environ.copy()
    if settings.BACKEND_INGESTION_URL:
        env["BACKEND_INGESTION_URL"] = settings.BACKEND_INGESTION_URL
    if settings.INGESTION_API_KEY:
        env["BACKEND_INGESTION_TOKEN"] = settings.INGESTION_API_KEY

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(crawler_dir),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await proc.communicate()
    except BaseException:
        # Ensure cancelled/timed-out Scrapy child is terminated, drained, and reaped
        # BEFORE caller cleanup releases in-process and DB source locks.
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await proc.communicate()
            except Exception:
                try:
                    await proc.wait()
                except Exception:
                    pass
        raise
    if proc.returncode != 0:
        err_text = (
            stderr_bytes.decode("utf-8", errors="replace").strip()
            or stdout_bytes.decode("utf-8", errors="replace").strip()
            or f"Scrapy exited with status {proc.returncode}"
        )
        return CrawlLaunchResult(exit_code=proc.returncode or 1, error=err_text[-1000:])
    return CrawlLaunchResult(exit_code=0)


async def _run_single_source_crawl(
    source_snapshot: Source,
    target_url: str,
    run_started_at: datetime,
    run_id: str,
    session_factory: async_sessionmaker[AsyncSession],
    spider_launcher: SpiderLauncher,
    *,
    retrieval_origin: str = "automated_crawl",
    crawl_timeout_seconds: float | None = None,
) -> bool:
    """Execute one crawl under both in-process and DB-backed per-source single-run lock."""
    source_id = source_snapshot.id
    spider_name = source_snapshot.spider_name or (source_snapshot.config or {}).get("spider_name")
    final_status = "completed"
    final_outcome: CrawlOutcome | None = None
    final_error: str | None = None
    effective_timeout = (
        crawl_timeout_seconds
        if crawl_timeout_seconds is not None
        else min(240.0, float(settings.CRAWLER_REQUEST_TIMEOUT_SECONDS))
    )

    try:
        logger.info(
            "Launching spider '%s' for source '%s' (run %s, timeout=%.0fs)...",
            spider_name,
            source_id,
            run_id,
            effective_timeout,
        )
        try:
            result = await asyncio.wait_for(
                spider_launcher(source_snapshot),
                timeout=effective_timeout,
            )
        except TimeoutError:
            result = CrawlLaunchResult(
                exit_code=1,
                error=f"Crawl timed out after {effective_timeout:.0f}s (Rule 4: records preserved)",
            )
        if result.exit_code != 0:
            final_status = "failed"
            final_error = result.error or f"Crawl exited with code {result.exit_code}"
            inferred = classify_retrieval_outcome(
                status=RetrievalStatus.FAILED.value,
                error=final_error,
            )
            final_outcome = CrawlOutcome(inferred)
            logger.error(
                "Spider '%s' failed for source '%s': %s", spider_name, source_id, final_error
            )
            async with session_factory() as db:
                await ingestion_service.record_retrieval(
                    db,
                    RetrievalIngestRequest(
                        source_id=source_id,
                        url=target_url,
                        status=RetrievalStatus.FAILED,
                        outcome=final_outcome,
                        retrieval_origin=retrieval_origin,
                        error=final_error,
                        retrieved_at=run_started_at,
                    ),
                )
        else:
            async with session_factory() as db:
                refreshed_src = await retrieval_repository.get_source_by_id(db, source_id)
                if refreshed_src and refreshed_src.last_outcome:
                    try:
                        final_outcome = CrawlOutcome(refreshed_src.last_outcome)
                    except ValueError:
                        final_outcome = CrawlOutcome.SUCCESS_WITH_ITEMS
        return True
    except Exception as exc:
        final_status = "failed"
        final_error = str(exc)
        final_outcome = CrawlOutcome.NETWORK_ERROR
        raise
    finally:
        finished_at = datetime.now(UTC)
        if run_id in _crawl_runs:
            existing = _crawl_runs[run_id]
            _crawl_runs[run_id] = AdminCrawlRunStatusRead(
                run_id=existing.run_id,
                source_id=existing.source_id,
                portal_key=existing.portal_key,
                spider_name=existing.spider_name,
                status=final_status,
                outcome=final_outcome,
                error=final_error,
                started_at=existing.started_at,
                finished_at=finished_at,
            )
        try:
            async with session_factory() as db:
                src_row = await retrieval_repository.get_source_by_id(db, source_id)
                if src_row is not None:
                    updated_cfg = dict(src_row.config or {})
                    updated_cfg["last_crawl_run"] = {
                        "run_id": run_id,
                        "status": final_status,
                        "outcome": final_outcome.value if final_outcome else None,
                        "error": final_error,
                        "started_at": run_started_at.isoformat(),
                        "finished_at": finished_at.isoformat(),
                    }
                    src_row.config = updated_cfg
                await retrieval_repository.release_source_lock(db, source_id, run_id=run_id)
        except Exception:
            logger.exception("Failed releasing DB source lock for %s (run %s)", source_id, run_id)
        async with _in_flight_lock:
            _in_flight_sources.discard(source_id)


def get_crawl_run_status(run_id: str) -> AdminCrawlRunStatusRead | None:
    """Return in-memory status for a recently triggered async crawl run."""
    return _crawl_runs.get(run_id)


async def trigger_single_source_crawl_async(
    source: Source,
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    spider_launcher: SpiderLauncher = launch_scrapy_spider,
    available_spiders: set[str] | None = None,
    lease_seconds: int = DEFAULT_SOURCE_LOCK_LEASE_SECONDS,
    now: datetime | None = None,
) -> AdminCrawlRunStatusRead:
    """
    Validate allowlisted spider/mode, acquire single-run DB lock, and launch a single
    source crawl asynchronously without blocking the FastAPI event loop.
    Raises `CrawlNotAllowedError` or `CrawlAlreadyRunningError` on conflict.
    """
    if source.crawl_mode == CrawlMode.MANUAL_IMPORT_ONLY.value:
        raise CrawlNotAllowedError(
            f"Source '{source.name}' is set to manual_import_only. Use Manual Import instead."
        )

    registered = (
        available_spiders if available_spiders is not None else discover_registered_spiders()
    )
    config = dict(source.config or {})
    spider_name = str(source.spider_name or config.get("spider_name") or "").strip()
    build_scrapy_argv(source, allowed_spiders=registered)

    run_id = f"run_{uuid.uuid4().hex[:12]}"
    started_at = _to_utc(now or datetime.now(UTC))

    async with _in_flight_lock:
        if source.id in _in_flight_sources:
            raise CrawlAlreadyRunningError(f"A crawl is already running for source '{source.id}'.")
        async with session_factory() as db:
            acquired = await retrieval_repository.try_acquire_source_lock(
                db,
                source.id,
                run_id=run_id,
                lease_seconds=lease_seconds,
                now=started_at,
            )
        if not acquired:
            raise CrawlAlreadyRunningError(f"A crawl is already running for source '{source.id}'.")
        _in_flight_sources.add(source.id)

    snapshot = Source(
        id=source.id,
        portal_key=source.portal_key,
        name=source.name,
        base_url=source.base_url,
        seed_urls=list(source.seed_urls) if source.seed_urls else None,
        spider_name=spider_name,
        crawl_mode=source.crawl_mode,
        config=config,
        schedule=source.schedule,
        is_active=source.is_active,
        last_retrieved_at=started_at,
    )
    target_url = str(
        (snapshot.seed_urls[0] if snapshot.seed_urls else None)
        or config.get("listing_url")
        or snapshot.base_url
    )

    run_status = AdminCrawlRunStatusRead(
        run_id=run_id,
        source_id=source.id,
        portal_key=source.portal_key or config.get("portal_key"),
        spider_name=spider_name,
        status="running",
        started_at=started_at,
    )
    _crawl_runs[run_id] = run_status

    async def _runner() -> None:
        try:
            await _run_single_source_crawl(
                snapshot,
                target_url,
                started_at,
                run_id,
                session_factory,
                spider_launcher,
                retrieval_origin="manual_trigger",
            )
        except Exception:
            logger.exception("Manual async crawl run %s failed for %s", run_id, source.id)
        finally:
            _crawl_tasks.pop(run_id, None)

    _crawl_tasks[run_id] = asyncio.create_task(_runner())
    return run_status


async def audit_freshness_job(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    now: datetime | None = None,
    missed_slots: int = 2,
) -> list[str]:
    """
    Periodic job: Scans active scholarships. Marks freshness 'uncertain' when the
    latest relevant retrieval failed or verification missed `missed_slots` runs,
    while preserving existing scholarship details and open/closed status.
    """
    logger.info("Executing freshness audit job...")
    audit_time = _to_utc(now or datetime.now(UTC))
    async with session_factory() as db:
        active_sources = await retrieval_repository.get_active_sources(db)
        stale_cutoffs: dict[str, datetime] = {}
        for source in active_sources:
            cutoff = stale_verification_cutoff(
                source.schedule,
                audit_time,
                missed_slots=missed_slots,
            )
            if cutoff is not None:
                stale_cutoffs[source.id] = cutoff

        marked_ids = await retrieval_repository.audit_active_scholarships_freshness(
            db,
            active_sources=active_sources,
            stale_cutoffs=stale_cutoffs,
        )
    if marked_ids:
        logger.warning(
            "Marked %d scholarship(s) as uncertain during freshness audit: %s",
            len(marked_ids),
            ", ".join(marked_ids),
        )
    return marked_ids


async def trigger_crawler_sync_job(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    spider_launcher: SpiderLauncher = launch_scrapy_spider,
    now: datetime | None = None,
    available_spiders: set[str] | None = None,
    crawl_timeout_seconds: float | None = None,
) -> list[str]:
    """
    Select active automated sources whose MYT schedules are due and launch each
    configured spider at most once per due window under an atomic DB lease lock.
    """
    run_started_at = _to_utc(now or datetime.now(UTC))
    registered_spiders = (
        available_spiders if available_spiders is not None else discover_registered_spiders()
    )
    due_jobs: list[tuple[Source, str, str]] = []
    claimed_ids: list[tuple[str, str]] = []
    try:
        async with session_factory() as db:
            active_sources = await retrieval_repository.get_active_sources(db)
            async with _in_flight_lock:
                for source in active_sources:
                    spider_name = source.spider_name or (source.config or {}).get("spider_name")
                    if not spider_name:
                        continue
                    if registered_spiders is not None and spider_name not in registered_spiders:
                        logger.info(
                            "Skipping source '%s': spider '%s' is not implemented yet.",
                            source.id,
                            spider_name,
                        )
                        continue
                    if source.id in _in_flight_sources:
                        logger.info(
                            "Source '%s' already crawling; skipping overlapping tick.",
                            source.id,
                        )
                        continue
                    if not is_source_due(source, run_started_at):
                        continue

                    run_id = f"sched_{uuid.uuid4().hex[:12]}"
                    acquired = await retrieval_repository.try_acquire_source_lock(
                        db,
                        source.id,
                        run_id=run_id,
                        lease_seconds=DEFAULT_SOURCE_LOCK_LEASE_SECONDS,
                        now=run_started_at,
                    )
                    if not acquired:
                        logger.info(
                            "Source '%s' DB crawl lock already active; skipping tick.",
                            source.id,
                        )
                        continue

                    _in_flight_sources.add(source.id)
                    claimed_ids.append((source.id, run_id))
                    config = dict(source.config or {})
                    # Stamp before launching to prevent same-interval re-triggers
                    refreshed = await retrieval_repository.get_source_by_id(db, source.id)
                    if refreshed is not None:
                        refreshed.last_retrieved_at = run_started_at
                        await db.commit()
                    snapshot = Source(
                        id=source.id,
                        portal_key=source.portal_key,
                        name=source.name,
                        base_url=source.base_url,
                        seed_urls=list(source.seed_urls) if source.seed_urls else None,
                        spider_name=str(spider_name),
                        crawl_mode=source.crawl_mode,
                        config=config,
                        schedule=source.schedule,
                        is_active=source.is_active,
                        last_retrieved_at=run_started_at,
                    )
                    target_url = str(
                        (snapshot.seed_urls[0] if snapshot.seed_urls else None)
                        or config.get("listing_url")
                        or snapshot.base_url
                    )
                    due_jobs.append((snapshot, target_url, run_id))
    except BaseException:
        if claimed_ids:
            async with _in_flight_lock:
                for sid, _rid in claimed_ids:
                    _in_flight_sources.discard(sid)
            async with session_factory() as db:
                for sid, rid in claimed_ids:
                    await retrieval_repository.release_source_lock(db, sid, run_id=rid)
        raise

    if not due_jobs:
        logger.info("No active sources due for crawling.")
        return []

    effective_timeout = (
        crawl_timeout_seconds
        if crawl_timeout_seconds is not None
        else min(240.0, float(settings.CRAWLER_REQUEST_TIMEOUT_SECONDS))
    )

    results = await asyncio.gather(
        *(
            _run_single_source_crawl(
                source_snapshot,
                target_url,
                run_started_at,
                run_id,
                session_factory,
                spider_launcher,
                retrieval_origin="automated_crawl",
                crawl_timeout_seconds=effective_timeout,
            )
            for source_snapshot, target_url, run_id in due_jobs
        ),
        return_exceptions=True,
    )
    launched_sources: list[str] = []
    for (source_snapshot, _target_url, _run_id), result in zip(due_jobs, results, strict=True):
        source_id = source_snapshot.id
        if isinstance(result, Exception):
            logger.error(
                "Unexpected error running crawl for source '%s': %s",
                source_id,
                result,
                exc_info=result,
            )
        elif isinstance(result, BaseException):
            raise result
        elif result:
            launched_sources.append(source_id)
    return launched_sources
