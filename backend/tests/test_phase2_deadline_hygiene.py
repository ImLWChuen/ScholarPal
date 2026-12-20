"""Phase 2 verification suite: MYT deadline boundaries, default discovery filtering,
include_closed toggle, unknown/rolling/uncertain preservation, saved closed apps,
admin review deadline flags, and reminder auto-suppression without AuditLog deletion.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.domain import (
    Application,
    ApplicationStage,
    ApplicationStatus,
    AuditLog,
    DeadlineType,
    FreshnessStatus,
    RecordOrigin,
    Reminder,
    Scholarship,
    ScholarshipVersion,
    StudentProfile,
    User,
    UserRole,
    VersionStatus,
)
from app.domain.extraction_review.schemas import StructuredScholarshipExtraction
from app.services.deadline_status import (
    MYT_ZONE,
    compute_effective_deadline_status,
    parse_deadline_myt,
)
from app.services.eligibility_service import evaluate_many, get_profile_view
from app.services.reminder_service import generate_and_dispatch_due_reminders
from app.services.scholarship_catalogue import list_published_catalogue


def test_myt_date_only_deadline_boundary() -> None:
    """Date-only '2026-12-21' parses to 2026-12-21T23:59:59+08:00 (15:59:59Z)."""
    parsed = parse_deadline_myt("2026-12-21")
    assert parsed == datetime(2026, 12, 21, 15, 59, 59, tzinfo=UTC)
    assert parsed.astimezone(MYT_ZONE).hour == 23
    assert parsed.astimezone(MYT_ZONE).minute == 59

    # StructuredScholarshipExtraction validator uses MYT end-of-day as well
    extracted = StructuredScholarshipExtraction(
        title="MYT Test",
        provider="Test Foundation",
        deadline="2026-12-21",
    )
    assert extracted.deadline == datetime(2026, 12, 21, 15, 59, 59, tzinfo=UTC)

    sch = Scholarship(
        id="sch-myt-bound",
        title="MYT Boundary Scholarship",
        provider="Test Provider",
        official_portal_url="https://provider.my/myt",
        deadline=parsed,
        status="open",
        freshness="fresh",
    )
    ver = ScholarshipVersion(
        id="ver-myt-bound",
        scholarship_id=sch.id,
        application_cycle="2026",
        version_number=1,
        title=sch.title,
        deadline=parsed,
        status=VersionStatus.APPROVED.value,
    )

    before_cutoff = compute_effective_deadline_status(
        sch, ver, now=datetime(2026, 12, 21, 15, 59, 0, tzinfo=UTC)
    )
    assert before_cutoff.application_status == ApplicationStatus.OPEN
    assert before_cutoff.deadline_type == DeadlineType.FIXED
    assert before_cutoff.deadline_passed is False
    assert before_cutoff.is_active_for_discovery is True

    after_cutoff = compute_effective_deadline_status(
        sch, ver, now=datetime(2026, 12, 21, 16, 0, 0, tzinfo=UTC)
    )
    assert after_cutoff.application_status == ApplicationStatus.CLOSED
    assert after_cutoff.deadline_type == DeadlineType.FIXED
    assert after_cutoff.deadline_passed is True
    assert after_cutoff.is_active_for_discovery is False


@pytest.mark.asyncio
async def test_discovery_hides_expired_closed_historical_past_cycle_and_demo(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    """
    Default student discovery hides expired, closed, historical, demo, and unverified past-cycle
    listings; keeps open, unknown, rolling, and retrieval-failed (uncertain) listings visible;
    include_closed=true surfaces closed/expired/historical (still excluding demo & draft).
    """
    now = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)  # 12:00 PM MYT
    future_dl = now + timedelta(days=30)
    past_dl = now - timedelta(days=2)

    async with async_db() as db:
        student = User(
            id="usr-p2-disc",
            email="p2.disc@example.test",
            full_name="Phase 2 Student",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        admin = User(
            id="adm-p2-disc",
            email="p2.admin@example.test",
            full_name="Phase 2 Admin",
            role=UserRole.ADMINISTRATOR.value,
            is_active=True,
        )
        profile = StudentProfile(
            id="prof-p2-disc",
            user_id=student.id,
            study_level="Undergraduate",
            nationality="Malaysian",
            cgpa=3.8,
        )
        records = [
            # 1. Active open fixed deadline -> VISIBLE
            Scholarship(
                id="sch-p2-open",
                title="Active Open Scholarship",
                provider="Provider A",
                official_portal_url="https://a.my/open",
                deadline=future_dl,
                status="open",
                freshness="fresh",
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
            # 2. Unknown deadline -> VISIBLE with application_status='unknown'
            Scholarship(
                id="sch-p2-unknown",
                title="Unknown Deadline Scholarship",
                provider="Provider A",
                official_portal_url="https://a.my/unknown",
                deadline=None,
                status="open",
                freshness="fresh",
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
            # 3. Rolling deadline -> VISIBLE with application_status='rolling'
            Scholarship(
                id="sch-p2-rolling",
                title="Rolling Intake Scholarship",
                provider="Provider A",
                official_portal_url="https://a.my/rolling",
                deadline=None,
                deadline_type=DeadlineType.ROLLING.value,
                status="open",
                freshness="fresh",
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
            # 4. Retrieval failed (uncertain freshness, future deadline) -> VISIBLE & NOT closed
            Scholarship(
                id="sch-p2-uncertain",
                title="Uncertain Freshness Scholarship",
                provider="Provider B",
                official_portal_url="https://b.my/uncertain",
                deadline=future_dl,
                status="open",
                freshness=FreshnessStatus.UNCERTAIN.value,
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
            # 5. Expired deadline -> HIDDEN by default, VISIBLE with include_closed=true
            Scholarship(
                id="sch-p2-expired",
                title="Expired Scholarship",
                provider="Provider B",
                official_portal_url="https://b.my/expired",
                deadline=past_dl,
                status="open",
                freshness="fresh",
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
            # 6. Historical origin -> HIDDEN by default, VISIBLE with include_closed=true
            Scholarship(
                id="sch-p2-historical",
                title="Historical 2026 Scholarship",
                provider="Provider B",
                official_portal_url="https://b.my/hist",
                deadline=past_dl,
                status="open",
                record_origin=RecordOrigin.HISTORICAL.value,
            ),
            # 7. Unverified past cycle (2025) without future deadline -> HIDDEN by default
            Scholarship(
                id="sch-p2-past-cycle",
                title="Past Cycle 2025 Scholarship",
                provider="Provider C",
                official_portal_url="https://c.my/2025",
                deadline=None,
                status="open",
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
            # 8. Demo scholarship -> NEVER shown in student discovery even with include_closed=true
            Scholarship(
                id="sch-p2-demo",
                title="[DEMO] Demo Scholarship",
                provider="Demo",
                official_portal_url="https://demo.invalid/p2",
                deadline=future_dl,
                status="demo",
                is_demo=True,
                record_origin=RecordOrigin.DEMO.value,
            ),
            # 9. Draft-only unpublished -> NEVER shown in student discovery
            Scholarship(
                id="sch-p2-draft-only",
                title="Draft Only Scholarship",
                provider="Provider C",
                official_portal_url="https://c.my/draft",
                deadline=past_dl,
                status="open",
                record_origin=RecordOrigin.LIVE_CRAWL.value,
            ),
        ]
        versions = [
            ScholarshipVersion(
                id="ver-p2-open",
                scholarship_id="sch-p2-open",
                application_cycle="2027",
                version_number=1,
                title="Active Open Scholarship",
                deadline=future_dl,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-unknown",
                scholarship_id="sch-p2-unknown",
                application_cycle="Annual: March/April",
                version_number=1,
                title="Unknown Deadline Scholarship",
                deadline=None,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-rolling",
                scholarship_id="sch-p2-rolling",
                application_cycle="Rolling Year-Round",
                version_number=1,
                title="Rolling Intake Scholarship",
                deadline=None,
                deadline_type=DeadlineType.ROLLING.value,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-uncertain",
                scholarship_id="sch-p2-uncertain",
                application_cycle="2027",
                version_number=1,
                title="Uncertain Freshness Scholarship",
                deadline=future_dl,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-expired",
                scholarship_id="sch-p2-expired",
                application_cycle="2026",
                version_number=1,
                title="Expired Scholarship",
                deadline=past_dl,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-historical",
                scholarship_id="sch-p2-historical",
                application_cycle="2026",
                version_number=1,
                title="Historical 2026 Scholarship",
                deadline=past_dl,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-past-cycle",
                scholarship_id="sch-p2-past-cycle",
                application_cycle="2025",
                version_number=1,
                title="Past Cycle 2025 Scholarship",
                deadline=None,
                status=VersionStatus.APPROVED.value,
                approved_by=admin.id,
                approved_at=now,
            ),
            ScholarshipVersion(
                id="ver-p2-demo",
                scholarship_id="sch-p2-demo",
                application_cycle="2027",
                version_number=1,
                title="[DEMO] Demo Scholarship",
                deadline=future_dl,
                status=VersionStatus.APPROVED.value,
            ),
            ScholarshipVersion(
                id="ver-p2-draft-only",
                scholarship_id="sch-p2-draft-only",
                application_cycle="2026",
                version_number=1,
                title="Draft Only Scholarship",
                deadline=past_dl,
                status=VersionStatus.DRAFT.value,
            ),
        ]
        # Student previously saved the expired scholarship -> must stay readable & intact
        saved_expired_app = Application(
            id="app-p2-saved-expired",
            student_id=student.id,
            scholarship_id="sch-p2-expired",
            stage=ApplicationStage.PREPARING.value,
            notes="Saved before deadline passed",
        )
        db.add_all([student, admin, profile, *records, *versions, saved_expired_app])
        await db.commit()

        # 1. Default active discovery hides expired, historical, past-cycle, demo, and draft
        active_items = await list_published_catalogue(db, include_closed=False, now=now)
        active_by_id = {item.id: item for item in active_items}
        assert set(active_by_id) == {
            "sch-p2-open",
            "sch-p2-unknown",
            "sch-p2-rolling",
            "sch-p2-uncertain",
        }
        assert active_by_id["sch-p2-open"].application_status == ApplicationStatus.OPEN
        assert active_by_id["sch-p2-unknown"].application_status == ApplicationStatus.UNKNOWN
        assert active_by_id["sch-p2-unknown"].deadline_type == DeadlineType.UNKNOWN
        assert active_by_id["sch-p2-unknown"].deadline_missing is True
        assert active_by_id["sch-p2-rolling"].application_status == ApplicationStatus.ROLLING
        assert active_by_id["sch-p2-rolling"].deadline_type == DeadlineType.ROLLING
        assert active_by_id["sch-p2-uncertain"].freshness_status == FreshnessStatus.UNCERTAIN
        assert active_by_id["sch-p2-uncertain"].application_status == ApplicationStatus.OPEN

        # 2. include_closed=True surfaces expired/historical/past-cycle as Closed (no demo/draft)
        all_items = await list_published_catalogue(db, include_closed=True, now=now)
        all_by_id = {item.id: item for item in all_items}
        assert "sch-p2-expired" in all_by_id
        assert all_by_id["sch-p2-expired"].application_status == ApplicationStatus.CLOSED
        assert "sch-p2-historical" in all_by_id
        assert all_by_id["sch-p2-historical"].application_status == ApplicationStatus.CLOSED
        assert "sch-p2-past-cycle" in all_by_id
        assert all_by_id["sch-p2-past-cycle"].application_status == ApplicationStatus.CLOSED
        assert all_by_id["sch-p2-past-cycle"].is_past_cycle is True
        assert "sch-p2-demo" not in all_by_id
        assert "sch-p2-draft-only" not in all_by_id

        # 3. evaluate_many("all") respects include_closed=False; "saved" retains closed apps
        pv = await get_profile_view(db, student.id)
        assert pv is not None
        pub_eval = await evaluate_many(db, student.id, pv, "all", now=now, include_closed=False)
        assert {i.scholarship_id for i in pub_eval.items} == {
            "sch-p2-open",
            "sch-p2-unknown",
            "sch-p2-rolling",
            "sch-p2-uncertain",
        }
        saved_eval = await evaluate_many(db, student.id, pv, "saved", now=now)
        assert [i.scholarship_id for i in saved_eval.items] == ["sch-p2-expired"]
        assert saved_eval.items[0].scholarship_status == "closed"

    # 4. Saved expired scholarship detail & tracker remain readable with Closed badge
    student_headers = {
        "Authorization": f"Bearer {create_access_token('usr-p2-disc', role='student')}"
    }
    detail_resp = await async_client.get("/api/v1/scholarships/sch-p2-expired")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["application_status"] == "closed"
    assert detail_resp.json()["deadline_passed"] is True

    apps_resp = await async_client.get("/api/v1/applications", headers=student_headers)
    assert apps_resp.status_code == 200
    assert len(apps_resp.json()) == 1
    assert apps_resp.json()[0]["scholarship_application_status"] == "closed"
    assert apps_resp.json()[0]["notes"] == "Saved before deadline passed"

    # 5. Admin review queue surfaces deadline_passed flag on expired draft
    admin_headers = {
        "Authorization": f"Bearer {create_access_token('adm-p2-disc', role='administrator')}"
    }
    queue_resp = await async_client.get("/api/v1/admin/reviews", headers=admin_headers)
    assert queue_resp.status_code == 200
    draft_item = next(
        item for item in queue_resp.json() if item["scholarship_id"] == "sch-p2-draft-only"
    )
    assert draft_item["deadline_passed"] is True
    assert draft_item["effective_application_status"] == "closed"


@pytest.mark.asyncio
async def test_reminder_auto_suppression_on_terminal_stage_and_passed_deadline(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    """
    Pending deadline reminders are soft-suppressed (is_cancelled=True, suppressed_at set,
    append-only AuditLog entry, zero AuditLog deletions) when an application moves to a
    terminal stage OR when the scholarship deadline passes.
    """
    now = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)
    future_dl = now + timedelta(days=5)
    past_dl = now - timedelta(hours=2)

    async with async_db() as db:
        student = User(
            id="usr-p2-rem",
            email="p2.rem@example.test",
            full_name="Reminder Student",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        sch_active = Scholarship(
            id="sch-p2-rem-active",
            title="Active Scholarship",
            provider="Provider",
            official_portal_url="https://p.my/a",
            deadline=future_dl,
            status="open",
        )
        ver_active = ScholarshipVersion(
            id="ver-p2-rem-active",
            scholarship_id=sch_active.id,
            application_cycle="2027",
            version_number=1,
            title="Active Scholarship",
            deadline=future_dl,
            status=VersionStatus.APPROVED.value,
        )
        sch_expired = Scholarship(
            id="sch-p2-rem-expired",
            title="Expired Scholarship",
            provider="Provider",
            official_portal_url="https://p.my/e",
            deadline=past_dl,
            status="open",
        )
        ver_expired = ScholarshipVersion(
            id="ver-p2-rem-expired",
            scholarship_id=sch_expired.id,
            application_cycle="2026",
            version_number=1,
            title="Expired Scholarship",
            deadline=past_dl,
            status=VersionStatus.APPROVED.value,
        )
        app_active = Application(
            id="app-p2-rem-active",
            student_id=student.id,
            scholarship_id=sch_active.id,
            stage=ApplicationStage.PREPARING.value,
        )
        app_expired = Application(
            id="app-p2-rem-expired",
            student_id=student.id,
            scholarship_id=sch_expired.id,
            stage=ApplicationStage.PREPARING.value,
        )
        rem_active = Reminder(
            id="rem-p2-stage",
            user_id=student.id,
            application_id=app_active.id,
            remind_at=now + timedelta(days=2),
            reminder_type="deadline",
            reminder_key=f"deadline:{app_active.id}:3d:{future_dl.date().isoformat()}",
            message="Deadline approaching",
            is_sent=False,
        )
        rem_expired = Reminder(
            id="rem-p2-passed",
            user_id=student.id,
            application_id=app_expired.id,
            remind_at=now - timedelta(hours=3),
            reminder_type="deadline",
            reminder_key=f"deadline:{app_expired.id}:0d:{past_dl.date().isoformat()}",
            message="Stale deadline reminder",
            is_sent=False,
        )
        db.add_all(
            [
                student,
                sch_active,
                ver_active,
                sch_expired,
                ver_expired,
                app_active,
                app_expired,
            ]
        )
        await db.flush()
        db.add_all([rem_active, rem_expired])
        await db.commit()

    headers = {"Authorization": f"Bearer {create_access_token('usr-p2-rem', role='student')}"}

    # 1. Moving application to Withdrawn auto-suppresses its pending deadline reminder
    patch_resp = await async_client.patch(
        "/api/v1/applications/app-p2-rem-active",
        json={"stage": "Withdrawn"},
        headers=headers,
    )
    assert patch_resp.status_code == 200

    # 2. Scheduler tick suppresses expired-deadline reminder and delivers 0 notifications
    async with async_db() as db:
        summary = await generate_and_dispatch_due_reminders(db, now=now)
        assert summary["notifications_delivered"] == 0

        r_stage = await db.get(Reminder, "rem-p2-stage")
        r_passed = await db.get(Reminder, "rem-p2-passed")
        assert r_stage is not None and r_stage.is_cancelled is True and r_stage.suppressed_at
        assert r_passed is not None and r_passed.is_cancelled is True and r_passed.suppressed_at
        assert r_passed.is_sent is False

        suppressed_logs = list(
            (
                await db.scalars(
                    select(AuditLog).where(
                        AuditLog.actor_id == "usr-p2-rem",
                        AuditLog.action == "reminder_suppressed",
                    )
                )
            ).all()
        )
        assert len(suppressed_logs) == 2
