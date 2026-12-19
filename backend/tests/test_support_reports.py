"""Tests for persistent Support Reports API (student ownership + admin triage)."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.domain.audit_notifications.models import AuditLog, Notification
from app.domain.profile_preparation.models import User
from app.domain.scholarship_discovery.models import Scholarship
from app.domain.shared_enums import UserRole


def _auth(user_id: str, role: str = UserRole.STUDENT.value) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, role=role)}"}


async def test_support_reports_student_crud_ownership_and_admin_triage(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        db.add(User(id="stu-rep-a", email="rep-a@test.my", full_name="Alice Student"))
        db.add(User(id="stu-rep-b", email="rep-b@test.my", full_name="Bob Student"))
        db.add(
            User(
                id="adm-rep-1",
                email="adm-rep@test.my",
                full_name="Admin Reviewer",
                role=UserRole.ADMINISTRATOR.value,
            )
        )
        db.add(
            Scholarship(
                id="sch-rep-1",
                title="Test Scholarship 2026",
                provider="Test Foundation",
                official_portal_url="https://test.example.my",
            )
        )
        await db.commit()

    headers_a = _auth("stu-rep-a")
    headers_b = _auth("stu-rep-b")
    headers_admin = _auth("adm-rep-1", UserRole.ADMINISTRATOR.value)

    # 1. Student A submits a data-correction report linked to sch-rep-1
    create_r = await async_client.post(
        "/api/v1/reports",
        headers=headers_a,
        json={
            "category": "Scholarship Data Correction",
            "subject": "Deadline extended to August 2026",
            "description": "The official portal now shows 15 Aug 2026 as the closing date.",
            "scholarship_id": "sch-rep-1",
        },
    )
    assert create_r.status_code == 201, create_r.text
    created = create_r.json()
    report_id = created["id"]
    assert created["status"] == "open"
    assert created["scholarship_title"] == "Test Scholarship 2026"

    # 2. Student B cannot see or delete Student A's report (Rule 8)
    list_b = await async_client.get("/api/v1/reports", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json() == []

    del_b = await async_client.delete(f"/api/v1/reports/{report_id}", headers=headers_b)
    assert del_b.status_code == 404

    # 3. Student cannot access admin reports endpoints (RBAC 403)
    stu_admin_list = await async_client.get("/api/v1/reports/admin", headers=headers_a)
    assert stu_admin_list.status_code == 403

    # 4. Admin lists reports and resolves Student A's report
    adm_list = await async_client.get("/api/v1/reports/admin?status=open", headers=headers_admin)
    assert adm_list.status_code == 200
    assert len(adm_list.json()) == 1
    assert adm_list.json()[0]["reporter_email"] == "rep-a@test.my"

    resolve_r = await async_client.patch(
        f"/api/v1/reports/admin/{report_id}",
        headers=headers_admin,
        json={"status": "resolved", "admin_notes": "Updated deadline in draft v2."},
    )
    assert resolve_r.status_code == 200, resolve_r.text
    resolved = resolve_r.json()
    assert resolved["status"] == "resolved"
    assert resolved["admin_notes"] == "Updated deadline in draft v2."
    assert resolved["resolved_at"] is not None
    first_resolved_at = resolved["resolved_at"]

    # Note-only update keeping status="resolved" preserves resolved_at
    note_r = await async_client.patch(
        f"/api/v1/reports/admin/{report_id}",
        headers=headers_admin,
        json={"status": "resolved", "admin_notes": "Published and verified."},
    )
    assert note_r.status_code == 200
    assert note_r.json()["resolved_at"] == first_resolved_at

    # Verify audit log + in-app notification created for Student A
    async with async_db() as db:
        audits = list(
            (
                await db.scalars(
                    select(AuditLog).where(
                        AuditLog.entity_type == "support_report",
                        AuditLog.entity_id == report_id,
                    )
                )
            ).all()
        )
        assert len(audits) == 2

        notifs = list(
            (
                await db.scalars(
                    select(Notification).where(
                        Notification.user_id == "stu-rep-a",
                        Notification.notification_type == "support_report",
                    )
                )
            ).all()
        )
        assert len(notifs) == 1
        assert "Resolved" in notifs[0].title

    # 5. Student A can delete their own report cleanly
    del_a = await async_client.delete(f"/api/v1/reports/{report_id}", headers=headers_a)
    assert del_a.status_code == 200
    list_a_after = await async_client.get("/api/v1/reports", headers=headers_a)
    assert list_a_after.json() == []
