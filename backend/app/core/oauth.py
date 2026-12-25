from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from app.core.config import settings

logger = logging.getLogger("scholarpal.oauth")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"

APPLE_AUTH_URL = "https://appleid.apple.com/auth/authorize"
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"

DEFAULT_GOOGLE_REDIRECT_URI = "http://localhost:9000/api/v1/auth/oauth/google/callback"
DEFAULT_APPLE_REDIRECT_URI = "http://localhost:9000/api/v1/auth/oauth/apple/callback"

# Apple enforces a strict maximum client_secret JWT lifetime of 6 months (15,777,000s).
# We sign short-lived 30-minute JWTs and cache them up to 25 minutes.
APPLE_CLIENT_SECRET_TTL_SECONDS = 1800
APPLE_CLIENT_SECRET_REFRESH_MARGIN_SECONDS = 300
APPLE_MAX_CLIENT_SECRET_TTL_SECONDS = 15_777_000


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

_LOCALHOST_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})

_apple_secret_cache: dict[tuple[str, str, str, str], tuple[str, int]] = {}
_jwks_clients: dict[str, jwt.PyJWKClient] = {}


def clear_oauth_caches() -> None:
    """Clear cached Apple client secrets and JWKS clients (useful in tests)."""
    _apple_secret_cache.clear()
    _jwks_clients.clear()


def _is_real_config_value(value: str | None, placeholders: tuple[str, ...]) -> bool:
    cleaned = (value or "").strip()
    if not cleaned:
        return False
    lowered = cleaned.lower()
    return not any(marker in lowered for marker in placeholders)


def _is_localhost_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").strip().lower()
    except ValueError:
        return True
    return host in _LOCALHOST_HOSTS or host.endswith(".localhost")


def _is_valid_redirect_url(url: str, *, require_https: bool) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    if require_https and scheme != "https":
        return False
    if scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if require_https and _is_localhost_url(url):
        return False
    return True


def normalize_apple_private_key(raw_key: str | None) -> str:
    """Normalize an Apple .p8 private key loaded from Vercel/env vars (escaped \\n, quotes)."""
    cleaned = (raw_key or "").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        cleaned = cleaned[1:-1].strip()
    cleaned = cleaned.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n")
    return cleaned.strip()


def _validate_apple_es256_private_key(pem_text: str) -> str | None:
    """Return an error description if `pem_text` is not a valid EC private key for ES256."""
    if "-----BEGIN" not in pem_text or "-----END" not in pem_text:
        return "APPLE_PRIVATE_KEY is missing PEM header/footer markers"
    try:
        key = load_pem_private_key(pem_text.encode("utf-8"), password=None)
    except Exception:
        return "APPLE_PRIVATE_KEY could not be parsed as a valid PEM private key"
    if not isinstance(key, EllipticCurvePrivateKey):
        return "APPLE_PRIVATE_KEY must be an Elliptic Curve (ES256 / P-256) private key"
    return None


def resolve_google_redirect_uri() -> str | None:
    """Resolve Google OAuth redirect URI with no localhost fallback outside dev/test."""
    raw = (settings.GOOGLE_REDIRECT_URI or "").strip()
    frontend = (settings.FRONTEND_BASE_URL or "").strip().rstrip("/")

    if not raw or raw == DEFAULT_GOOGLE_REDIRECT_URI:
        if frontend and not _is_localhost_url(frontend):
            raw = f"{frontend}/api/v1/auth/oauth/google/callback"
        elif settings.is_dev_or_test:
            raw = DEFAULT_GOOGLE_REDIRECT_URI
        else:
            return None

    if not _is_real_config_value(raw, ("<your-", "changeme")):
        return None
    if not _is_valid_redirect_url(raw, require_https=not settings.is_dev_or_test):
        return None
    return raw


def resolve_apple_redirect_uri() -> str | None:
    """Resolve Apple Sign In Return URL with strict HTTPS non-localhost enforcement in prod."""
    raw = (settings.APPLE_REDIRECT_URI or "").strip()
    frontend = (settings.FRONTEND_BASE_URL or "").strip().rstrip("/")

    if not raw or raw == DEFAULT_APPLE_REDIRECT_URI:
        if frontend and not _is_localhost_url(frontend):
            raw = f"{frontend}/api/v1/auth/oauth/apple/callback"
        elif settings.is_dev_or_test:
            raw = DEFAULT_APPLE_REDIRECT_URI
        else:
            return None

    if not _is_real_config_value(raw, ("<your-", "changeme")):
        return None
    if not _is_valid_redirect_url(raw, require_https=not settings.is_dev_or_test):
        return None
    return raw


