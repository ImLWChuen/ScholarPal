"""
Tests for ScholarPal Fixtures and Seed Data.

Verifies:
- 5 Monitored sources seeded
- 2 Fictional administrators seeded with UserRole.ADMINISTRATOR
- 15 Fictional scholarships seeded across all study levels (Secondary, Pre-U,
  Undergraduate, Postgraduate)
- 1 additional income-tested demo scholarship for chat examples
- All 15 fictional scholarships marked with status='demo' and demo flags
  so they never appear as current opportunities
- 5 Boundary-case student profiles (income exactly at threshold, missing
  fields, unmet mandatory rule, subject results boundary, study level mismatch)
- Execution of seed insertion preserves database referential integrity
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import Base
from app.core.fixtures import (
    FIXTURE_ADMINISTRATORS,
    FIXTURE_SCHOLARSHIPS,
    FIXTURE_SOURCES,
    FIXTURE_STUDENT_PROFILES,
    FIXTURE_STUDENT_USERS,
)
from app.core.seed import seed_data_sync
from app.domain import (
    RequiredDocument,
    Requirement,
    Scholarship,
    Source,
    StudentProfile,
    User,
    UserRole,
)
from app.domain.eligibility_impact.engine import evaluate_requirements
from app.domain.eligibility_impact.registry import ProfileView, RequirementView
from app.domain.shared_enums import OverallEligibility, RequirementOutcome


@pytest.fixture
def sync_session() -> Session:
    """Creates an in-memory SQLite session with full schema for fixture testing."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def test_fixture_source_counts():
    """Verify source fixtures count and demo configurations."""
    assert len(FIXTURE_SOURCES) == 4
    for src in FIXTURE_SOURCES:
        assert src["config"].get("is_demo") is True
        assert src["is_active"] is True


def test_fixture_administrators_count_and_roles():
    """Verify exactly 2 administrators are defined with UserRole.ADMINISTRATOR."""
    assert len(FIXTURE_ADMINISTRATORS) == 2
    for admin in FIXTURE_ADMINISTRATORS:
        assert admin["role"] == UserRole.ADMINISTRATOR.value
        assert admin["is_verified"] is True
        assert "@demo.scholarpal.internal" in admin["email"]


def test_fixture_scholarships_distribution_and_demo_flags():
    """
    Verify the 15 fictional scholarships exist across all study levels, and
    are explicitly marked with status='demo' and demo flags. The separate
    income-tested demo fixture is validated by the chat Phase 3b tests.
    """
    fictional_scholarships = [
        s for s in FIXTURE_SCHOLARSHIPS if s["title"].startswith("[DEMO FICTIONAL]")
    ]
    assert len(fictional_scholarships) == 15

    # Check study level distribution across versions
    secondary_count = sum(1 for s in fictional_scholarships if "sec" in s["id"])
    preu_count = sum(1 for s in fictional_scholarships if "preu" in s["id"])
    ug_count = sum(1 for s in fictional_scholarships if "ug" in s["id"])
    pg_count = sum(1 for s in fictional_scholarships if "pg" in s["id"])

    assert secondary_count == 3
    assert preu_count == 4
    assert ug_count == 5
    assert pg_count == 3

    # Safety guarantee: every fictional scholarship is flagged as demo
    for sch in fictional_scholarships:
        assert sch["status"] == "demo", f"Scholarship {sch['id']} must have status='demo'"
        assert sch["freshness"] == "demo_fixture"
        assert sch["title"].startswith("[DEMO FICTIONAL]")
        assert "demo.scholarpal.internal" in sch["official_portal_url"]


def test_fixture_student_profiles_boundary_cases():
    """
    Verify 5 student profiles covering the specified boundary cases:
    1. Income exactly at threshold
    2. Missing fields (Rule 5 compliant NULL)
    3. Unmet mandatory rule
    4. Subject results boundary
    5. Study level / citizenship mismatch
    """
    assert len(FIXTURE_STUDENT_PROFILES) == 5
    assert len(FIXTURE_STUDENT_USERS) == 5

    # Boundary 1: Income exactly at threshold (RM 4,800 B40 ceiling)
    p1 = next(p for p in FIXTURE_STUDENT_PROFILES if p["id"] == "prof-demo-income-boundary")
    assert p1["household_income"] == 4800.0
    assert p1["cgpa"] == 3.85

    # Boundary 2: Missing fields (Rule 5 compliant NULL)
    p2 = next(p for p in FIXTURE_STUDENT_PROFILES if p["id"] == "prof-demo-missing-fields")
    assert p2["household_income"] is None
    assert p2["cgpa"] is None

    # Boundary 3: Unmet mandatory rule (CGPA 3.48 vs 3.50 cutoff)
    p3 = next(p for p in FIXTURE_STUDENT_PROFILES if p["id"] == "prof-demo-unmet-mandatory")
    assert p3["cgpa"] == 3.48
    assert p3["household_income"] == 3200.0

    # Boundary 4: Subject results boundary (Exactly 7 A/A+ when 8 required)
    p4 = next(p for p in FIXTURE_STUDENT_PROFILES if p["id"] == "prof-demo-grades-boundary")
    results = p4["academic_results"]
    assert results["exam"] == "SPM"
    assert sum(subject["grade"] in ("A+", "A") for subject in results["subjects"]) == 7

    # Boundary 5: Study level and citizenship mismatch
    p5 = next(p for p in FIXTURE_STUDENT_PROFILES if p["id"] == "prof-demo-mismatch")
    assert p5["study_level"] == "Postgraduate"
    assert p5["nationality"] == "Singaporean"


