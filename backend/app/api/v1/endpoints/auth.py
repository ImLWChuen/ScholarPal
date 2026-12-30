from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_admin, require_student
from app.core.config import settings
from app.core.email import send_password_reset_email
from app.core.oauth import (
    OAuthIdentity,
    OAuthProviderError,
    build_apple_authorize_url,
    build_google_authorize_url,
    create_oauth_state_token,
    create_pending_link_token,
    create_pending_oauth_signup_token,
    decode_pending_link_token,
    decode_pending_oauth_signup_token,
    exchange_apple_code,
    exchange_google_code,
    is_apple_configured,
    is_google_configured,
    verify_oauth_state_token,
)
from app.core.rate_limiter import (
    change_password_rate_limiter,
    forgot_password_rate_limiter,
    get_client_ip,
    get_login_rate_limit_key,
    login_rate_limiter,
    refresh_rate_limiter,
    register_rate_limiter,
    reset_password_rate_limiter,
)
from app.core.security import (
    create_access_token,
    create_password_reset_token,
    decode_password_reset_token,
    decode_token,
    get_password_hash,
    issue_refresh_session,
    password_fingerprint,
    revoke_all_user_refresh_sessions,
    revoke_refresh_session_by_token,
    rotate_refresh_session,
    verify_password,
)
from app.domain.auth_schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LinkedOAuthAccountItem,
    LinkedOAuthAccountsResponse,
    LoginRequest,
    MessageResponse,
    OAuthCompleteRegistrationRequest,
    OAuthLinkRequest,
    OAuthLinkStartResponse,
    OAuthProvidersStatusResponse,
    RefreshTokenResponse,
    RegisterRequest,
    ResetPasswordRequest,
    TokenResponse,
)
from app.domain.profile_preparation.models import OAuthAccount, StudentProfile, User
from app.domain.profile_preparation.schemas import UserRead
from app.domain.shared_enums import UserRole
from app.repositories.audit_repository import audit_log_repository
from app.services.email_notification_service import (
    enqueue_security_email,
    flush_email_delivery_now,
)

logger = logging.getLogger("scholarpal.auth")

router = APIRouter()
dev_auth_router = APIRouter()


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account (always student role)",
)
async def register(
    data: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    register_rate_limiter.check_and_record(get_client_ip(request))
    if not data.accept_terms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You must agree to the Terms of Service to create an account.",
        )

    email_clean = data.email.lower().strip()

    existing = await db.scalar(select(User).where(User.email == email_clean))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    # Public registration strictly assigns the student role
    role_str = UserRole.STUDENT.value
    user_id = f"usr-{uuid4()}"
    hashed_pwd = await asyncio.to_thread(get_password_hash, data.password)

    new_user = User(
        id=user_id,
        email=email_clean,
        hashed_password=hashed_pwd,
        full_name=data.full_name,
        role=role_str,
        is_active=True,
        is_verified=False,
        terms_accepted_version=settings.CURRENT_TERMS_VERSION,
        terms_accepted_at=datetime.now(UTC),
    )
    db.add(new_user)

    profile = StudentProfile(
        id=f"prof-{uuid4()}",
        user_id=user_id,
    )
    db.add(profile)

    await db.commit()
    await db.refresh(new_user)
    return UserRead.model_validate(new_user)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate and receive short-lived access token and httpOnly refresh cookie",
)
async def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    rate_key = get_login_rate_limit_key(request, data.email)

    with login_rate_limiter.reserve_attempt(rate_key):
        email_clean = data.email.lower().strip()
        user = await db.scalar(select(User).where(User.email == email_clean))

        password_ok = False
        if user:
            password_ok = await asyncio.to_thread(
                verify_password,
                data.password,
                user.hashed_password,
            )

        if not user or not password_ok:
            login_rate_limiter.record_failed_attempt(rate_key)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Inactive user account",
            )

        login_rate_limiter.reset(rate_key)

    access_token = create_access_token(subject=user.id, role=user.role)
    refresh_token, _session = await issue_refresh_session(db, user_id=user.id)

    _set_refresh_cookie(response, refresh_token)

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserRead.model_validate(user),
    )