def get_google_config_errors() -> list[str]:
    """Return human-safe diagnostic labels for missing/malformed Google OAuth configuration."""
    errors: list[str] = []
    if not _is_real_config_value(settings.GOOGLE_CLIENT_ID, _GOOGLE_PLACEHOLDERS):
        errors.append("GOOGLE_CLIENT_ID")
    if not _is_real_config_value(settings.GOOGLE_CLIENT_SECRET, _GOOGLE_PLACEHOLDERS):
        errors.append("GOOGLE_CLIENT_SECRET")
    if resolve_google_redirect_uri() is None:
        errors.append("GOOGLE_REDIRECT_URI (must be HTTPS and non-localhost in production)")
    if not settings.is_dev_or_test and (
        not settings.FRONTEND_BASE_URL or _is_localhost_url(settings.FRONTEND_BASE_URL)
    ):
        errors.append("FRONTEND_BASE_URL (must be HTTPS and non-localhost in production)")
    return errors


def get_apple_config_errors() -> list[str]:
    """Return human-safe diagnostic labels for missing/malformed Apple OAuth configuration."""
    errors: list[str] = []
    if not _is_real_config_value(settings.APPLE_CLIENT_ID, _APPLE_PLACEHOLDERS):
        errors.append("APPLE_CLIENT_ID")
    if not _is_real_config_value(settings.APPLE_TEAM_ID, _APPLE_PLACEHOLDERS):
        errors.append("APPLE_TEAM_ID")
    if not _is_real_config_value(settings.APPLE_KEY_ID, _APPLE_PLACEHOLDERS):
        errors.append("APPLE_KEY_ID")
    if not _is_real_config_value(settings.APPLE_PRIVATE_KEY, _APPLE_PLACEHOLDERS):
        errors.append("APPLE_PRIVATE_KEY")
    elif not settings.is_dev_or_test:
        key_err = _validate_apple_es256_private_key(
            normalize_apple_private_key(settings.APPLE_PRIVATE_KEY)
        )
        if key_err:
            errors.append(key_err)
    if resolve_apple_redirect_uri() is None:
        errors.append("APPLE_REDIRECT_URI (must be HTTPS and non-localhost in production)")
    if not settings.is_dev_or_test and (
        not settings.FRONTEND_BASE_URL or _is_localhost_url(settings.FRONTEND_BASE_URL)
    ):
        errors.append("FRONTEND_BASE_URL (must be HTTPS and non-localhost in production)")
    return errors


def is_google_configured() -> bool:
    return not get_google_config_errors()


def is_apple_configured() -> bool:
    return not get_apple_config_errors()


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
            options={"require": ["exp", "type", "provider", "nonce"]},
        )
    except jwt.PyJWTError as err:
        raise OAuthProviderError("Expired or invalid OAuth state. Please try again.") from err

    if payload.get("type") != "oauth_state" or payload.get("provider") != expected_provider:
        raise OAuthProviderError("OAuth state provider mismatch. Please try again.")
    return payload


