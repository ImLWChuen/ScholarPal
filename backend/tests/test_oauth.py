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
    monkeypatch.setattr(
        settings,
        "GOOGLE_REDIRECT_URI",
        "http://localhost:8000/api/v1/auth/oauth/google/callback",
    )
    monkeypatch.setattr(settings, "APPLE_CLIENT_ID", "com.scholarpal.web")
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TESTTEAM12")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "TESTKEY123")
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", "test-key")
    monkeypatch.setattr(
        settings,
        "APPLE_REDIRECT_URI",
        "http://localhost:8000/api/v1/auth/oauth/apple/callback",
    )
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
    assert resp_1.headers["location"].startswith("http://localhost:5173/finish-signup?")
    assert settings.REFRESH_COOKIE_NAME not in resp_1.cookies

    from urllib.parse import parse_qs, urlparse

    signup_token = parse_qs(urlparse(resp_1.headers["location"]).query)["token"][0]

    # User has NOT been created yet before accepting Terms
    async with async_db() as session:
        assert (
            await session.scalar(select(User).where(User.email == "siti.student@example.com"))
            is None
        )

    # Leaving or submitting without accepting Terms must fail and create no account
    resp_decline = await async_client.post(
        "/api/v1/auth/oauth/complete-registration",
        json={"signup_token": signup_token, "accept_terms": False},
    )
    assert resp_decline.status_code == 400

    # Accepting Terms completes registration and records version + timestamp
    resp_complete = await async_client.post(
        "/api/v1/auth/oauth/complete-registration",
        json={"signup_token": signup_token, "accept_terms": True},
    )
    assert resp_complete.status_code == 201
    assert settings.REFRESH_COOKIE_NAME in resp_complete.cookies
    assert resp_complete.json()["user"]["terms_accepted_version"] == settings.CURRENT_TERMS_VERSION
    assert resp_complete.json()["user"]["terms_accepted_at"] is not None

    async with async_db() as session:
        users = (
            (await session.execute(select(User).where(User.email == "siti.student@example.com")))
            .scalars()
            .all()
        )
        assert len(users) == 1
        assert users[0].role == UserRole.STUDENT.value
        assert users[0].terms_accepted_version == settings.CURRENT_TERMS_VERSION
        assert users[0].terms_accepted_at is not None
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

    # Repeat sign-in restores the exact same account and routes directly to /dashboard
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
    assert resp_1.headers["location"].startswith("http://localhost:5173/finish-signup?")

    from urllib.parse import parse_qs, urlparse

    signup_token = parse_qs(urlparse(resp_1.headers["location"]).query)["token"][0]
    resp_complete = await async_client.post(
        "/api/v1/auth/oauth/complete-registration",
        json={"signup_token": signup_token, "accept_terms": True},
    )
    assert resp_complete.status_code == 201

    # Subsequent Apple sign-in: name is absent from callback -> proceeds directly to /dashboard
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


async def test_email_registration_requires_terms_and_records_version(
    async_client: AsyncClient,
) -> None:
    resp_no_terms = await async_client.post(
        "/api/v1/auth/register",
        json={
            "email": "noterms@example.com",
            "password": "Password123!",
            "full_name": "No Terms User",
            "accept_terms": False,
        },
    )
    assert resp_no_terms.status_code == 400

    resp_ok = await async_client.post(
        "/api/v1/auth/register",
        json={
            "email": "withterms@example.com",
            "password": "Password123!",
            "full_name": "With Terms User",
            "accept_terms": True,
        },
    )
    assert resp_ok.status_code == 201
    assert resp_ok.json()["terms_accepted_version"] == settings.CURRENT_TERMS_VERSION
    assert resp_ok.json()["terms_accepted_at"] is not None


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
            terms_accepted_version=settings.CURRENT_TERMS_VERSION,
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


