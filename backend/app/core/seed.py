"""
Seed data entry point for ScholarPal PostgreSQL database.
Populates baseline users, sources, scholarships, versions, requirements, and applications.
Includes 15 realistic fictional scholarships and 5 boundary-case student profiles,
all marked with explicit demo flags so they never appear as current opportunities.

Adheres strictly to ScholarPal Non-Negotiable Rules:
- Rule 1 & 2: Predefined rules with 3-state evaluation (satisfied, unmet, unresolved).
- Rule 4: Preserves records with 'fresh' freshness.
- Rule 5: Unknown values remain None, never zero.
- Rule 7: External provider submission portal URLs.
- Rule 8: Student ownership on student records.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_DNS, uuid5

from sqlalchemy import or_, select

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.core.fixtures import (
    FIXTURE_ADMINISTRATORS,
    FIXTURE_DOCUMENTS,
    FIXTURE_REQUIREMENTS,
    FIXTURE_SCHOLARSHIP_VERSIONS,
    FIXTURE_SCHOLARSHIPS,
    FIXTURE_SOURCES,
    FIXTURE_STUDENT_PROFILES,
    FIXTURE_STUDENT_USERS,
)
from app.core.security import get_password_hash, verify_password
from app.domain import (
    Application,
    ApplicationStage,
    ApplicationStatus,
    ApplicationTask,
    ComparisonSet,
    ComparisonSetItem,
    DeadlineType,
    Notification,
    RecordOrigin,
    RequiredDocument,
    Requirement,
    Scholarship,
    ScholarshipVersion,
    Source,
    StudentProfile,
    User,
    UserRole,
    VersionStatus,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("seed")

SAMPLE_USERS = [
    {
        "id": "student-demo-123",
        "email": "ahmad.student@scholarpal.my",
        "full_name": "Ahmad bin Abdullah",
        "role": UserRole.STUDENT.value,
        "is_active": True,
    },
    {
        "id": "admin-demo-001",
        "email": "admin.siti@scholarpal.my",
        "full_name": "Siti Aminah (Scholarship Reviewer)",
        "role": UserRole.ADMINISTRATOR.value,
        "is_active": True,
    },
]

SAMPLE_SOURCES = [
    {
        "id": "src-yayasan-khazanah",
        "name": "Yayasan Khazanah",
        "base_url": "https://www.yayasankhazanah.com.my",
        "config": {
            "spider_name": "yayasan_khazanah",
            "listing_url": "https://www.yayasankhazanah.com.my/scholarship-programmes",
            "crawl_delay": 2,
            "timeout": 15,
        },
        "schedule": "0 2 * * *",
        "is_active": True,
    },
    {
        "id": "src-jpa-penajaan",
        "name": "JPA Penajaan (eSila)",
        "base_url": "https://penajaan.jpa.gov.my",
        "config": {
            "spider_name": "jpa",
            "listing_url": "https://penajaan.jpa.gov.my",
            "crawl_delay": 3,
            "timeout": 20,
        },
        "schedule": "0 3 * * *",
        "is_active": True,
    },
    {
        "id": "src-yayasan-petronas",
        "name": "PETRONAS",
        "base_url": "https://www.petronas.com/careers/students-graduates",
        "config": {
            "spider_name": "petronas",
            "listing_url": "https://www.petronas.com/careers/students-graduates",
            "crawl_delay": 2,
            "timeout": 15,
        },
        "schedule": "0 5 * * *",
        "is_active": True,
    },
    {
        "id": "src-yayasan-sarawak",
        "name": "Yayasan Sarawak",
        "base_url": "https://yayasansarawak.org.my",
        "config": {
            "spider_name": "yayasan_sarawak",
            "listing_url": "https://yayasansarawak.org.my/en/biasiswa/",
            "crawl_delay": 3,
            "timeout": 20,
        },
        "schedule": "0 6 * * *",
        "is_active": True,
    },
    {
        "id": "src-kuok-foundation",
        "name": "Kuok Foundation Berhad",
        "base_url": "https://kuokfoundation.com",
        "config": {
            "spider_name": "generic_malaysia",
            "portal_key": "kuok_foundation",
            "listing_url": "https://kuokfoundation.com/study-awards/",
            "crawl_delay": 2,
            "timeout": 20,
        },
        "schedule": "0 7 * * *",
        "is_active": True,
    },
    {
        "id": "src-penang-future-foundation",
        "name": "Penang Future Foundation",
        "base_url": "https://penangfuturefoundation.my",
        "config": {
            "spider_name": "generic_malaysia",
            "portal_key": "penang_future_foundation",
            "listing_url": "https://penangfuturefoundation.my/scholarship-eligibility/",
            "crawl_delay": 2,
            "timeout": 20,
        },
        "schedule": "0 7 * * *",
        "is_active": True,
    },
    {
        "id": "src-ytar",
        "name": "Yayasan Tunku Abdul Rahman",
        "base_url": "https://www.yayasantar.org.my",
        "config": {
            "spider_name": "generic_malaysia",
            "portal_key": "ytar",
            "listing_url": "https://www.yayasantar.org.my/ytar-tar-scholarship",
            "crawl_delay": 2,
            "timeout": 20,
        },
        "schedule": "0 8 * * *",
        "is_active": True,
    },
    {
        "id": "src-yayasan-gamuda",
        "name": "Yayasan Gamuda",
        "base_url": "https://gamuda.com",
        "config": {
            "spider_name": "generic_malaysia",
            "portal_key": "yayasan_gamuda",
            "listing_url": "https://gamuda.com/yayasan-gamuda/scholarship/",
            "crawl_delay": 2,
            "timeout": 20,
        },
        "schedule": "0 8 * * *",
        "is_active": True,
    },
    {
        "id": "src-huazong-education-fund",
        "name": "Huazong Education Fund (华总教育基金)",
        "base_url": "https://www.dama-huazong.com",
        "config": {
            "spider_name": "generic_malaysia",
            "portal_key": "huazong_education_fund",
            "listing_url": "https://www.dama-huazong.com/fund",
            "crawl_delay": 2,
            "timeout": 20,
        },
        "schedule": "0 9 * * *",
        "is_active": True,
    },
]

_LEGACY_PORTAL_URL_REPLACEMENTS: dict[str, tuple[str, str]] = {
    "sch-khazanah-global-2026": (
        "https://www.yayasankhazanah.com.my/scholarships/global",
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme",
    ),
    "sch-jpa-ppn-2026": (
        "https://esilav2.jpa.gov.my",
        "https://penajaan.jpa.gov.my/info-penajaan/latihan-sebelum-perkhidmatan/"
        "program-pelajar/program-penajaan-nasional-ppn.html",
    ),
}

SAMPLE_SCHOLARSHIPS = [
    {
        "id": "sch-khazanah-global-2026",
        "source_id": "src-yayasan-khazanah",
        "title": "Yayasan Khazanah Global Scholarship Programme 2026",
        "provider": "Yayasan Khazanah",
        "programme_key": "khazanah-global-scholarship-programme",
        "official_portal_url": _LEGACY_PORTAL_URL_REPLACEMENTS["sch-khazanah-global-2026"][1],
        "deadline": datetime(2026, 6, 30, 23, 59, 59, tzinfo=UTC),
        "deadline_type": DeadlineType.FIXED.value,
        "status": "open",
        "application_status": ApplicationStatus.CLOSED.value,
        "record_origin": RecordOrigin.HISTORICAL.value,
        "freshness": "fresh",
        "last_verified_at": datetime.now(UTC),
    },
    {
        "id": "sch-jpa-ppn-2026",
        "source_id": "src-jpa-penajaan",
        "title": "JPA Program Penajaan Nasional (PPN) 2026",
        "provider": "Jabatan Perkhidmatan Awam (JPA)",
        "programme_key": "program-penajaan-nasional-ppn",
        "official_portal_url": _LEGACY_PORTAL_URL_REPLACEMENTS["sch-jpa-ppn-2026"][1],
        "deadline": datetime(2026, 7, 15, 23, 59, 59, tzinfo=UTC),
        "deadline_type": DeadlineType.FIXED.value,
        "status": "open",
        "application_status": ApplicationStatus.CLOSED.value,
        "record_origin": RecordOrigin.HISTORICAL.value,
        "freshness": "fresh",
        "last_verified_at": datetime.now(UTC),
    },
    {
        "id": "sch-petronas-pesp-2026",
        "source_id": "src-yayasan-petronas",
        "title": "Petronas Education Sponsorship Programme (PESP) 2026",
        "provider": "Yayasan PETRONAS",
        "official_portal_url": "https://educationsponsorship.petronas.com.my",
        "deadline": datetime(2026, 5, 31, 23, 59, 59, tzinfo=UTC),
        "deadline_type": DeadlineType.FIXED.value,
        "status": "open",
        "application_status": ApplicationStatus.CLOSED.value,
        "record_origin": RecordOrigin.HISTORICAL.value,
        "freshness": "fresh",
        "last_verified_at": datetime.now(UTC),
    },
]

SAMPLE_VERSIONS = [
    {
        "id": "ver-khazanah-global-2026-v1",
        "scholarship_id": "sch-khazanah-global-2026",
        "application_cycle": "2026",
        "version_number": 1,
        "title": "Yayasan Khazanah Global Scholarship Programme 2026",
        "description": "Full scholarship for premier undergraduate degrees abroad.",
        "coverage_details": {
            "currency": "MYR",
            "tuition": "Full",
            "monthly_allowance": 3500,
            "living_allowance": True,
            "airfare": True,
            "bond_years": 5,
            "duration": "Up to 4 years (full undergraduate degree)",
            "renewal_terms": "Maintain Second Class Upper / CGPA 3.50+ each academic year",
            "notes": "Service bond with Khazanah Nasional or designated GLCs upon graduation.",
            "other_benefits": ["Return airfare", "Leadership development programme", "Mentorship"],
            "summary": (
                "Full overseas tuition, living stipend, return flights, and leadership training."
            ),
        },
        "deadline": datetime(2026, 6, 30, 23, 59, 59, tzinfo=UTC),
        "status": VersionStatus.APPROVED.value,
        "approved_by": "admin-demo-001",
        "approved_at": datetime.now(UTC),
    },
    {
        "id": "ver-jpa-ppn-2026-v1",
        "scholarship_id": "sch-jpa-ppn-2026",
        "application_cycle": "2026",
        "version_number": 1,
        "title": "JPA Program Penajaan Nasional (PPN) 2026",
        "description": "Federal civil service sponsorship for top SPM scorers.",
        "coverage_details": {
            "currency": "MYR",
            "tuition": "Full",
            "monthly_allowance": 2200,
            "stipend": "Monthly",
            "book_allowance": True,
            "bond_years": 6,
            "duration": "Pre-university + Undergraduate duration (4–5 years)",
            "renewal_terms": "Maintain CGPA 3.30+ and good academic standing each semester",
            "notes": "Convertible loan / civil service bond per JPA sponsorship agreement.",
            "other_benefits": ["Book allowance", "Thesis allowance", "Return airfare (overseas)"],
            "summary": "Federal tuition coverage with monthly stipend and academic allowances.",
        },
        "deadline": datetime(2026, 7, 15, 23, 59, 59, tzinfo=UTC),
        "status": VersionStatus.APPROVED.value,
        "approved_by": "admin-demo-001",
        "approved_at": datetime.now(UTC),
    },
    {
        "id": "ver-petronas-pesp-2026-v1",
        "scholarship_id": "sch-petronas-pesp-2026",
        "application_cycle": "2026",
        "version_number": 1,
        "title": "Petronas Education Sponsorship Programme (PESP) 2026",
        "description": (
            "Education sponsorship for high-achieving Malaysian students in STEM "
            "and energy-related fields."
        ),
        "coverage_details": {
            "currency": "MYR",
            "tuition": "Full tuition at UTP or approved partner universities",
            "monthly_allowance": 1500,
            "bond_years": 4,
            "duration": "Foundation + Undergraduate degree (up to 5 years)",
            "renewal_terms": "Maintain minimum CGPA 3.00 each semester with satisfactory conduct",
            "notes": "Service bond with PETRONAS upon graduation.",
            "other_benefits": ["Laptop grant", "Book allowance", "Industrial internship placement"],
            "summary": (
                "Full tuition, monthly subsistence allowance, laptop grant, "
                "and PETRONAS career track."
            ),
        },
        "deadline": datetime(2026, 5, 31, 23, 59, 59, tzinfo=UTC),
        "status": VersionStatus.APPROVED.value,
        "approved_by": "admin-demo-001",
        "approved_at": datetime.now(UTC),
    },
]

SAMPLE_REQUIREMENTS = [
    {
        "id": "req-khazanah-cgpa",
        "scholarship_version_id": "ver-khazanah-global-2026-v1",
        "type": "academic_cgpa",
        "operator": "gte",
        "value": 3.75,
        "is_mandatory": True,
        "source_excerpt": "Obtained a minimum CGPA of 3.75 or equivalent.",
        "is_subjective": False,
    },
    {
        "id": "req-khazanah-citizenship",
        "scholarship_version_id": "ver-khazanah-global-2026-v1",
        "type": "nationality",
        "operator": "eq",
        "value": "Malaysian",
        "is_mandatory": True,
        "source_excerpt": "Must be a Malaysian citizen.",
        "is_subjective": False,
    },
    {
        "id": "req-jpa-cgpa",
        "scholarship_version_id": "ver-jpa-ppn-2026-v1",
        "type": "academic_cgpa",
        "operator": "gte",
        "value": 3.80,
        "is_mandatory": True,
        "source_excerpt": "Memperoleh sekurang-kurangnya PNGK 3.80.",
        "is_subjective": False,
    },
    {
        "id": "req-jpa-citizenship",
        "scholarship_version_id": "ver-jpa-ppn-2026-v1",
        "type": "nationality",
        "operator": "eq",
        "value": "Malaysian",
        "is_mandatory": True,
        "source_excerpt": "Warganegara Malaysia.",
        "is_subjective": False,
    },
]

SAMPLE_DOCUMENTS = [
    {
        "id": "doc-khazanah-spm",
        "scholarship_version_id": "ver-khazanah-global-2026-v1",
        "name": "Certified SPM Result Slip",
        "description": "Original or certified copy of SPM examination results.",
        "is_mandatory": True,
        "format_instructions": "PDF under 5MB",
    },
    {
        "id": "doc-khazanah-ic",
        "scholarship_version_id": "ver-khazanah-global-2026-v1",
        "name": "Identity Card (MyKad) Copy",
        "description": "Front and back copy of MyKad.",
        "is_mandatory": True,
        "format_instructions": "PDF under 2MB",
    },
]

DEMO_STUDENT_PROFILE = {
    "id": "profile-student-demo",
    "user_id": "student-demo-123",
    "study_level": "Undergraduate",
    "education_level": "Undergraduate",
    "nationality": "Malaysian",
    "citizenship": "Malaysian",
    "state_of_origin": "Penang",
    "field_of_study": "Software Engineering",
    "intended_field": "Computer Science",
    # Rule 5: Unknown values remain None, never 0
    "household_income": None,
    "cgpa": 3.82,
}

DEMO_APPLICATION = {
    "id": "app-student-demo-khazanah",
    "student_id": "student-demo-123",
    "scholarship_id": "sch-khazanah-global-2026",
    "stage": ApplicationStage.PREPARING.value,
    "notes": "Targeting Oxford or Cambridge Computer Science admissions.",
}

DEMO_TASKS = [
    {
        "id": "task-demo-transcript",
        "application_id": "app-student-demo-khazanah",
        "title": "Upload Academic Transcripts",
        "description": "Obtain certified true copy from university examination department.",
        "task_key": "task_upload_transcript",
        "is_completed": False,
        "due_date": datetime(2026, 5, 1, 23, 59, 59, tzinfo=UTC),
    },
    {
        "id": "task-demo-essay",
        "application_id": "app-student-demo-khazanah",
        "title": "Draft Leadership Essay",
        "description": "Draft personal statement highlighting Malaysian nation-building.",
        "task_key": "task_draft_leadership_essay",
        "is_completed": True,
        "completed_at": datetime.now(UTC),
    },
]

DEMO_COMPARISON_SET = {
    "id": "cmp-student-demo-1",
    "student_id": "student-demo-123",
    "name": "My Top Malaysian Engineering Sponsorships",
}

DEMO_COMPARISON_SET_ITEMS = [
    {
        "id": "cmpi-student-demo-1-0",
        "comparison_set_id": "cmp-student-demo-1",
        "scholarship_id": "sch-khazanah-global-2026",
        "award_offer_id": None,
        "item_type": "scholarship",
        "item_ref_id": "sch-khazanah-global-2026",
        "position": 0,
    },
    {
        "id": "cmpi-student-demo-1-1",
        "comparison_set_id": "cmp-student-demo-1",
        "scholarship_id": "sch-jpa-ppn-2026",
        "award_offer_id": None,
        "item_type": "scholarship",
        "item_ref_id": "sch-jpa-ppn-2026",
        "position": 1,
    },
    {
        "id": "cmpi-student-demo-1-2",
        "comparison_set_id": "cmp-student-demo-1",
        "scholarship_id": "sch-petronas-pesp-2026",
        "award_offer_id": None,
        "item_type": "scholarship",
        "item_ref_id": "sch-petronas-pesp-2026",
        "position": 2,
    },
]

DEMO_NOTIFICATION = {
    "id": "notif-student-demo-1",
    "user_id": "student-demo-123",
    "title": "Yayasan Khazanah 2026 Application Cycle Announcement",
    "content": "Review the Yayasan Khazanah Global Scholarship 2026 requirements and key dates.",
    "notification_type": "deadline_warning",
    "is_read": False,
}


_DEV_SEED_ENVIRONMENTS = frozenset({"development", "dev", "local", "test"})


def _resolve_dev_seed_admin() -> tuple[str, str, str] | None:
    """Return (email, password, full_name) for optional dev-only admin seeding."""
    if settings.ENVIRONMENT.strip().lower() not in _DEV_SEED_ENVIRONMENTS:
        return None
    email = (settings.SEED_ADMIN_EMAIL or "").strip().lower()
    password = settings.SEED_ADMIN_PASSWORD or ""
    if not email or not password:
        return None
    full_name = (settings.SEED_ADMIN_FULL_NAME or "").strip() or "ScholarPal Admin"
    return email, password, full_name


def _sync_dev_admin_user(
    session: AsyncSession | Session,
    existing: User | None,
    email: str,
    password: str,
    full_name: str,
) -> bool:
    """Create or promote the configured dev admin user with a hashed password."""
    if existing is None:
        session.add(
            User(
                id=f"admin-dev-{uuid5(NAMESPACE_DNS, email)}",
                email=email,
                hashed_password=get_password_hash(password),
                full_name=full_name,
                role=UserRole.ADMINISTRATOR.value,
                is_active=True,
                is_verified=True,
            )
        )
        return True

    existing.role = UserRole.ADMINISTRATOR.value
    existing.is_active = True
    existing.is_verified = True
    if not existing.hashed_password or not verify_password(password, existing.hashed_password):
        existing.hashed_password = get_password_hash(password)
    return False


def _build_seed_sources() -> list[dict[str, Any]]:
    """Combine primary and fixture sources without duplicating source IDs."""
    all_sources = list(SAMPLE_SOURCES)
    seen_ids = {src["id"] for src in all_sources}
    for src in FIXTURE_SOURCES:
        if src["id"] not in seen_ids:
            all_sources.append(src)
            seen_ids.add(src["id"])
    return all_sources


def _sync_source_record(
    session: AsyncSession | Session,
    existing: Source | None,
    src_data: dict[str, Any],
) -> bool:
    """Insert a new Source or backfill missing config defaults on an existing one."""
    if existing is None:
        session.add(Source(**src_data))
        return True

    default_config = src_data.get("config") or {}
    existing_config = existing.config or {}
    merged_config = {**default_config, **existing_config}
    if merged_config != existing_config:
        existing.config = merged_config
    return False


def _sync_scholarship_record(
    session: AsyncSession | Session,
    existing: Scholarship | None,
    item: dict[str, Any],
    *,
    can_backfill_programme_key: bool = True,
) -> bool:
    """Insert a new Scholarship, replace known legacy URLs, and backfill canonical programme_key."""
    if existing is None:
        session.add(Scholarship(**item))
        return True

    replacement = _LEGACY_PORTAL_URL_REPLACEMENTS.get(existing.id)
    if replacement is not None and existing.official_portal_url == replacement[0]:
        existing.official_portal_url = replacement[1]
    target_key = item.get("programme_key")
    if can_backfill_programme_key and target_key and not existing.programme_key:
        existing.programme_key = target_key
    target_origin = item.get("record_origin")
    if target_origin and existing.record_origin != target_origin:
        existing.record_origin = target_origin
    target_app_status = item.get("application_status")
    if target_app_status and existing.application_status == ApplicationStatus.UNKNOWN.value:
        existing.application_status = target_app_status
    target_deadline_type = item.get("deadline_type")
    if target_deadline_type and existing.deadline_type == DeadlineType.UNKNOWN.value:
        existing.deadline_type = target_deadline_type
    return False


def _prepare_programme_key_conflict_query(existing: Scholarship, item: dict[str, Any]):
    """Build a conflict query checking global (provider, key) and (source_id, key) ownership."""
    target_key = item.get("programme_key")
    if not target_key or existing.programme_key:
        return None
    target_source_id = existing.source_id or item.get("source_id")
    owner_filters = [Scholarship.provider == existing.provider]
    if target_source_id:
        owner_filters.append(Scholarship.source_id == target_source_id)
    return (
        select(Scholarship.id)
        .where(
            Scholarship.programme_key == target_key,
            Scholarship.id != existing.id,
            or_(*owner_filters),
        )
        .limit(1)
    )


async def _can_backfill_programme_key_async(
    session: AsyncSession,
    existing: Scholarship,
    item: dict[str, Any],
) -> bool:
    """Return True iff assigning item's programme_key causes no global or source conflict."""
    stmt = _prepare_programme_key_conflict_query(existing, item)
    return stmt is not None and (await session.scalar(stmt)) is None


