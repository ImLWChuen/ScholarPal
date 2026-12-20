"""
Scheduled jobs and background change orchestration.
Includes crawler synchronization and freshness audits.
Note: In accordance with Non-negotiable Rule 4, failed retrieval retains the last known record
and flags uncertain freshness; it NEVER marks a scholarship closed.
"""

from __future__ import annotations

import ast
import asyncio
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.domain.scholarship_discovery.models import Source
from app.domain.scholarship_discovery.schemas import RetrievalIngestRequest, RetrievalStatus
from app.repositories.retrieval_repository import _to_utc, retrieval_repository
from app.services.ingestion import ingestion_service

logger = logging.getLogger(__name__)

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
    """Find the most recent UTC minute <= now that matches the 5-field cron schedule."""
    minutes, hours, doms, months, dows, dom_wildcard, dow_wildcard = _parse_cron_expression(
        schedule
    )
    now_utc = _to_utc(now)
    cursor = now_utc.replace(second=0, microsecond=0)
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
                    return cursor.replace(hour=hr, minute=mn)

        cursor = (cursor - timedelta(days=1)).replace(hour=23, minute=59)

    return None


def is_source_due(source: Source, now: datetime | None = None) -> bool:
    """
    Determine whether an active Source is due to crawl at `now`.
    Pure due-time decision separated from the runner heartbeat.
    """
    if not source.is_active:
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
    `missed_slots` scheduled runs (e.g. for missed_slots=2, missing both the
    latest slot and the preceding slot marks verification stale).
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


async def launch_scrapy_spider(source: Source) -> CrawlLaunchResult:
    """Launch the configured Scrapy spider in a subprocess for a due Source."""
    config: dict[str, Any] = source.config or {}
    spider_name = config.get("spider_name")
    if not spider_name:
        return CrawlLaunchResult(
            exit_code=1, error=f"Missing spider_name in config for {source.id}"
        )

    crawler_dir = Path(settings.CRAWLER_WORKDIR)
    if not crawler_dir.exists():
        return CrawlLaunchResult(
            exit_code=1,
            error=f"Crawler working directory does not exist: {crawler_dir}",
        )

    cmd = [
        sys.executable,
        "-m",
        "scrapy",
        "crawl",
        str(spider_name),
        "-a",
        f"source_id={source.id}",
    ]
    listing_url = config.get("listing_url")
    if listing_url:
        cmd.extend(["-a", f"listing_url={listing_url}"])
    portal_key = config.get("portal_key")
    if portal_key:
        cmd.extend(["-a", f"portal_key={portal_key}"])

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
    stdout_bytes, stderr_bytes = await proc.communicate()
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
    session_factory: async_sessionmaker[AsyncSession],
    spider_launcher: SpiderLauncher,
) -> bool:
    """Execute one due crawl under the per-source overlap guard."""
    source_id = source_snapshot.id
    spider_name = (source_snapshot.config or {}).get("spider_name")
    try:
        logger.info(f"Launching spider '{spider_name}' for source '{source_id}'...")
        result = await spider_launcher(source_snapshot)
        if result.exit_code != 0:
            logger.error(f"Spider '{spider_name}' failed for source '{source_id}': {result.error}")
            async with session_factory() as db:
                await ingestion_service.record_retrieval(
                    db,
                    RetrievalIngestRequest(
                        source_id=source_id,
                        url=target_url,
                        status=RetrievalStatus.FAILED,
                        error=result.error or f"Crawl exited with code {result.exit_code}",
                        retrieved_at=run_started_at,
                    ),
                )
        return True
    finally:
        async with _in_flight_lock:
            _in_flight_sources.discard(source_id)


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
            f"Marked {len(marked_ids)} scholarship(s) as uncertain during freshness audit: "
            f"{', '.join(marked_ids)}"
        )
    return marked_ids


async def trigger_crawler_sync_job(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    spider_launcher: SpiderLauncher = launch_scrapy_spider,
    now: datetime | None = None,
    available_spiders: set[str] | None = None,
) -> list[str]:
    """
    Select active sources whose schedules are due and launch each configured spider
    at most once per due window, guarding against overlapping scheduler ticks.
    Sources whose configured spider is not yet implemented are skipped cleanly.
    Returns the list of source IDs launched in this invocation.
    """
    run_started_at = now or datetime.now(UTC)
    registered_spiders = (
        available_spiders if available_spiders is not None else discover_registered_spiders()
    )
    due_jobs: list[tuple[Source, str]] = []
    claimed_ids: list[str] = []
    try:
        async with session_factory() as db:
            active_sources = await retrieval_repository.get_active_sources(db)
            async with _in_flight_lock:
                for source in active_sources:
                    spider_name = (source.config or {}).get("spider_name")
                    if not spider_name:
                        continue
                    if registered_spiders is not None and spider_name not in registered_spiders:
                        logger.info(
                            f"Skipping source '{source.id}': spider '{spider_name}' "
                            "is not implemented yet."
                        )
                        continue
                    if source.id in _in_flight_sources:
                        logger.info(
                            f"Source '{source.id}' already crawling; skipping overlapping tick."
                        )
                        continue
                    if is_source_due(source, run_started_at):
                        _in_flight_sources.add(source.id)
                        claimed_ids.append(source.id)
                        config = dict(source.config or {})
                        # Stamp before launching to prevent same-interval re-triggers
                        source.last_retrieved_at = run_started_at
                        snapshot = Source(
                            id=source.id,
                            name=source.name,
                            base_url=source.base_url,
                            config=config,
                            schedule=source.schedule,
                            is_active=source.is_active,
                            last_retrieved_at=run_started_at,
                        )
                        target_url = str(config.get("listing_url") or snapshot.base_url)
                        due_jobs.append((snapshot, target_url))
            if due_jobs:
                await db.commit()
    except BaseException:
        if claimed_ids:
            async with _in_flight_lock:
                for sid in claimed_ids:
                    _in_flight_sources.discard(sid)
        raise

    if not due_jobs:
        logger.info("No active sources due for crawling.")
        return []

    results = await asyncio.gather(
        *(
            _run_single_source_crawl(
                source_snapshot, target_url, run_started_at, session_factory, spider_launcher
            )
            for source_snapshot, target_url in due_jobs
        ),
        return_exceptions=True,
    )
    launched_sources: list[str] = []
    for (source_snapshot, _target_url), result in zip(due_jobs, results, strict=True):
        source_id = source_snapshot.id
        if isinstance(result, Exception):
            logger.error(
                f"Unexpected error running crawl for source '{source_id}': {result}",
                exc_info=result,
            )
        elif isinstance(result, BaseException):
            raise result
        elif result:
            launched_sources.append(source_id)
    return launched_sources
