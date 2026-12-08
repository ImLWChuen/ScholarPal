"""Published scholarship catalogue hydration and latest-approved-version resolution."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.eligibility_impact.models import Requirement
from app.domain.scholarship_discovery.models import (
    Retrieval,
    Scholarship,
    ScholarshipVersion,
    Source,
    published_scholarship_filter,
)
from app.domain.scholarship_discovery.schemas import ScholarshipRead
from app.domain.shared_enums import VersionStatus

_DISCOVERY_REQUIREMENT_TYPES = ("study_level", "field_of_study", "stem_field")
_CYCLE_YEAR_RE = re.compile(r"(?<!\d)(20\d{2})(?!\d)")


def _cycle_year_sort_key(application_cycle: str | None) -> int:
    match = _CYCLE_YEAR_RE.search(application_cycle or "")
    return int(match.group(1)) if match else 0


def _approved_version_rank(ver: ScholarshipVersion) -> tuple[int, int, float, str]:
    created = ver.created_at
    if created is None:
        created_ts = 0.0
    elif created.tzinfo is None:
        created_ts = created.replace(tzinfo=UTC).timestamp()
    else:
        created_ts = created.timestamp()
    return (
        _cycle_year_sort_key(ver.application_cycle),
        ver.version_number,
        created_ts,
        ver.id,
    )


async def load_latest_approved_versions(
    db: AsyncSession,
    scholarship_ids: Sequence[str],
) -> dict[str, ScholarshipVersion]:
    """Return latest approved version per scholarship ID, ordered by cycle and revision."""
    ids = list(dict.fromkeys(scholarship_ids))
    if not ids:
        return {}

    approved_versions = (
        await db.scalars(
            select(ScholarshipVersion).where(
                ScholarshipVersion.scholarship_id.in_(ids),
                ScholarshipVersion.status == VersionStatus.APPROVED.value,
            )
        )
    ).all()

    latest_by_sch: dict[str, ScholarshipVersion] = {}
    for version in approved_versions:
        existing = latest_by_sch.get(version.scholarship_id)
        if existing is None or _approved_version_rank(version) > _approved_version_rank(existing):
            latest_by_sch[version.scholarship_id] = version
    return latest_by_sch


async def get_latest_approved_version(
    db: AsyncSession, scholarship_id: str
) -> ScholarshipVersion | None:
    """Return latest approved version for a single scholarship ID, or None."""
    return (await load_latest_approved_versions(db, [scholarship_id])).get(scholarship_id)


def resolve_effective_deadline(
    scholarship: Scholarship | None,
    approved_version: ScholarshipVersion | None,
) -> datetime | None:
    """Use selected approved version's deadline (even None); fall back only when unversioned."""
    if approved_version is not None:
        return approved_version.deadline
    return scholarship.deadline if scholarship is not None else None


def resolve_effective_title(
    scholarship: Scholarship | None,
    approved_version: ScholarshipVersion | None,
) -> str | None:
    """Use the selected approved version's non-empty title, else the parent scholarship title."""
    if approved_version is not None and approved_version.title:
        return approved_version.title
    return scholarship.title if scholarship is not None else None


def _append_unique_strings(target: list[str], value: Any) -> None:
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned and cleaned not in target:
            target.append(cleaned)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in target:
                    target.append(cleaned)