def build_google_authorize_url(state: str, nonce: str) -> str:
    errors = get_google_config_errors()
    if errors:
        logger.error("Google OAuth misconfigured; missing/invalid settings: %s", ", ".join(errors))
        raise OAuthProviderError(
            "Google sign-in is not configured on this server yet.",
            status_code=503,
        )
    redirect_uri = resolve_google_redirect_uri()
    assert redirect_uri is not None
    params = {
        "client_id": (settings.GOOGLE_CLIENT_ID or "").strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def build_apple_authorize_url(state: str, nonce: str) -> str:
    errors = get_apple_config_errors()
    if errors:
        logger.error("Apple OAuth misconfigured; missing/invalid settings: %s", ", ".join(errors))
        raise OAuthProviderError(
            "Apple sign-in is not configured on this server yet.",
            status_code=503,
        )
    redirect_uri = resolve_apple_redirect_uri()
    assert redirect_uri is not None
    params = {
        "client_id": (settings.APPLE_CLIENT_ID or "").strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "response_mode": "form_post",
        "scope": "name email",
        "state": state,
        "nonce": nonce,
    }
    return f"{APPLE_AUTH_URL}?{urlencode(params)}"


def generate_apple_client_secret(
    *,
    now: datetime | None = None,
    force_refresh: bool = False,
) -> str:
    """
    Generate (and cache) a short-lived ES256 client_secret JWT for Apple's token endpoint.
    Normalizes escaped \\n newlines from Vercel environment variables and guarantees
    exp - iat is strictly below Apple's 6-month (15,777,000s) maximum.
    """
    errors = get_apple_config_errors()
    if errors:
        logger.error("Apple OAuth misconfigured during secret generation: %s", ", ".join(errors))
        raise OAuthProviderError("Apple sign-in is not configured.", status_code=503)

    client_id = (settings.APPLE_CLIENT_ID or "").strip()
    team_id = (settings.APPLE_TEAM_ID or "").strip()
    key_id = (settings.APPLE_KEY_ID or "").strip()
    private_key = normalize_apple_private_key(settings.APPLE_PRIVATE_KEY)

    key_err = _validate_apple_es256_private_key(private_key)
    if key_err:
        logger.error("Apple OAuth private key validation failed: %s", key_err)
        raise OAuthProviderError(
            "Apple sign-in is misconfigured on this server. Please contact support.",
            status_code=503,
        )

    now_dt = now or datetime.now(UTC)
    now_ts = int(now_dt.timestamp())
    key_digest = hashlib.sha256(private_key.encode("utf-8")).hexdigest()
    cache_key = (client_id, team_id, key_id, key_digest)

    if now is None and not force_refresh:
        cached = _apple_secret_cache.get(cache_key)
        if cached is not None:
            cached_token, cached_exp = cached
            if cached_exp - now_ts > APPLE_CLIENT_SECRET_REFRESH_MARGIN_SECONDS:
                return cached_token

    exp_ts = now_ts + APPLE_CLIENT_SECRET_TTL_SECONDS
    headers = {"kid": key_id, "alg": "ES256"}
    payload = {
        "iss": team_id,
        "iat": now_ts,
        "exp": exp_ts,
        "aud": "https://appleid.apple.com",
        "sub": client_id,
    }
    try:
        token = jwt.encode(payload, private_key, algorithm="ES256", headers=headers)
    except Exception as err:
        logger.error("Failed to sign Apple ES256 client_secret JWT (%s)", type(err).__name__)
        raise OAuthProviderError(
            "Apple sign-in is misconfigured on this server. Please contact support.",
            status_code=503,
        ) from err

    if now is None:
        _apple_secret_cache[cache_key] = (token, exp_ts)
    return token


def _get_jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    client = _jwks_clients.get(jwks_url)
    if client is None:
        client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)
        _jwks_clients[jwks_url] = client
    return client


async def _verify_oidc_id_token(
    id_token: str,
    jwks_url: str,
    audience: str,
    issuers: tuple[str, ...],
    expected_nonce: str | None,
    *,
    algorithms: tuple[str, ...] = ("RS256", "ES256"),
) -> dict[str, Any]:
    jwk_client = _get_jwks_client(jwks_url)
    signing_key = await asyncio.to_thread(jwk_client.get_signing_key_from_jwt, id_token)
    claims = jwt.decode(
        id_token,
        signing_key.key,
        algorithms=list(algorithms),
        audience=audience,
        issuer=list(issuers),
        options={"require": ["exp", "iss", "aud", "sub"]},
    )
    if expected_nonce:
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not secrets.compare_digest(
            token_nonce, expected_nonce
        ):
            raise OAuthProviderError("Invalid OIDC nonce in ID token.")
    return claims


def _parse_email_verified(raw: Any, *, default_if_missing: bool = False) -> bool:
    if raw is None:
        return default_if_missing
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return raw == 1
    if isinstance(raw, str):
        return raw.strip().lower() == "true"
    return False


