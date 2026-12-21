"""Phase 3: Authentication, Persistent Refresh Sessions, Security, RBAC/IDOR, Rate Limits & SSRF."""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db
from app.core.config import Settings, settings
from app.core.rate_limiter import (
    change_password_rate_limiter,
    forgot_password_rate_limiter,
    refresh_rate_limiter,
    register_rate_limiter,
    reset_password_rate_limiter,
)
from app.core.security import (
    create_access_token,
    create_password_reset_token,
    get_password_hash,
    hash_refresh_token,
)
from app.core.url_safety import UnsafeURLError, validate_public_http_url
from app.domain.applications_interviews.models import Application, ApplicationStage
from app.domain.audit_notifications.models import AuditLog, Reminder
from app.domain.extraction_review.models import RequiredDocument
from app.domain.profile_preparation.models import RefreshSession, StudentProfile, User
from app.domain.scholarship_discovery.models import Scholarship, ScholarshipVersion
from app.domain.shared_enums import RecordOrigin, UserRole, VersionStatus
from app.main import create_application


async def _seed_user(
    db: AsyncSession,
    *,
    user_id: str,
    email: str,
    password: str = "StrongPass123!",
    role: UserRole = UserRole.STUDENT,
    with_profile: bool = True,
) -> User:
    user = User(
        id=user_id,
        email=email,
        hashed_password=get_password_hash(password),
        full_name=f"User {user_id}",
        role=role.value,
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    if with_profile and role == UserRole.STUDENT:
        db.add(
            StudentProfile(
                id=f"prof-{user_id}",
                user_id=user_id,
                study_level="Undergraduate",
                nationality="Malaysian",
                cgpa=3.75,
            )
        )
    await db.commit()
    return user


# ---------------------------------------------------------------------------
# 1. Persistent Refresh Sessions: Hash Storage, Rotation, Reuse & Revocation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_refresh_session_persists_rotates_and_revokes_on_reuse(
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        await _seed_user(db, user_id="usr-p3-rot", email="rot@example.test")

    # Build two separate FastAPI app instances backed by the same DB to prove persistence
    async def override_get_db():
        async with async_db() as session:
            yield session

    app_a = create_application()
    app_a.dependency_overrides[get_db] = override_get_db
    app_b = create_application()
    app_b.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(transport=ASGITransport(app=app_a), base_url="http://test") as client_a:
        login_res = await client_a.post(
            "/api/v1/auth/login",
            json={"email": "rot@example.test", "password": "StrongPass123!"},
        )
        assert login_res.status_code == 200
        tok_1 = login_res.cookies.get(settings.REFRESH_COOKIE_NAME)
        assert tok_1

    # Verify DB stores SHA-256 hash only (never the raw JWT)
    async with async_db() as db:
        rows = list(
            (
                await db.scalars(
                    select(RefreshSession).where(RefreshSession.user_id == "usr-p3-rot")
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].token_hash == hash_refresh_token(tok_1)
        assert rows[0].token_hash != tok_1
        assert rows[0].revoked_at is None
        family_id = rows[0].family_id

    # Rotate on a brand-new FastAPI app instance (simulates process restart / fresh worker)
    async with AsyncClient(transport=ASGITransport(app=app_b), base_url="http://test") as client_b:
        client_b.cookies.set(settings.REFRESH_COOKIE_NAME, tok_1)
        rot_res = await client_b.post("/api/v1/auth/refresh")
        assert rot_res.status_code == 200
        tok_2 = rot_res.cookies.get(settings.REFRESH_COOKIE_NAME)
        assert tok_2 and tok_2 != tok_1

        # Replaying already-consumed tok_1 triggers family revocation and 401
        client_b.cookies.set(settings.REFRESH_COOKIE_NAME, tok_1)
        reuse_res = await client_b.post("/api/v1/auth/refresh")
        assert reuse_res.status_code == 401

        # Even the previously valid tok_2 in the same family is now revoked
        client_b.cookies.set(settings.REFRESH_COOKIE_NAME, tok_2)
        post_reuse_res = await client_b.post("/api/v1/auth/refresh")
        assert post_reuse_res.status_code == 401

    async with async_db() as db:
        fam_rows = list(
            (
                await db.scalars(
                    select(RefreshSession).where(RefreshSession.family_id == family_id)
                )
            ).all()
        )
        assert len(fam_rows) == 2
        assert all(row.revoked_at is not None for row in fam_rows)
        old_row = next(r for r in fam_rows if r.token_hash == hash_refresh_token(tok_1))
        new_row = next(r for r in fam_rows if r.token_hash == hash_refresh_token(tok_2))
        assert old_row.replaced_by_id == new_row.id


@pytest.mark.asyncio
async def test_refresh_revocation_on_logout_change_password_and_reset_password(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as db:
        await _seed_user(db, user_id="usr-p3-rev", email="rev@example.test")

    # 1. Logout revokes that session
    r_login1 = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "rev@example.test", "password": "StrongPass123!"},
    )
    assert r_login1.status_code == 200
    tok_logout = r_login1.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert tok_logout

    r_logout = await async_client.post("/api/v1/auth/logout")
    assert r_logout.status_code == 200

    async_client.cookies.set(settings.REFRESH_COOKIE_NAME, tok_logout)
    assert (await async_client.post("/api/v1/auth/refresh")).status_code == 401

    # 2. change-password revokes ALL active sessions for that user across devices
    r_dev1 = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "rev@example.test", "password": "StrongPass123!"},
    )
    tok_dev1 = r_dev1.cookies.get(settings.REFRESH_COOKIE_NAME)
    access_dev1 = r_dev1.json()["access_token"]

    r_dev2 = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "rev@example.test", "password": "StrongPass123!"},
    )
    tok_dev2 = r_dev2.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert tok_dev1 and tok_dev2 and tok_dev1 != tok_dev2

    r_chg = await async_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "StrongPass123!", "new_password": "NewStrongPass456!"},
        headers={"Authorization": f"Bearer {access_dev1}"},
    )
    assert r_chg.status_code == 200

    for old_tok in (tok_dev1, tok_dev2):
        async_client.cookies.set(settings.REFRESH_COOKIE_NAME, old_tok)
        assert (await async_client.post("/api/v1/auth/refresh")).status_code == 401

    # 3. reset-password also revokes ALL active sessions for that user
    r_dev3 = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "rev@example.test", "password": "NewStrongPass456!"},
    )
    tok_dev3 = r_dev3.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert tok_dev3

    async with async_db() as db:
        user = await db.get(User, "usr-p3-rev")
        assert user is not None
        reset_tok = create_password_reset_token(user.id, user.hashed_password)

    r_rst = await async_client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_tok, "new_password": "ResetStrongPass789!"},
    )
    assert r_rst.status_code == 200

    async_client.cookies.set(settings.REFRESH_COOKIE_NAME, tok_dev3)
    assert (await async_client.post("/api/v1/auth/refresh")).status_code == 401


