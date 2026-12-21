from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.profile_preparation.models import RefreshSession

_hasher = PasswordHasher()


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def hash_refresh_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of a raw refresh token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def get_password_hash(password: str) -> str:
    """Hash a password synchronously using argon2."""
    return _hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against an argon2 hash synchronously."""
    if not plain_password or not hashed_password:
        return False
    try:
        return _hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    subject: str,
    role: str,
    expires_delta: timedelta | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Generate a short-lived JWT access token."""
    now = datetime.now(UTC)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    payload: dict[str, Any] = {
        "sub": str(subject),
        "role": str(role),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "jti": str(uuid4()),
    }
    if extra_claims:
        payload.update(extra_claims)

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(
    subject: str,
    session_id: str | None = None,
    expires_delta: timedelta | None = None,
    *,
    jti: str | None = None,
    now: datetime | None = None,
) -> str:
    """
    Encode a signed refresh JWT bound to a session family (`sid`).
    Note: Call `issue_refresh_session` to persist the hashed token in PostgreSQL.
    """
    issued_at = now or datetime.now(UTC)
    expire = (
        issued_at + expires_delta
        if expires_delta is not None
        else issued_at + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    sid = session_id or str(uuid4())
    token_jti = jti or str(uuid4())

    payload: dict[str, Any] = {
        "sub": str(subject),
        "sid": sid,
        "type": "refresh",
        "iat": int(issued_at.timestamp()),
        "exp": int(expire.timestamp()),
        "jti": token_jti,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


async def issue_refresh_session(
    db: AsyncSession,
    *,
    user_id: str,
    family_id: str | None = None,
    expires_delta: timedelta | None = None,
    commit: bool = True,
) -> tuple[str, RefreshSession]:
    """
    Issue a signed refresh JWT and persist its SHA-256 hash in `refresh_sessions`.
    Raw tokens are never stored in the database.
    """
    now = datetime.now(UTC)
    expire = (
        now + expires_delta
        if expires_delta is not None
        else now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    resolved_family_id = family_id or str(uuid4())
    session_row_id = f"rs_{uuid4().hex}"

    raw_token = create_refresh_token(
        subject=user_id,
        session_id=resolved_family_id,
        expires_delta=expire - now,
        jti=session_row_id,
        now=now,
    )
    session_row = RefreshSession(
        id=session_row_id,
        user_id=str(user_id),
        family_id=resolved_family_id,
        token_hash=hash_refresh_token(raw_token),
        expires_at=expire,
        revoked_at=None,
        replaced_by_id=None,
    )
    db.add(session_row)
    if commit:
        await db.commit()
    else:
        await db.flush()
    return raw_token, session_row


async def rotate_refresh_session(
    db: AsyncSession,
    *,
    raw_token: str,
    user_id: str,
    family_id: str,
    expires_delta: timedelta | None = None,
) -> str:
    """
    Atomically rotate a persisted refresh session token.
    - Revokes the presented token and links `replaced_by_id` to the newly issued row.
    - If an already-revoked or already-rotated token is presented (reuse detected),
      revokes the entire token family and raises HTTP 401.
    """
    now = datetime.now(UTC)
    token_hash = hash_refresh_token(raw_token)
    session_row = await db.scalar(
        select(RefreshSession).where(RefreshSession.token_hash == token_hash)
    )
    if (
        session_row is None
        or session_row.user_id != str(user_id)
        or session_row.family_id != str(family_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked or is unrecognized",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if session_row.revoked_at is not None or session_row.replaced_by_id is not None:
        # Refresh token reuse detected -> revoke every active token in this family
        await db.execute(
            update(RefreshSession)
            .where(
                RefreshSession.family_id == session_row.family_id,
                RefreshSession.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked or already consumed",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if _as_utc(session_row.expires_at) <= now:
        session_row.revoked_at = now
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )

    new_raw_token, new_row = await issue_refresh_session(
        db,
        user_id=user_id,
        family_id=session_row.family_id,
        expires_delta=expires_delta,
        commit=False,
    )
    session_row.revoked_at = now
    session_row.replaced_by_id = new_row.id
    await db.commit()
    return new_raw_token


async def revoke_refresh_session_by_token(
    db: AsyncSession,
    raw_token: str,
    *,
    commit: bool = True,
) -> bool:
    """Revoke the refresh session (and its family) matching the presented raw token."""
    now = datetime.now(UTC)
    token_hash = hash_refresh_token(raw_token)
    session_row = await db.scalar(
        select(RefreshSession).where(RefreshSession.token_hash == token_hash)
    )
    if session_row is None:
        return False

    await db.execute(
        update(RefreshSession)
        .where(
            RefreshSession.family_id == session_row.family_id,
            RefreshSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    if commit:
        await db.commit()
    return True


async def revoke_all_user_refresh_sessions(
    db: AsyncSession,
    user_id: str,
    *,
    commit: bool = True,
) -> int:
    """Revoke all active persisted refresh sessions belonging to `user_id`."""
    now = datetime.now(UTC)
    result = await db.execute(
        update(RefreshSession)
        .where(
            RefreshSession.user_id == str(user_id),
            RefreshSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    if commit:
        await db.commit()
    return int(result.rowcount or 0)


def decode_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT token."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


def verify_student_ownership(resource_owner_id: Any, current_student_id: Any) -> None:
    """
    Enforces Rule 8: Backend enforces record ownership on every student endpoint.
    Raises HTTPException(403) if the resource does not belong to the current authenticated student.
    """
    if str(resource_owner_id) != str(current_student_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: You do not have permission to access or modify this record.",
        )


def password_fingerprint(hashed_password: str) -> str:
    """Short fingerprint of the current password hash so reset tokens are single-use."""
    return hashlib.sha256(hashed_password.encode("utf-8")).hexdigest()[:16]


def create_password_reset_token(user_id: str, hashed_password: str) -> str:
    """Create a short-lived signed JWT for password recovery."""
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "type": "password_reset",
        "pwd_fp": password_fingerprint(hashed_password),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "jti": str(uuid4()),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_password_reset_token(token: str) -> dict[str, Any]:
    """Decode and validate a password reset JWT."""
    payload = decode_token(token)
    if payload.get("type") != "password_reset" or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid password reset token.",
        )
    return payload
