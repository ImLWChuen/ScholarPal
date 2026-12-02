"""
Tests for Google and Apple OAuth/OIDC Authentication, Account Linking,
Private Relay Emails, Absent Name on Returning Apple Sign-In, Cancellation,
and Role-Based Redirects.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.oauth import OAuthIdentity, create_oauth_state_token
from app.core.security import get_password_hash
from app.domain.profile_preparation.models import OAuthAccount, StudentProfile, User
from app.domain.shared_enums import UserRole


@pytest.fixture(autouse=True)
def configure_oauth_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "test-google-client-id")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "test-google-secret")
    monkeypatch.setattr(settings, "APPLE_CLIENT_ID", "com.scholarpal.web")
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TESTTEAM12")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "TESTKEY123")
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", "test-key")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "http://localhost:5173")


async def test_google_login_redirects_with_state_cookie(async_client: AsyncClient) -> None:
    resp = await async_client.get(
        "/api/v1/auth/oauth/google/login",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    assert "client_id=test-google-client-id" in location
    assert settings.OAUTH_STATE_COOKIE_NAME in resp.cookies


async def test_apple_login_redirects_with_form_post(async_client: AsyncClient) -> None:
    resp = await async_client.get(
        "/api/v1/auth/oauth/apple/login",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.startswith("https://appleid.apple.com/auth/authorize")
    assert "response_mode=form_post" in location
    assert settings.OAUTH_STATE_COOKIE_NAME in resp.cookies


async def test_unconfigured_provider_redirects_with_readable_error(
    async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", None)
    resp = await async_client.get(
        "/api/v1/auth/oauth/google/login",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert "oauth_error=" in resp.headers["location"]
    assert "oauth_provider=google" in resp.headers["location"]


async def test_google_first_time_registration_and_repeat_signin(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    state_1, _nonce_1 = create_oauth_state_token("google")
    identity = OAuthIdentity(
        provider="google",
        subject="google-sub-1001",
        email="siti.student@example.com",
        email_verified=True,
        full_name="Siti Nurhaliza",
    )

    with patch(
        "app.api.v1.endpoints.auth.exchange_google_code",
        new=AsyncMock(return_value=identity),
    ):
        resp_1 = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=auth-code-1&state={state_1}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state_1},
            follow_redirects=False,
        )

    assert resp_1.status_code == 302
    assert resp_1.headers["location"] == "http://localhost:5173/profile"
    assert settings.REFRESH_COOKIE_NAME in resp_1.cookies

    async with async_db() as session:
        users = (
            (await session.execute(select(User).where(User.email == "siti.student@example.com")))
            .scalars()
            .all()
        )
        assert len(users) == 1
        assert users[0].role == UserRole.STUDENT.value
        profile = await session.scalar(
            select(StudentProfile).where(StudentProfile.user_id == users[0].id)
        )
        assert profile is not None
        oauth_acc = await session.scalar(
            select(OAuthAccount).where(
                OAuthAccount.provider == "google",
                OAuthAccount.provider_subject == "google-sub-1001",
            )
        )
        assert oauth_acc is not None
        first_user_id = users[0].id

    # Repeat sign-in restores the exact same account and routes to /dashboard
    state_2, _nonce_2 = create_oauth_state_token("google")
    with patch(
        "app.api.v1.endpoints.auth.exchange_google_code",
        new=AsyncMock(return_value=identity),
    ):
        resp_2 = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=auth-code-2&state={state_2}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state_2},
            follow_redirects=False,
        )

    assert resp_2.status_code == 302
    assert resp_2.headers["location"] == "http://localhost:5173/dashboard"
    assert settings.REFRESH_COOKIE_NAME in resp_2.cookies

    async with async_db() as session:
        users = (await session.execute(select(User))).scalars().all()
        assert len(users) == 1
        assert users[0].id == first_user_id


async def test_apple_private_relay_and_absent_name_on_return(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    state_1, _ = create_oauth_state_token("apple")
    first_identity = OAuthIdentity(
        provider="apple",
        subject="apple-sub-999",
        email="xyz123@privaterelay.appleid.com",
        email_verified=True,
        full_name="Daniel Tan",
    )

    with patch(
        "app.api.v1.endpoints.auth.exchange_apple_code",
        new=AsyncMock(return_value=first_identity),
    ):
        resp_1 = await async_client.post(
            "/api/v1/auth/oauth/apple/callback",
            data={
                "code": "apple-code-1",
                "state": state_1,
                "user": json.dumps({"name": {"firstName": "Daniel", "lastName": "Tan"}}),
            },
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state_1},
            follow_redirects=False,
        )
    assert resp_1.status_code == 302
    assert resp_1.headers["location"] == "http://localhost:5173/profile"

    # Subsequent Apple sign-in: name is absent from callback
    state_2, _ = create_oauth_state_token("apple")
    return_identity = OAuthIdentity(
        provider="apple",
        subject="apple-sub-999",
        email="xyz123@privaterelay.appleid.com",
        email_verified=True,
        full_name=None,
    )
    with patch(
        "app.api.v1.endpoints.auth.exchange_apple_code",
        new=AsyncMock(return_value=return_identity),
    ):
        resp_2 = await async_client.post(
            "/api/v1/auth/oauth/apple/callback",
            data={"code": "apple-code-2", "state": state_2},
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state_2},
            follow_redirects=False,
        )
    assert resp_2.status_code == 302
    assert resp_2.headers["location"] == "http://localhost:5173/dashboard"

    async with async_db() as session:
        user = await session.scalar(
            select(User).where(User.email == "xyz123@privaterelay.appleid.com")
        )
        assert user is not None
        assert user.full_name == "Daniel Tan"


async def test_existing_email_requires_proof_of_ownership_before_linking(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    async with async_db() as session:
        existing_user = User(
            id="usr-existing-1",
            email="existing@example.com",
            hashed_password=get_password_hash("CorrectPass123!"),
            full_name="Existing Admin",
            role=UserRole.ADMINISTRATOR.value,
            is_active=True,
            is_verified=True,
        )
        session.add(existing_user)
        await session.commit()

    state, _ = create_oauth_state_token("google")
    identity = OAuthIdentity(
        provider="google",
        subject="google-sub-link-1",
        email="existing@example.com",
        email_verified=True,
        full_name="Existing Admin",
    )

    with patch(
        "app.api.v1.endpoints.auth.exchange_google_code",
        new=AsyncMock(return_value=identity),
    ):
        resp_cb = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=c1&state={state}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state},
            follow_redirects=False,
        )

    assert resp_cb.status_code == 302
    location = resp_cb.headers["location"]
    assert "oauth_link=" in location
    assert settings.REFRESH_COOKIE_NAME not in resp_cb.cookies

    from urllib.parse import parse_qs, urlparse

    link_token = parse_qs(urlparse(location).query)["oauth_link"][0]

    # Wrong password must be rejected (401) and must not link
    resp_wrong = await async_client.post(
        "/api/v1/auth/oauth/link",
        json={"link_token": link_token, "password": "WrongPassword!"},
    )
    assert resp_wrong.status_code == 401

    # Correct password proves ownership, links provider, and signs in as administrator
    resp_ok = await async_client.post(
        "/api/v1/auth/oauth/link",
        json={"link_token": link_token, "password": "CorrectPass123!"},
    )
    assert resp_ok.status_code == 200
    body = resp_ok.json()
    assert body["user"]["role"] == "administrator"
    assert settings.REFRESH_COOKIE_NAME in resp_ok.cookies

    # Subsequent OAuth login routes existing administrator directly to /admin
    state_2, _ = create_oauth_state_token("google")
    with patch(
        "app.api.v1.endpoints.auth.exchange_google_code",
        new=AsyncMock(return_value=identity),
    ):
        resp_admin = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=c2&state={state_2}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state_2},
            follow_redirects=False,
        )
    assert resp_admin.status_code == 302
    assert resp_admin.headers["location"] == "http://localhost:5173/admin"


async def test_oauth_cancellation_and_state_mismatch_redirect_cleanly(
    async_client: AsyncClient,
) -> None:
    resp_cancel = await async_client.get(
        "/api/v1/auth/oauth/google/callback?error=access_denied",
        follow_redirects=False,
    )
    assert resp_cancel.status_code == 302
    assert "oauth_error=" in resp_cancel.headers["location"]
    assert "cancelled" in resp_cancel.headers["location"].lower()

    resp_apple_cancel = await async_client.post(
        "/api/v1/auth/oauth/apple/callback",
        data={"error": "user_cancelled_authorize"},
        follow_redirects=False,
    )
    assert resp_apple_cancel.status_code == 302
    assert "oauth_error=" in resp_apple_cancel.headers["location"]

    resp_bad_state = await async_client.get(
        "/api/v1/auth/oauth/google/callback?code=abc&state=tampered",
        cookies={settings.OAUTH_STATE_COOKIE_NAME: "different"},
        follow_redirects=False,
    )
    assert resp_bad_state.status_code == 302
    assert "oauth_error=" in resp_bad_state.headers["location"]