def test_seeded_spm_boundary_fails_eight_grade_requirement(sync_session: Session):
    seed_data_sync(sync_session)
    student = sync_session.get(StudentProfile, "prof-demo-grades-boundary")
    assert student is not None
    profile = ProfileView.from_profile(student)
    assert profile.spm_a_count == 7
    requirements = sync_session.scalars(
        select(Requirement).where(Requirement.scholarship_version_id == "ver-demo-preu-04-v1")
    )
    verdict, evaluations, *_ = evaluate_requirements(
        profile, [RequirementView.model_validate(row) for row in requirements]
    )
    spm = next(item for item in evaluations if item.requirement_id == "req-demo-preu-04-spm")
    assert spm.state == RequirementOutcome.UNMET
    assert verdict == OverallEligibility.DOES_NOT_MEET


def test_seed_data_sync_database_execution(sync_session: Session):
    """
    Verify that seed_data_sync populates the database cleanly and preserves
    foreign keys, uniqueness constraints, and relationships.
    """
    seed_data_sync(sync_session)

    # 1. Verify users seeded
    users = sync_session.execute(select(User)).scalars().all()
    admins = [u for u in users if u.role == UserRole.ADMINISTRATOR.value]
    students = [u for u in users if u.role == UserRole.STUDENT.value]
    assert len(admins) >= 2
    assert len(students) >= 5

    # 2. Verify sources seeded
    sources = sync_session.execute(select(Source)).scalars().all()
    assert len(sources) >= 5

    # 3. Verify scholarships and demo isolation
    all_scholarships = sync_session.execute(select(Scholarship)).scalars().all()
    demo_scholarships = [s for s in all_scholarships if s.status == "demo"]
    assert len(demo_scholarships) == len(FIXTURE_SCHOLARSHIPS)

    # Verify query for live open opportunities NEVER includes demo scholarships
    live_open_scholarships = (
        sync_session.execute(select(Scholarship).where(Scholarship.status == "open"))
        .scalars()
        .all()
    )
    for live in live_open_scholarships:
        assert not live.title.startswith("[DEMO FICTIONAL]")
        assert live.status != "demo"

    # 4. Verify boundary student profiles
    profiles = sync_session.execute(select(StudentProfile)).scalars().all()
    assert len(profiles) >= 5

    # Verify income boundary profile
    income_prof = next(p for p in profiles if p.id == "prof-demo-income-boundary")
    assert income_prof.household_income == 4800.0

    # Verify missing fields profile (Rule 5)
    missing_prof = next(p for p in profiles if p.id == "prof-demo-missing-fields")
    assert missing_prof.household_income is None
    assert missing_prof.cgpa is None

    # 5. Verify requirements and documents
    requirements = sync_session.execute(select(Requirement)).scalars().all()
    assert len(requirements) >= 30

    documents = sync_session.execute(select(RequiredDocument)).scalars().all()
    assert len(documents) >= 6


def test_seed_data_sync_backfills_missing_source_config(sync_session: Session):
    """Verify re-seeding backfills missing spider_name/listing_url without overwriting overrides."""
    legacy_khazanah = Source(
        id="src-yayasan-khazanah",
        name="Yayasan Khazanah",
        base_url="https://www.yayasankhazanah.com.my",
        config={"crawl_delay": 9, "timeout": 15},
        schedule="0 2 * * *",
        is_active=True,
    )
    sync_session.add(legacy_khazanah)
    sync_session.commit()

    seed_data_sync(sync_session)

    updated = sync_session.get(Source, "src-yayasan-khazanah")
    assert updated is not None
    assert updated.config["spider_name"] == "yayasan_khazanah"
    assert (
        updated.config["listing_url"] == "https://www.yayasankhazanah.com.my/scholarship-programmes"
    )
    assert updated.config["crawl_delay"] == 9