# ---------------------------------------------------------------------------
# 2. Fail-Closed Test Endpoints & Production Settings Enforcement
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("env_value", ["production", "staging", ""])
async def test_dev_test_endpoints_return_404_outside_dev_test(
    monkeypatch: pytest.MonkeyPatch,
    env_value: str,
) -> None:
    monkeypatch.setattr(settings, "ENVIRONMENT", env_value)
    prod_app = create_application()
    async with AsyncClient(transport=ASGITransport(app=prod_app), base_url="http://test") as client:
        assert (await client.get("/api/v1/auth/test-student")).status_code == 404
        assert (await client.get("/api/v1/auth/test-admin")).status_code == 404


def test_production_settings_enforce_strong_secrets_and_secure_cookies() -> None:
    # Weak placeholder / repeated characters rejected in production
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a" * 40,
            INGESTION_API_KEY="k9X!2mQ7pL4zV8rW1nB6cF3tY0jH5sD9",
        )
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="my-placeholder-secret-value-over-32-chars",
            INGESTION_API_KEY="k9X!2mQ7pL4zV8rW1nB6cF3tY0jH5sD9",
        )

    # Strong secrets succeed and force REFRESH_COOKIE_SECURE=True even if False was passed
    prod = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="p7R#9vK2mN4qX8wZ1bL6cF3tY0jH5sD9eA2u",
        INGESTION_API_KEY="k9X!2mQ7pL4zV8rW1nB6cF3tY0jH5sD9eA2u",
        REFRESH_COOKIE_SECURE=False,
    )
    assert prod.REFRESH_COOKIE_SECURE is True
    assert prod.is_dev_or_test is False


