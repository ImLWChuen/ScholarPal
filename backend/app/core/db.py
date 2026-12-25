from __future__ import annotations

import os
import ssl as ssl_module
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import pool
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

_SUPABASE_HOST_SUFFIXES = (".supabase.co", ".supabase.com", ".pooler.supabase.com")


def normalize_async_database_url(database_url: str) -> tuple[str, dict[str, str]]:
    """
    Normalize PostgreSQL URLs to `postgresql+asyncpg://` and extract query flags
    (`sslmode`, `pgbouncer`) that `asyncpg.connect()` rejects as raw URL params.
    """
    raw = (database_url or "").strip()
    if raw.startswith("postgres://"):
        raw = "postgresql+asyncpg://" + raw[len("postgres://") :]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+asyncpg://" + raw[len("postgresql://") :]

    extracted: dict[str, str] = {}
    if raw.startswith("postgresql+asyncpg://"):
        parsed = make_url(raw)
        query = dict(parsed.query)
        changed = False
        for key in ("sslmode", "ssl", "pgbouncer"):
            if key in query:
                val = query.pop(key)
                extracted[key] = str(val[0] if isinstance(val, (list, tuple)) else val)
                changed = True
        if changed:
            raw = parsed.set(query=query).render_as_string(hide_password=False)
    return raw, extracted


def _is_supabase_host(host: str | None) -> bool:
    if not host:
        return False
    lowered = host.strip().lower()
    return any(lowered.endswith(suffix) for suffix in _SUPABASE_HOST_SUFFIXES)


def _resolve_ssl_connect_arg(
    *,
    host: str | None,
    ssl_mode: str,
    ssl_root_cert: str | None = None,
) -> Any:
    """
    Resolve `asyncpg` `ssl` connect argument:
    - `disable` -> explicit `False` (prevents `asyncpg` from inheriting `PGSSLMODE`).
    - `auto` on Supabase hosts -> `verify-full` SSLContext when `DB_SSL_ROOT_CERT` is configured;
      otherwise `"require"` (TLS encryption; Supabase uses its own private root CA).
    - `auto` on non-Supabase hosts -> `None` (driver default).
    - `require` -> `"require"` (TLS encryption without CA/hostname verification).
    - `verify-ca` / `verify-full` -> `ssl.SSLContext` using `DB_SSL_ROOT_CERT` or system CA store.
    """
    mode = (ssl_mode or "auto").strip().lower()
    if mode == "disable":
        return False
    if mode == "auto":
        if _is_supabase_host(host):
            if ssl_root_cert:
                ctx = ssl_module.create_default_context(cafile=ssl_root_cert)
                ctx.check_hostname = True
                return ctx
            return "require"
        return None
    if mode == "require":
        return "require"
    if mode in {"verify-ca", "verify-full"}:
        ctx = ssl_module.create_default_context(cafile=ssl_root_cert if ssl_root_cert else None)
        ctx.check_hostname = mode == "verify-full"
        return ctx
    return "require"


def build_async_engine_config(
    database_url: str,
    *,
    echo: bool = False,
    ssl_mode: str | None = None,
    ssl_root_cert: str | None = None,
    use_pgbouncer: bool | None = None,
    connect_timeout: int | None = None,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_recycle: int | None = None,
    use_null_pool: bool = False,
) -> tuple[str, dict[str, Any]]:
    """
    Build SQLAlchemy `create_async_engine` URL and kwargs with automatic Supabase TLS,
    PgBouncer statement-cache handling, and safe pooling defaults.
    """
    clean_url, url_flags = normalize_async_database_url(database_url)
    kwargs: dict[str, Any] = {"echo": echo, "future": True}

    if clean_url.startswith("sqlite"):
        if use_null_pool:
            kwargs["poolclass"] = pool.NullPool
        return clean_url, kwargs

    parsed = make_url(clean_url)
    host = parsed.host
    port = parsed.port

    effective_ssl_mode = ssl_mode or settings.DB_SSL_MODE
    if effective_ssl_mode == "auto" and "sslmode" in url_flags:
        effective_ssl_mode = url_flags["sslmode"]
    elif effective_ssl_mode == "auto" and "ssl" in url_flags:
        effective_ssl_mode = url_flags["ssl"]

    effective_pgbouncer = (
        use_pgbouncer
        if use_pgbouncer is not None
        else (
            settings.DB_USE_PGBOUNCER
            or url_flags.get("pgbouncer", "").lower() in {"1", "true", "yes"}
            or (host is not None and "pooler.supabase.com" in host.lower())
            or port == 6543
        )
    )

    connect_args: dict[str, Any] = {
        "timeout": connect_timeout or settings.DB_CONNECT_TIMEOUT_SECONDS,
    }

    ssl_arg = _resolve_ssl_connect_arg(
        host=host,
        ssl_mode=effective_ssl_mode,
        ssl_root_cert=ssl_root_cert if ssl_root_cert is not None else settings.DB_SSL_ROOT_CERT,
    )
    if ssl_arg is not None:
        connect_args["ssl"] = ssl_arg

    if effective_pgbouncer:
        # Supabase PgBouncer Transaction Pooler does not support prepared statements
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_cache_size"] = 0

    kwargs["connect_args"] = connect_args
    kwargs["pool_pre_ping"] = True

    if use_null_pool:
        kwargs["poolclass"] = pool.NullPool
    else:
        kwargs["pool_size"] = pool_size if pool_size is not None else settings.DB_POOL_SIZE
        kwargs["max_overflow"] = (
            max_overflow if max_overflow is not None else settings.DB_MAX_OVERFLOW
        )
        kwargs["pool_recycle"] = (
            pool_recycle if pool_recycle is not None else settings.DB_POOL_RECYCLE_SECONDS
        )

    return clean_url, kwargs


def create_scholar_async_engine(
    database_url: str | None = None,
    *,
    echo: bool | None = None,
    use_null_pool: bool | None = None,
) -> AsyncEngine:
    target_url = database_url or settings.DATABASE_URL
    target_echo = (settings.ENVIRONMENT == "development") if echo is None else echo
    vercel_env = (os.getenv("VERCEL") or "").strip().lower() in {"1", "true", "yes"}
    effective_null_pool = (
        use_null_pool if use_null_pool is not None else (settings.DB_USE_NULL_POOL or vercel_env)
    )
    clean_url, engine_kwargs = build_async_engine_config(
        target_url,
        echo=target_echo,
        use_null_pool=effective_null_pool,
    )
    return create_async_engine(clean_url, **engine_kwargs)


engine = create_scholar_async_engine()

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