async def test_apple_state_cookie_uses_samesite_none_and_secure(
    async_client: AsyncClient,
) -> None:
    resp = await async_client.get(
        "/api/v1/auth/oauth/apple/login",
        follow_redirects=False,
    )
    assert resp.status_code == 302
    set_cookie_header = resp.headers.get("set-cookie", "").lower()
    assert "samesite=none" in set_cookie_header
    assert "secure" in set_cookie_header


async def test_google_token_exchange_http_error_redirects_cleanly(
    async_client: AsyncClient,
) -> None:
    import httpx

    state, _ = create_oauth_state_token("google")
    with patch(
        "app.core.oauth.httpx.AsyncClient.post",
        new=AsyncMock(side_effect=httpx.ConnectError("network down")),
    ):
        resp = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=c1&state={state}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state},
            follow_redirects=False,
        )
    assert resp.status_code == 302
    assert "oauth_error=" in resp.headers["location"]
    assert "oauth_provider=google" in resp.headers["location"]


async def test_oauth_link_rate_limited_by_account(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    from app.core.oauth import create_pending_link_token

    async with async_db() as session:
        user = User(
            id="usr-link-limit",
            email="limit@example.com",
            hashed_password=get_password_hash("CorrectPass123!"),
            full_name="Rate Limit User",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        session.add(user)
        await session.commit()

    link_token = create_pending_link_token(
        user_id="usr-link-limit",
        provider="google",
        provider_subject="sub-limit-1",
        email="limit@example.com",
    )

    # 5 failed attempts from different forwarded IPs still count against the account
    for idx in range(5):
        resp = await async_client.post(
            "/api/v1/auth/oauth/link",
            json={"link_token": link_token, "password": "WrongPassword!"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
        )
        assert resp.status_code == 401

    resp_locked = await async_client.post(
        "/api/v1/auth/oauth/link",
        json={"link_token": link_token, "password": "CorrectPass123!"},
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert resp_locked.status_code == 429


async def test_placeholder_credentials_treated_as_unconfigured(
    async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings,
        "GOOGLE_CLIENT_ID",
        "your-google-client-id.apps.googleusercontent.com",
    )
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "your-google-client-secret")
    google_resp = await async_client.get(
        "/api/v1/auth/oauth/google/login",
        follow_redirects=False,
    )
    assert google_resp.status_code == 302
    assert "oauth_error=" in google_resp.headers["location"]
    assert "oauth_provider=google" in google_resp.headers["location"]

    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "YOUR_APPLE_TEAM_ID")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "YOUR_APPLE_KEY_ID")
    monkeypatch.setattr(
        settings,
        "APPLE_PRIVATE_KEY",
        "-----BEGIN PRIVATE KEY-----\nYOUR_APPLE_P8_PRIVATE_KEY\n-----END PRIVATE KEY-----",
    )
    apple_resp = await async_client.get(
        "/api/v1/auth/oauth/apple/login",
        follow_redirects=False,
    )
    assert apple_resp.status_code == 302
    assert "oauth_error=" in apple_resp.headers["location"]
    assert "oauth_provider=apple" in apple_resp.headers["location"]


def test_apple_dynamic_es256_client_secret_and_newline_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from app.core.oauth import (
        APPLE_MAX_CLIENT_SECRET_TTL_SECONDS,
        clear_oauth_caches,
        generate_apple_client_secret,
    )

    clear_oauth_caches()
    private_key = ec.generate_private_key(ec.SECP256R1())
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    # Simulate Vercel env var with wrapping quotes and literal "\n" escapes
    escaped_env_pem = '"' + pem.replace("\n", "\\n") + '"'
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", escaped_env_pem)
    monkeypatch.setattr(settings, "APPLE_CLIENT_ID", "com.scholarpal.web")
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TEAM123456")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "KEY1234567")

    secret_jwt = generate_apple_client_secret()
    cached_jwt = generate_apple_client_secret()
    assert secret_jwt == cached_jwt

    header = jwt.get_unverified_header(secret_jwt)
    assert header["alg"] == "ES256"
    assert header["kid"] == "KEY1234567"

    decoded = jwt.decode(
        secret_jwt,
        private_key.public_key(),
        algorithms=["ES256"],
        audience="https://appleid.apple.com",
    )
    assert decoded["iss"] == "TEAM123456"
    assert decoded["sub"] == "com.scholarpal.web"
    lifetime = decoded["exp"] - decoded["iat"]
    assert 60 <= lifetime < APPLE_MAX_CLIENT_SECRET_TTL_SECONDS
    assert lifetime <= 3600


async def test_apple_production_callback_sets_samesite_none_refresh_and_rotates_to_lax(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "REFRESH_COOKIE_SECURE", True)
    monkeypatch.setattr(settings, "REFRESH_COOKIE_SAMESITE", "lax")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://scholarpal.vercel.app")
    monkeypatch.setattr(
        settings,
        "APPLE_REDIRECT_URI",
        "https://scholarpal.vercel.app/api/v1/auth/oauth/apple/callback",
    )
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", pem)
    monkeypatch.setattr(
        settings,
        "BACKEND_CORS_ORIGINS",
        ["https://scholarpal.vercel.app"],
    )

    async with async_db() as session:
        user = User(
            id="usr-apple-prod",
            email="relay.prod@privaterelay.appleid.com",
            hashed_password="",
            full_name="Prod Apple Student",
            role=UserRole.STUDENT.value,
            is_active=True,
            is_verified=True,
            terms_accepted_version=settings.CURRENT_TERMS_VERSION,
        )
        session.add(user)
        session.add(
            OAuthAccount(
                id="oauth-apple-prod",
                user_id="usr-apple-prod",
                provider="apple",
                provider_subject="apple-prod-sub-1",
                provider_email="relay.prod@privaterelay.appleid.com",
            )
        )
        await session.commit()

    state, _ = create_oauth_state_token("apple")
    identity = OAuthIdentity(
        provider="apple",
        subject="apple-prod-sub-1",
        email="relay.prod@privaterelay.appleid.com",
        email_verified=True,
        full_name=None,
    )
    with patch(
        "app.api.v1.endpoints.auth.exchange_apple_code",
        new=AsyncMock(return_value=identity),
    ):
        # Cross-site Origin & Sec-Fetch-Site from appleid.apple.com MUST NOT be blocked
        resp = await async_client.post(
            "/api/v1/auth/oauth/apple/callback",
            data={"code": "apple-prod-code", "state": state},
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state},
            headers={
                "Origin": "https://appleid.apple.com",
                "Sec-Fetch-Site": "cross-site",
            },
            follow_redirects=False,
        )

    assert resp.status_code == 302
    assert resp.headers["location"] == "https://scholarpal.vercel.app/dashboard"
    # No tokens leaked in URL query params
    assert "token" not in resp.headers["location"].lower()

    set_cookies = [v.lower() for v in resp.headers.get_list("set-cookie")]
    refresh_headers = [h for h in set_cookies if h.startswith(f"{settings.REFRESH_COOKIE_NAME}=")]
    assert refresh_headers, "Refresh cookie must be set on Apple callback"
    assert "httponly" in refresh_headers[0]
    assert "secure" in refresh_headers[0]
    assert "samesite=none" in refresh_headers[0]

    raw_refresh = resp.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert raw_refresh

    # Untrusted cross-site Origin must be rejected on POST /refresh (CSRF defense)
    csrf_resp = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: raw_refresh},
        headers={"Origin": "https://evil-attacker.example"},
    )
    assert csrf_resp.status_code == 403

    # Legitimate same-origin POST /refresh (including trailing slash) rotates cookie to SameSite=Lax
    ok_refresh = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: raw_refresh},
        headers={"Origin": "https://scholarpal.vercel.app/"},
    )
    assert ok_refresh.status_code == 200
    rotated_headers = [
        v.lower()
        for v in ok_refresh.headers.get_list("set-cookie")
        if v.lower().startswith(f"{settings.REFRESH_COOKIE_NAME}=")
    ]
    assert rotated_headers
    assert "samesite=lax" in rotated_headers[0]
    assert "secure" in rotated_headers[0]

    rotated_refresh = ok_refresh.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert rotated_refresh

    # Logout clears cookie with matching path and security attributes
    logout_resp = await async_client.post(
        "/api/v1/auth/logout",
        cookies={settings.REFRESH_COOKIE_NAME: rotated_refresh},
        headers={"Origin": "https://scholarpal.vercel.app"},
    )
    assert logout_resp.status_code == 200
    delete_headers = [
        v.lower()
        for v in logout_resp.headers.get_list("set-cookie")
        if v.lower().startswith(f"{settings.REFRESH_COOKIE_NAME}=")
    ]
    assert delete_headers
    assert f"path={settings.REFRESH_COOKIE_PATH}" in delete_headers[0]
    assert "max-age=0" in delete_headers[0]
    assert "secure" in delete_headers[0]
    assert "samesite=lax" in delete_headers[0]