@router.post(
    "/refresh",
    response_model=RefreshTokenResponse,
    summary="Exchange httpOnly refresh token for a new short-lived access token",
)
async def refresh(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> RefreshTokenResponse:
    _verify_cookie_csrf_origin(request)
    refresh_rate_limiter.check_and_record(get_client_ip(request))
    token = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing refresh token cookie",
        )

    payload = decode_token(token)
    if payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type: refresh token required",
        )

    user_id = payload.get("sub")
    sid = payload.get("sid")
    jti = payload.get("jti")
    if not user_id or not sid or not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token claims",
        )

    user = await db.scalar(select(User).where(User.id == user_id))
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    new_refresh_token = await rotate_refresh_session(
        db,
        raw_token=token,
        user_id=user.id,
        family_id=str(sid),
    )
    new_access_token = create_access_token(subject=user.id, role=user.role)

    _set_refresh_cookie(response, new_refresh_token)

    return RefreshTokenResponse(
        access_token=new_access_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Clear refresh token cookie and invalidate server-side session",
)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    _verify_cookie_csrf_origin(request)
    token = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if token:
        await revoke_refresh_session_by_token(db, token)

    secure_cookie = settings.REFRESH_COOKIE_SECURE or (not settings.is_dev_or_test)
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
        httponly=True,
        secure=secure_cookie or settings.REFRESH_COOKIE_SAMESITE == "none",
        samesite=settings.REFRESH_COOKIE_SAMESITE,
    )
    return MessageResponse(message="Successfully logged out")


@router.get(
    "/me",
    response_model=UserRead,
    summary="Retrieve current authenticated user",
)
async def get_me(current_user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(current_user)


@router.post(
    "/change-password",
    response_model=MessageResponse,
    summary="Change password for the currently authenticated user",
)
async def change_password(
    data: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    change_password_rate_limiter.check_and_record(f"{get_client_ip(request)}:{current_user.id}")
    if not current_user.hashed_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "This account signs in via an external provider and has no local password. "
                "Use Forgot Password to set a password."
            ),
        )

    valid_current = await asyncio.to_thread(
        verify_password, data.current_password, current_user.hashed_password
    )
    if not valid_current:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )

    if data.new_password == data.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from your current password.",
        )

    new_hash = await asyncio.to_thread(get_password_hash, data.new_password)
    await db.execute(
        update(User).where(User.id == current_user.id).values(hashed_password=new_hash)
    )
    revoked_sessions = await revoke_all_user_refresh_sessions(db, current_user.id, commit=False)
    await audit_log_repository.record_event(
        db,
        actor_id=current_user.id,
        action="password_changed",
        entity_type="user",
        entity_id=current_user.id,
        changes={
            "method": "authenticated_change_password",
            "revoked_refresh_sessions": revoked_sessions,
        },
        ip_address=get_client_ip(request),
        commit=False,
    )
    # Record the security alert atomically in the same transaction as the password update
    security_delivery = await enqueue_security_email(
        db,
        user=current_user,
        event_type="password_changed",
        idempotency_key=f"security:pwd_changed:{current_user.id}:{uuid4().hex[:12]}",
        commit=False,
        flush_now=False,
    )
    await db.commit()
    if security_delivery is not None:
        await flush_email_delivery_now(db, security_delivery.id)
    return MessageResponse(message="Password updated successfully.")


@dev_auth_router.get(
    "/test-student",
    summary="Endpoint protected by require_student (dev/test only)",
)
async def test_student_role(
    current_student: User = Depends(require_student),
) -> dict[str, str]:
    if not settings.is_dev_or_test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return {
        "message": "Authorized as student",
        "user_id": current_student.id,
        "role": current_student.role,
    }


@dev_auth_router.get(
    "/test-admin",
    summary="Endpoint protected by require_admin (dev/test only)",
)
async def test_admin_role(
    current_admin: User = Depends(require_admin),
) -> dict[str, str]:
    if not settings.is_dev_or_test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return {
        "message": "Authorized as administrator",
        "user_id": current_admin.id,
        "role": current_admin.role,
    }


