from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.core.config import settings

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"

APPLE_AUTH_URL = "https://appleid.apple.com/auth/authorize"
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"


class OAuthProviderError(Exception):
    """Raised when an OAuth flow fails, is misconfigured, or cannot be verified."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(slots=True)
class OAuthIdentity:
    provider: str
    subject: str
    email: str
    email_verified: bool
    full_name: str | None


_GOOGLE_PLACEHOLDERS = (
    "your-google-client-id",
    "your-google-client-secret",
    "<your-",
    "changeme",
)

_APPLE_PLACEHOLDERS = (
    "your_apple_team_id",
    "your_apple_key_id",
    "your_apple_p8_private_key",
    "<your-",
    "changeme",
)


def _is_real_config_value(value: str | None, placeholders: tuple[str, ...]) -> bool:
    cleaned = (value or "").strip()
    if not cleaned:
        return False
    lowered = cleaned.lower()
    return not any(marker in lowered for marker in placeholders)


def is_google_configured() -> bool:
    return (
        _is_real_config_value(settings.GOOGLE_CLIENT_ID, _GOOGLE_PLACEHOLDERS)
        and _is_real_config_value(settings.GOOGLE_CLIENT_SECRET, _GOOGLE_PLACEHOLDERS)
        and _is_real_config_value(settings.GOOGLE_REDIRECT_URI, ("<your-",))
    )


def is_apple_configured() -> bool:
    return (
        _is_real_config_value(settings.APPLE_CLIENT_ID, _APPLE_PLACEHOLDERS)
        and _is_real_config_value(settings.APPLE_TEAM_ID, _APPLE_PLACEHOLDERS)
        and _is_real_config_value(settings.APPLE_KEY_ID, _APPLE_PLACEHOLDERS)
        and _is_real_config_value(settings.APPLE_PRIVATE_KEY, _APPLE_PLACEHOLDERS)
        and _is_real_config_value(settings.APPLE_REDIRECT_URI, ("<your-",))
    )


def create_oauth_state_token(provider: str, next_path: str | None = None) -> tuple[str, str]:
    """Create a signed short-lived state JWT containing a cryptographic nonce."""
    now = datetime.now(UTC)
    nonce = secrets.token_urlsafe(24)
    payload: dict[str, Any] = {
        "type": "oauth_state",
        "provider": provider,
        "nonce": nonce,
        "next_path": next_path or "",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, nonce


def verify_oauth_state_token(
    state_param: str | None,
    cookie_token: str | None,
    expected_provider: str,
) -> dict[str, Any]:
    """Validate that the returned OAuth state matches the signed httpOnly state cookie."""
    if not state_param or not cookie_token:
        raise OAuthProviderError("Missing OAuth state. Please try signing in again.")
    if not secrets.compare_digest(state_param, cookie_token):
        raise OAuthProviderError("Invalid OAuth state mismatch. Please try signing in again.")
    try:
        payload = jwt.decode(
            state_param,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.PyJWTError as err:
        raise OAuthProviderError("Expired or invalid OAuth state. Please try again.") from err

    if payload.get("type") != "oauth_state" or payload.get("provider") != expected_provider:
        raise OAuthProviderError("OAuth state provider mismatch. Please try again.")
    return payload


def build_google_authorize_url(state: str, nonce: str) -> str:
    if not is_google_configured():
        raise OAuthProviderError(
            "Google sign-in is not configured on this server yet.",
            status_code=503,
        )
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def build_apple_authorize_url(state: str, nonce: str) -> str:
    if not is_apple_configured():
        raise OAuthProviderError(
            "Apple sign-in is not configured on this server yet.",
            status_code=503,
        )
    params = {
        "client_id": settings.APPLE_CLIENT_ID,
        "redirect_uri": settings.APPLE_REDIRECT_URI,
        "response_type": "code",
        "response_mode": "form_post",
        "scope": "name email",
        "state": state,
        "nonce": nonce,
    }
    return f"{APPLE_AUTH_URL}?{urlencode(params)}"


def generate_apple_client_secret() -> str:
    """Generate a short-lived ES256 client_secret JWT for Apple's token endpoint."""
    if not is_apple_configured():
        raise OAuthProviderError("Apple sign-in is not configured.", status_code=503)
    now = datetime.now(UTC)
    private_key = (settings.APPLE_PRIVATE_KEY or "").replace("\\n", "\n")
    headers = {"kid": settings.APPLE_KEY_ID, "alg": "ES256"}
    payload = {
        "iss": settings.APPLE_TEAM_ID,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "aud": "https://appleid.apple.com",
        "sub": settings.APPLE_CLIENT_ID,
    }
    return jwt.encode(payload, private_key, algorithm="ES256", headers=headers)


async def _verify_oidc_id_token(
    id_token: str,
    jwks_url: str,
    audience: str,
    issuers: tuple[str, ...],
    expected_nonce: str | None,
) -> dict[str, Any]:
    jwk_client = jwt.PyJWKClient(jwks_url)
    signing_key = await asyncio.to_thread(jwk_client.get_signing_key_from_jwt, id_token)
    claims = jwt.decode(
        id_token,
        signing_key.key,
        algorithms=["RS256", "ES256"],
        audience=audience,
        issuer=list(issuers),
    )
    if expected_nonce and claims.get("nonce") != expected_nonce:
        raise OAuthProviderError("Invalid OIDC nonce in ID token.")
    return claims