# ---------------------------------------------------------------------------
# 3. Published-Only Student Lookups & Server-Generated Primary Keys
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_student_lookups_reject_unpublished_and_demo_but_allow_published_closed(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    past_dl = datetime.now(UTC) - timedelta(days=10)
    future_dl = datetime.now(UTC) + timedelta(days=30)

    async with async_db() as db:
        await _seed_user(db, user_id="usr-p3-pub", email="pub@example.test")

        db.add_all(
            [
                Scholarship(
                    id="sch-p3-draft",
                    title="Draft Scholarship",
                    provider="Provider",
                    official_portal_url="https://example.org/draft",
                    deadline=future_dl,
                    status="open",
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-p3-rejected",
                    title="Rejected Scholarship",
                    provider="Provider",
                    official_portal_url="https://example.org/rejected",
                    deadline=future_dl,
                    status="open",
                    is_demo=False,
                ),
                Scholarship(
                    id="sch-p3-demo",
                    title="[DEMO] Demo Scholarship",
                    provider="Provider",
                    official_portal_url="https://example.org/demo",
                    deadline=future_dl,
                    status="open",
                    is_demo=True,
                    record_origin=RecordOrigin.DEMO.value,
                ),
                Scholarship(
                    id="sch-p3-closed",
                    title="Published Closed Historical Scholarship",
                    provider="Provider",
                    official_portal_url="https://example.org/closed",
                    deadline=past_dl,
                    status="closed",
                    is_demo=False,
                    record_origin=RecordOrigin.HISTORICAL.value,
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                ScholarshipVersion(
                    id="ver-p3-draft",
                    scholarship_id="sch-p3-draft",
                    application_cycle="2027",
                    version_number=1,
                    title="Draft Scholarship",
                    deadline=future_dl,
                    status=VersionStatus.DRAFT.value,
                ),
                ScholarshipVersion(
                    id="ver-p3-rejected",
                    scholarship_id="sch-p3-rejected",
                    application_cycle="2027",
                    version_number=1,
                    title="Rejected Scholarship",
                    deadline=future_dl,
                    status=VersionStatus.REJECTED.value,
                ),
                ScholarshipVersion(
                    id="ver-p3-demo",
                    scholarship_id="sch-p3-demo",
                    application_cycle="2027",
                    version_number=1,
                    title="[DEMO] Demo Scholarship",
                    deadline=future_dl,
                    status=VersionStatus.APPROVED.value,
                ),
                ScholarshipVersion(
                    id="ver-p3-closed",
                    scholarship_id="sch-p3-closed",
                    application_cycle="2026",
                    version_number=1,
                    title="Published Closed Historical Scholarship",
                    deadline=past_dl,
                    status=VersionStatus.APPROVED.value,
                ),
            ]
        )
        await db.commit()

    headers = {"Authorization": f"Bearer {create_access_token('usr-p3-pub', role='student')}"}

    for hidden_id in ("sch-p3-draft", "sch-p3-rejected", "sch-p3-demo"):
        assert (await async_client.get(f"/api/v1/scholarships/{hidden_id}")).status_code == 404
        assert (
            await async_client.post(
                "/api/v1/applications",
                json={"scholarship_id": hidden_id},
                headers=headers,
            )
        ).status_code == 404
        assert (
            await async_client.post(
                "/api/v1/eligibility/evaluate",
                json={"scholarship_id": hidden_id},
                headers=headers,
            )
        ).status_code == 404
        assert (
            await async_client.post(
                "/api/v1/eligibility/what-if",
                json={
                    "scope": "named",
                    "scholarship_ids": [hidden_id],
                    "overrides": {"cgpa": 3.9},
                },
                headers=headers,
            )
        ).status_code == 404
        assert (
            await async_client.post(
                "/api/v1/reports",
                json={
                    "category": "data_issue",
                    "subject": "Bad data",
                    "description": "Trying to probe hidden scholarship.",
                    "scholarship_id": hidden_id,
                },
                headers=headers,
            )
        ).status_code == 404

    # Published closed/historical scholarship remains accessible across all four endpoints
    assert (await async_client.get("/api/v1/scholarships/sch-p3-closed")).status_code == 200
    assert (
        await async_client.post(
            "/api/v1/eligibility/evaluate",
            json={"scholarship_id": "sch-p3-closed"},
            headers=headers,
        )
    ).status_code == 200
    assert (
        await async_client.post(
            "/api/v1/reports",
            json={
                "category": "data_issue",
                "subject": "Closed cycle update",
                "description": "Reporting new cycle info for closed listing.",
                "scholarship_id": "sch-p3-closed",
            },
            headers=headers,
        )
    ).status_code == 201

    app_res = await async_client.post(
        "/api/v1/applications",
        json={"scholarship_id": "sch-p3-closed"},
        headers=headers,
    )
    assert app_res.status_code == 201
    assert app_res.json()["scholarship_application_status"] == "closed"

    # Verify zero deadline reminders are created for closed application
    async with async_db() as db:
        rems = list((await db.scalars(select(Reminder))).all())
        assert rems == []


@pytest.mark.asyncio
async def test_client_supplied_ids_are_ignored_on_post_create_routes(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    future_dl = datetime.now(UTC) + timedelta(days=30)
    async with async_db() as db:
        await _seed_user(db, user_id="usr-p3-pk", email="pk@example.test", with_profile=False)
        db.add(
            Scholarship(
                id="sch-p3-pk",
                title="PK Test Scholarship",
                provider="Provider",
                official_portal_url="https://example.org/pk",
                deadline=future_dl,
                status="open",
                is_demo=False,
            )
        )
        await db.flush()
        ver = ScholarshipVersion(
            id="ver-p3-pk",
            scholarship_id="sch-p3-pk",
            application_cycle="2027",
            version_number=1,
            title="PK Test Scholarship",
            deadline=future_dl,
            status=VersionStatus.APPROVED.value,
        )
        db.add(ver)
        await db.flush()
        db.add(
            RequiredDocument(
                id="doc-p3-pk",
                scholarship_version_id=ver.id,
                name="Transcript",
                is_mandatory=True,
            )
        )
        await db.commit()

    headers = {"Authorization": f"Bearer {create_access_token('usr-p3-pk', role='student')}"}

    r_prof = await async_client.post(
        "/api/v1/profiles",
        json={"id": "attacker-prof-id", "study_level": "Undergraduate", "cgpa": 3.8},
        headers=headers,
    )
    assert r_prof.status_code == 201
    assert r_prof.json()["id"] != "attacker-prof-id"
    assert r_prof.json()["id"].startswith("prof_")

    r_app = await async_client.post(
        "/api/v1/applications",
        json={"id": "attacker-app-id", "scholarship_id": "sch-p3-pk"},
        headers=headers,
    )
    assert r_app.status_code == 201
    app_id = r_app.json()["id"]
    assert app_id != "attacker-app-id"
    assert app_id.startswith("app_")

    r_task = await async_client.post(
        "/api/v1/tasks",
        json={"id": "attacker-task-id", "application_id": app_id, "title": "Draft essay"},
        headers=headers,
    )
    assert r_task.status_code == 201
    assert r_task.json()["id"] != "attacker-task-id"
    assert r_task.json()["id"].startswith("task_")

    r_int = await async_client.post(
        "/api/v1/interviews",
        json={
            "id": "attacker-int-id",
            "application_id": app_id,
            "scheduled_at": (datetime.now(UTC) + timedelta(days=5)).isoformat(),
            "round_name": "Panel",
        },
        headers=headers,
    )
    assert r_int.status_code == 201
    assert r_int.json()["id"] != "attacker-int-id"
    assert r_int.json()["id"].startswith("int_")

    r_off = await async_client.post(
        "/api/v1/offers",
        json={
            "id": "attacker-off-id",
            "application_id": app_id,
            "offer_amount": 50000,
            "currency": "MYR",
        },
        headers=headers,
    )
    assert r_off.status_code == 201
    assert r_off.json()["id"] != "attacker-off-id"
    assert r_off.json()["id"].startswith("off_")

    r_notif = await async_client.post(
        "/api/v1/notifications",
        json={
            "id": "attacker-notif-id",
            "user_id": "someone-else",
            "title": "Test",
            "content": "Body",
        },
        headers=headers,
    )
    assert r_notif.status_code == 201
    assert r_notif.json()["id"] != "attacker-notif-id"
    assert r_notif.json()["id"].startswith("notif_")
    assert r_notif.json()["user_id"] == "usr-p3-pk"


# ---------------------------------------------------------------------------
# 4. Complete RBAC & IDOR Matrix
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_rbac_and_idor_matrix(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    future_dl = datetime.now(UTC) + timedelta(days=30)
    async with async_db() as db:
        await _seed_user(db, user_id="usr-p3-a", email="a@example.test")
        await _seed_user(db, user_id="usr-p3-b", email="b@example.test")
        await _seed_user(
            db,
            user_id="adm-p3-1",
            email="adm@example.test",
            role=UserRole.ADMINISTRATOR,
            with_profile=False,
        )
        db.add(
            Scholarship(
                id="sch-p3-rbac",
                title="RBAC Scholarship",
                provider="Provider",
                official_portal_url="https://example.org/rbac",
                deadline=future_dl,
                status="open",
                is_demo=False,
            )
        )
        await db.flush()
        db.add(
            ScholarshipVersion(
                id="ver-p3-rbac",
                scholarship_id="sch-p3-rbac",
                application_cycle="2027",
                version_number=1,
                title="RBAC Scholarship",
                deadline=future_dl,
                status=VersionStatus.APPROVED.value,
            )
        )
        db.add(
            Application(
                id="app-p3-a",
                student_id="usr-p3-a",
                scholarship_id="sch-p3-rbac",
                stage=ApplicationStage.SAVED.value,
            )
        )
        await db.commit()

    # 1. Unauthenticated -> 401 across student & admin routes
    for method, path in (
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/profiles/me"),
        ("GET", "/api/v1/applications"),
        ("GET", "/api/v1/tasks"),
        ("GET", "/api/v1/interviews"),
        ("GET", "/api/v1/offers"),
        ("GET", "/api/v1/reminders"),
        ("GET", "/api/v1/notifications"),
        ("GET", "/api/v1/reports"),
        ("GET", "/api/v1/comparisons/current"),
        ("GET", "/api/v1/eligibility/saved"),
        ("GET", "/api/v1/admin/reviews"),
        ("GET", "/api/v1/ingestion/sources"),
        ("GET", "/api/v1/ingestion/retrievals"),
        ("GET", "/api/v1/reports/admin"),
    ):
        res = await async_client.request(method, path)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"

    # 2. Student B cannot read or mutate Student A's records (404 anti-enumeration)
    headers_b = {"Authorization": f"Bearer {create_access_token('usr-p3-b', role='student')}"}
    assert (
        await async_client.get("/api/v1/profiles/prof-usr-p3-a", headers=headers_b)
    ).status_code == 404
    assert (
        await async_client.get("/api/v1/applications/app-p3-a", headers=headers_b)
    ).status_code == 404
    assert (
        await async_client.patch(
            "/api/v1/applications/app-p3-a",
            json={"notes": "IDOR attempt"},
            headers=headers_b,
        )
    ).status_code == 404
    assert (
        await async_client.delete("/api/v1/applications/app-p3-a", headers=headers_b)
    ).status_code == 404

    # 3. Student accessing Admin endpoints -> 403
    for method, path in (
        ("GET", "/api/v1/admin/reviews"),
        ("GET", "/api/v1/admin/reviews/ver-p3-rbac"),
        ("POST", "/api/v1/admin/retrievals/ret-1/reextract"),
        ("GET", "/api/v1/ingestion/sources"),
        ("GET", "/api/v1/ingestion/retrievals"),
        ("GET", "/api/v1/reports/admin"),
    ):
        res = await async_client.request(method, path, headers=headers_b)
        assert res.status_code == 403, f"Student {method} {path} returned {res.status_code}"

    # 4. Admin can access admin endpoints and mutating action records AuditLog
    headers_admin = {
        "Authorization": f"Bearer {create_access_token('adm-p3-1', role='administrator')}"
    }
    assert (
        await async_client.get("/api/v1/admin/reviews", headers=headers_admin)
    ).status_code == 200
    assert (
        await async_client.get("/api/v1/ingestion/sources", headers=headers_admin)
    ).status_code == 200

    # Student creates report, admin updates it -> AuditLog written
    headers_a = {"Authorization": f"Bearer {create_access_token('usr-p3-a', role='student')}"}
    rep = await async_client.post(
        "/api/v1/reports",
        json={
            "category": "bug",
            "subject": "Audit check",
            "description": "Verifying admin audit log creation.",
        },
        headers=headers_a,
    )
    assert rep.status_code == 201
    rep_id = rep.json()["id"]

    upd = await async_client.patch(
        f"/api/v1/reports/admin/{rep_id}",
        json={"status": "resolved", "admin_notes": "Verified"},
        headers=headers_admin,
    )
    assert upd.status_code == 200

    async with async_db() as db:
        logs = list(
            (
                await db.scalars(
                    select(AuditLog).where(
                        AuditLog.actor_id == "adm-p3-1",
                        AuditLog.action == "admin_update_support_report",
                        AuditLog.entity_id == rep_id,
                    )
                )
            ).all()
        )
        assert len(logs) == 1


# ---------------------------------------------------------------------------
# 5. Rate Limiting, CORS, Security Headers & SSRF Validator
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_auth_rate_limiting_429(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with async_db() as db:
        await _seed_user(db, user_id="usr-p3-rl", email="rl@example.test")

    monkeypatch.setattr(register_rate_limiter, "max_requests", 2)
    monkeypatch.setattr(forgot_password_rate_limiter, "max_requests", 2)
    monkeypatch.setattr(reset_password_rate_limiter, "max_requests", 2)
    monkeypatch.setattr(refresh_rate_limiter, "max_requests", 2)
    monkeypatch.setattr(change_password_rate_limiter, "max_requests", 2)

    # /register -> 3rd call hits 429
    for idx in range(2):
        await async_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"rlreg{idx}@example.test",
                "password": "StrongPassword123!",
                "full_name": "Rate Test",
                "accept_terms": True,
            },
        )
    r_reg_429 = await async_client.post(
        "/api/v1/auth/register",
        json={
            "email": "rlreg3@example.test",
            "password": "StrongPassword123!",
            "full_name": "Rate Test",
            "accept_terms": True,
        },
    )
    assert r_reg_429.status_code == 429
    assert "Retry-After" in r_reg_429.headers

    # /forgot-password -> 3rd call hits 429
    for _ in range(2):
        r = await async_client.post(
            "/api/v1/auth/forgot-password", json={"email": "rl@example.test"}
        )
        assert r.status_code == 200
    assert (
        await async_client.post("/api/v1/auth/forgot-password", json={"email": "rl@example.test"})
    ).status_code == 429

    # /reset-password -> 3rd call hits 429
    for _ in range(2):
        await async_client.post(
            "/api/v1/auth/reset-password",
            json={"token": "invalid-token", "new_password": "NewPassword123!"},
        )
    assert (
        await async_client.post(
            "/api/v1/auth/reset-password",
            json={"token": "invalid-token", "new_password": "NewPassword123!"},
        )
    ).status_code == 429

    # /refresh -> 3rd call hits 429
    for _ in range(2):
        await async_client.post("/api/v1/auth/refresh")
    assert (await async_client.post("/api/v1/auth/refresh")).status_code == 429

    # /change-password -> 3rd call hits 429
    headers = {"Authorization": f"Bearer {create_access_token('usr-p3-rl', role='student')}"}
    for _ in range(2):
        await async_client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "WrongPassword123!", "new_password": "NewPassword123!"},
            headers=headers,
        )
    assert (
        await async_client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "WrongPassword123!", "new_password": "NewPassword123!"},
            headers=headers,
        )
    ).status_code == 429


