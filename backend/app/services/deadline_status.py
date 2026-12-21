"""
Centralized Malaysia Time (Asia/Kuala_Lumpur, UTC+8) deadline, cycle, and freshness status engine.

Single source of truth reused across:
- Scholarship catalogue discovery & search
- Scholarship detail & trust metadata serialization
- Eligibility evaluation & recommendations
- Saved applications & tracker hydration
- Admin review queue & publish-gate flags
- Reminder generation, suppression, and dispatch
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.domain.shared_enums import (
    ApplicationStatus,
    DeadlineType,
    FreshnessStatus,
    RecordOrigin,
)

MYT_ZONE = ZoneInfo("Asia/Kuala_Lumpur")

_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_ROLLING_RE = re.compile(
    r"\b(?:rolling|year[- ]round|open\s+all\s+year|throughout\s+the\s+year|"
    r"sepanjang\s+tahun|terbuka\s+sepanjang\s+masa)\b",
    re.IGNORECASE,
)


def as_utc(dt: datetime) -> datetime:
    """Normalize a datetime to UTC; naive datetimes are assumed to be in UTC for stored rows."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def now_myt(now: datetime | None = None) -> datetime:
    """Return the canonical current timestamp in Asia/Kuala_Lumpur (UTC+8)."""
    ref = as_utc(now) if now is not None else datetime.now(UTC)
    return ref.astimezone(MYT_ZONE)


def parse_deadline_myt(val: Any) -> datetime | None:
    """
    Parse a scholarship deadline into a timezone-aware UTC datetime using MYT rules:
    - Date-only `date` or `YYYY-MM-DD` string -> 23:59:59+08:00 (15:59:59Z), never 23:59:59Z.
    - Naive `datetime` or naive ISO timestamp string -> assumed Asia/Kuala_Lumpur (UTC+8).
    - Timezone-aware `datetime` or ISO string with offset/Z -> converted cleanly to UTC.
    """
    if val is None:
        return None
    if isinstance(val, datetime):
        aware = val.replace(tzinfo=MYT_ZONE) if val.tzinfo is None else val
        return aware.astimezone(UTC)
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, 23, 59, 59, tzinfo=MYT_ZONE).astimezone(UTC)
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            return None
        if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
            parsed_date = date.fromisoformat(cleaned)
            return datetime(
                parsed_date.year,
                parsed_date.month,
                parsed_date.day,
                23,
                59,
                59,
                tzinfo=MYT_ZONE,
            ).astimezone(UTC)
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        aware = parsed.replace(tzinfo=MYT_ZONE) if parsed.tzinfo is None else parsed
        return aware.astimezone(UTC)
    raise ValueError(f"Unsupported deadline value type: {type(val).__name__}")


def extract_explicit_cycle_years(application_cycle: str | None) -> list[int]:
    """Return sorted unique 4-digit years (20xx) present in an application cycle label."""
    if not application_cycle:
        return []
    return sorted({int(m.group(1)) for m in _YEAR_RE.finditer(application_cycle)})


def is_unverified_past_cycle(
    application_cycle: str | None,
    cycle_status: str | None,
    deadline: datetime | None,
    *,
    now: datetime | None = None,
) -> bool:
    """
    Return True when a listing represents an unverified previous application cycle
    (e.g. cycle '2025' in 2026 without a future deadline) or an explicitly CLOSED cycle.
    Recurring annual schedules without an explicit past year return False.
    """
    ref_myt = now_myt(now)
    ref_utc = ref_myt.astimezone(UTC)

    if deadline is not None and as_utc(deadline) >= ref_utc:
        return False

    normalized_cs = (cycle_status or "").strip().upper()
    if normalized_cs == "CLOSED":
        return True

    years = extract_explicit_cycle_years(application_cycle)
    if years and max(years) < ref_myt.year:
        return True
    return False


@dataclass(frozen=True)
class EffectiveDeadlineStatus:
    """Computed deadline, lifecycle, cycle, and freshness verdict in Asia/Kuala_Lumpur."""

    deadline: datetime | None
    deadline_type: DeadlineType
    application_status: ApplicationStatus
    freshness_status: FreshnessStatus
    deadline_passed: bool
    is_past_cycle: bool
    deadline_missing: bool
    is_active_for_discovery: bool


