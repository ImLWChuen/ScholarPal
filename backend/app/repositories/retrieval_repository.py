from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.url_safety import canonicalize_url
from app.domain.extraction_review.models import ExtractionReview
from app.domain.scholarship_discovery.models import (
    Retrieval,
    RetrievalProcessingClaim,
    Scholarship,
    ScholarshipVersion,
    Source,
    VersionStatus,
)
from app.domain.scholarship_discovery.schemas import RetrievalSourceSummary
from app.domain.shared_enums import CrawlMode, CrawlOutcome, FreshnessStatus, RetrievalStatus
from app.repositories.base import BaseRepository, with_row_lock

FAILURE_OUTCOMES = frozenset(
    {
        CrawlOutcome.EMPTY_UNEXPECTED.value,
        CrawlOutcome.BLOCKED_403.value,
        CrawlOutcome.TIMEOUT.value,
        CrawlOutcome.PARSE_ERROR.value,
        CrawlOutcome.NETWORK_ERROR.value,
    }
)


def classify_retrieval_outcome(
    *,
    status: str,
    http_status_code: int | None = None,
    error: str | None = None,
    explicit_outcome: str | CrawlOutcome | None = None,
    is_duplicate: bool = False,
) -> str:
    """Resolve granular `CrawlOutcome` from explicit value or status/HTTP/error signals."""
    if explicit_outcome is not None:
        return (
            explicit_outcome.value
            if isinstance(explicit_outcome, CrawlOutcome)
            else str(explicit_outcome)
        )
    if status == RetrievalStatus.SUCCESS.value:
        return (
            CrawlOutcome.SUCCESS_NO_CHANGE.value
            if is_duplicate
            else CrawlOutcome.SUCCESS_WITH_ITEMS.value
        )

    err_lower = (error or "").lower()
    if http_status_code in {403, 429} or any(
        tok in err_lower for tok in ("403", "forbidden", "cloudflare", "captcha", "anti-bot", "waf")
    ):
        return CrawlOutcome.BLOCKED_403.value
    if http_status_code in {408, 504} or any(
        tok in err_lower for tok in ("timeout", "timed out", "deadline exceeded")
    ):
        return CrawlOutcome.TIMEOUT.value
    if any(
        tok in err_lower
        for tok in ("0 items", "zero items", "empty_unexpected", "no scholarship items")
    ):
        return CrawlOutcome.EMPTY_UNEXPECTED.value
    if any(
        tok in err_lower
        for tok in ("parse", "selector", "malformed", "corrupt", "json", "empty snapshot", "html")
    ):
        return CrawlOutcome.PARSE_ERROR.value
    return CrawlOutcome.NETWORK_ERROR.value


class ClaimLostError(RuntimeError):
    """Raised when an active processing claim lease is lost or reclaimed before completion."""


def _normalized_title_key(title: str | None) -> str:
    if not title:
        return ""
    return " ".join(title.split()).casefold()


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _programme_key_legacy_variants(programme_key: str) -> tuple[str, ...]:
    """Return alternative .html/.htm legacy key forms to avoid duplicate rows."""
    lower = programme_key.lower()
    variants: list[str] = []
    for ext in (".html", ".htm"):
        if lower.endswith(ext):
            stem = programme_key[: -len(ext)]
            if stem:
                variants.append(stem)
        else:
            variants.append(f"{programme_key}{ext}")
    return tuple(dict.fromkeys(v for v in variants if v != programme_key))


def _url_variants(url: str) -> tuple[str, ...]:
    canon = canonicalize_url(url)
    candidates: list[str] = []
    for candidate in (url, canon):
        if not candidate:
            continue
        stripped = candidate.rstrip("/")
        candidates.append(candidate)
        if stripped:
            candidates.append(stripped)
            candidates.append(f"{stripped}/")
    return tuple(dict.fromkeys(candidates)) or (url,)


def _source_entry_urls(source: Source) -> set[str]:
    urls: set[str] = set()
    for raw in (source.base_url, (source.config or {}).get("listing_url")):
        if isinstance(raw, str) and raw.strip():
            urls.update(_url_variants(raw.strip()))
    return urls


def is_source_entry_url(source: Source | None, url: str) -> bool:
    """Return True when `url` matches a Source's base_url or configured listing_url."""
    if source is None:
        return False
    entry_urls = _source_entry_urls(source)
    return any(candidate in entry_urls for candidate in _url_variants(url))


class AmbiguousScholarshipMatchError(ValueError):
    """Raised when multiple scholarships share (source_id, programme_key) across providers."""