async def _hydrate_published_scholarships(
    db: AsyncSession, scholarships: list[Scholarship]
) -> list[ScholarshipRead]:
    """Attach latest approved version specification, timestamps, and discovery facets."""
    if not scholarships:
        return []

    scholarship_ids = [item.id for item in scholarships]
    latest_version_by_sch = await load_latest_approved_versions(db, scholarship_ids)

    version_ids = [ver.id for ver in latest_version_by_sch.values()]
    study_levels_by_ver: dict[str, list[str]] = {vid: [] for vid in version_ids}
    fields_by_ver: dict[str, list[str]] = {vid: [] for vid in version_ids}
    if version_ids:
        req_rows = (
            await db.scalars(
                select(Requirement)
                .where(
                    Requirement.scholarship_version_id.in_(version_ids),
                    Requirement.type.in_(_DISCOVERY_REQUIREMENT_TYPES),
                )
                .order_by(Requirement.scholarship_version_id, Requirement.id)
            )
        ).all()
        for req in req_rows:
            if req.type == "study_level":
                _append_unique_strings(study_levels_by_ver[req.scholarship_version_id], req.value)
            elif req.type == "field_of_study":
                _append_unique_strings(fields_by_ver[req.scholarship_version_id], req.value)
            elif req.type == "stem_field" and req.value is True:
                _append_unique_strings(fields_by_ver[req.scholarship_version_id], "STEM")

    retrieval_ids = list(
        {ver.retrieval_id for ver in latest_version_by_sch.values() if ver.retrieval_id}
    )
    retrieval_at_by_id: dict[str, datetime] = {}
    if retrieval_ids:
        ret_rows = (
            await db.execute(
                select(Retrieval.id, Retrieval.retrieved_at).where(Retrieval.id.in_(retrieval_ids))
            )
        ).all()
        retrieval_at_by_id = {row[0]: row[1] for row in ret_rows if row[1] is not None}

    source_ids = list({sch.source_id for sch in scholarships if sch.source_id})
    source_at_by_id: dict[str, datetime] = {}
    if source_ids:
        src_rows = (
            await db.execute(
                select(Source.id, Source.last_retrieved_at).where(Source.id.in_(source_ids))
            )
        ).all()
        source_at_by_id = {row[0]: row[1] for row in src_rows if row[1] is not None}

    hydrated: list[ScholarshipRead] = []
    for sch in scholarships:
        ver = latest_version_by_sch.get(sch.id)
        last_checked = (
            (retrieval_at_by_id.get(ver.retrieval_id) if ver and ver.retrieval_id else None)
            or (source_at_by_id.get(sch.source_id) if sch.source_id else None)
            or sch.last_verified_at
        )
        last_reviewed = (ver.approved_at if ver else None) or sch.last_verified_at
        hydrated.append(
            ScholarshipRead(
                id=sch.id,
                source_id=sch.source_id,
                title=resolve_effective_title(sch, ver) or sch.title,
                provider=sch.provider,
                programme_key=sch.programme_key,
                official_portal_url=sch.official_portal_url,
                deadline=resolve_effective_deadline(sch, ver),
                status=sch.status,
                freshness=sch.freshness,
                last_verified_at=sch.last_verified_at,
                created_at=sch.created_at,
                updated_at=sch.updated_at,
                approved_version_id=ver.id if ver else None,
                application_cycle=ver.application_cycle if ver else None,
                description=ver.description if ver else None,
                coverage_details=ver.coverage_details if ver else None,
                study_levels=study_levels_by_ver.get(ver.id, []) if ver else [],
                fields_of_study=fields_by_ver.get(ver.id, []) if ver else [],
                last_checked_at=last_checked,
                last_reviewed_at=last_reviewed,
            )
        )
    return hydrated


async def list_published_catalogue(db: AsyncSession, *, limit: int = 100) -> list[ScholarshipRead]:
    """List published, non-demo scholarships with their latest approved specification."""
    result = await db.scalars(
        select(Scholarship)
        .where(*published_scholarship_filter(include_demo=False))
        .order_by(Scholarship.title, Scholarship.id)
        .limit(limit)
    )
    return await _hydrate_published_scholarships(db, list(result.all()))


async def get_published_catalogue_item(
    db: AsyncSession, scholarship_id: str
) -> ScholarshipRead | None:
    """Retrieve a single published, non-demo scholarship with its latest approved specification."""
    scholarship = await db.scalar(
        select(Scholarship).where(
            Scholarship.id == scholarship_id,
            *published_scholarship_filter(include_demo=False),
        )
    )
    if scholarship is None:
        return None
    hydrated = await _hydrate_published_scholarships(db, [scholarship])
    return hydrated[0]
