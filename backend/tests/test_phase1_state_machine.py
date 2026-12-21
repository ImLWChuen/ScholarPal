"""Phase 1 verification suite: Alembic 0015 migrations, state machine immutability,
canonical URL/cycle uniqueness, append-only AuditLog, and seed origin isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from httpx import AsyncClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.core.db import Base
from app.core.security import create_access_token
from app.core.seed import seed_data
from app.domain import (
    Application,
    ApplicationStatus,
    AuditLog,
    DeadlineType,
    RecordOrigin,
    Reminder,
    RequiredDocument,
    Requirement,
    Scholarship,
    ScholarshipVersion,
    Source,
    User,
    UserRole,
    VersionStatus,
)
from app.repositories.retrieval_repository import retrieval_repository
from app.services.reminder_service import generate_and_dispatch_due_reminders


def _make_alembic_cfg(db_path: Path) -> Config:
    repo_root = Path(__file__).resolve().parent.parent
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    return cfg


def test_alembic_0015_empty_upgrade_downgrade_and_reupgrade(tmp_path: Path) -> None:
    """Empty DB upgrades cleanly to head (0015), downgrades to 0014, and re-upgrades to 0015."""
    db_file = tmp_path / "phase1_empty.db"
    cfg = _make_alembic_cfg(db_file)

    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    insp = inspect(engine)

    tables = set(insp.get_table_names())
    assert "eligibility_rules" not in tables

    sch_cols = {c["name"] for c in insp.get_columns("scholarships")}
    assert {
        "deadline_type",
        "application_status",
        "record_origin",
        "last_successful_check_at",
        "last_attempted_check_at",
        "last_reviewed_at",
        "last_reviewed_by",
    }.issubset(sch_cols)

    ver_cols = {c["name"] for c in insp.get_columns("scholarship_versions")}
    assert {"deadline_type", "canonical_url", "parent_version_id"}.issubset(ver_cols)
    ver_indexes = {idx["name"] for idx in insp.get_indexes("scholarship_versions")}
    assert "uq_scholarship_versions_canonical_url_cycle_ver" in ver_indexes

    rem_cols = {c["name"] for c in insp.get_columns("reminders")}
    assert {"is_cancelled", "suppressed_at"}.issubset(rem_cols)

    # Downgrade cleanly back to 0014
    command.downgrade(cfg, "0014_retrieval_source_documents")
    insp_down = inspect(engine)
    assert "eligibility_rules" in set(insp_down.get_table_names())
    sch_cols_down = {c["name"] for c in insp_down.get_columns("scholarships")}
    assert "record_origin" not in sch_cols_down
    assert "deadline_type" not in sch_cols_down

    # Re-upgrade cleanly back to head
    command.upgrade(cfg, "head")
    insp_reup = inspect(engine)
    assert "eligibility_rules" not in set(insp_reup.get_table_names())
    assert "record_origin" in {c["name"] for c in insp_reup.get_columns("scholarships")}


def test_alembic_0015_populated_0014_upgrade_backfills(tmp_path: Path) -> None:
    """Populated 0014 DB upgrades cleanly to 0015 with origin, status, and review backfills."""
    db_file = tmp_path / "phase1_populated.db"
    cfg = _make_alembic_cfg(db_file)

    command.upgrade(cfg, "0014_retrieval_source_documents")
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, full_name, role, is_active, is_verified) "
                "VALUES ('adm-1', 'adm@test.my', 'Admin One', 'administrator', 1, 1)"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO scholarships
                (id, title, provider, official_portal_url, deadline,
                 status, is_demo, freshness, last_verified_at)
                VALUES
                ('sch-khazanah-global-2026', 'Khazanah 2026', 'Yayasan Khazanah',
                 'https://yk.my/g', '2026-06-30 23:59:59', 'open', 0, 'fresh',
                 '2026-06-01 00:00:00'),
                ('sch-demo-1', 'Demo Sch', 'Demo', 'https://demo.invalid/1',
                 NULL, 'demo', 1, 'demo_fixture', NULL),
                ('sch-live-1', 'Live Sch', 'Kuok Foundation', 'https://kuok.my/1',
                 '2027-03-31 23:59:59', 'open', 0, 'fresh', '2026-12-20 00:00:00')
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO scholarship_versions
                (id, scholarship_id, application_cycle, version_number, title,
                 deadline, status, approved_by, approved_at)
                VALUES
                ('ver-live-1', 'sch-live-1', '2027', 1, 'Live Sch 2027',
                 '2027-03-31 23:59:59', 'approved', 'adm-1', '2026-12-20 01:00:00'),
                ('ver-demo-1', 'sch-demo-1', '2026', 1, 'Demo Sch 2026',
                 NULL, 'approved', 'adm-1', '2026-01-01 00:00:00')
                """
            )
        )
        conn.execute(
            text(
                "INSERT INTO reminders (id, user_id, remind_at, reminder_type, message, is_sent) "
                "VALUES ('rem-pop-1', 'adm-1', '2027-03-20 00:00:00', 'deadline', 'Test', 0)"
            )
        )

    command.upgrade(cfg, "head")

    with engine.begin() as conn:
        rows = {
            row[0]: row[1:]
            for row in conn.execute(
                text(
                    "SELECT id, record_origin, deadline_type, application_status, "
                    "last_successful_check_at, last_reviewed_by, last_reviewed_at "
                    "FROM scholarships"
                )
            ).fetchall()
        }
        assert rows["sch-khazanah-global-2026"][:3] == ("historical", "fixed", "closed")
        assert rows["sch-demo-1"][:3] == ("demo", "unknown", "unknown")
        assert rows["sch-live-1"][:3] == ("live_crawl", "fixed", "open")
        assert rows["sch-live-1"][3] is not None
        assert rows["sch-live-1"][4] == "adm-1"
        assert rows["sch-live-1"][5] is not None

        ver_types = dict(
            conn.execute(text("SELECT id, deadline_type FROM scholarship_versions")).fetchall()
        )
        assert ver_types == {"ver-live-1": "fixed", "ver-demo-1": "unknown"}

        rem_row = conn.execute(
            text("SELECT is_cancelled, suppressed_at FROM reminders WHERE id = 'rem-pop-1'")
        ).fetchone()
        assert rem_row is not None
        assert bool(rem_row[0]) is False
        assert rem_row[1] is None