@pytest.mark.asyncio
async def test_security_headers_and_explicit_cors(
    async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    res = await async_client.get("/health")
    assert res.status_code == 200
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "permissions-policy" in res.headers

    # CORS preflight returns explicit methods & headers (not wildcard '*')
    preflight = await async_client.options(
        "/api/v1/scholarships",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
    allow_methods = preflight.headers.get("access-control-allow-methods", "")
    assert "*" not in allow_methods and "GET" in allow_methods
    allow_headers = preflight.headers.get("access-control-allow-headers", "")
    assert "*" not in allow_headers and "Authorization" in allow_headers

    # HSTS enabled when ENVIRONMENT is production
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    prod_app = create_application()
    async with AsyncClient(
        transport=ASGITransport(app=prod_app), base_url="http://test"
    ) as prod_client:
        prod_res = await prod_client.get("/health")
        assert "max-age=31536000" in prod_res.headers.get("strict-transport-security", "")


@pytest.mark.parametrize(
    "blocked_url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "ftp://example.org/file.pdf",
        "http://user:pass@example.org/portal",
        "http://localhost/admin",
        "http://sub.localhost/admin",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://127.0.0.1:9000/api",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://172.16.5.10/internal",
        "http://192.168.1.1/router",
        "http://100.64.0.1/cgnat",
        "http://[::1]/loopback",
        "http://[::ffff:127.0.0.1]/mapped",
        "http://2130706433/",
        "http://intranet/secret",
    ],
)
def test_ssrf_validator_blocks_unsafe_urls(blocked_url: str) -> None:
    with pytest.raises(UnsafeURLError):
        validate_public_http_url(blocked_url, resolve_dns=False)


def test_ssrf_validator_blocks_private_dns_resolution_and_allows_public_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # DNS rebinding to loopback must be blocked
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))],
    )
    with pytest.raises(UnsafeURLError, match="non-public address"):
        validate_public_http_url("https://rebind.attacker.test/scholarship")

    # Public routable IP passes
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    valid = validate_public_http_url("https://www.yayasankhazanah.com.my/scholarship-programmes")
    assert valid == "https://www.yayasankhazanah.com.my/scholarship-programmes"