class RetrievalRepository(BaseRepository[Retrieval]):
    """Repository for Source lookup, Retrieval history, processing claims, and versions."""

    def __init__(self) -> None:
        super().__init__(model=Retrieval)

    async def get_source_by_id(self, db: AsyncSession, source_id: str) -> Source | None:
        result = await db.execute(select(Source).where(Source.id == source_id))
        return result.scalars().first()

    async def get_source_by_portal_key(self, db: AsyncSession, portal_key: str) -> Source | None:
        result = await db.execute(
            select(Source).where(Source.portal_key == portal_key.strip().lower())
        )
        return result.scalars().first()

    async def get_all_sources(self, db: AsyncSession) -> list[Source]:
        result = await db.execute(select(Source).order_by(Source.name.asc(), Source.id.asc()))
        return list(result.scalars().all())

    async def get_active_sources(self, db: AsyncSession) -> list[Source]:
        result = await db.execute(
            select(Source)
            .where(
                Source.is_active.is_(True),
                Source.crawl_mode != CrawlMode.MANUAL_IMPORT_ONLY.value,
            )
            .order_by(Source.id.asc())
        )
        return list(result.scalars().all())

    async def try_acquire_source_lock(
        self,
        db: AsyncSession,
        source_id: str,
        *,
        run_id: str,
        lease_seconds: int = 900,
        now: datetime | None = None,
    ) -> bool:
        """
        Atomically acquire a single-run DB lease on `sources` (PostgreSQL & SQLite safe).
        Reclaims automatically if an existing lease has expired (`locked_until <= now`).
        """
        current = _to_utc(now or datetime.now(UTC))
        lease_until = current + timedelta(seconds=lease_seconds)
        res = await db.execute(
            update(Source)
            .where(
                Source.id == source_id,
                or_(Source.locked_until.is_(None), Source.locked_until <= current),
            )
            .values(
                locked_until=lease_until,
                lock_token=run_id,
                active_run_id=run_id,
                last_attempted_at=current,
            )
        )
        if res.rowcount == 1:
            await db.commit()
            return True
        await db.rollback()
        return False

    async def release_source_lock(
        self,
        db: AsyncSession,
        source_id: str,
        *,
        run_id: str,
    ) -> None:
        """Release a single-run DB lease only if owned by `run_id`."""
        await db.execute(
            update(Source)
            .where(Source.id == source_id, Source.lock_token == run_id)
            .values(locked_until=None, lock_token=None, active_run_id=None)
        )
        await db.commit()

    async def update_source_health_from_retrieval(
        self,
        db: AsyncSession,
        source: Source,
        retrieval: Retrieval,
        *,
        outcome: str,
        item_count: int | None = None,
        commit: bool = False,
    ) -> None:
        """Update Source health metrics and consecutive failure counters from a Retrieval."""
        at = _to_utc(retrieval.retrieved_at)
        source.last_attempted_at = at
        source.last_retrieved_at = at
        source.last_outcome = outcome
        source.last_http_status = retrieval.http_status_code
        if item_count is not None:
            source.last_item_count = item_count
        elif retrieval.item_count is not None:
            source.last_item_count = retrieval.item_count

        if outcome in FAILURE_OUTCOMES:
            source.consecutive_failures = int(source.consecutive_failures or 0) + 1
            source.last_error_summary = (retrieval.error or outcome)[:500]
        else:
            source.consecutive_failures = 0
            source.last_successful_at = at
            source.last_error_summary = None

        if commit:
            await db.commit()

    async def find_cross_portal_duplicate(
        self,
        db: AsyncSession,
        *,
        source_id: str,
        canonical_url: str,
        provider: str,
        title: str,
    ) -> Scholarship | None:
        """Detect a matching Scholarship owned by a *different* Source without overwriting it."""
        url_variants = _url_variants(canonical_url)
        by_url = await db.scalar(
            select(Scholarship)
            .where(
                Scholarship.source_id.is_not(None),
                Scholarship.source_id != source_id,
                Scholarship.official_portal_url.in_(url_variants),
            )
            .limit(1)
        )
        if by_url is not None:
            return by_url

        norm_title = _normalized_title_key(title)
        if not norm_title:
            return None
        candidates = (
            await db.scalars(
                select(Scholarship).where(
                    Scholarship.source_id.is_not(None),
                    Scholarship.source_id != source_id,
                    Scholarship.provider == provider,
                )
            )
        ).all()
        for candidate in candidates:
            if _normalized_title_key(candidate.title) == norm_title:
                return candidate
        return None

    async def resolve_unique_canonical_url(
        self,
        db: AsyncSession,
        *,
        canonical_url: str,
        application_cycle: str,
        version_number: int,
        scholarship_id: str,
        programme_key: str | None = None,
    ) -> str:
        """
        Return `canonical_url` if unused by another scholarship for the same
        (application_cycle, version_number); otherwise append `#<programme_key>` so
        distinct programmes sharing one official hub URL stay uniquely identifiable.
        """
        conflict = await db.scalar(
            select(ScholarshipVersion.id)
            .where(
                ScholarshipVersion.canonical_url == canonical_url,
                ScholarshipVersion.application_cycle == application_cycle,
                ScholarshipVersion.version_number == version_number,
                ScholarshipVersion.scholarship_id != scholarship_id,
            )
            .limit(1)
        )
        if conflict is None:
            return canonical_url
        discriminator = (programme_key or scholarship_id).strip()
        return f"{canonical_url}#{discriminator}"

    async def update_source_last_retrieved_at(
        self, db: AsyncSession, source: Source, retrieved_at: datetime
    ) -> Source:
        source.last_retrieved_at = retrieved_at
        await db.commit()
        await db.refresh(source)
        return source

    async def list_history(
        self,
        db: AsyncSession,
        *,
        source_id: str | None = None,
        status: str | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[Retrieval]:
        stmt = select(Retrieval)
        if source_id is not None:
            stmt = stmt.where(Retrieval.source_id == source_id)
        if status is not None:
            stmt = stmt.where(Retrieval.status == status)
        stmt = (
            stmt.order_by(Retrieval.retrieved_at.desc(), Retrieval.id.desc())
            .offset(skip)
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def list_source_retrieval_summaries(
        self,
        db: AsyncSession,
    ) -> list[RetrievalSourceSummary]:
        """Return per-source retrieval totals, health metrics, and active lock status."""
        sources = await self.get_all_sources(db)
        if not sources:
            return []

        counts_stmt = select(
            Retrieval.source_id,
            func.count(Retrieval.id).label("total_retrievals"),
            func.coalesce(
                func.sum(case((Retrieval.status == RetrievalStatus.SUCCESS.value, 1), else_=0)),
                0,
            ).label("success_count"),
            func.coalesce(
                func.sum(case((Retrieval.status == RetrievalStatus.FAILED.value, 1), else_=0)),
                0,
            ).label("failed_count"),
            func.max(Retrieval.retrieved_at).label("latest_retrieved_at"),
        ).group_by(Retrieval.source_id)
        counts_by_source = {row.source_id: row for row in (await db.execute(counts_stmt)).all()}

        now_utc = datetime.now(UTC)
        summaries: list[RetrievalSourceSummary] = []
        for src in sources:
            row = counts_by_source.get(src.id)
            locked_until = _to_utc(src.locked_until) if src.locked_until is not None else None
            is_running = bool(locked_until is not None and locked_until > now_utc)
            cfg = src.config or {}
            raw_seeds = src.seed_urls
            if not raw_seeds:
                listing = cfg.get("listing_url")
                raw_seeds = [listing] if isinstance(listing, str) and listing else [src.base_url]
            try:
                parsed_mode = CrawlMode(src.crawl_mode)
            except ValueError:
                parsed_mode = CrawlMode.AUTOMATED
            parsed_outcome: CrawlOutcome | None = None
            if src.last_outcome:
                try:
                    parsed_outcome = CrawlOutcome(src.last_outcome)
                except ValueError:
                    parsed_outcome = None

            summaries.append(
                RetrievalSourceSummary(
                    source_id=src.id,
                    portal_key=src.portal_key or cfg.get("portal_key"),
                    source_name=src.name,
                    base_url=src.base_url,
                    seed_urls=list(raw_seeds),
                    spider_name=src.spider_name or cfg.get("spider_name"),
                    crawl_mode=parsed_mode,
                    schedule=src.schedule,
                    is_active=bool(src.is_active),
                    consecutive_failures=int(src.consecutive_failures or 0),
                    last_attempted_at=src.last_attempted_at or src.last_retrieved_at,
                    last_successful_at=src.last_successful_at,
                    last_outcome=parsed_outcome,
                    last_http_status=src.last_http_status,
                    last_error_summary=src.last_error_summary,
                    last_item_count=src.last_item_count,
                    admin_notes=src.admin_notes,
                    is_running=is_running,
                    locked_until=locked_until if is_running else None,
                    active_run_id=src.active_run_id if is_running else None,
                    total_retrievals=int(row.total_retrievals or 0) if row else 0,
                    success_count=int(row.success_count or 0) if row else 0,
                    failed_count=int(row.failed_count or 0) if row else 0,
                    latest_retrieved_at=row.latest_retrieved_at if row else src.last_retrieved_at,
                )
            )

        summaries.sort(
            key=lambda item: (
                0 if item.total_retrievals > 0 else 1,
                -_to_utc(item.latest_retrieved_at).timestamp()
                if item.latest_retrieved_at is not None
                else 0.0,
                item.source_name.casefold(),
            )
        )
        return summaries

    async def try_acquire_claim(
        self,
        db: AsyncSession,
        *,
        source_id: str,
        url: str,
        content_hash: str,
        stale_after_seconds: int = 300,
    ) -> tuple[RetrievalProcessingClaim | None, bool]:
        """
        Atomically claim (source_id, url, content_hash) for processing.

        Returns (claim, True) if acquired or reclaimed from an interrupted run;
        returns (existing_claim, False) if already processed or actively held.
        """
        now = datetime.now(UTC)
        new_claim = RetrievalProcessingClaim(
            id=f"clm_{uuid.uuid4().hex[:12]}",
            source_id=source_id,
            url=url,
            content_hash=content_hash,
            claimed_at=now,
            processed_at=None,
        )
        try:
            async with db.begin_nested():
                db.add(new_claim)
                await db.flush()
            await db.commit()
            await db.refresh(new_claim)
            return new_claim, True
        except IntegrityError:
            pass

        existing_stmt = select(RetrievalProcessingClaim).where(
            RetrievalProcessingClaim.source_id == source_id,
            RetrievalProcessingClaim.url == url,
            RetrievalProcessingClaim.content_hash == content_hash,
        )
        existing = (await db.execute(existing_stmt)).scalars().first()
        if existing is None:
            return None, False

        if existing.processed_at is not None:
            return existing, False

        prev_claimed_at = existing.claimed_at
        claimed_utc = _to_utc(prev_claimed_at)
        is_stale = stale_after_seconds <= 0 or (now - claimed_utc) >= timedelta(
            seconds=stale_after_seconds
        )
        if not is_stale:
            return existing, False

        reclaim_stmt = (
            update(RetrievalProcessingClaim)
            .where(
                RetrievalProcessingClaim.id == existing.id,
                RetrievalProcessingClaim.processed_at.is_(None),
                RetrievalProcessingClaim.claimed_at == prev_claimed_at,
            )
            .values(claimed_at=now)
        )
        res = await db.execute(reclaim_stmt)
        if res.rowcount == 1:
            await db.commit()
            await db.refresh(existing)
            return existing, True
        await db.rollback()
        return existing, False

    async def mark_claim_processed(
        self,
        db: AsyncSession,
        claim_id: str,
        *,
        expected_claimed_at: datetime,
        processed_at: datetime | None = None,
    ) -> None:
        now_processed = processed_at or datetime.now(UTC)
        res = await db.execute(
            update(RetrievalProcessingClaim)
            .where(
                RetrievalProcessingClaim.id == claim_id,
                RetrievalProcessingClaim.processed_at.is_(None),
                RetrievalProcessingClaim.claimed_at == expected_claimed_at,
            )
            .values(processed_at=now_processed)
        )
        if res.rowcount != 1:
            raise ClaimLostError(
                f"Processing claim '{claim_id}' was reclaimed or released before commit."
            )

    async def release_unfinished_claim(
        self,
        db: AsyncSession,
        claim_id: str,
        *,
        expected_claimed_at: datetime,
    ) -> None:
        """Delete an unfinished claim only if our claim generation still owns it."""
        await db.execute(
            delete(RetrievalProcessingClaim).where(
                RetrievalProcessingClaim.id == claim_id,
                RetrievalProcessingClaim.processed_at.is_(None),
                RetrievalProcessingClaim.claimed_at == expected_claimed_at,
            )
        )
        await db.commit()

    async def find_scholarship(
        self,
        db: AsyncSession,
        *,
        provider: str,
        programme_key: str | None = None,
        official_portal_url: str | None = None,
        title: str | None = None,
        source_id: str | None = None,
    ) -> Scholarship | None:
        """
        Match a Scholarship using stable provider + programme_key first,
        then source_id + programme_key (bridging provider display-name variants),
        then provider-scoped legacy .html/.htm key variants,
        then portal URL (only adopting a legacy unkeyed row when title also matches).
        """
        scoped = select(Scholarship)
        if source_id is not None:
            scoped = scoped.where(Scholarship.source_id == source_id)
        if programme_key:
            stmt = scoped.where(
                Scholarship.provider == provider,
                Scholarship.programme_key == programme_key,
            )
            matched = (await db.execute(stmt)).scalars().first()
            if matched is not None:
                return matched

            if source_id:
                source_stmt = select(Scholarship).where(
                    Scholarship.source_id == source_id,
                    Scholarship.programme_key == programme_key,
                )
                source_matches = list((await db.execute(source_stmt)).scalars().all())
                if len(source_matches) == 1:
                    return source_matches[0]
                if len(source_matches) > 1:
                    raise AmbiguousScholarshipMatchError(
                        f"Multiple scholarships share source_id='{source_id}' and "
                        f"programme_key='{programme_key}' under different provider names."
                    )

            legacy_key_variants = _programme_key_legacy_variants(programme_key)
            if legacy_key_variants:
                variant_stmt = scoped.where(
                    Scholarship.provider == provider,
                    Scholarship.programme_key.in_(legacy_key_variants),
                )
                variant_matches = list((await db.execute(variant_stmt)).scalars().all())
                if len(variant_matches) == 1:
                    return variant_matches[0]
                if official_portal_url and variant_matches:
                    url_set = set(_url_variants(official_portal_url))
                    for candidate in variant_matches:
                        if candidate.official_portal_url in url_set:
                            return candidate

            if official_portal_url and title:
                legacy_stmt = scoped.where(
                    Scholarship.provider == provider,
                    Scholarship.official_portal_url == official_portal_url,
                    Scholarship.programme_key.is_(None),
                )
                legacy_matches = list((await db.execute(legacy_stmt)).scalars().all())
                candidate_title_key = _normalized_title_key(title)
                if (
                    len(legacy_matches) == 1
                    and _normalized_title_key(legacy_matches[0].title) == candidate_title_key
                ):
                    legacy_matches[0].programme_key = programme_key
                    return legacy_matches[0]
            return None

        if official_portal_url:
            if title:
                exact_stmt = scoped.where(
                    Scholarship.provider == provider,
                    Scholarship.official_portal_url == official_portal_url,
                    Scholarship.title == title,
                )
                exact = (await db.execute(exact_stmt)).scalars().first()
                if exact is not None:
                    return exact

            url_stmt = scoped.where(
                Scholarship.provider == provider,
                Scholarship.official_portal_url == official_portal_url,
                Scholarship.programme_key.is_(None),
            )
            url_matches = list((await db.execute(url_stmt)).scalars().all())
            if len(url_matches) == 1 and title is None:
                return url_matches[0]

        return None

    async def get_or_create_scholarship(
        self,
        db: AsyncSession,
        *,
        source_id: str,
        title: str,
        provider: str,
        programme_key: str | None,
        official_portal_url: str,
        deadline: datetime | None,
        last_verified_at: datetime | None,
    ) -> Scholarship:
        """Atomically resolve or create a Scholarship record for (provider, programme_key)."""
        existing = await self.find_scholarship(
            db,
            provider=provider,
            programme_key=programme_key,
            official_portal_url=official_portal_url,
            title=title,
            source_id=source_id,
        )
        if existing is not None:
            return existing

        scholarship = Scholarship(
            id=f"sch_{uuid.uuid4().hex[:12]}",
            source_id=source_id,
            title=title,
            provider=provider,
            programme_key=programme_key,
            official_portal_url=official_portal_url,
            deadline=deadline,
            status="open",
            freshness="fresh",
            last_verified_at=last_verified_at,
        )
        try:
            async with db.begin_nested():
                db.add(scholarship)
                await db.flush()
            return scholarship
        except IntegrityError:
            matched = await self.find_scholarship(
                db,
                provider=provider,
                programme_key=programme_key,
                official_portal_url=official_portal_url,
                title=title,
                source_id=source_id,
            )
            if matched is not None:
                return matched
            raise

    async def get_next_version_number(
        self,
        db: AsyncSession,
        *,
        scholarship_id: str,
        application_cycle: str,
    ) -> int:
        stmt = select(func.coalesce(func.max(ScholarshipVersion.version_number), 0)).where(
            ScholarshipVersion.scholarship_id == scholarship_id,
            ScholarshipVersion.application_cycle == application_cycle,
        )
        current_max = (await db.execute(stmt)).scalar_one()
        return int(current_max) + 1

    async def create_next_version(
        self,
        db: AsyncSession,
        *,
        scholarship_id: str,
        retrieval_id: str | None,
        application_cycle: str,
        title: str,
        description: str | None,
        coverage_details: dict | None,
        deadline: datetime | None,
        raw_extracted_data: dict | None,
        cycle_status: str | None = None,
        cycle_windows: list[dict] | None = None,
        field_restrictions: dict | None = None,
        study_destinations: list[str] | None = None,
        approved_universities: list[str] | None = None,
        extraction_warnings: list[dict] | None = None,
        deadline_type: str | None = None,
        canonical_url: str | None = None,
        parent_version_id: str | None = None,
        max_attempts: int = 5,
    ) -> ScholarshipVersion:
        """Allocate and persist the next cycle version number safely under concurrency."""
        from app.domain.shared_enums import DeadlineType

        resolved_deadline_type = (
            deadline_type
            if deadline_type is not None
            else (DeadlineType.FIXED.value if deadline is not None else DeadlineType.UNKNOWN.value)
        )
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "sqlite":
            # Acquire SQLite's write lock before reading max(version_number) to avoid
            # snapshot-upgrade deadlocks between concurrent writers.
            await db.execute(
                update(Scholarship)
                .where(Scholarship.id == scholarship_id)
                .values(freshness=Scholarship.freshness)
            )
        elif bind is not None:
            await db.execute(
                select(Scholarship.id).where(Scholarship.id == scholarship_id).with_for_update()
            )

        last_error: IntegrityError | None = None
        for _ in range(max_attempts):
            try:
                async with db.begin_nested():
                    next_version = await self.get_next_version_number(
                        db,
                        scholarship_id=scholarship_id,
                        application_cycle=application_cycle,
                    )
                    version = ScholarshipVersion(
                        id=f"ver_{uuid.uuid4().hex[:12]}",
                        scholarship_id=scholarship_id,
                        retrieval_id=retrieval_id,
                        application_cycle=application_cycle,
                        cycle_status=cycle_status,
                        cycle_windows=cycle_windows,
                        version_number=next_version,
                        title=title,
                        description=description,
                        coverage_details=coverage_details,
                        field_restrictions=field_restrictions,
                        study_destinations=study_destinations,
                        approved_universities=approved_universities,
                        extraction_warnings=extraction_warnings,
                        deadline=deadline,
                        deadline_type=resolved_deadline_type,
                        canonical_url=canonical_url,
                        parent_version_id=parent_version_id,
                        status=VersionStatus.DRAFT.value,
                        raw_extracted_data=raw_extracted_data,
                    )
                    db.add(version)
                    await db.flush()
                    return version
            except IntegrityError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    async def clone_version_to_draft(
        self,
        db: AsyncSession,
        source_version_id: str,
        *,
        application_cycle: str | None = None,
    ) -> ScholarshipVersion:
        """
        Copy-on-write helper: clone an approved/existing ScholarshipVersion together
        with its Requirement and RequiredDocument children into a new DRAFT version
        linked via `parent_version_id` without mutating the source version in place.
        """
        from app.domain.eligibility_impact.models import Requirement
        from app.domain.extraction_review.models import RequiredDocument

        source = await db.get(ScholarshipVersion, source_version_id)
        if source is None:
            raise LookupError(f"ScholarshipVersion '{source_version_id}' not found.")

        target_cycle = application_cycle or source.application_cycle
        cloned = await self.create_next_version(
            db,
            scholarship_id=source.scholarship_id,
            retrieval_id=source.retrieval_id,
            application_cycle=target_cycle,
            title=source.title,
            description=source.description,
            coverage_details=dict(source.coverage_details) if source.coverage_details else None,
            deadline=source.deadline,
            raw_extracted_data=(
                dict(source.raw_extracted_data) if source.raw_extracted_data else None
            ),
            cycle_status=source.cycle_status,
            cycle_windows=list(source.cycle_windows) if source.cycle_windows else None,
            field_restrictions=(
                dict(source.field_restrictions) if source.field_restrictions else None
            ),
            study_destinations=(
                list(source.study_destinations) if source.study_destinations else None
            ),
            approved_universities=(
                list(source.approved_universities) if source.approved_universities else None
            ),
            extraction_warnings=(
                list(source.extraction_warnings) if source.extraction_warnings else None
            ),
            deadline_type=source.deadline_type,
            canonical_url=source.canonical_url,
            parent_version_id=source.id,
        )

        reqs = list(
            (
                await db.scalars(
                    select(Requirement).where(Requirement.scholarship_version_id == source.id)
                )
            ).all()
        )
        for req in reqs:
            db.add(
                Requirement(
                    id=f"req_{uuid.uuid4().hex[:12]}",
                    scholarship_version_id=cloned.id,
                    type=req.type,
                    operator=req.operator,
                    value=req.value,
                    is_mandatory=req.is_mandatory,
                    source_excerpt=req.source_excerpt,
                    is_subjective=req.is_subjective,
                    study_level_scope=list(req.study_level_scope)
                    if req.study_level_scope is not None
                    else None,
                    confidence=req.confidence,
                    uncertainty_note=req.uncertainty_note,
                )
            )

        docs = list(
            (
                await db.scalars(
                    select(RequiredDocument).where(
                        RequiredDocument.scholarship_version_id == source.id
                    )
                )
            ).all()
        )
        for doc in docs:
            db.add(
                RequiredDocument(
                    id=f"doc_{uuid.uuid4().hex[:12]}",
                    scholarship_version_id=cloned.id,
                    name=doc.name,
                    description=doc.description,
                    is_mandatory=doc.is_mandatory,
                    format_instructions=doc.format_instructions,
                    study_level_scope=list(doc.study_level_scope)
                    if doc.study_level_scope is not None
                    else None,
                )
            )

        await db.flush()
        return cloned

    async def get_latest_approved_version(
        self,
        db: AsyncSession,
        scholarship_id: str,
    ) -> ScholarshipVersion | None:
        """Return the latest approved version representing student-facing values."""
        from app.services.scholarship_catalogue import (
            get_latest_approved_version as _get_latest_approved_version,
        )

        return await _get_latest_approved_version(db, scholarship_id)

    async def get_latest_version(
        self,
        db: AsyncSession,
        scholarship_id: str,
    ) -> ScholarshipVersion | None:
        stmt = (
            select(ScholarshipVersion)
            .where(ScholarshipVersion.scholarship_id == scholarship_id)
            .order_by(
                ScholarshipVersion.created_at.desc(), ScholarshipVersion.version_number.desc()
            )
            .limit(1)
        )
        return (await db.execute(stmt)).scalars().first()

    async def get_scholarships_linked_to_retrieval(
        self,
        db: AsyncSession,
        retrieval_id: str,
    ) -> list[Scholarship]:
        """
        Return all distinct Scholarships already associated with `retrieval_id` via an
        ingested ScholarshipVersion or ExtractionReview clarification record, ordered
        deterministically by Scholarship.id.
        """
        linked_by_id: dict[str, Scholarship] = {}

        ver_stmt = (
            select(Scholarship)
            .join(ScholarshipVersion, ScholarshipVersion.scholarship_id == Scholarship.id)
            .where(ScholarshipVersion.retrieval_id == retrieval_id)
            .order_by(Scholarship.id.asc())
        )
        for scholarship in (await db.execute(ver_stmt)).scalars().all():
            linked_by_id[scholarship.id] = scholarship

        retrieval = await self.get_by_id(db, retrieval_id)
        if retrieval is not None:
            rev_stmt = (
                select(ExtractionReview, Scholarship)
                .join(Scholarship, ExtractionReview.scholarship_id == Scholarship.id)
                .where(Scholarship.source_id == retrieval.source_id)
                .order_by(Scholarship.id.asc())
            )
            for rev, scholarship in (await db.execute(rev_stmt)).all():
                if (rev.extracted_data or {}).get("retrieval_id") == retrieval_id:
                    linked_by_id[scholarship.id] = scholarship

        return [linked_by_id[sid] for sid in sorted(linked_by_id)]

    async def get_scholarships_for_retrieval(
        self,
        db: AsyncSession,
        source: Source,
        url: str,
        *,
        lock_rows: bool = False,
    ) -> list[Scholarship]:
        """Return scholarships impacted by a retrieval attempt for source + url."""
        stmt = select(Scholarship).where(Scholarship.source_id == source.id)
        if not is_source_entry_url(source, url):
            stmt = stmt.where(Scholarship.official_portal_url.in_(_url_variants(url)))
        stmt = stmt.order_by(Scholarship.id.asc())
        if lock_rows:
            stmt = with_row_lock(stmt, db)
        return list((await db.execute(stmt)).scalars().all())

    async def mark_scholarships_uncertain(
        self,
        db: AsyncSession,
        source: Source,
        url: str,
        *,
        attempted_at: datetime | None = None,
        commit: bool = True,
    ) -> list[str]:
        """
        Mark affected scholarships as uncertain without modifying open/closed status
        or previously known scholarship details (Rule 4).
        """
        affected = await self.get_scholarships_for_retrieval(db, source, url, lock_rows=True)
        marked_ids: list[str] = []
        ts = _to_utc(attempted_at or datetime.now(UTC))
        for scholarship in affected:
            scholarship.last_attempted_check_at = ts
            if scholarship.freshness != FreshnessStatus.UNCERTAIN.value:
                scholarship.freshness = FreshnessStatus.UNCERTAIN.value
                marked_ids.append(scholarship.id)
        if commit and affected:
            await db.commit()
        return marked_ids

    async def has_newer_failed_retrieval(
        self,
        db: AsyncSession,
        *,
        scholarship: Scholarship,
        verified_at: datetime,
        reference_url: str | None = None,
        entry_urls: set[str] | None = None,
    ) -> bool:
        """
        Return True when the latest relevant retrieval for `scholarship` is a failure
        strictly newer than `verified_at`.
        """
        if not scholarship.source_id:
            return False
        if entry_urls is None:
            source = await self.get_source_by_id(db, scholarship.source_id)
            entry_urls = _source_entry_urls(source) if source is not None else set()

        relevant_urls = set(_url_variants(scholarship.official_portal_url)) | entry_urls
        if reference_url:
            relevant_urls.update(_url_variants(reference_url))
        if not relevant_urls:
            return False

        verified_utc = _to_utc(verified_at)
        latest_relevant_stmt = (
            select(Retrieval)
            .where(
                Retrieval.source_id == scholarship.source_id,
                Retrieval.url.in_(relevant_urls),
            )
            .order_by(Retrieval.retrieved_at.desc(), Retrieval.id.desc())
            .limit(1)
        )
        latest_relevant = (await db.execute(latest_relevant_stmt)).scalars().first()
        return bool(
            latest_relevant is not None
            and latest_relevant.status == RetrievalStatus.FAILED.value
            and _to_utc(latest_relevant.retrieved_at) > verified_utc
        )

    async def refresh_verified_scholarships(
        self,
        db: AsyncSession,
        *,
        source_id: str,
        url: str,
        content_hash: str,
        verified_at: datetime,
    ) -> list[str]:
        """
        Return matching scholarships to 'fresh' only when a succeeding retrieval's
        content hash matches the scholarship's active approved version (or latest
        known version if none is approved yet), provenance matches official portal
        or reference retrieval URL, and no newer unresolved failure supersedes verified_at.
        """
        url_variants = _url_variants(url)
        ref_url_subquery = (
            select(ScholarshipVersion.scholarship_id)
            .join(Retrieval, ScholarshipVersion.retrieval_id == Retrieval.id)
            .where(Retrieval.url.in_(url_variants))
        )
        stmt = (
            select(Scholarship)
            .where(
                Scholarship.source_id == source_id,
                or_(
                    Scholarship.official_portal_url.in_(url_variants),
                    Scholarship.id.in_(ref_url_subquery),
                ),
            )
            .order_by(Scholarship.id.asc())
        )
        stmt = with_row_lock(stmt, db)
        candidates = list((await db.execute(stmt)).scalars().all())
        source = await self.get_source_by_id(db, source_id)
        entry_urls = _source_entry_urls(source) if source is not None else set()
        verified_utc = _to_utc(verified_at)
        refreshed_ids: list[str] = []

        for scholarship in candidates:
            reference_version = await self.get_latest_approved_version(db, scholarship.id)
            if reference_version is None:
                reference_version = await self.get_latest_version(db, scholarship.id)
            if reference_version is None or not reference_version.retrieval_id:
                continue

            ref_retrieval = await self.get_by_id(db, reference_version.retrieval_id)
            if ref_retrieval is None or ref_retrieval.content_hash != content_hash:
                continue

            portal_matches = (
                scholarship.official_portal_url is not None
                and scholarship.official_portal_url in url_variants
            )
            ref_matches = ref_retrieval.url in url_variants
            if not (portal_matches or ref_matches):
                continue

            if scholarship.last_verified_at is not None and verified_utc < _to_utc(
                scholarship.last_verified_at
            ):
                continue

            if await self.has_newer_failed_retrieval(
                db,
                scholarship=scholarship,
                verified_at=verified_utc,
                reference_url=ref_retrieval.url,
                entry_urls=entry_urls,
            ):
                continue

            from app.services.deadline_status import compute_effective_deadline_status

            eff = compute_effective_deadline_status(
                scholarship, reference_version, now=verified_utc
            )
            scholarship.freshness = FreshnessStatus.FRESH.value
            scholarship.last_verified_at = verified_utc
            scholarship.last_successful_check_at = verified_utc
            scholarship.last_attempted_check_at = verified_utc
            scholarship.deadline_type = eff.deadline_type.value
            scholarship.application_status = eff.application_status.value
            refreshed_ids.append(scholarship.id)

        if refreshed_ids:
            await db.commit()
        return refreshed_ids

    async def audit_active_scholarships_freshness(
        self,
        db: AsyncSession,
        *,
        active_sources: Sequence[Source] | None = None,
        stale_cutoffs: Mapping[str, datetime] | None = None,
    ) -> list[str]:
        """
        Scan scholarships tied to active sources and mark any still labeled 'fresh'
        as 'uncertain' when their most recent relevant retrieval failed or when their
        last verification predates the missed-schedule cutoff.
        """
        sources = (
            list(active_sources)
            if active_sources is not None
            else await self.get_active_sources(db)
        )
        if not sources:
            return []
        sources_by_id = {src.id: src for src in sources}

        stmt = (
            select(Scholarship)
            .where(
                Scholarship.source_id.in_(sources_by_id),
                Scholarship.freshness != FreshnessStatus.UNCERTAIN.value,
            )
            .order_by(Scholarship.id.asc())
        )
        stmt = with_row_lock(stmt, db)
        scholarships = list((await db.execute(stmt)).scalars().all())
        marked_ids: list[str] = []

        for scholarship in scholarships:
            source = sources_by_id.get(scholarship.source_id or "")
            if source is None:
                continue

            cutoff = (stale_cutoffs or {}).get(source.id)
            if cutoff is not None and scholarship.last_verified_at is not None:
                if _to_utc(scholarship.last_verified_at) < cutoff:
                    scholarship.freshness = FreshnessStatus.UNCERTAIN.value
                    marked_ids.append(scholarship.id)
                    continue

            relevant_urls = set(
                _url_variants(scholarship.official_portal_url)
            ) | _source_entry_urls(source)
            latest_stmt = (
                select(Retrieval)
                .where(
                    Retrieval.source_id == source.id,
                    Retrieval.url.in_(relevant_urls),
                )
                .order_by(Retrieval.retrieved_at.desc(), Retrieval.id.desc())
                .limit(1)
            )
            latest = (await db.execute(latest_stmt)).scalars().first()
            if latest is not None and latest.status == RetrievalStatus.FAILED.value:
                scholarship.freshness = FreshnessStatus.UNCERTAIN.value
                marked_ids.append(scholarship.id)

        if marked_ids:
            await db.commit()
        return marked_ids


retrieval_repository = RetrievalRepository()
