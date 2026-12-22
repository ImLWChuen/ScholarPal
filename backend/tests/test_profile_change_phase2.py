from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from httpx import AsyncClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.core.security import create_access_token
from app.domain.applications_interviews.models import Application, ApplicationTask
from app.domain.audit_notifications.models import AuditLog, Notification, Reminder
from app.domain.eligibility_impact.models import ProfileChangeProposal, Requirement
from app.domain.eligibility_impact.schemas import SimulationOverrides
from app.domain.profile_preparation.models import StudentProfile, User
from app.domain.scholarship_discovery.models import ScholarshipVersion, VersionStatus
from app.domain.shared_enums import UserRole
from app.services import reassessment_service
from app.services.profile_change_service import (
    ProfileChangeError,
    cancel_proposal,
    confirm_proposal,
    create_proposal,
    get_proposal,
)
from app.services.reassessment_service import (
    reassess_after_publish,
    reconcile_unreassessed_versions_job,
)
from tests.test_eligibility_impact import STUDENT_ID, _seed_sample_database


@pytest.fixture
async def phase2_db(async_db: async_sessionmaker[AsyncSession]):
    async with async_db() as db:
        await _seed_sample_database(db)
    return async_db


async def _snapshot_tables(db: AsyncSession, models: tuple[type, ...]) -> dict[str, list[str]]:
    snapshots: dict[str, list[str]] = {}
    for model in models:
        rows = (await db.scalars(select(model))).all()
        snapshots[model.__tablename__] = sorted(
            json.dumps(
                {column.key: getattr(row, column.key) for column in model.__table__.columns},
                sort_keys=True,
                default=str,
            )
            for row in rows
        )
    return snapshots


@pytest.mark.asyncio
async def test_proposal_is_durable_expires_and_replaces_prior_pending(
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime(2026, 12, 4, 12, tzinfo=UTC)
    async with phase2_db() as db:
        write_tables = (
            StudentProfile,
            Application,
            ApplicationTask,
            Reminder,
            Notification,
            AuditLog,
        )
        before_snapshots = await _snapshot_tables(db, write_tables)
        response = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.9),
            now=now,
        )
        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
        assert profile is not None and profile.cgpa == 3.82
        after_snapshots = await _snapshot_tables(db, write_tables)
        assert after_snapshots == before_snapshots
        first = await db.get(ProfileChangeProposal, response.proposal_id)
        assert first is not None
        assert first.status == "pending"
        assert first.expires_at.replace(tzinfo=UTC) == now + timedelta(minutes=15)
        assert first.changes == {"cgpa": {"before": 3.82, "after": 3.9}}

        replacement = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.95),
            now=now + timedelta(minutes=1),
        )
        await db.refresh(first)
        assert first.status == "cancelled"
        assert replacement.proposal_id != first.id

        with pytest.raises(ProfileChangeError, match="match your profile"):
            await create_proposal(
                db,
                user_id=STUDENT_ID,
                overrides=SimulationOverrides(cgpa=3.82),
                now=now,
            )


@pytest.mark.asyncio
async def test_confirm_applies_once_audits_and_preserves_application_work(
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    async with phase2_db() as db:
        app = await db.scalar(select(Application).where(Application.id == "app-ahmad-jpa"))
        assert app is not None
        app.stage = "Submitted"
        submitted_at = datetime(2026, 1, 12, tzinfo=UTC)
        app.submitted_at = submitted_at
        existing_task = ApplicationTask(
            id="task-phase2-completed",
            application_id=app.id,
            title="Existing completed task",
            task_key="existing_completed",
            is_completed=True,
            completed_at=submitted_at,
        )
        db.add(existing_task)
        await db.commit()

        proposal = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.78, household_income=None),
        )
        result = await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)
        replay = await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)
        assert replay == result
        assert result.tasks_created == 1
        assert result.impact.items[0].after.is_simulation is False
        assert result.impact.items[0].after.overall_result.value.startswith("Does not meet")
        assert result.impact.unchanged[0].overall_result.value.startswith("Meets")

        await db.refresh(app)
        assert app.stage == "Submitted"
        assert app.submitted_at.replace(tzinfo=UTC) == submitted_at
        await db.refresh(existing_task)
        assert existing_task.is_completed is True
        task_count = await db.scalar(
            select(func.count(ApplicationTask.id)).where(
                ApplicationTask.task_key == f"reassess:profile:{proposal.proposal_id}"
            )
        )
        reassessment_task = await db.scalar(
            select(ApplicationTask).where(
                ApplicationTask.task_key == f"reassess:profile:{proposal.proposal_id}"
            )
        )
        audit_count = await db.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.action == "profile_updated",
                AuditLog.entity_id == "profile-student-demo",
            )
        )
        assert task_count == 1
        assert reassessment_task is not None
        assert "satisfied → unmet" in reassessment_task.description.casefold()
        assert audit_count == 1