async def exchange_google_code(code: str, expected_nonce: str | None) -> OAuthIdentity:
    if not is_google_configured():
        raise OAuthProviderError("Google sign-in is not configured.", status_code=503)

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )
    except httpx.HTTPError as err:
        raise OAuthProviderError(
            "Unable to reach Google authentication service. Please try again."
        ) from err
    if resp.status_code != 200:
        raise OAuthProviderError("Failed to exchange Google authorization code.")

    token_data = resp.json()
    id_token = token_data.get("id_token")
    if not id_token:
        raise OAuthProviderError("Google response did not include an ID token.")

    try:
        claims = await _verify_oidc_id_token(
            id_token=id_token,
            jwks_url=GOOGLE_JWKS_URL,
            audience=settings.GOOGLE_CLIENT_ID or "",
            issuers=("https://accounts.google.com", "accounts.google.com"),
            expected_nonce=expected_nonce,
        )
    except jwt.PyJWTError as err:
        raise OAuthProviderError("Could not verify Google ID token.") from err

    email = str(claims.get("email") or "").strip().lower()
    subject = str(claims.get("sub") or "").strip()
    email_verified = bool(claims.get("email_verified"))
    if not subject or not email:
        raise OAuthProviderError("Google account did not provide a valid email.")
    if not email_verified:
        raise OAuthProviderError("Google email address must be verified before signing in.")

    full_name = str(claims.get("name") or "").strip() or None
    return OAuthIdentity(
        provider="google",
        subject=subject,
        email=email,
        email_verified=email_verified,
        full_name=full_name,
    )


def _extract_apple_name(user_json: str | None) -> str | None:
    if not user_json:
        return None
    try:
        parsed = json.loads(user_json)
    except json.JSONDecodeError:
        return None
    name_obj = parsed.get("name") if isinstance(parsed, dict) else None
    if not isinstance(name_obj, dict):
        return None
    parts = [
        str(name_obj.get("firstName") or "").strip(),
        str(name_obj.get("lastName") or "").strip(),
    ]
    joined = " ".join(p for p in parts if p).strip()
    return joined or None


async def exchange_apple_code(
    code: str,
    expected_nonce: str | None,
    user_json: str | None = None,
) -> OAuthIdentity:
    if not is_apple_configured():
        raise OAuthProviderError("Apple sign-in is not configured.", status_code=503)

    client_secret = generate_apple_client_secret()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                APPLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.APPLE_CLIENT_ID,
                    "client_secret": client_secret,
                    "redirect_uri": settings.APPLE_REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )
    except httpx.HTTPError as err:
        raise OAuthProviderError(
            "Unable to reach Apple authentication service. Please try again."
        ) from err
    if resp.status_code != 200:
        raise OAuthProviderError("Failed to exchange Apple authorization code.")

    token_data = resp.json()
    id_token = token_data.get("id_token")
    if not id_token:
        raise OAuthProviderError("Apple response did not include an ID token.")

    try:
        claims = await _verify_oidc_id_token(
            id_token=id_token,
            jwks_url=APPLE_JWKS_URL,
            audience=settings.APPLE_CLIENT_ID or "",
            issuers=("https://appleid.apple.com",),
            expected_nonce=expected_nonce,
        )
    except jwt.PyJWTError as err:
        raise OAuthProviderError("Could not verify Apple ID token.") from err

    subject = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or "").strip().lower()
    raw_verified = claims.get("email_verified", True)
    email_verified = raw_verified in (True, "true", "True", 1)
    if not subject:
        raise OAuthProviderError("Apple account did not provide a subject identifier.")
    if not email:
        raise OAuthProviderError("Apple account did not provide an email address.")
    if not email_verified:
        raise OAuthProviderError("Apple email address must be verified before signing in.")

    return OAuthIdentity(
        provider="apple",
        subject=subject,
        email=email,
        email_verified=email_verified,
        full_name=_extract_apple_name(user_json),
    )


def create_pending_link_token(
    user_id: str,
    provider: str,
    provider_subject: str,
    email: str,
) -> str:
    """Create a short-lived signed token requiring password proof before linking."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "type": "oauth_link",
        "user_id": user_id,
        "provider": provider,
        "provider_subject": provider_subject,
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_pending_link_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.PyJWTError as err:
        raise OAuthProviderError("Expired or invalid account-linking token.") from err

    if payload.get("type") != "oauth_link":
        raise OAuthProviderError("Invalid account-linking token type.")
    return payload


def create_pending_oauth_signup_token(
    provider: str,
    provider_subject: str,
    email: str,
    full_name: str | None,
) -> str:
    """Create a short-lived signed token for completing first-time OAuth Terms acceptance."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "type": "oauth_signup",
        "provider": provider,
        "provider_subject": provider_subject,
        "email": email,
        "full_name": full_name or "",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_pending_oauth_signup_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.PyJWTError as err:
        raise OAuthProviderError(
            "Expired or invalid registration session. Please try again."
        ) from err

    if payload.get("type") != "oauth_signup":
        raise OAuthProviderError("Invalid registration session token.")
    return payload