async def test_refresh_and_logout_csrf_origin_referer_and_sec_fetch_site(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.security import issue_refresh_session

    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://scholarpal.vercel.app/")
    monkeypatch.setattr(
        settings,
        "BACKEND_CORS_ORIGINS",
        ["https://scholarpal.vercel.app/", "https://*.vercel.app"],
    )

    async with async_db() as session:
        user = User(
            id="usr-csrf-matrix",
            email="csrf@example.com",
            hashed_password=get_password_hash("StrongPass123!"),
            full_name="CSRF Student",
            role=UserRole.STUDENT.value,
            is_active=True,
        )
        session.add(user)
        await session.commit()
        tok1, _ = await issue_refresh_session(session, user_id=user.id)
        tok2, _ = await issue_refresh_session(session, user_id=user.id)
        tok3, _ = await issue_refresh_session(session, user_id=user.id)

    # 1. Wildcard *.vercel.app must NOT permit unrelated vercel.app origins
    r_wild = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: tok1},
        headers={"Origin": "https://attacker-preview.vercel.app"},
    )
    assert r_wild.status_code == 403

    # 2. Malformed / Origin: null must be rejected
    r_null = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: tok1},
        headers={"Origin": "null"},
    )
    assert r_null.status_code == 403

    # 3. Missing Origin + mismatched Referer -> 403
    r_bad_ref = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: tok1},
        headers={"Referer": "https://evil.example/dashboard"},
    )
    assert r_bad_ref.status_code == 403

    # 4. Missing Origin + matching Referer (with path/query) -> 200
    r_ok_ref = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: tok1},
        headers={"Referer": "https://scholarpal.vercel.app/dashboard?tab=1"},
    )
    assert r_ok_ref.status_code == 200

    # 5. Missing Origin & Referer + Sec-Fetch-Site: cross-site -> 403
    r_sfs_cross = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: tok2},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert r_sfs_cross.status_code == 403

    # 6. Missing Origin & Referer + Sec-Fetch-Site: same-origin -> 200
    r_sfs_same = await async_client.post(
        "/api/v1/auth/refresh",
        cookies={settings.REFRESH_COOKIE_NAME: tok2},
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert r_sfs_same.status_code == 200

    # 7. Trailing-slash Origin on logout -> 200, cross-site Sec-Fetch-Site on logout -> 403
    r_logout_bad = await async_client.post(
        "/api/v1/auth/logout",
        cookies={settings.REFRESH_COOKIE_NAME: tok3},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert r_logout_bad.status_code == 403
    r_logout_ok = await async_client.post(
        "/api/v1/auth/logout",
        cookies={settings.REFRESH_COOKIE_NAME: tok3},
        headers={"Origin": "https://scholarpal.vercel.app/"},
    )
    assert r_logout_ok.status_code == 200


async def test_oauth_providers_status_and_production_localhost_rejection(
    async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resp_dev = await async_client.get("/api/v1/auth/oauth/providers")
    assert resp_dev.status_code == 200
    assert resp_dev.json() == {"google": True, "apple": True}

    # In production, HTTP localhost redirects must be rejected as misconfigured
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "http://localhost:5173")
    monkeypatch.setattr(
        settings,
        "GOOGLE_REDIRECT_URI",
        "http://localhost:9000/api/v1/auth/oauth/google/callback",
    )
    monkeypatch.setattr(
        settings,
        "APPLE_REDIRECT_URI",
        "http://localhost:9000/api/v1/auth/oauth/apple/callback",
    )

    resp_prod = await async_client.get("/api/v1/auth/oauth/providers")
    assert resp_prod.status_code == 200
    assert resp_prod.json() == {"google": False, "apple": False}

    login_resp = await async_client.get("/api/v1/auth/oauth/google/login", follow_redirects=False)
    assert login_resp.status_code == 302
    assert "oauth_error=" in login_resp.headers["location"]


async def test_oauth_link_enqueues_security_email_and_terms_update_mode(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
) -> None:
    from app.domain.audit_notifications.models import EmailDelivery

    async with async_db() as session:
        user = User(
            id="usr-sec-link",
            email="seclink@example.com",
            hashed_password=get_password_hash("CorrectPass123!"),
            full_name="Security Link User",
            role=UserRole.STUDENT.value,
            is_active=True,
            terms_accepted_version="2020-01-01",
        )
        session.add(user)
        await session.commit()

    from app.core.oauth import create_pending_link_token

    link_token = create_pending_link_token(
        user_id="usr-sec-link",
        provider="apple",
        provider_subject="apple-sec-sub-1",
        email="seclink@example.com",
    )

    resp = await async_client.post(
        "/api/v1/auth/oauth/link",
        json={"link_token": link_token, "password": "CorrectPass123!"},
    )
    assert resp.status_code == 200

    async with async_db() as session:
        deliveries = list(
            (
                await session.scalars(
                    select(EmailDelivery).where(
                        EmailDelivery.user_id == "usr-sec-link",
                        EmailDelivery.category == "security",
                    )
                )
            ).all()
        )
        assert len(deliveries) == 1
        assert deliveries[0].payload.get("event_type") == "oauth_linked"
        assert deliveries[0].status == "sent"

    # Returning linked user with outdated Terms version gets mode=terms_update on /finish-signup
    state, _ = create_oauth_state_token("apple")
    with patch(
        "app.api.v1.endpoints.auth.exchange_apple_code",
        new=AsyncMock(
            return_value=OAuthIdentity(
                provider="apple",
                subject="apple-sec-sub-1",
                email="seclink@example.com",
                email_verified=True,
                full_name=None,
            )
        ),
    ):
        resp_terms = await async_client.post(
            "/api/v1/auth/oauth/apple/callback",
            data={"code": "c-terms", "state": state},
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state},
            follow_redirects=False,
        )
    assert resp_terms.status_code == 302
    assert "/finish-signup?" in resp_terms.headers["location"]
    assert "mode=terms_update" in resp_terms.headers["location"]


@pytest.mark.asyncio
async def test_apple_exchange_never_trusts_unsigned_form_email_or_missing_email_verified(
    monkeypatch: pytest.MonkeyPatch,
):
    from unittest.mock import MagicMock

    from app.core.oauth import OAuthProviderError, exchange_apple_code

    monkeypatch.setattr(settings, "APPLE_CLIENT_ID", "com.scholarpal.web")
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TEAM123456")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "KEY1234567")
    monkeypatch.setattr(
        settings,
        "APPLE_PRIVATE_KEY",
        "-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----",
    )
    monkeypatch.setattr(
        settings,
        "APPLE_REDIRECT_URI",
        "https://scholarpal.my/api/v1/auth/oauth/apple/callback",
    )

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"id_token": "fake.jwt.token"}

    async def _fake_post(*args, **kwargs):
        return fake_resp

    monkeypatch.setattr("app.core.oauth.generate_apple_client_secret", lambda: "signed-secret")
    monkeypatch.setattr("app.core.oauth.httpx.AsyncClient.post", _fake_post)

    # 1. ID token omits `email`; unsigned form `user` email MUST NOT be trusted
    monkeypatch.setattr(
        "app.core.oauth._verify_oidc_id_token",
        AsyncMock(return_value={"sub": "apple-sub-no-email"}),
    )
    with pytest.raises(OAuthProviderError, match="did not provide an email"):
        await exchange_apple_code(
            code="auth-code",
            expected_nonce="nonce-1",
            user_json='{"email": "spoofed@example.com", "name": {"firstName": "Test"}}',
        )

    # 2. ID token has `email` but omits `email_verified` -> rejected
    monkeypatch.setattr(
        "app.core.oauth._verify_oidc_id_token",
        AsyncMock(return_value={"sub": "apple-sub-unverified", "email": "user@example.com"}),
    )
    with pytest.raises(OAuthProviderError, match="must be verified"):
        await exchange_apple_code(code="auth-code", expected_nonce="nonce-1", user_json=None)