def _can_backfill_programme_key_sync(
    session: Session,
    existing: Scholarship,
    item: dict[str, Any],
) -> bool:
    """Sync equivalent of _can_backfill_programme_key_async for SQLite test seeding."""
    stmt = _prepare_programme_key_conflict_query(existing, item)
    return stmt is not None and session.scalar(stmt) is None


async def seed_data(
    session: AsyncSession | None = None,
    *,
    include_demo_fixtures: bool | None = None,
) -> None:
    """Inserts monitored sources and, when enabled, isolated demo/historical fixtures."""
    seed_demos = (
        include_demo_fixtures
        if include_demo_fixtures is not None
        else settings.ENVIRONMENT.strip().lower() in _DEV_SEED_ENVIRONMENTS
    )
    if session is not None:
        await _seed_with_async_session(session, include_demo_fixtures=seed_demos)
    else:
        logger.info("Initializing database session for seed data...")
        async with AsyncSessionLocal() as db_session:
            await _seed_with_async_session(db_session, include_demo_fixtures=seed_demos)


async def _seed_with_async_session(
    session: AsyncSession,
    *,
    include_demo_fixtures: bool = True,
) -> None:
    """Internal helper to execute seed insertion in an async session."""
    # 1. Seed Users: Admins, baseline students, and boundary personas (dev/demo only)
    all_users = (
        SAMPLE_USERS + FIXTURE_ADMINISTRATORS + FIXTURE_STUDENT_USERS
        if include_demo_fixtures
        else []
    )
    for user_data in all_users:
        existing = await session.execute(select(User).where(User.id == user_data["id"]))
        if not existing.scalars().first():
            session.add(User(**user_data))
            logger.info(f"Seeded user: {user_data['full_name']} ({user_data['role']})")
    if dev_admin := _resolve_dev_seed_admin():
        email, password, full_name = dev_admin
        existing_dev_admin = (
            (await session.execute(select(User).where(User.email == email))).scalars().first()
        )
        if _sync_dev_admin_user(session, existing_dev_admin, email, password, full_name):
            logger.info(f"Seeded dev administrator: {email}")
    await session.flush()

    # 2. Seed Sources: Monitored Malaysian Scholarship Sources (crawl-permitted official portals)
    for src_data in _build_seed_sources():
        existing = (
            (await session.execute(select(Source).where(Source.id == src_data["id"])))
            .scalars()
            .first()
        )
        if _sync_source_record(session, existing, src_data):
            logger.info(f"Seeded source: {src_data['name']}")
    await session.flush()

    if not include_demo_fixtures:
        await session.commit()
        logger.info("Seeded monitored sources only (demo/historical fixtures skipped).")
        return

    # 3. Seed Scholarships: Historical 2026 samples + 15 Fictional Demo Scholarships
    all_scholarships = [dict(s) for s in SAMPLE_SCHOLARSHIPS] + [
        {
            **s,
            "is_demo": True,
            "record_origin": RecordOrigin.DEMO.value,
            "deadline_type": (
                DeadlineType.FIXED.value
                if s.get("deadline") is not None
                else DeadlineType.UNKNOWN.value
            ),
        }
        for s in FIXTURE_SCHOLARSHIPS
    ]
    for item in all_scholarships:
        item.setdefault("is_demo", item.get("status") == "demo")
        item.setdefault(
            "record_origin",
            RecordOrigin.DEMO.value if item.get("is_demo") else RecordOrigin.HISTORICAL.value,
        )
        existing = (
            (await session.execute(select(Scholarship).where(Scholarship.id == item["id"])))
            .scalars()
            .first()
        )
        can_backfill = (
            await _can_backfill_programme_key_async(session, existing, item)
            if existing is not None
            else True
        )
        if _sync_scholarship_record(
            session, existing, item, can_backfill_programme_key=can_backfill
        ):
            logger.info(f"Seeded scholarship: {item['title']} (status: {item.get('status')})")
    await session.flush()

    # 4. Seed Scholarship Versions
    all_versions = SAMPLE_VERSIONS + FIXTURE_SCHOLARSHIP_VERSIONS
    for ver_data in all_versions:
        existing = await session.execute(
            select(ScholarshipVersion).where(ScholarshipVersion.id == ver_data["id"])
        )
        if not existing.scalars().first():
            payload = dict(ver_data)
            payload.setdefault(
                "deadline_type",
                DeadlineType.FIXED.value
                if payload.get("deadline") is not None
                else DeadlineType.UNKNOWN.value,
            )
            session.add(ScholarshipVersion(**payload))
            logger.info(f"Seeded version: {ver_data['id']}")
    await session.flush()

    # 5. Seed Version Requirements
    all_requirements = SAMPLE_REQUIREMENTS + FIXTURE_REQUIREMENTS
    for req_data in all_requirements:
        existing = await session.execute(
            select(Requirement).where(Requirement.id == req_data["id"])
        )
        if not existing.scalars().first():
            session.add(Requirement(**req_data))
            logger.info(f"Seeded requirement: {req_data['id']} (type: {req_data.get('type')})")

    # 6. Seed Required Documents
    all_documents = SAMPLE_DOCUMENTS + FIXTURE_DOCUMENTS
    for doc_data in all_documents:
        existing = await session.execute(
            select(RequiredDocument).where(RequiredDocument.id == doc_data["id"])
        )
        if not existing.scalars().first():
            session.add(RequiredDocument(**doc_data))
            logger.info(f"Seeded required document: {doc_data['name']}")
    await session.flush()

    # 8. Seed Student Profiles: Baseline + 5 Boundary Cases
    all_profiles = [DEMO_STUDENT_PROFILE] + FIXTURE_STUDENT_PROFILES
    for prof_data in all_profiles:
        existing_profile = await session.execute(
            select(StudentProfile).where(StudentProfile.user_id == prof_data["user_id"])
        )
        if not existing_profile.scalars().first():
            session.add(StudentProfile(**prof_data))
            income_label = (
                f"RM {prof_data['household_income']:,.2f}"
                if prof_data.get("household_income") is not None
                else "None (Rule 5 Null)"
            )
            logger.info(
                f"Seeded student profile for user: {prof_data['user_id']} (income: {income_label})"
            )
    await session.flush()

    # 9. Seed Demo Application
    existing_app_res = await session.execute(
        select(Application).where(
            Application.student_id == DEMO_APPLICATION["student_id"],
            Application.scholarship_id == DEMO_APPLICATION["scholarship_id"],
        )
    )
    app_row = existing_app_res.scalars().first()
    if not app_row:
        app_row = Application(**DEMO_APPLICATION)
        session.add(app_row)
        await session.flush()
        logger.info("Seeded demo application in Preparing stage")
    else:
        logger.info(f"Reusing existing demo application: {app_row.id}")

    # 10. Seed Application Tasks using the resolved app_row.id
    for task_data in DEMO_TASKS:
        task_payload = dict(task_data)
        task_payload["application_id"] = app_row.id
        existing = await session.execute(
            select(ApplicationTask).where(
                ApplicationTask.application_id == app_row.id,
                ApplicationTask.task_key == task_payload["task_key"],
            )
        )
        if not existing.scalars().first():
            session.add(ApplicationTask(**task_payload))
            logger.info(f"Seeded application task: {task_payload['title']}")
    await session.flush()

    # 11. Seed Demo Comparison Set & Bridge Items
    existing_cmp = (
        (
            await session.execute(
                select(ComparisonSet).where(ComparisonSet.id == DEMO_COMPARISON_SET["id"])
            )
        )
        .scalars()
        .first()
    )
    if not existing_cmp:
        session.add(ComparisonSet(**DEMO_COMPARISON_SET))
        await session.flush()
        for cmp_item in DEMO_COMPARISON_SET_ITEMS:
            session.add(ComparisonSetItem(**cmp_item))
        logger.info("Seeded demo student comparison set")
    else:
        existing_board_items = (
            (
                await session.execute(
                    select(ComparisonSetItem).where(
                        ComparisonSetItem.comparison_set_id == DEMO_COMPARISON_SET["id"]
                    )
                )
            )
            .scalars()
            .all()
        )
        if not existing_board_items:
            for cmp_item in DEMO_COMPARISON_SET_ITEMS:
                session.add(ComparisonSetItem(**cmp_item))

    # 12. Seed Demo Notification
    existing_notif = await session.execute(
        select(Notification).where(Notification.id == DEMO_NOTIFICATION["id"])
    )
    if not existing_notif.scalars().first():
        session.add(Notification(**DEMO_NOTIFICATION))
        logger.info("Seeded demo student notification")

    await session.commit()
    logger.info("Seed data processing completed successfully.")