@pytest.mark.asyncio
async def test_fingerprint_conflict_expires_proposal_and_cancel_is_scoped(
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    async with phase2_db() as db:
        proposal = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.9),
        )
        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
        assert profile is not None
        profile.cgpa = 3.85
        await db.commit()
        with pytest.raises(ProfileChangeError) as conflict:
            await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)
        assert conflict.value.code == "profile_changed"
        saved = await db.get(ProfileChangeProposal, proposal.proposal_id)
        assert saved is not None and saved.status == "expired"

        other = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.9),
        )
        with pytest.raises(ProfileChangeError) as foreign:
            await get_proposal(db, user_id="student-no-saved-apps", proposal_id=other.proposal_id)
        assert foreign.value.status_code == 404
        with pytest.raises(ProfileChangeError) as foreign_confirm:
            await confirm_proposal(
                db, user_id="student-no-saved-apps", proposal_id=other.proposal_id
            )
        assert foreign_confirm.value.status_code == 404
        with pytest.raises(ProfileChangeError) as foreign_cancel:
            await cancel_proposal(
                db, user_id="student-no-saved-apps", proposal_id=other.proposal_id
            )
        assert foreign_cancel.value.status_code == 404
        cancelled = await cancel_proposal(db, user_id=STUDENT_ID, proposal_id=other.proposal_id)
        assert cancelled.status == "cancelled"
        with pytest.raises(ProfileChangeError) as cancelled_confirm:
            await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=other.proposal_id)
        assert cancelled_confirm.value.code == "proposal_cancelled"


@pytest.mark.asyncio
async def test_confirm_failure_rolls_back_profile_audit_and_claim(
    phase2_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with phase2_db() as db:
        proposal = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.9),
        )

        async def fail_reassessment(*args, **kwargs):
            raise RuntimeError("forced reassessment failure")

        monkeypatch.setattr(
            "app.services.profile_change_service.reassess_after_profile_change",
            fail_reassessment,
        )
        with pytest.raises(RuntimeError, match="forced reassessment failure"):
            await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)

        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
        saved_proposal = await db.get(ProfileChangeProposal, proposal.proposal_id)
        audit_count = await db.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.action == "profile_updated",
                AuditLog.entity_id == "profile-student-demo",
            )
        )
        assert profile is not None and profile.cgpa == 3.82
        assert saved_proposal is not None and saved_proposal.status == "pending"
        assert audit_count == 0


@pytest.mark.asyncio
async def test_profile_update_routes_require_a_proposal(
    async_client: AsyncClient,
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    token = create_access_token(subject=STUDENT_ID, role=UserRole.STUDENT.value)
    response = await async_client.patch(
        "/api/v1/profiles/me",
        headers={"Authorization": f"Bearer {token}"},
        json={"cgpa": 3.9},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "profile_change_proposal_required"


@pytest.mark.asyncio
async def test_explicit_null_clears_income_and_expiry_is_enforced(
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    async with phase2_db() as db:
        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
        assert profile is not None
        profile.household_income = 4500
        await db.commit()
        proposal = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(household_income=None),
        )
        result = await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)
        await db.refresh(profile)
        assert profile.household_income is None
        assert result.applied_changes[0].after is None

        expired = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.95),
            now=datetime(2026, 12, 4, tzinfo=UTC),
        )
        with pytest.raises(ProfileChangeError) as error:
            await confirm_proposal(
                db,
                user_id=STUDENT_ID,
                proposal_id=expired.proposal_id,
                now=datetime(2026, 12, 4, 0, 16, tzinfo=UTC),
            )
        assert error.value.code == "proposal_expired"