def compute_effective_deadline_status(
    scholarship: Any,
    approved_version: Any | None = None,
    *,
    now: datetime | None = None,
) -> EffectiveDeadlineStatus:
    """
    Compute canonical deadline_type, application_status, freshness_status, and discovery
    eligibility in Asia/Kuala_Lumpur (UTC+8) without trusting stored status columns blindly.

    Rule 4 invariant: retrieval failure (`freshness == 'uncertain'`) preserves the last
    known record and flags `freshness_status='uncertain'`; it NEVER auto-closes a listing.
    """
    ref_myt = now_myt(now)
    ref_utc = ref_myt.astimezone(UTC)

    # 1. Effective deadline: latest approved version overrides scholarship baseline when present.
    raw_deadline = (
        getattr(approved_version, "deadline", None)
        if approved_version is not None
        else getattr(scholarship, "deadline", None)
    )
    deadline_utc = as_utc(raw_deadline) if isinstance(raw_deadline, datetime) else None

    application_cycle = (
        getattr(approved_version, "application_cycle", None)
        if approved_version is not None
        else None
    )
    cycle_status = (
        getattr(approved_version, "cycle_status", None) if approved_version is not None else None
    )

    # 2. Freshness status (verified / stale / uncertain)
    raw_freshness = str(getattr(scholarship, "freshness", "fresh") or "fresh").strip().lower()
    if raw_freshness == FreshnessStatus.UNCERTAIN.value:
        freshness_status = FreshnessStatus.UNCERTAIN
    elif raw_freshness == FreshnessStatus.STALE.value:
        freshness_status = FreshnessStatus.STALE
    else:
        freshness_status = FreshnessStatus.VERIFIED

    # 3. Deadline type (fixed / rolling / unknown)
    ver_dt = (
        str(getattr(approved_version, "deadline_type", "") or "").strip().lower()
        if approved_version is not None
        else ""
    )
    sch_dt = str(getattr(scholarship, "deadline_type", "") or "").strip().lower()
    is_rolling_hint = (
        ver_dt == DeadlineType.ROLLING.value
        or sch_dt == DeadlineType.ROLLING.value
        or bool(application_cycle and _ROLLING_RE.search(application_cycle))
    )
    if is_rolling_hint and deadline_utc is None:
        deadline_type = DeadlineType.ROLLING
    elif deadline_utc is not None:
        deadline_type = DeadlineType.FIXED
    else:
        deadline_type = DeadlineType.UNKNOWN

    # 4. Expiry & cycle flags in MYT
    deadline_passed = deadline_utc is not None and deadline_utc < ref_utc
    is_past_cycle = is_unverified_past_cycle(
        application_cycle, cycle_status, deadline_utc, now=ref_utc
    )
    deadline_missing = deadline_utc is None and deadline_type != DeadlineType.ROLLING

    # 5. Effective application_status (Rule 4: uncertain freshness never auto-closes)
    record_origin = (
        str(getattr(scholarship, "record_origin", RecordOrigin.LIVE_CRAWL.value) or "live_crawl")
        .strip()
        .lower()
    )
    raw_status = str(getattr(scholarship, "status", "open") or "open").strip().lower()
    is_demo = bool(getattr(scholarship, "is_demo", False)) or raw_status == "demo"
    normalized_cs = str(cycle_status or "").strip().upper()

    if record_origin == RecordOrigin.HISTORICAL.value:
        application_status = ApplicationStatus.CLOSED
    elif raw_status == "closed" or normalized_cs == "CLOSED":
        application_status = ApplicationStatus.CLOSED
    elif deadline_passed or is_past_cycle:
        application_status = ApplicationStatus.CLOSED
    elif deadline_type == DeadlineType.ROLLING:
        application_status = ApplicationStatus.ROLLING
    elif raw_status == "upcoming":
        application_status = ApplicationStatus.UPCOMING
    elif deadline_utc is not None:
        application_status = ApplicationStatus.OPEN
    else:
        application_status = ApplicationStatus.UNKNOWN

    # 6. Default student discovery visibility (hide expired, closed, historical, demo, past-cycle)
    is_active_for_discovery = (
        not is_demo
        and record_origin not in {RecordOrigin.DEMO.value, RecordOrigin.HISTORICAL.value}
        and application_status != ApplicationStatus.CLOSED
        and not deadline_passed
        and not is_past_cycle
    )

    return EffectiveDeadlineStatus(
        deadline=deadline_utc,
        deadline_type=deadline_type,
        application_status=application_status,
        freshness_status=freshness_status,
        deadline_passed=deadline_passed,
        is_past_cycle=is_past_cycle,
        deadline_missing=deadline_missing,
        is_active_for_discovery=is_active_for_discovery,
    )
