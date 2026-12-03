from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.scholarship_discovery.models import (
    Retrieval,
    RetrievalProcessingClaim,
    Scholarship,
    ScholarshipVersion,
    Source,
)
from app.repositories.base import BaseRepository


class RetrievalRepository(BaseRepository[Retrieval]):
    """Repository for Source lookup, Retrieval history, processing claims, and versions."""

    def __init__(self) -> None:
        super().__init__(model=Retrieval)

    async def get_source_by_id(self, db: AsyncSession, source_id: str) -> Source | None:
        result = await db.execute(select(Source).where(Source.id == source_id))
        return result.scalars().first()

    async def get_active_sources(self, db: AsyncSession) -> list[Source]:
        result = await db.execute(
            select(Source).where(Source.is_active.is_(True)).order_by(Source.id.asc())
        )
        return list(result.scalars().all())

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
        claimed_utc = (
            prev_claimed_at.replace(tzinfo=UTC)
            if prev_claimed_at.tzinfo is None
            else prev_claimed_at.astimezone(UTC)
        )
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
        claim: RetrievalProcessingClaim,
        processed_at: datetime | None = None,
    ) -> RetrievalProcessingClaim:
        claim.processed_at = processed_at or datetime.now(UTC)
        await db.flush()
        return claim

    async def release_unfinished_claim(self, db: AsyncSession, claim_id: str) -> None:
        """Delete an unfinished claim so interrupted processing can be retried."""
        await db.execute(
            delete(RetrievalProcessingClaim).where(
                RetrievalProcessingClaim.id == claim_id,
                RetrievalProcessingClaim.processed_at.is_(None),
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
    ) -> Scholarship | None:
        """
        Match a Scholarship using stable provider + programme_key first,
        then portal URL (or title when sharing one provider URL).
        """
        if programme_key:
            stmt = select(Scholarship).where(
                Scholarship.provider == provider,
                Scholarship.programme_key == programme_key,
            )
            matched = (await db.execute(stmt)).scalars().first()
            if matched is not None:
                return matched

            if official_portal_url:
                legacy_stmt = select(Scholarship).where(
                    Scholarship.provider == provider,
                    Scholarship.official_portal_url == official_portal_url,
                    Scholarship.programme_key.is_(None),
                )
                legacy_matches = list((await db.execute(legacy_stmt)).scalars().all())
                if len(legacy_matches) == 1:
                    legacy_matches[0].programme_key = programme_key
                    return legacy_matches[0]
            return None

        if official_portal_url:
            if title:
                exact_stmt = select(Scholarship).where(
                    Scholarship.provider == provider,
                    Scholarship.official_portal_url == official_portal_url,
                    Scholarship.title == title,
                )
                exact = (await db.execute(exact_stmt)).scalars().first()
                if exact is not None:
                    return exact

            url_stmt = select(Scholarship).where(
                Scholarship.provider == provider,
                Scholarship.official_portal_url == official_portal_url,
                Scholarship.programme_key.is_(None),
            )
            url_matches = list((await db.execute(url_stmt)).scalars().all())
            if len(url_matches) == 1 and title is None:
                return url_matches[0]

        return None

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


retrieval_repository = RetrievalRepository()