def test_seed_data_sync_updates_legacy_portal_urls(sync_session: Session):
    """Verify re-seeding replaces legacy broken URLs without clobbering custom admin overrides."""
    expected_ppn_url = (
        "https://penajaan.jpa.gov.my/info-penajaan/latihan-sebelum-perkhidmatan/"
        "program-pelajar/program-penajaan-nasional-ppn.html"
    )
    expected_khazanah_url = (
        "https://www.yayasankhazanah.com.my/scholarship-programmes/"
        "khazanah-global-scholarship-programme"
    )
    legacy_ppn = Scholarship(
        id="sch-jpa-ppn-2026",
        title="JPA Program Penajaan Nasional (PPN) 2026",
        provider="Jabatan Perkhidmatan Awam (JPA)",
        official_portal_url="https://esilav2.jpa.gov.my",
        status="open",
        freshness="fresh",
        is_demo=False,
    )
    legacy_khazanah = Scholarship(
        id="sch-khazanah-global-2026",
        title="Yayasan Khazanah Global Scholarship Programme 2026",
        provider="Yayasan Khazanah",
        official_portal_url="https://www.yayasankhazanah.com.my/scholarships/global",
        status="open",
        freshness="fresh",
        is_demo=False,
    )
    sync_session.add_all([legacy_ppn, legacy_khazanah])
    sync_session.commit()

    seed_data_sync(sync_session)

    updated_ppn = sync_session.get(Scholarship, "sch-jpa-ppn-2026")
    updated_khazanah = sync_session.get(Scholarship, "sch-khazanah-global-2026")
    assert updated_ppn is not None
    assert updated_ppn.official_portal_url == expected_ppn_url
    assert updated_khazanah is not None
    assert updated_khazanah.official_portal_url == expected_khazanah_url

    # A custom admin-updated URL must not be overwritten on re-seed.
    custom_url = "https://penajaan.jpa.gov.my/custom-ppn-override.html"
    updated_ppn.official_portal_url = custom_url
    sync_session.commit()

    seed_data_sync(sync_session)
    assert sync_session.get(Scholarship, "sch-jpa-ppn-2026").official_portal_url == custom_url


def test_seed_data_sync_preserves_conflicting_rows_without_crashing(sync_session: Session):
    """Verify re-seeding detects global (provider, key) conflicts even with null source_id."""
    seed_data_sync(sync_session)
    khazanah = sync_session.get(Scholarship, "sch-khazanah-global-2026")
    jpa = sync_session.get(Scholarship, "sch-jpa-ppn-2026")
    assert khazanah is not None and jpa is not None
    assert khazanah.programme_key == "khazanah-global-scholarship-programme"
    assert jpa.programme_key == "program-penajaan-nasional-ppn"

    # Simulate legacy unkeyed Khazanah row with source_id=None alongside an existing crawled twin.
    khazanah.source_id = None
    khazanah.programme_key = None
    jpa.programme_key = None
    sync_session.flush()

    crawled_khazanah = Scholarship(
        id="sch_crawled_khazanah_global",
        source_id="src-yayasan-khazanah",
        title="Khazanah Global Scholarship Programme",
        provider="Yayasan Khazanah",
        programme_key="khazanah-global-scholarship-programme",
        official_portal_url=khazanah.official_portal_url,
        status="open",
        freshness="fresh",
        is_demo=False,
    )
    crawled_jpa = Scholarship(
        id="sch_crawled_jpa_ppn",
        source_id="src-jpa-penajaan",
        title="Program Penajaan Nasional (PPN)",
        provider="JPA Penajaan (eSila)",
        programme_key="program-penajaan-nasional-ppn",
        official_portal_url=jpa.official_portal_url,
        status="open",
        freshness="fresh",
        is_demo=False,
    )
    sync_session.add_all([crawled_khazanah, crawled_jpa])
    sync_session.commit()

    # Re-seeding must not raise IntegrityError and must preserve both existing records intact.
    seed_data_sync(sync_session)

    assert sync_session.get(Scholarship, "sch_crawled_khazanah_global") is not None
    assert sync_session.get(Scholarship, "sch_crawled_jpa_ppn") is not None
    assert sync_session.get(Scholarship, "sch-khazanah-global-2026").programme_key is None
    assert sync_session.get(Scholarship, "sch-jpa-ppn-2026").programme_key is None


def test_seed_dev_admin_user_from_env_and_skip_in_production(
    sync_session: Session, monkeypatch: pytest.MonkeyPatch
):
    """Verify optional dev admin seeding works in dev/test and is ignored in production."""
    from app.core.config import settings
    from app.core.security import verify_password

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SEED_ADMIN_EMAIL", "admin1@scholarpal.my")
    monkeypatch.setattr(settings, "SEED_ADMIN_PASSWORD", "admin1scholarpal")
    seed_data_sync(sync_session)
    assert (
        sync_session.execute(select(User).where(User.email == "admin1@scholarpal.my"))
        .scalars()
        .first()
        is None
    )

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    seed_data_sync(sync_session)
    admin = (
        sync_session.execute(select(User).where(User.email == "admin1@scholarpal.my"))
        .scalars()
        .first()
    )
    assert admin is not None
    assert admin.role == UserRole.ADMINISTRATOR.value
    assert admin.is_active is True
    assert admin.is_verified is True
    assert verify_password("admin1scholarpal", admin.hashed_password)

    # Idempotent re-seed with updated password refreshes hash without duplicating user
    monkeypatch.setattr(settings, "SEED_ADMIN_PASSWORD", "updatedadminpass")
    seed_data_sync(sync_session)
    admins = (
        sync_session.execute(select(User).where(User.email == "admin1@scholarpal.my"))
        .scalars()
        .all()
    )
    assert len(admins) == 1
    assert verify_password("updatedadminpass", admins[0].hashed_password)