def seed_data_sync(session: Session) -> None:
    """
    Synchronous seed insertion helper for synchronous SQLite testing and verification.
    Seeds users, sources, 15 fictional scholarships, 5 boundary student profiles,
    and administrators.
    """
    # 1. Users
    all_users = SAMPLE_USERS + FIXTURE_ADMINISTRATORS + FIXTURE_STUDENT_USERS
    for user_data in all_users:
        if not session.execute(select(User).where(User.id == user_data["id"])).scalars().first():
            session.add(User(**user_data))
    if dev_admin := _resolve_dev_seed_admin():
        email, password, full_name = dev_admin
        existing_dev_admin = (
            session.execute(select(User).where(User.email == email)).scalars().first()
        )
        _sync_dev_admin_user(session, existing_dev_admin, email, password, full_name)
    session.flush()

    # 2. Sources
    for src_data in _build_seed_sources():
        existing = (
            session.execute(select(Source).where(Source.id == src_data["id"])).scalars().first()
        )
        _sync_source_record(session, existing, src_data)
    session.flush()

    # 3. Scholarships
    all_scholarships = [dict(s) for s in SAMPLE_SCHOLARSHIPS] + [
        {
            **s,
            "is_demo": True,
            "record_origin": RecordOrigin.DEMO.value,
            "deadline_type": (
                DeadlineType.FIXED.value
                if s.get("deadline") is not None
                else DeadlineType.UNKNOWN.value
            ),
        }
        for s in FIXTURE_SCHOLARSHIPS
    ]
    for item in all_scholarships:
        payload = dict(item)
        if payload.get("status") == "demo" and "is_demo" not in payload:
            payload["is_demo"] = True
        payload.setdefault(
            "record_origin",
            RecordOrigin.DEMO.value if payload.get("is_demo") else RecordOrigin.HISTORICAL.value,
        )
        existing = (
            session.execute(select(Scholarship).where(Scholarship.id == payload["id"]))
            .scalars()
            .first()
        )
        can_backfill = (
            _can_backfill_programme_key_sync(session, existing, payload)
            if existing is not None
            else True
        )
        _sync_scholarship_record(
            session, existing, payload, can_backfill_programme_key=can_backfill
        )
    session.flush()

    # 4. Scholarship Versions
    all_versions = SAMPLE_VERSIONS + FIXTURE_SCHOLARSHIP_VERSIONS
    for ver_data in all_versions:
        if (
            not session.execute(
                select(ScholarshipVersion).where(ScholarshipVersion.id == ver_data["id"])
            )
            .scalars()
            .first()
        ):
            payload = dict(ver_data)
            payload.setdefault(
                "deadline_type",
                DeadlineType.FIXED.value
                if payload.get("deadline") is not None
                else DeadlineType.UNKNOWN.value,
            )
            session.add(ScholarshipVersion(**payload))
    session.flush()

    # 5. Requirements
    all_requirements = SAMPLE_REQUIREMENTS + FIXTURE_REQUIREMENTS
    for req_data in all_requirements:
        if (
            not session.execute(select(Requirement).where(Requirement.id == req_data["id"]))
            .scalars()
            .first()
        ):
            session.add(Requirement(**req_data))

    # 6. Documents
    all_documents = SAMPLE_DOCUMENTS + FIXTURE_DOCUMENTS
    for doc_data in all_documents:
        if (
            not session.execute(
                select(RequiredDocument).where(RequiredDocument.id == doc_data["id"])
            )
            .scalars()
            .first()
        ):
            session.add(RequiredDocument(**doc_data))
    session.flush()

    # 8. Profiles
    all_profiles = [DEMO_STUDENT_PROFILE] + FIXTURE_STUDENT_PROFILES
    for prof_data in all_profiles:
        if (
            not session.execute(
                select(StudentProfile).where(StudentProfile.user_id == prof_data["user_id"])
            )
            .scalars()
            .first()
        ):
            session.add(StudentProfile(**prof_data))
    session.flush()

    # 9. Applications
    existing_app = (
        session.execute(
            select(Application).where(
                Application.student_id == DEMO_APPLICATION["student_id"],
                Application.scholarship_id == DEMO_APPLICATION["scholarship_id"],
            )
        )
        .scalars()
        .first()
    )
    if not existing_app:
        app_row = Application(**DEMO_APPLICATION)
        session.add(app_row)
        session.flush()
    else:
        app_row = existing_app

    # 10. Tasks
    for task_data in DEMO_TASKS:
        task_payload = dict(task_data)
        task_payload["application_id"] = app_row.id
        if (
            not session.execute(
                select(ApplicationTask).where(
                    ApplicationTask.application_id == app_row.id,
                    ApplicationTask.task_key == task_payload["task_key"],
                )
            )
            .scalars()
            .first()
        ):
            session.add(ApplicationTask(**task_payload))
    session.flush()

    # 11. Comparison Set & Bridge Items
    existing_cmp_sync = (
        session.execute(select(ComparisonSet).where(ComparisonSet.id == DEMO_COMPARISON_SET["id"]))
        .scalars()
        .first()
    )
    if not existing_cmp_sync:
        session.add(ComparisonSet(**DEMO_COMPARISON_SET))
        session.flush()
        for cmp_item in DEMO_COMPARISON_SET_ITEMS:
            session.add(ComparisonSetItem(**cmp_item))
    else:
        existing_board_items_sync = (
            session.execute(
                select(ComparisonSetItem).where(
                    ComparisonSetItem.comparison_set_id == DEMO_COMPARISON_SET["id"]
                )
            )
            .scalars()
            .all()
        )
        if not existing_board_items_sync:
            for cmp_item in DEMO_COMPARISON_SET_ITEMS:
                session.add(ComparisonSetItem(**cmp_item))

    # 12. Notification
    if (
        not session.execute(select(Notification).where(Notification.id == DEMO_NOTIFICATION["id"]))
        .scalars()
        .first()
    ):
        session.add(Notification(**DEMO_NOTIFICATION))

    session.commit()
    logger.info("Synchronous seed data processing completed successfully.")


