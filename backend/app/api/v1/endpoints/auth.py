from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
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
    LoginRequest,
    MessageResponse,
    OAuthCompleteRegistrationRequest,
    OAuthLinkRequest,
    RefreshTokenResponse,
    RegisterRequest,
    ResetPasswordRequest,
    TokenResponse,
)
from app.domain.profile_preparation.models import OAuthAccount, StudentProfile, User
from app.domain.profile_preparation.schemas import UserRead
from app.domain.shared_enums import UserRole
from app.repositories.audit_repository import audit_log_repository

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
    token = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if token:
        await revoke_refresh_session_by_token(db, token)

    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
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
    await db.commit()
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


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=settings.REFRESH_COOKIE_SECURE or (not settings.is_dev_or_test),
        samesite=settings.REFRESH_COOKIE_SAMESITE,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path=settings.REFRESH_COOKIE_PATH,
    )


def _frontend_error_redirect(message: str, provider: str | None = None) -> RedirectResponse:
    params: dict[str, str] = {"oauth_error": message}
    if provider:
        params["oauth_provider"] = provider
    url = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/login?{urlencode(params)}"
    resp = RedirectResponse(url=url, status_code=status.HTTP_302_FOUND)
    resp.delete_cookie(key=settings.OAUTH_STATE_COOKIE_NAME, path="/api/v1/auth")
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
            _set_refresh_cookie(resp, refresh_token)
            resp.delete_cookie(key=settings.OAUTH_STATE_COOKIE_NAME, path="/api/v1/auth")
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
            }
        )
        resp = RedirectResponse(
            url=f"{settings.FRONTEND_BASE_URL.rstrip('/')}/finish-signup?{params}",
            status_code=status.HTTP_302_FOUND,
        )
        resp.delete_cookie(key=settings.OAUTH_STATE_COOKIE_NAME, path="/api/v1/auth")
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
        resp.delete_cookie(key=settings.OAUTH_STATE_COOKIE_NAME, path="/api/v1/auth")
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
    resp.delete_cookie(key=settings.OAUTH_STATE_COOKIE_NAME, path="/api/v1/auth")
    return resp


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
    is_apple = provider_clean == "apple"
    resp.set_cookie(
        key=settings.OAUTH_STATE_COOKIE_NAME,
        value=state,
        httponly=True,
        secure=True if is_apple else settings.REFRESH_COOKIE_SECURE,
        samesite="none" if is_apple else "lax",
        max_age=600,
        path="/api/v1/auth",
    )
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
    if error:
        msg = (
            "Google sign-in was cancelled. You can try again or sign in with email."
            if error == "access_denied"
            else f"Google sign-in failed ({error}). Please try again."
        )
        return _frontend_error_redirect(msg, provider="google")

    if not code:
        return _frontend_error_redirect("Missing Google authorization code.", provider="google")

    try:
        state_payload = verify_oauth_state_token(
            state,
            request.cookies.get(settings.OAUTH_STATE_COOKIE_NAME),
            expected_provider="google",
        )
        identity = await exchange_google_code(code, expected_nonce=state_payload.get("nonce"))
        return await _complete_oauth_callback(
            db, identity, next_path=state_payload.get("next_path")
        )
    except OAuthProviderError as err:
        return _frontend_error_redirect(err.message, provider="google")


@router.post(
    "/oauth/apple/callback",
    summary="Handle Apple Sign In form_post callback",
)
async def apple_oauth_callback_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    raw_body = (await request.body()).decode("utf-8", errors="ignore")
    form = {k: v[0] for k, v in parse_qs(raw_body, keep_blank_values=True).items() if v}
    code = form.get("code")
    state = form.get("state")
    error = form.get("error")
    user = form.get("user")

    if error:
        msg = (
            "Apple sign-in was cancelled. You can try again or sign in with email."
            if error in {"user_cancelled_authorize", "access_denied"}
            else f"Apple sign-in failed ({error}). Please try again."
        )
        return _frontend_error_redirect(msg, provider="apple")

    if not code:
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
        return await _complete_oauth_callback(
            db, identity, next_path=state_payload.get("next_path")
        )
    except OAuthProviderError as err:
        return _frontend_error_redirect(err.message, provider="apple")


@router.get(
    "/oauth/apple/callback",
    summary="Handle Apple Sign In GET error/cancellation fallback",
)
async def apple_oauth_callback_get(
    error: str | None = Query(default=None),
) -> RedirectResponse:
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
        await db.commit()

    access_token = create_access_token(subject=user.id, role=user.role)
    refresh_token, _session = await issue_refresh_session(db, user_id=user.id)
    _set_refresh_cookie(response, refresh_token)

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserRead.model_validate(user),
    )


async def _deliver_password_reset_safely(to_email: str, reset_url: str) -> None:
    try:
        await send_password_reset_email(to_email, reset_url)
    except Exception:
        # Never propagate background mail delivery errors into request handling.
        pass


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    summary="Request a password reset email",
)
async def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    email_clean = data.email.lower().strip()
    forgot_password_rate_limiter.check_and_record(f"{get_client_ip(request)}:{email_clean}")
    user = await db.scalar(select(User).where(User.email == email_clean))
    if user and user.is_active:
        token = create_password_reset_token(user.id, user.hashed_password or "")
        reset_url = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password?token={token}"
        background_tasks.add_task(_deliver_password_reset_safely, user.email, reset_url)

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
    await db.commit()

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