def _extract_origin(url: str | None) -> str | None:
    """Normalize an HTTP(S) Origin/Referer to `scheme://netloc` (no path/slash/wildcard)."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or cleaned.lower() == "null" or "*" in cleaned:
        return None
    if any(ch.isspace() for ch in cleaned):
        return None
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return f"{scheme}://{parsed.netloc.lower()}"


def _allowed_csrf_origins() -> set[str]:
    """Build exact allowed origins strictly from FRONTEND_BASE_URL and BACKEND_CORS_ORIGINS."""
    allowed: set[str] = set()
    for raw in settings.BACKEND_CORS_ORIGINS:
        normalized = _extract_origin(str(raw))
        if normalized:
            allowed.add(normalized)
    frontend_origin = _extract_origin(settings.FRONTEND_BASE_URL)
    if frontend_origin:
        allowed.add(frontend_origin)
    return allowed


def _verify_cookie_csrf_origin(request: Request) -> None:
    """
    Enforce exact-origin CSRF defense on cookie-authenticated POST endpoints
    (`/refresh`, `/logout`) so SameSite=None initial OAuth cookies remain CSRF-safe:
    1. If `Origin` is present: require exact match against FRONTEND_BASE_URL / BACKEND_CORS_ORIGINS.
    2. Else if `Referer` is present: require its normalized origin to match exactly.
    3. Else check `Sec-Fetch-Site`: reject `"cross-site"`; allow same-origin/same-site/none
       or non-browser clients without Fetch Metadata headers.
    """
    allowed = _allowed_csrf_origins()

    raw_origin = request.headers.get("origin")
    if raw_origin is not None:
        origin = _extract_origin(raw_origin)
        if not origin or origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-site request origin not permitted.",
            )
        return

    raw_referer = request.headers.get("referer")
    if raw_referer is not None:
        referer_origin = _extract_origin(raw_referer)
        if not referer_origin or referer_origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-site request referer not permitted.",
            )
        return

    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-site request not permitted.",
        )


def _set_refresh_cookie(
    response: Response,
    refresh_token: str,
    *,
    cross_site_callback: bool = False,
) -> None:
    """
    Set httpOnly refresh cookie.
    During Apple's cross-site `form_post` -> 302 callback in HTTPS production,
    use `SameSite=None; Secure` so Safari/WebKit, Chromium, and Firefox retain the
    cookie across the cross-site POST redirect; the very first same-site
    `POST /api/v1/auth/refresh` rotates it back to `settings.REFRESH_COOKIE_SAMESITE`.
    """
    secure_cookie = settings.REFRESH_COOKIE_SECURE or (not settings.is_dev_or_test)
    samesite = (
        "none" if (cross_site_callback and secure_cookie) else settings.REFRESH_COOKIE_SAMESITE
    )
    if samesite == "none":
        secure_cookie = True
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=secure_cookie,
        samesite=samesite,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path=settings.REFRESH_COOKIE_PATH,
    )


def _delete_oauth_state_cookie(response: Response, *, provider: str | None = None) -> None:
    is_apple = provider == "apple"
    secure_cookie = (
        True if is_apple else (settings.REFRESH_COOKIE_SECURE or (not settings.is_dev_or_test))
    )
    response.delete_cookie(
        key=settings.OAUTH_STATE_COOKIE_NAME,
        path="/api/v1/auth",
        httponly=True,
        secure=secure_cookie,
        samesite="none" if is_apple else "lax",
    )


def _set_oauth_state_cookie(response: Response, state: str, *, provider: str) -> None:
    is_apple = provider == "apple"
    response.set_cookie(
        key=settings.OAUTH_STATE_COOKIE_NAME,
        value=state,
        httponly=True,
        secure=True
        if is_apple
        else (settings.REFRESH_COOKIE_SECURE or (not settings.is_dev_or_test)),
        samesite="none" if is_apple else "lax",
        max_age=600,
        path="/api/v1/auth",
    )


def _frontend_error_redirect(message: str, provider: str | None = None) -> RedirectResponse:
    params: dict[str, str] = {"oauth_error": message}
    if provider:
        params["oauth_provider"] = provider
    url = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/login?{urlencode(params)}"
    resp = RedirectResponse(url=url, status_code=status.HTTP_302_FOUND)
    _delete_oauth_state_cookie(resp, provider=provider)
    return resp


def _frontend_link_redirect(
    *,
    provider: str | None = None,
    linked: bool = False,
    error: str | None = None,
    next_path: str | None = None,
) -> RedirectResponse:
    dest = (
        next_path
        if (
            next_path
            and next_path.startswith("/")
            and not next_path.startswith("//")
            and next_path not in {"/login", "/register"}
        )
        else "/profile"
    )
    params: dict[str, str] = {}
    if linked and provider:
        params["oauth_linked"] = provider
    if error:
        params["oauth_link_error"] = error
        if provider:
            params["oauth_provider"] = provider
    query = f"?{urlencode(params)}" if params else ""
    resp = RedirectResponse(
        url=f"{settings.FRONTEND_BASE_URL.rstrip('/')}{dest}{query}",
        status_code=status.HTTP_302_FOUND,
    )
    _delete_oauth_state_cookie(resp, provider=provider)
    return resp


def _extract_link_mode_from_cookie(
    request: Request,
    expected_provider: str,
) -> tuple[bool, str | None]:
    """Check whether the current state cookie belongs to an authenticated profile link flow."""
    cookie_token = request.cookies.get(settings.OAUTH_STATE_COOKIE_NAME)
    if not cookie_token:
        return False, None
    try:
        payload = verify_oauth_state_token(
            cookie_token,
            cookie_token,
            expected_provider=expected_provider,
        )
    except OAuthProviderError:
        return False, None
    if payload.get("link_user_id"):
        return True, str(payload.get("next_path") or "/profile")
    return False, None


async def _complete_authenticated_oauth_link(
    db: AsyncSession,
    identity: OAuthIdentity,
    *,
    target_user_id: str,
    next_path: str | None,
    ip_address: str | None,
) -> RedirectResponse:
    provider_label = "Apple" if identity.provider == "apple" else "Google"
    target_user = await db.scalar(select(User).where(User.id == target_user_id))
    if not target_user or not target_user.is_active:
        return _frontend_error_redirect(
            "This ScholarPal account is inactive.",
            provider=identity.provider,
        )

    existing_by_sub = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == identity.provider,
            OAuthAccount.provider_subject == identity.subject,
        )
    )
    if existing_by_sub is not None:
        if existing_by_sub.user_id != target_user.id:
            return _frontend_link_redirect(
                provider=identity.provider,
                error=(
                    f"This {provider_label} account is already linked to another "
                    "ScholarPal account."
                ),
                next_path=next_path,
            )
        resp = _frontend_link_redirect(
            provider=identity.provider,
            linked=True,
            next_path=next_path,
        )
        refresh_token, _session = await issue_refresh_session(db, user_id=target_user.id)
        _set_refresh_cookie(
            resp,
            refresh_token,
            cross_site_callback=(identity.provider == "apple"),
        )
        return resp

    existing_same_provider = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.user_id == target_user.id,
            OAuthAccount.provider == identity.provider,
        )
    )
    if existing_same_provider is not None:
        return _frontend_link_redirect(
            provider=identity.provider,
            error=f"Your account is already linked to a {provider_label} account.",
            next_path=next_path,
        )

    db.add(
        OAuthAccount(
            id=f"oauth-{uuid4()}",
            user_id=target_user.id,
            provider=identity.provider,
            provider_subject=identity.subject,
            provider_email=identity.email,
        )
    )
    await audit_log_repository.record_event(
        db,
        actor_id=target_user.id,
        action="oauth_linked",
        entity_type="user",
        entity_id=target_user.id,
        changes={"provider": identity.provider, "method": "authenticated_profile_link"},
        ip_address=ip_address,
        commit=False,
    )
    security_delivery = await enqueue_security_email(
        db,
        user=target_user,
        event_type="oauth_linked",
        provider=identity.provider,
        idempotency_key=(
            f"security:oauth_linked:{target_user.id}:{identity.provider}:{identity.subject}"
        ),
        commit=False,
        flush_now=False,
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return _frontend_link_redirect(
            provider=identity.provider,
            error=(
                f"This {provider_label} account could not be linked because it is already in use."
            ),
            next_path=next_path,
        )

    if security_delivery is not None:
        await flush_email_delivery_now(db, security_delivery.id)

    resp = _frontend_link_redirect(
        provider=identity.provider,
        linked=True,
        next_path=next_path,
    )
    refresh_token, _session = await issue_refresh_session(db, user_id=target_user.id)
    _set_refresh_cookie(
        resp,
        refresh_token,
        cross_site_callback=(identity.provider == "apple"),
    )
    return resp


def _safe_next_path(next_path: str | None, role: str) -> str:
    if role == UserRole.ADMINISTRATOR.value:
        return "/admin"
    if (
        next_path
        and next_path.startswith("/")
        and not next_path.startswith("//")
        and next_path not in {"/login", "/register", "/admin"}
    ):
        return next_path
    return "/dashboard"


async def _complete_oauth_callback(
    db: AsyncSession,
    identity: OAuthIdentity,
    next_path: str | None,
) -> RedirectResponse:
    # 1. Existing linked provider identity (handles Apple private relay & absent name)
    oauth_acc = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == identity.provider,
            OAuthAccount.provider_subject == identity.subject,
        )
    )
    if oauth_acc:
        user = await db.scalar(select(User).where(User.id == oauth_acc.user_id))
        if not user or not user.is_active:
            return _frontend_error_redirect(
                "This ScholarPal account is inactive.", provider=identity.provider
            )
        if user.terms_accepted_version == settings.CURRENT_TERMS_VERSION:
            dest = _safe_next_path(next_path, user.role)
            resp = RedirectResponse(
                url=f"{settings.FRONTEND_BASE_URL.rstrip('/')}{dest}",
                status_code=status.HTTP_302_FOUND,
            )
            refresh_token, _session = await issue_refresh_session(db, user_id=user.id)
            _set_refresh_cookie(
                resp,
                refresh_token,
                cross_site_callback=(identity.provider == "apple"),
            )
            _delete_oauth_state_cookie(resp, provider=identity.provider)
            return resp

        # Returning user who has not yet accepted current Terms -> compact finish step
        signup_token = create_pending_oauth_signup_token(
            provider=identity.provider,
            provider_subject=identity.subject,
            email=user.email,
            full_name=user.full_name,
        )
        params = urlencode(
            {
                "token": signup_token,
                "provider": identity.provider,
                "email": user.email,
                "name": user.full_name,
                "mode": "terms_update",
            }
        )
        resp = RedirectResponse(
            url=f"{settings.FRONTEND_BASE_URL.rstrip('/')}/finish-signup?{params}",
            status_code=status.HTTP_302_FOUND,
        )
        _delete_oauth_state_cookie(resp, provider=identity.provider)
        return resp

    # 2. Email matches an existing unlinked account -> require proof of ownership first
    existing_user = await db.scalar(select(User).where(User.email == identity.email))
    if existing_user:
        if not existing_user.is_active:
            return _frontend_error_redirect(
                "This ScholarPal account is inactive.", provider=identity.provider
            )
        link_token = create_pending_link_token(
            user_id=existing_user.id,
            provider=identity.provider,
            provider_subject=identity.subject,
            email=identity.email,
        )
        params = urlencode(
            {
                "oauth_link": link_token,
                "email": identity.email,
                "provider": identity.provider,
            }
        )
        resp = RedirectResponse(
            url=f"{settings.FRONTEND_BASE_URL.rstrip('/')}/login?{params}",
            status_code=status.HTTP_302_FOUND,
        )
        _delete_oauth_state_cookie(resp, provider=identity.provider)
        return resp

    # 3. First-time OAuth registration -> require Terms acceptance before creating account
    fallback_name = (
        identity.full_name
        or (identity.email.split("@")[0].replace(".", " ").title() if "@" in identity.email else "")
        or "ScholarPal Student"
    )
    signup_token = create_pending_oauth_signup_token(
        provider=identity.provider,
        provider_subject=identity.subject,
        email=identity.email,
        full_name=fallback_name[:255],
    )
    params = urlencode(
        {
            "token": signup_token,
            "provider": identity.provider,
            "email": identity.email,
            "name": fallback_name[:255],
        }
    )
    resp = RedirectResponse(
        url=f"{settings.FRONTEND_BASE_URL.rstrip('/')}/finish-signup?{params}",
        status_code=status.HTTP_302_FOUND,
    )
    _delete_oauth_state_cookie(resp, provider=identity.provider)
    return resp


@router.get(
    "/oauth/providers",
    response_model=OAuthProvidersStatusResponse,
    summary="Report which external OAuth providers are configured on this deployment",
)
async def get_oauth_providers_status() -> OAuthProvidersStatusResponse:
    return OAuthProvidersStatusResponse(
        google=is_google_configured(),
        apple=is_apple_configured(),
    )


@router.get(
    "/oauth/accounts",
    response_model=LinkedOAuthAccountsResponse,
    summary="List Google and Apple link status for the authenticated user",
)
async def list_my_linked_oauth_accounts(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LinkedOAuthAccountsResponse:
    rows = (
        await db.scalars(
            select(OAuthAccount)
            .where(OAuthAccount.user_id == current_user.id)
            .order_by(OAuthAccount.created_at.asc())
        )
    ).all()
    by_provider = {row.provider.lower(): row for row in rows}
    accounts: list[LinkedOAuthAccountItem] = []
    for prov in ("google", "apple"):
        row = by_provider.get(prov)
        accounts.append(
            LinkedOAuthAccountItem(
                provider=prov,
                linked=row is not None,
                provider_email=row.provider_email if row is not None else None,
                linked_at=row.created_at if row is not None else None,
            )
        )
    return LinkedOAuthAccountsResponse(
        has_password=bool((current_user.hashed_password or "").strip()),
        providers_available=OAuthProvidersStatusResponse(
            google=is_google_configured(),
            apple=is_apple_configured(),
        ),
        accounts=accounts,
    )


@router.post(
    "/oauth/{provider}/link-start",
    response_model=OAuthLinkStartResponse,
    summary="Start an authenticated Google or Apple link flow for the current user",
)
async def start_authenticated_oauth_link(
    provider: str,
    response: Response,
    next: str | None = Query(default="/profile"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OAuthLinkStartResponse:
    provider_clean = provider.lower().strip()
    if provider_clean not in {"google", "apple"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported sign-in provider.",
        )

    existing = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.user_id == current_user.id,
            OAuthAccount.provider == provider_clean,
        )
    )
    if existing is not None:
        provider_label = "Apple" if provider_clean == "apple" else "Google"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Your ScholarPal account is already linked to {provider_label}.",
        )

    safe_next = (
        next
        if (next and next.startswith("/") and not next.startswith("//"))
        else ("/admin" if current_user.role == UserRole.ADMINISTRATOR.value else "/profile")
    )
    state, nonce = create_oauth_state_token(
        provider_clean,
        next_path=safe_next,
        link_user_id=current_user.id,
    )
    try:
        if provider_clean == "google":
            authorize_url = build_google_authorize_url(state, nonce)
        else:
            authorize_url = build_apple_authorize_url(state, nonce)
    except OAuthProviderError as err:
        raise HTTPException(
            status_code=err.status_code,
            detail=err.message,
        ) from err

    _set_oauth_state_cookie(response, state, provider=provider_clean)
    return OAuthLinkStartResponse(authorize_url=authorize_url)


@router.get(
    "/oauth/{provider}/login",
    summary="Initiate Google or Apple OAuth/OIDC authorization redirect",
)
async def oauth_login(
    provider: str,
    next: str | None = Query(default=None),
) -> RedirectResponse:
    provider_clean = provider.lower().strip()
    if provider_clean not in {"google", "apple"}:
        return _frontend_error_redirect("Unsupported sign-in provider.")

    state, nonce = create_oauth_state_token(provider_clean, next_path=next)
    try:
        if provider_clean == "google":
            authorize_url = build_google_authorize_url(state, nonce)
        else:
            authorize_url = build_apple_authorize_url(state, nonce)
    except OAuthProviderError as err:
        return _frontend_error_redirect(err.message, provider=provider_clean)

    resp = RedirectResponse(url=authorize_url, status_code=status.HTTP_302_FOUND)
    _set_oauth_state_cookie(resp, state, provider=provider_clean)
    return resp


@router.get(
    "/oauth/google/callback",
    summary="Handle Google OAuth callback",
)
async def google_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    in_link_mode, link_next_path = _extract_link_mode_from_cookie(request, "google")
    if error:
        if in_link_mode:
            msg = (
                "Google account linking was cancelled."
                if error == "access_denied"
                else f"Google account linking failed ({error}). Please try again."
            )
            return _frontend_link_redirect(provider="google", error=msg, next_path=link_next_path)
        msg = (
            "Google sign-in was cancelled. You can try again or sign in with email."
            if error == "access_denied"
            else f"Google sign-in failed ({error}). Please try again."
        )
        return _frontend_error_redirect(msg, provider="google")

    if not code:
        if in_link_mode:
            return _frontend_link_redirect(
                provider="google",
                error="Missing Google authorization code.",
                next_path=link_next_path,
            )
        return _frontend_error_redirect("Missing Google authorization code.", provider="google")

    try:
        state_payload = verify_oauth_state_token(
            state,
            request.cookies.get(settings.OAUTH_STATE_COOKIE_NAME),
            expected_provider="google",
        )
        identity = await exchange_google_code(code, expected_nonce=state_payload.get("nonce"))
        link_user_id = state_payload.get("link_user_id")
        if link_user_id:
            return await _complete_authenticated_oauth_link(
                db,
                identity,
                target_user_id=str(link_user_id),
                next_path=state_payload.get("next_path"),
                ip_address=get_client_ip(request),
            )
        return await _complete_oauth_callback(
            db, identity, next_path=state_payload.get("next_path")
        )
    except OAuthProviderError as err:
        if in_link_mode:
            return _frontend_link_redirect(
                provider="google", error=err.message, next_path=link_next_path
            )
        return _frontend_error_redirect(err.message, provider="google")
    except Exception:
        logger.exception("Unexpected error during Google OAuth callback")
        if in_link_mode:
            return _frontend_link_redirect(
                provider="google",
                error="Google account linking could not be completed right now. Please try again.",
                next_path=link_next_path,
            )
        return _frontend_error_redirect(
            "Google sign-in could not be completed right now. Please try again.",
            provider="google",
        )


@router.post(
    "/oauth/apple/callback",
    summary="Handle Apple Sign In form_post callback",
)
async def apple_oauth_callback_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    in_link_mode, link_next_path = _extract_link_mode_from_cookie(request, "apple")
    raw_bytes = await request.body()
    if len(raw_bytes) > 65_536:
        msg = "Apple sign-in response was too large. Please try again."
        if in_link_mode:
            return _frontend_link_redirect(provider="apple", error=msg, next_path=link_next_path)
        return _frontend_error_redirect(msg, provider="apple")
    raw_body = raw_bytes.decode("utf-8", errors="ignore")
    form = {k: v[0] for k, v in parse_qs(raw_body, keep_blank_values=True).items() if v}
    code = form.get("code")
    state = form.get("state")
    error = form.get("error")
    user = form.get("user")

    if error:
        if in_link_mode:
            msg = (
                "Apple account linking was cancelled."
                if error in {"user_cancelled_authorize", "access_denied"}
                else f"Apple account linking failed ({error}). Please try again."
            )
            return _frontend_link_redirect(provider="apple", error=msg, next_path=link_next_path)
        msg = (
            "Apple sign-in was cancelled. You can try again or sign in with email."
            if error in {"user_cancelled_authorize", "access_denied"}
            else f"Apple sign-in failed ({error}). Please try again."
        )
        return _frontend_error_redirect(msg, provider="apple")

    if not code:
        if in_link_mode:
            return _frontend_link_redirect(
                provider="apple",
                error="Missing Apple authorization code.",
                next_path=link_next_path,
            )
        return _frontend_error_redirect("Missing Apple authorization code.", provider="apple")

    try:
        state_payload = verify_oauth_state_token(
            state,
            request.cookies.get(settings.OAUTH_STATE_COOKIE_NAME),
            expected_provider="apple",
        )
        identity = await exchange_apple_code(
            code,
            expected_nonce=state_payload.get("nonce"),
            user_json=user,
        )
        link_user_id = state_payload.get("link_user_id")
        if link_user_id:
            return await _complete_authenticated_oauth_link(
                db,
                identity,
                target_user_id=str(link_user_id),
                next_path=state_payload.get("next_path"),
                ip_address=get_client_ip(request),
            )
        return await _complete_oauth_callback(
            db, identity, next_path=state_payload.get("next_path")
        )
    except OAuthProviderError as err:
        if in_link_mode:
            return _frontend_link_redirect(
                provider="apple", error=err.message, next_path=link_next_path
            )
        return _frontend_error_redirect(err.message, provider="apple")
    except Exception:
        logger.exception("Unexpected error during Apple OAuth callback")
        if in_link_mode:
            return _frontend_link_redirect(
                provider="apple",
                error="Apple account linking could not be completed right now. Please try again.",
                next_path=link_next_path,
            )
        return _frontend_error_redirect(
            "Apple sign-in could not be completed right now. Please try again.",
            provider="apple",
        )


@router.get(
    "/oauth/apple/callback",
    summary="Handle Apple Sign In GET error/cancellation fallback",
)
async def apple_oauth_callback_get(
    request: Request,
    error: str | None = Query(default=None),
) -> RedirectResponse:
    in_link_mode, link_next_path = _extract_link_mode_from_cookie(request, "apple")
    if in_link_mode:
        msg = (
            "Apple account linking was cancelled."
            if error in {"user_cancelled_authorize", "access_denied"}
            else "Apple account linking could not be completed. Please try again."
        )
        return _frontend_link_redirect(provider="apple", error=msg, next_path=link_next_path)
    msg = (
        "Apple sign-in was cancelled. You can try again or sign in with email."
        if error in {"user_cancelled_authorize", "access_denied"}
        else "Apple sign-in could not be completed. Please try again."
    )
    return _frontend_error_redirect(msg, provider="apple")


@router.post(
    "/oauth/link",
    response_model=TokenResponse,
    summary="Verify existing account password to link an OAuth provider identity",
)
async def link_oauth_account(
    data: OAuthLinkRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    try:
        payload = decode_pending_link_token(data.link_token)
    except OAuthProviderError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=err.message,
        ) from err

    user_id = payload.get("user_id")
    provider = payload.get("provider")
    provider_subject = payload.get("provider_subject")
    provider_email = payload.get("email")

    user = await db.scalar(select(User).where(User.id == user_id))
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Account not found or inactive.",
        )

    if not user.hashed_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account does not have a password set. Sign in with its linked provider.",
        )

    rate_key = f"oauth_link:{user.id}"
    with login_rate_limiter.reserve_attempt(rate_key):
        password_ok = await asyncio.to_thread(verify_password, data.password, user.hashed_password)
        if not password_ok:
            login_rate_limiter.record_failed_attempt(rate_key)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect password. Ownership could not be verified.",
            )
        login_rate_limiter.reset(rate_key)

    existing_link = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == provider,
            OAuthAccount.provider_subject == provider_subject,
        )
    )
    security_delivery = None
    if not existing_link:
        db.add(
            OAuthAccount(
                id=f"oauth-{uuid4()}",
                user_id=user.id,
                provider=provider,
                provider_subject=provider_subject,
                provider_email=provider_email,
            )
        )
        # Record the security alert atomically in the same transaction as the new OAuth link
        security_delivery = await enqueue_security_email(
            db,
            user=user,
            event_type="oauth_linked",
            provider=str(provider or ""),
            idempotency_key=f"security:oauth_linked:{user.id}:{provider}:{provider_subject}",
            commit=False,
            flush_now=False,
        )
        await db.commit()

    if security_delivery is not None:
        await flush_email_delivery_now(db, security_delivery.id)

    access_token = create_access_token(subject=user.id, role=user.role)
    refresh_token, _session = await issue_refresh_session(db, user_id=user.id)
    _set_refresh_cookie(response, refresh_token)

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserRead.model_validate(user),
    )


async def _deliver_password_reset_safely(
    to_email: str,
    reset_url: str,
    *,
    recipient_name: str | None = None,
) -> None:
    try:
        await asyncio.wait_for(
            send_password_reset_email(to_email, reset_url, recipient_name=recipient_name),
            timeout=settings.EMAIL_INLINE_TIMEOUT_SECONDS,
        )
    except Exception:
        # Never propagate mail delivery errors or leak reset URL/token into request handling.
        logger.warning("Password reset email delivery did not complete cleanly.")


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    summary="Request a password reset email",
)
async def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    started = time.monotonic()
    email_clean = data.email.lower().strip()
    forgot_password_rate_limiter.check_and_record(f"{get_client_ip(request)}:{email_clean}")
    user = await db.scalar(select(User).where(User.email == email_clean))
    if user and user.is_active:
        token = create_password_reset_token(user.id, user.hashed_password or "")
        reset_url = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password?token={token}"
        # Awaited with short timeout instead of BackgroundTasks (Vercel serverless-safe)
        await _deliver_password_reset_safely(
            user.email,
            reset_url,
            recipient_name=user.full_name,
        )

    # Apply a uniform minimum response floor when using real network transport so
    # missing/inactive accounts cannot be distinguished from active accounts by timing.
    if (
        settings.resolved_email_provider in {"resend", "smtp"}
        and settings.PASSWORD_RESET_MIN_RESPONSE_MS > 0
    ):
        target_seconds = min(
            float(settings.EMAIL_INLINE_TIMEOUT_SECONDS),
            (settings.PASSWORD_RESET_MIN_RESPONSE_MS + secrets.randbelow(120)) / 1000.0,
        )
        remaining = target_seconds - (time.monotonic() - started)
        if remaining > 0:
            await asyncio.sleep(remaining)

    return MessageResponse(message="If an account uses this email, we’ll send a reset link.")


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    summary="Reset password using a single-use password reset token",
)
async def reset_password(
    data: ResetPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    reset_password_rate_limiter.check_and_record(get_client_ip(request))
    payload = decode_password_reset_token(data.token)
    user_id = payload.get("sub")
    token_fp = payload.get("pwd_fp")

    user = await db.scalar(select(User).where(User.id == user_id))
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset link.",
        )

    original_hashed_password = user.hashed_password or ""
    current_fp = password_fingerprint(original_hashed_password)
    if token_fp != current_fp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This password reset link has already been used or is no longer valid.",
        )

    new_hashed_password = await asyncio.to_thread(get_password_hash, data.new_password)
    result = await db.execute(
        update(User)
        .where(
            User.id == user.id,
            User.is_active.is_(True),
            User.hashed_password == original_hashed_password,
        )
        .values(hashed_password=new_hashed_password)
    )
    if result.rowcount != 1:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This password reset link has already been used or is no longer valid.",
        )

    revoked_sessions = await revoke_all_user_refresh_sessions(db, user.id, commit=False)
    await audit_log_repository.record_event(
        db,
        actor_id=user.id,
        action="password_reset",
        entity_type="user",
        entity_id=user.id,
        changes={"revoked_refresh_sessions": revoked_sessions},
        ip_address=get_client_ip(request),
        commit=False,
    )
    # Record the security alert atomically in the same transaction as the password reset
    security_delivery = await enqueue_security_email(
        db,
        user=user,
        event_type="password_reset",
        idempotency_key=f"security:pwd_reset:{user.id}:{uuid4().hex[:12]}",
        commit=False,
        flush_now=False,
    )
    await db.commit()
    if security_delivery is not None:
        await flush_email_delivery_now(db, security_delivery.id)

    return MessageResponse(message="Your password has been updated. You can now sign in.")


@router.post(
    "/oauth/complete-registration",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Complete first-time Google or Apple registration after accepting Terms of Service",
)
async def complete_oauth_registration(
    data: OAuthCompleteRegistrationRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    if not data.accept_terms:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You must agree to the Terms of Service to create an account.",
        )

    try:
        payload = decode_pending_oauth_signup_token(data.signup_token)
    except OAuthProviderError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=err.message,
        ) from err

    provider = str(payload.get("provider") or "")
    provider_subject = str(payload.get("provider_subject") or "")
    email = str(payload.get("email") or "").strip().lower()
    token_name = str(payload.get("full_name") or "").strip()
    chosen_name = (data.full_name or "").strip() or token_name or "ScholarPal Student"

    oauth_acc = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == provider,
            OAuthAccount.provider_subject == provider_subject,
        )
    )
    if oauth_acc:
        user = await db.scalar(select(User).where(User.id == oauth_acc.user_id))
        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This ScholarPal account is inactive.",
            )
        user.terms_accepted_version = settings.CURRENT_TERMS_VERSION
        user.terms_accepted_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(user)
    else:
        existing_user = await db.scalar(select(User).where(User.email == email))
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account already exists for this email. Sign in to verify ownership.",
            )

        user_id = f"usr-{uuid4()}"
        user = User(
            id=user_id,
            email=email,
            hashed_password="",
            full_name=chosen_name[:255],
            role=UserRole.STUDENT.value,
            is_active=True,
            is_verified=True,
            terms_accepted_version=settings.CURRENT_TERMS_VERSION,
            terms_accepted_at=datetime.now(UTC),
        )
        db.add(user)
        db.add(StudentProfile(id=f"prof-{uuid4()}", user_id=user_id))
        db.add(
            OAuthAccount(
                id=f"oauth-{uuid4()}",
                user_id=user_id,
                provider=provider,
                provider_subject=provider_subject,
                provider_email=email,
            )
        )
        await db.commit()
        await db.refresh(user)

    access_token = create_access_token(subject=user.id, role=user.role)
    refresh_token, _session = await issue_refresh_session(db, user_id=user.id)
    _set_refresh_cookie(response, refresh_token)

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserRead.model_validate(user),
    )