@pytest.mark.asyncio
async def test_approved_version_child_immutability_and_clone_to_draft(
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    """
    Approved versions and their Requirement / RequiredDocument children cannot be mutated or
    deleted in place; copy-on-write clone_version_to_draft produces an editable new DRAFT version.
    """
    async with async_db() as db:
        sch = Scholarship(
            id="sch-cow-1",
            title="Copy On Write Scholarship",
            provider="Test Foundation",
            official_portal_url="https://testfoundation.my/awards/cow",
        )
        ver = ScholarshipVersion(
            id="ver-cow-1",
            scholarship_id=sch.id,
            application_cycle="2027",
            version_number=1,
            title="Copy On Write Scholarship 2027",
            canonical_url="https://testfoundation.my/awards/cow",
            deadline=datetime(2027, 4, 30, 15, 59, 59, tzinfo=UTC),
            deadline_type=DeadlineType.FIXED.value,
            status=VersionStatus.DRAFT.value,
        )
        req = Requirement(
            id="req-cow-1",
            scholarship_version_id=ver.id,
            type="academic_cgpa",
            operator="gte",
            value=3.5,
            is_mandatory=True,
            source_excerpt="Minimum CGPA 3.50",
        )
        doc = RequiredDocument(
            id="doc-cow-1",
            scholarship_version_id=ver.id,
            name="Official Transcript",
            is_mandatory=True,
        )
        db.add_all([sch, ver, req, doc])
        await db.commit()

        # Approve version
        ver.status = VersionStatus.APPROVED.value
        await db.commit()

        # 1. Updating child Requirement on APPROVED version must fail
        req.value = 3.8
        with pytest.raises(ValueError, match="Cannot modify or delete Requirement"):
            await db.commit()
        await db.rollback()

        # 2. Deleting child RequiredDocument on APPROVED version must fail
        doc_loaded = await db.get(RequiredDocument, "doc-cow-1")
        assert doc_loaded is not None
        await db.delete(doc_loaded)
        with pytest.raises(ValueError, match="Cannot modify or delete RequiredDocument"):
            await db.commit()
        await db.rollback()

        # 3. Direct deletion of APPROVED version must fail
        ver_loaded = await db.get(ScholarshipVersion, "ver-cow-1")
        assert ver_loaded is not None
        await db.delete(ver_loaded)
        with pytest.raises(ValueError, match="cannot be deleted directly"):
            await db.commit()
        await db.rollback()

        # 4. Illegal transition APPROVED -> DRAFT must fail
        ver_loaded = await db.get(ScholarshipVersion, "ver-cow-1")
        assert ver_loaded is not None
        ver_loaded.status = VersionStatus.DRAFT.value
        with pytest.raises(ValueError, match="cannot transition to 'draft'"):
            await db.commit()
        await db.rollback()

        # 5. Copy-on-write clone_version_to_draft produces editable v2 linked via parent_version_id
        cloned = await retrieval_repository.clone_version_to_draft(db, "ver-cow-1")
        await db.commit()
        assert cloned.status == VersionStatus.DRAFT.value
        assert cloned.version_number == 2
        assert cloned.parent_version_id == "ver-cow-1"

        cloned_reqs = list(
            (
                await db.scalars(
                    select(Requirement).where(Requirement.scholarship_version_id == cloned.id)
                )
            ).all()
        )
        assert len(cloned_reqs) == 1
        cloned_reqs[0].value = 3.75
        await db.commit()

        # Original v1 remains untouched
        orig_req = await db.get(Requirement, "req-cow-1")
        assert orig_req is not None and orig_req.value == 3.5

        # 6. APPROVED -> ARCHIVED transition is permitted, and ARCHIVED is immutable
        ver_loaded = await db.get(ScholarshipVersion, "ver-cow-1")
        assert ver_loaded is not None
        ver_loaded.status = VersionStatus.ARCHIVED.value
        await db.commit()

        ver_loaded.status = VersionStatus.APPROVED.value
        with pytest.raises(ValueError, match="Archived scholarship version"):
            await db.commit()
        await db.rollback()


def test_canonical_url_cycle_uniqueness_and_audit_log_append_only() -> None:
    """Verify canonical_url + cycle + version uniqueness and strict AuditLog immutability."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    db: Session = session_factory()
    try:
        sch1 = Scholarship(
            id="sch-cu-1",
            title="Sch 1",
            provider="Prov A",
            official_portal_url="https://example.my/prog",
        )
        sch2 = Scholarship(
            id="sch-cu-2",
            title="Sch 2",
            provider="Prov B",
            official_portal_url="https://example.my/prog",
        )
        v1 = ScholarshipVersion(
            id="v-cu-1",
            scholarship_id="sch-cu-1",
            application_cycle="2027",
            version_number=1,
            title="Prog 2027",
            canonical_url="https://example.my/prog",
        )
        db.add_all([sch1, sch2, v1])
        db.commit()

        # Same canonical_url + cycle + version_number must violate partial unique index
        v_dup = ScholarshipVersion(
            id="v-cu-dup",
            scholarship_id="sch-cu-2",
            application_cycle="2027",
            version_number=1,
            title="Prog 2027 Duplicate",
            canonical_url="https://example.my/prog",
        )
        db.add(v_dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Different cycle on same canonical_url succeeds (historical vs current separation)
        v_next_cycle = ScholarshipVersion(
            id="v-cu-2028",
            scholarship_id="sch-cu-1",
            application_cycle="2028",
            version_number=1,
            title="Prog 2028",
            canonical_url="https://example.my/prog",
        )
        # Blank/whitespace canonical_url normalizes to None (excluded from partial unique index)
        v_blank1 = ScholarshipVersion(
            id="v-cu-blank1",
            scholarship_id="sch-cu-1",
            application_cycle="2029",
            version_number=1,
            title="Prog 2029",
            canonical_url="   ",
        )
        v_blank2 = ScholarshipVersion(
            id="v-cu-blank2",
            scholarship_id="sch-cu-2",
            application_cycle="2029",
            version_number=1,
            title="Prog 2029 B",
            canonical_url="",
        )
        db.add_all([v_next_cycle, v_blank1, v_blank2])
        db.commit()
        assert v_blank1.canonical_url is None
        assert v_blank2.canonical_url is None

        # Append-only AuditLog forbids both UPDATE and DELETE
        aud = AuditLog(
            id="aud-imm-1",
            actor_id=None,
            action="test_event",
            entity_type="scholarship",
            entity_id="sch-cu-1",
        )
        db.add(aud)
        db.commit()

        aud.action = "tampered"
        with pytest.raises(ValueError, match="append-only"):
            db.commit()
        db.rollback()

        aud_loaded = db.get(AuditLog, "aud-imm-1")
        assert aud_loaded is not None
        db.delete(aud_loaded)
        with pytest.raises(ValueError, match="append-only"):
            db.commit()
        db.rollback()
    finally:
        db.close()


@pytest.mark.asyncio
async def test_reminder_suppression_preserves_append_only_audit_log(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    """
    Cancelling and restoring a keyed reminder uses Reminder.is_cancelled/suppressed_at
    and appends new AuditLog entries without ever deleting from audit_log.
    """
    now = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)
    deadline = now + timedelta(days=5)

    async with async_db() as db:
        db.add(
            User(
                id="usr-rem-p1",
                email="rem.p1@example.test",
                full_name="Reminder Student",
                role=UserRole.STUDENT.value,
                is_active=True,
            )
        )
        db.add(
            Scholarship(
                id="sch-rem-p1",
                title="Phase 1 Reminder Scholarship",
                provider="Test Provider",
                official_portal_url="https://provider.my/p1",
                deadline=deadline,
                deadline_type=DeadlineType.FIXED.value,
            )
        )
        db.add(
            ScholarshipVersion(
                id="ver-rem-p1",
                scholarship_id="sch-rem-p1",
                application_cycle="2027",
                version_number=1,
                title="Phase 1 Reminder Scholarship 2027",
                deadline=deadline,
                deadline_type=DeadlineType.FIXED.value,
                status=VersionStatus.APPROVED.value,
            )
        )
        db.add(
            Application(
                id="app-rem-p1",
                student_id="usr-rem-p1",
                scholarship_id="sch-rem-p1",
                stage="Preparing",
            )
        )
        await db.commit()

    headers = {"Authorization": f"Bearer {create_access_token('usr-rem-p1', role='student')}"}

    # 1. Create a 3-day deadline reminder
    create_resp = await async_client.post(
        "/api/v1/reminders",
        json={"application_id": "app-rem-p1", "days_before": 3},
        headers=headers,
    )
    assert create_resp.status_code == 201
    rem_id = create_resp.json()["id"]

    # 2. Cancel it -> soft-suppressed, hidden from list, append-only audit entry recorded
    del_resp = await async_client.delete(f"/api/v1/reminders/{rem_id}", headers=headers)
    assert del_resp.status_code == 200

    list_after_cancel = (await async_client.get("/api/v1/reminders", headers=headers)).json()
    assert list_after_cancel == []

    # 3. Scheduler run does NOT regenerate the suppressed 3d reminder
    async with async_db() as db:
        await generate_and_dispatch_due_reminders(db, now=now, intervals_days=(3,))
        rem_row = await db.get(Reminder, rem_id)
        assert rem_row is not None
        assert rem_row.is_cancelled is True
        assert rem_row.suppressed_at is not None

    # 4. Re-creating the same 3d interval reactivates the reminder and appends `reminder_restored`
    recreate_resp = await async_client.post(
        "/api/v1/reminders",
        json={"application_id": "app-rem-p1", "days_before": 3},
        headers=headers,
    )
    assert recreate_resp.status_code == 201
    assert recreate_resp.json()["id"] == rem_id
    assert recreate_resp.json()["is_cancelled"] is False

    async with async_db() as db:
        actions = list(
            (
                await db.scalars(
                    select(AuditLog.action)
                    .where(
                        AuditLog.actor_id == "usr-rem-p1",
                        AuditLog.entity_type == "reminder_key",
                    )
                    .order_by(AuditLog.timestamp.asc(), AuditLog.id.asc())
                )
            ).all()
        )
        assert len(actions) == 2
        assert set(actions) == {"reminder_cancelled", "reminder_restored"}


@pytest.mark.asyncio
async def test_seed_data_origin_classification_and_demo_isolation(
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    """
    seed_data(include_demo_fixtures=False) seeds monitored sources only;
    include_demo_fixtures=True classifies legacy 2026 samples as historical and demos as demo.
    """
    async with async_db() as db:
        await seed_data(db, include_demo_fixtures=False)
        sources_count = len((await db.scalars(select(Source))).all())
        scholarships_count = len((await db.scalars(select(Scholarship))).all())
        assert sources_count >= 9
        assert scholarships_count == 0

        await seed_data(db, include_demo_fixtures=True)
        khazanah = await db.get(Scholarship, "sch-khazanah-global-2026")
        assert khazanah is not None
        assert khazanah.record_origin == RecordOrigin.HISTORICAL.value
        assert khazanah.application_status == ApplicationStatus.CLOSED.value
        assert khazanah.deadline_type == DeadlineType.FIXED.value

        demo_rows = list(
            (await db.scalars(select(Scholarship).where(Scholarship.is_demo.is_(True)))).all()
        )
        assert len(demo_rows) >= 15
        assert all(row.record_origin == RecordOrigin.DEMO.value for row in demo_rows)