@pytest.mark.asyncio
async def test_proposal_can_update_all_student_profile_fields(
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    async with phase2_db() as db:
        proposal = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(
                cgpa=3.7,
                household_income=0,
                intended_field="Data Science",
                field_of_study="Physics",
                study_level="Postgraduate",
                education_level="Postgraduate",
                nationality="Singaporean",
                citizenship="Singaporean",
                state_of_origin="Selangor",
                academic_results={"Mathematics": "A"},
            ),
        )
        await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)
        profile = await db.scalar(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
        assert profile is not None
        assert profile.cgpa == 3.7
        assert profile.household_income == 0
        assert profile.intended_field == "Data Science"
        assert profile.field_of_study == "Physics"
        assert profile.study_level == "Postgraduate"
        assert profile.education_level == "Postgraduate"
        assert profile.nationality == "Singaporean"
        assert profile.citizenship == "Singaporean"
        assert profile.state_of_origin == "Selangor"
        assert profile.academic_results == {"Mathematics": "A"}


@pytest.mark.asyncio
async def test_approved_version_reassessment_is_idempotent_and_repairable(
    phase2_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    version_id = "ver-jpa-ppn-2026-v2-phase2"
    async with phase2_db() as db:
        old = await db.get(ScholarshipVersion, "ver-jpa-ppn-2026-v1")
        assert old is not None
        new = ScholarshipVersion(
            id=version_id,
            scholarship_id=old.scholarship_id,
            application_cycle=old.application_cycle,
            version_number=2,
            title=old.title,
            deadline=datetime(2027, 1, 1),
            status=VersionStatus.APPROVED.value,
            approved_by="admin-demo-001",
            approved_at=datetime.now(UTC),
        )
        db.add(new)
        db.add(
            Requirement(
                id=f"req-{version_id}-cgpa",
                scholarship_version_id=version_id,
                type="academic_cgpa",
                operator="gte",
                value=3.9,
                is_mandatory=True,
                source_excerpt="Minimum CGPA 3.90.",
            )
        )
        second_user_id = "usr-phase2-reassess-other"
        db.add(
            User(
                id=second_user_id,
                email="phase2-reassess-other@example.test",
                full_name="Second applicant",
                role="student",
            )
        )
        db.add(
            StudentProfile(
                id="prof-phase2-reassess-other",
                user_id=second_user_id,
                cgpa=3.5,
            )
        )
        db.add(
            Application(
                id="app-phase2-reassess-other",
                student_id=second_user_id,
                scholarship_id=old.scholarship_id,
                stage="Saved",
            )
        )
        await db.commit()

        original_evaluator = reassessment_service._evaluate_version

        def fail_for_ahmad(profile, requirements, field_restrictions=None):
            if profile.cgpa == 3.82:
                raise RuntimeError("forced student reassessment failure")
            return original_evaluator(profile, requirements, field_restrictions=field_restrictions)

        monkeypatch.setattr("app.services.reassessment_service._evaluate_version", fail_for_ahmad)
        complete = await reassess_after_publish(
            db, scholarship_id=old.scholarship_id, new_version_id=version_id
        )
        assert complete is False
        first_task_count = await db.scalar(
            select(func.count(ApplicationTask.id)).where(
                ApplicationTask.task_key == f"reassess:version:{version_id}"
            )
        )
        first_notification_count = await db.scalar(
            select(func.count(Notification.id)).where(
                Notification.notification_type == "scholarship_reassessment"
            )
        )
        assert first_task_count == 1
        assert first_notification_count == 1
        assert (
            await db.scalar(
                select(func.count(ApplicationTask.id)).where(
                    ApplicationTask.application_id == "app-ahmad-jpa",
                    ApplicationTask.task_key == f"reassess:version:{version_id}",
                )
            )
            == 0
        )
        assert (
            await db.scalar(
                select(AuditLog.id).where(
                    AuditLog.action == "version_reassessed",
                    AuditLog.entity_id == version_id,
                )
            )
            is None
        )

        # A subsequent publication can retire this version before the repair job runs.
        new.status = VersionStatus.ARCHIVED.value
        await db.commit()
        # The scheduler retries only because the marker is absent; prior successful work dedupes.
        monkeypatch.setattr(
            "app.services.reassessment_service._evaluate_version", original_evaluator
        )
        reconciled = await reconcile_unreassessed_versions_job(session_factory=phase2_db)
        assert version_id in reconciled
        assert (
            await db.scalar(
                select(func.count(ApplicationTask.id)).where(
                    ApplicationTask.task_key == f"reassess:version:{version_id}"
                )
            )
            == 2
        )
        assert await reassess_after_publish(
            db, scholarship_id=old.scholarship_id, new_version_id=version_id
        )
        assert (
            await db.scalar(
                select(func.count(ApplicationTask.id)).where(
                    ApplicationTask.task_key == f"reassess:version:{version_id}"
                )
            )
            == 2
        )


@pytest.mark.postgresql
@pytest.mark.asyncio
async def test_concurrent_confirm_is_idempotent_on_postgresql(
    phase2_db: async_sessionmaker[AsyncSession],
) -> None:
    bind = phase2_db.kw["bind"]
    if bind.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row-lock concurrency check")

    async with phase2_db() as db:
        proposal = await create_proposal(
            db,
            user_id=STUDENT_ID,
            overrides=SimulationOverrides(cgpa=3.9),
        )

    async def confirm_once():
        async with phase2_db() as db:
            return await confirm_proposal(db, user_id=STUDENT_ID, proposal_id=proposal.proposal_id)

    first, second = await asyncio.gather(confirm_once(), confirm_once())
    assert first == second
    async with phase2_db() as db:
        assert (
            await db.scalar(
                select(func.count(AuditLog.id)).where(AuditLog.action == "profile_updated")
            )
            == 1
        )


def test_phase2_migration_upgrades_and_downgrades() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    database = Path(__file__).with_name(f"phase2-migration-test-{uuid4().hex}.db")
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(config, "head")
    async_engine = create_engine(f"sqlite:///{database.as_posix()}")
    try:
        inspector = inspect(async_engine)
        assert "profile_change_proposals" in inspector.get_table_names()
        assert "uq_profile_change_proposals_pending_user" in {
            item["name"] for item in inspector.get_indexes("profile_change_proposals")
        }
        assert "uq_notifications_scholarship_reassessment" in {
            item["name"] for item in inspector.get_indexes("notifications")
        }
        command.downgrade(config, "0006_scholarship_programme_key")
        inspector = inspect(async_engine)
        assert "profile_change_proposals" not in inspector.get_table_names()
        assert "uq_notifications_scholarship_reassessment" not in {
            item["name"] for item in inspector.get_indexes("notifications")
        }
    finally:
        async_engine.dispose()
        database.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_repair_uses_live_baseline_instead_of_archived_rollback_parent(phase2_db):
    async with phase2_db() as db:
        live = await db.get(ScholarshipVersion, "ver-jpa-ppn-2026-v1")
        archived = ScholarshipVersion(
            id="archived-parent",
            scholarship_id=live.scholarship_id,
            application_cycle="2028",
            version_number=1,
            title=live.title,
            approved_at=datetime.now(UTC),
            status=VersionStatus.ARCHIVED.value,
        )
        replacement = ScholarshipVersion(
            id="rollback-version",
            parent_version_id=archived.id,
            scholarship_id=live.scholarship_id,
            application_cycle="2028",
            version_number=2,
            title=live.title,
            approved_at=datetime.now(UTC),
            status=VersionStatus.APPROVED.value,
        )
        approval = AuditLog(
            id="rollback-approval",
            entity_type="scholarship_version",
            entity_id=replacement.id,
            action="review_approve",
            changes={"previous_live_version_id": live.id},
        )
        db.add_all([archived, replacement, approval])
        await db.commit()
        baseline = await reassessment_service._publication_baseline(db, replacement)
        assert baseline.id == live.id