@pytest.mark.asyncio
async def test_profile_linked_oauth_accounts_list_link_and_anti_hijack(
    async_client: AsyncClient,
    async_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    from urllib.parse import parse_qs, urlsplit

    from app.core.security import create_access_token
    from app.domain.audit_notifications.models import EmailDelivery

    monkeypatch.setattr(
        settings,
        "GOOGLE_CLIENT_ID",
        "test-google-client.apps.googleusercontent.com",
    )
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "test-google-secret-value")
    monkeypatch.setattr(
        settings,
        "GOOGLE_REDIRECT_URI",
        "https://scholarpal.my/api/v1/auth/oauth/google/callback",
    )
    monkeypatch.setattr(settings, "APPLE_CLIENT_ID", None)
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", None)
    monkeypatch.setattr(settings, "APPLE_KEY_ID", None)
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", None)

    async with async_db() as db:
        db.add_all(
            [
                User(
                    id="usr-link-a",
                    email="student.a@example.com",
                    hashed_password=get_password_hash("StrongPass123!"),
                    full_name="Student A",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id="usr-link-b",
                    email="student.b@example.com",
                    hashed_password=get_password_hash("StrongPass123!"),
                    full_name="Student B",
                    role=UserRole.STUDENT.value,
                    is_active=True,
                    is_verified=True,
                ),
            ]
        )
        await db.commit()

    # 1. Unauthenticated requests rejected
    assert (await async_client.get("/api/v1/auth/oauth/accounts")).status_code == 401
    assert (await async_client.post("/api/v1/auth/oauth/google/link-start")).status_code == 401

    h_a = {"Authorization": f"Bearer {create_access_token('usr-link-a', UserRole.STUDENT.value)}"}
    h_b = {"Authorization": f"Bearer {create_access_token('usr-link-b', UserRole.STUDENT.value)}"}

    # 2. Initial status shows neither provider linked and Google available / Apple unavailable
    r_init = await async_client.get("/api/v1/auth/oauth/accounts", headers=h_a)
    assert r_init.status_code == 200
    init_body = r_init.json()
    assert init_body["has_password"] is True
    assert init_body["providers_available"] == {"google": True, "apple": False}
    by_prov = {item["provider"]: item for item in init_body["accounts"]}
    assert by_prov["google"]["linked"] is False
    assert by_prov["apple"]["linked"] is False

    # 3. Authenticated link-start sets HttpOnly state cookie and returns Google authorize URL
    r_start = await async_client.post(
        "/api/v1/auth/oauth/google/link-start?next=/profile",
        headers=h_a,
    )
    assert r_start.status_code == 200
    auth_url = r_start.json()["authorize_url"]
    parsed_auth = urlsplit(auth_url)
    assert parsed_auth.netloc == "accounts.google.com"
    state_val = parse_qs(parsed_auth.query)["state"][0]
    state_cookie = r_start.cookies.get(settings.OAUTH_STATE_COOKIE_NAME)
    assert state_cookie == state_val

    # 4. Cancellation during link mode redirects back to /profile (not /login)
    r_cancel = await async_client.get(
        "/api/v1/auth/oauth/google/callback?error=access_denied",
        cookies={settings.OAUTH_STATE_COOKIE_NAME: state_cookie},
        follow_redirects=False,
    )
    assert r_cancel.status_code == 302
    assert "/profile?" in r_cancel.headers["location"]
    assert "oauth_link_error=" in r_cancel.headers["location"]

    # 5. Successful Google callback links identity to Student A (even with a different Gmail)
    google_identity = OAuthIdentity(
        provider="google",
        subject="google-sub-linked-a",
        email="student.a.alt@gmail.com",
        email_verified=True,
        full_name="Student A Gmail",
    )
    with patch(
        "app.api.v1.endpoints.auth.exchange_google_code",
        new=AsyncMock(return_value=google_identity),
    ):
        r_cb = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=ok-code&state={state_val}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: state_cookie},
            follow_redirects=False,
        )
    assert r_cb.status_code == 302
    assert r_cb.headers["location"].endswith("/profile?oauth_linked=google")

    # 6. Linked accounts endpoint now shows Google linked with provider_email; second link -> 409
    r_after = await async_client.get("/api/v1/auth/oauth/accounts", headers=h_a)
    assert r_after.status_code == 200
    after_by_prov = {item["provider"]: item for item in r_after.json()["accounts"]}
    assert after_by_prov["google"]["linked"] is True
    assert after_by_prov["google"]["provider_email"] == "student.a.alt@gmail.com"
    assert after_by_prov["apple"]["linked"] is False

    r_dup = await async_client.post("/api/v1/auth/oauth/google/link-start", headers=h_a)
    assert r_dup.status_code == 409

    # Atomic security email was persisted for Student A
    async with async_db() as db:
        sec_rows = list(
            (
                await db.scalars(
                    select(EmailDelivery).where(
                        EmailDelivery.user_id == "usr-link-a",
                        EmailDelivery.category == "security",
                    )
                )
            ).all()
        )
        assert len(sec_rows) == 1
        assert sec_rows[0].payload.get("event_type") == "oauth_linked"

    # 7. Anti-hijack: Student B cannot link Student A's Google subject
    r_start_b = await async_client.post("/api/v1/auth/oauth/google/link-start", headers=h_b)
    assert r_start_b.status_code == 200
    state_b = parse_qs(urlsplit(r_start_b.json()["authorize_url"]).query)["state"][0]
    cookie_b = r_start_b.cookies.get(settings.OAUTH_STATE_COOKIE_NAME)
    with patch(
        "app.api.v1.endpoints.auth.exchange_google_code",
        new=AsyncMock(return_value=google_identity),
    ):
        r_hijack = await async_client.get(
            f"/api/v1/auth/oauth/google/callback?code=steal&state={state_b}",
            cookies={settings.OAUTH_STATE_COOKIE_NAME: cookie_b},
            follow_redirects=False,
        )
    assert r_hijack.status_code == 302
    assert "/profile?" in r_hijack.headers["location"]
    assert "oauth_link_error=" in r_hijack.headers["location"]

    r_b_accounts = await async_client.get("/api/v1/auth/oauth/accounts", headers=h_b)
    b_by_prov = {item["provider"]: item for item in r_b_accounts.json()["accounts"]}
    assert b_by_prov["google"]["linked"] is False