def main() -> None:
    """CLI entrypoint for database seeding."""
    parser = argparse.ArgumentParser(
        description=(
            "ScholarPal database seed command. Populates sources, fictional scholarships, "
            "administrators, and boundary student profiles."
        )
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Print summary count of seeded fixtures.",
    )
    parser.add_argument(
        "--skip-demo",
        action="store_true",
        help="Seed monitored sources only and skip demo/historical fixtures.",
    )
    parser.add_argument(
        "--include-demo",
        action="store_true",
        help="Explicitly include demo/historical fixtures even outside dev environments.",
    )
    args = parser.parse_args()

    if args.summary:
        print("ScholarPal Fixture Data Summary:")
        print(f"- Monitored Sources: {len(FIXTURE_SOURCES)}")
        print(f"- Administrators: {len(FIXTURE_ADMINISTRATORS)}")
        print(f"- Boundary Student Profiles: {len(FIXTURE_STUDENT_PROFILES)}")
        print(f"- Fictional Scholarships (Demo Flagged): {len(FIXTURE_SCHOLARSHIPS)}")
        print(f"- Scholarship Versions: {len(FIXTURE_SCHOLARSHIP_VERSIONS)}")
        print(f"- Deterministic Requirements: {len(FIXTURE_REQUIREMENTS)}")
        print(f"- Required Documents: {len(FIXTURE_DOCUMENTS)}")
        return

    include_demo: bool | None = None
    if args.skip_demo:
        include_demo = False
    elif args.include_demo:
        include_demo = True
    asyncio.run(seed_data(include_demo_fixtures=include_demo))


if __name__ == "__main__":
    main()
