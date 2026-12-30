"""
Tests for Password Recovery Flow (/forgot-password and /reset-password).
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token, get_password_hash
from app.domain.profile_preparation.models import User
from app.domain.shared_enums import UserRole


async def test_forgot_password_unknown_email_returns_generic_message(
    async_client: AsyncClient,
) -> None:
    with patch(
        "app.api.v1.endpoints.auth.send_password_reset_email",
        new=AsyncMock(),
    ) as mock_send:
        resp = await async_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "nobody@example.com"},
        )
    assert resp.status_code == 200
    assert resp.json()["message"] == "If an account uses this email, we’ll send a reset link."
    mock_send.assert_not_awaited()


async def test_forgot_and_reset_password_single_use_flow(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as session:
        user = User(
            id="usr-reset-1",
            email="reset.student@example.com",
            hashed_password=get_password_hash("OldPassword123!"),
            full_name="Reset Student",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        session.add(user)
        await session.commit()

    captured_url: list[str] = []
    captured_names: list[str | None] = []

    async def fake_send(
        to_email: str,
        reset_url: str,
        *,
        recipient_name: str | None = None,
    ) -> None:
        captured_url.append(reset_url)
        captured_names.append(recipient_name)

    with patch(
        "app.api.v1.endpoints.auth.send_password_reset_email",
        side_effect=fake_send,
    ):
        resp_req = await async_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "reset.student@example.com"},
        )
    assert resp_req.status_code == 200
    assert resp_req.json()["message"] == "If an account uses this email, we’ll send a reset link."
    assert len(captured_url) == 1
    assert captured_names == ["Reset Student"]
    assert "/reset-password?token=" in captured_url[0]

    token = captured_url[0].split("token=")[1]

    # Reset password
    resp_reset = await async_client.post(
        "/api/v1/auth/reset-password",
        json={"token": token, "new_password": "NewPassword456!"},
    )
    assert resp_reset.status_code == 200

    # Reusing the same token must fail (single-use)
    resp_reuse = await async_client.post(
        "/api/v1/auth/reset-password",
        json={"token": token, "new_password": "AnotherPassword789!"},
    )
    assert resp_reuse.status_code == 400

    # Old password fails, new password succeeds
    resp_old = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "reset.student@example.com", "password": "OldPassword123!"},
    )
    assert resp_old.status_code == 401

    resp_new = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "reset.student@example.com", "password": "NewPassword456!"},
    )
    assert resp_new.status_code == 200


async def test_reset_password_rejects_wrong_token_type(async_client: AsyncClient) -> None:
    wrong_token = create_access_token("usr-1", role="student", expires_delta=timedelta(minutes=5))
    resp = await async_client.post(
        "/api/v1/auth/reset-password",
        json={"token": wrong_token, "new_password": "ValidPassword123!"},
    )
    assert resp.status_code == 400


async def test_forgot_password_smtp_failure_still_returns_generic_message(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as session:
        user = User(
            id="usr-reset-fail",
            email="reset.fail@example.com",
            hashed_password=get_password_hash("OldPassword123!"),
            full_name="Reset Fail",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        session.add(user)
        await session.commit()

    with patch(
        "app.api.v1.endpoints.auth.send_password_reset_email",
        new=AsyncMock(side_effect=RuntimeError("SMTP connection failed")),
    ):
        resp = await async_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "reset.fail@example.com"},
        )

    assert resp.status_code == 200
    assert resp.json()["message"] == "If an account uses this email, we’ll send a reset link."


async def test_authenticated_change_password_and_oauth_rejection(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    from app.core.security import create_access_token

    async with async_db() as session:
        session.add(
            User(
                id="usr-chgpwd-1",
                email="chgpwd@example.com",
                hashed_password=get_password_hash("InitialPass123!"),
                full_name="Password User",
                role=UserRole.STUDENT.value,
                is_active=True,
            )
        )
        session.add(
            User(
                id="usr-chgpwd-oauth",
                email="oauth-only@example.com",
                hashed_password=None,
                full_name="OAuth User",
                role=UserRole.STUDENT.value,
                is_active=True,
            )
        )
        await session.commit()

    headers = {"Authorization": f"Bearer {create_access_token('usr-chgpwd-1', role='student')}"}
    oauth_headers = {
        "Authorization": f"Bearer {create_access_token('usr-chgpwd-oauth', role='student')}"
    }

    # OAuth-only account gets clear 400
    oauth_resp = await async_client.post(
        "/api/v1/auth/change-password",
        headers=oauth_headers,
        json={"current_password": "any", "new_password": "NewPassword456!"},
    )
    assert oauth_resp.status_code == 400

    # Wrong current password rejected
    bad_resp = await async_client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "WrongPassword!", "new_password": "NewPassword456!"},
    )
    assert bad_resp.status_code == 400

    # Same password rejected
    same_resp = await async_client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "InitialPass123!", "new_password": "InitialPass123!"},
    )
    assert same_resp.status_code == 400

    # Valid change succeeds and updates login credentials
    ok_resp = await async_client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "InitialPass123!", "new_password": "UpdatedPass456!"},
    )
    assert ok_resp.status_code == 200, ok_resp.text

    old_login = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "chgpwd@example.com", "password": "InitialPass123!"},
    )
    assert old_login.status_code == 401

    new_login = await async_client.post(
        "/api/v1/auth/login",
        json={"email": "chgpwd@example.com", "password": "UpdatedPass456!"},
    )
    assert new_login.status_code == 200