async def exchange_google_code(code: str, expected_nonce: str | None) -> OAuthIdentity:
    errors = get_google_config_errors()
    if errors:
        logger.error("Google OAuth misconfigured during code exchange: %s", ", ".join(errors))
        raise OAuthProviderError("Google sign-in is not configured.", status_code=503)

    redirect_uri = resolve_google_redirect_uri()
    assert redirect_uri is not None
    client_id = (settings.GOOGLE_CLIENT_ID or "").strip()

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": (settings.GOOGLE_CLIENT_SECRET or "").strip(),
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
    except httpx.HTTPError as err:
        logger.warning("Google token endpoint network error: %s", type(err).__name__)
        raise OAuthProviderError(
            "Unable to reach Google authentication service. Please try again."
        ) from err
    if resp.status_code != 200:
        logger.warning("Google token exchange rejected with HTTP %s", resp.status_code)
        raise OAuthProviderError("Failed to exchange Google authorization code.")

    try:
        token_data = resp.json()
    except ValueError as err:
        logger.warning("Google token endpoint returned malformed JSON")
        raise OAuthProviderError("Invalid response from Google authentication service.") from err

    id_token = token_data.get("id_token") if isinstance(token_data, dict) else None
    if not id_token or not isinstance(id_token, str):
        raise OAuthProviderError("Google response did not include an ID token.")

    try:
        claims = await _verify_oidc_id_token(
            id_token=id_token,
            jwks_url=GOOGLE_JWKS_URL,
            audience=client_id,
            issuers=("https://accounts.google.com", "accounts.google.com"),
            expected_nonce=expected_nonce,
            algorithms=("RS256",),
        )
    except OAuthProviderError:
        raise
    except jwt.PyJWTError as err:
        logger.warning("Google ID token verification failed: %s", type(err).__name__)
        raise OAuthProviderError("Could not verify Google ID token.") from err

    email = str(claims.get("email") or "").strip().lower()
    subject = str(claims.get("sub") or "").strip()
    email_verified = _parse_email_verified(claims.get("email_verified"), default_if_missing=False)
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


def _extract_apple_user_email(user_json: str | None) -> str | None:
    if not user_json:
        return None
    try:
        parsed = json.loads(user_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    raw = str(parsed.get("email") or "").strip().lower()
    return raw or None


async def exchange_apple_code(
    code: str,
    expected_nonce: str | None,
    user_json: str | None = None,
) -> OAuthIdentity:
    errors = get_apple_config_errors()
    if errors:
        logger.error("Apple OAuth misconfigured during code exchange: %s", ", ".join(errors))
        raise OAuthProviderError("Apple sign-in is not configured.", status_code=503)

    redirect_uri = resolve_apple_redirect_uri()
    assert redirect_uri is not None
    client_id = (settings.APPLE_CLIENT_ID or "").strip()
    client_secret = generate_apple_client_secret()

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                APPLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
    except httpx.HTTPError as err:
        logger.warning("Apple token endpoint network error: %s", type(err).__name__)
        raise OAuthProviderError(
            "Unable to reach Apple authentication service. Please try again."
        ) from err
    if resp.status_code != 200:
        logger.warning("Apple token exchange rejected with HTTP %s", resp.status_code)
        raise OAuthProviderError("Failed to exchange Apple authorization code.")

    try:
        token_data = resp.json()
    except ValueError as err:
        logger.warning("Apple token endpoint returned malformed JSON")
        raise OAuthProviderError("Invalid response from Apple authentication service.") from err

    id_token = token_data.get("id_token") if isinstance(token_data, dict) else None
    if not id_token or not isinstance(id_token, str):
        raise OAuthProviderError("Apple response did not include an ID token.")

    try:
        claims = await _verify_oidc_id_token(
            id_token=id_token,
            jwks_url=APPLE_JWKS_URL,
            audience=client_id,
            issuers=("https://appleid.apple.com",),
            expected_nonce=expected_nonce,
            algorithms=("RS256", "ES256"),
        )
    except OAuthProviderError:
        raise
    except jwt.PyJWTError as err:
        logger.warning("Apple ID token verification failed: %s", type(err).__name__)
        raise OAuthProviderError("Could not verify Apple ID token.") from err

    subject = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or "").strip().lower() or (
        _extract_apple_user_email(user_json) or ""
    )
    email_verified = _parse_email_verified(claims.get("email_verified"), default_if_missing=True)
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
