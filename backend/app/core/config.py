from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

logger = logging.getLogger("scholarpal.config")

ROOT_DIR = Path(__file__).resolve().parents[3]
BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/scholarpal"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(
            ROOT_DIR / ".env",
            BACKEND_DIR / ".env",
        ),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    PROJECT_NAME: str = "ScholarPal API"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"

    # Database (Shared Supabase PostgreSQL or local PostgreSQL)
    SUPABASE_URL: str | None = None
    POSTGRES_SERVER: str | None = None
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "postgres"
    DATABASE_URL: str = DEFAULT_DATABASE_URL
    DB_SSL_MODE: Literal["auto", "disable", "require", "verify-ca", "verify-full"] = "auto"
    DB_SSL_ROOT_CERT: str | None = None
    DB_USE_PGBOUNCER: bool = False
    DB_USE_NULL_POOL: bool = False
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DB_POOL_RECYCLE_SECONDS: int = Field(default=300, ge=30)
    DB_CONNECT_TIMEOUT_SECONDS: int = Field(default=15, ge=3)

    # Operational & Startup flags
    RUN_MIGRATIONS: bool = False
    SEED_DATA: bool = False
    SEED_ADMIN_EMAIL: str | None = None
    SEED_ADMIN_PASSWORD: str | None = None
    SEED_ADMIN_FULL_NAME: str = "ScholarPal Admin"
    SCHEDULER_INTERVAL_SECONDS: int = Field(default=60, ge=1)
    CRAWLER_WORKDIR: str = str(ROOT_DIR / "crawler")
    # Injected at runtime by Vercel service binding (do not set manually in Vercel env)
    CRAWLER_URL: str | None = None
    # Keep bounded well under Vercel Hobby's 300s maxDuration so Pass 1/Pass 2 outbox flushes fit
    CRAWLER_REQUEST_TIMEOUT_SECONDS: float = Field(default=220.0, gt=0)
    BACKEND_INGESTION_URL: str | None = None
    INGESTION_API_KEY: str = "dev-internal-ingestion-key"
    CRON_SECRET: str | None = None
    # Optional least-privilege secret for lightweight (run_crawler=false) ticks
    LIGHTWEIGHT_CRON_SECRET: str | None = None
    # Shared wall-clock budget for /api/v1/internal/scheduler/tick under Vercel Hobby 300s cap
    SCHEDULER_TICK_BUDGET_SECONDS: float = Field(default=260.0, gt=10.0, le=290.0)
    VERCEL_URL: str | None = None
    VERCEL_PROJECT_PRODUCTION_URL: str | None = None

    # CORS
    BACKEND_CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
    ]
    BACKEND_CORS_ALLOW_METHODS: list[str] = [
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    ]
    BACKEND_CORS_ALLOW_HEADERS: list[str] = [
        "Authorization",
        "Content-Type",
        "Accept",
        "Origin",
        "X-Requested-With",
        "X-Ingestion-Token",
    ]

    # Security & Authentication
    SECRET_KEY: str = "change-this-in-production-super-secret-key-at-least-32-bytes-long"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15  # Short-lived access token (15 mins)
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7  # Refresh token valid for 7 days
    REFRESH_COOKIE_NAME: str = "refresh_token"
    REFRESH_COOKIE_PATH: str = "/api/v1/auth"
    REFRESH_COOKIE_SAMESITE: str = "lax"
    REFRESH_COOKIE_SECURE: bool = False
    FRONTEND_BASE_URL: str = "http://localhost:5173"
    CURRENT_TERMS_VERSION: str = "2026-12-02"

    # External OAuth / OIDC Providers (Google & Apple)
    OAUTH_STATE_COOKIE_NAME: str = "scholarpal_oauth_state"
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: str | None = None
    GOOGLE_REDIRECT_URI: str = "http://localhost:9000/api/v1/auth/oauth/google/callback"
    APPLE_CLIENT_ID: str | None = None
    APPLE_TEAM_ID: str | None = None
    APPLE_KEY_ID: str | None = None
    APPLE_PRIVATE_KEY: str | None = None
    APPLE_REDIRECT_URI: str = "http://localhost:9000/api/v1/auth/oauth/apple/callback"

    # Email Transport, Password Reset & Outbox Quotas
    PASSWORD_RESET_EXPIRE_MINUTES: int = 30
    PASSWORD_RESET_MIN_RESPONSE_MS: int = Field(default=400, ge=0, le=5000)
    EMAIL_PROVIDER: Literal["auto", "resend", "smtp", "console", "disabled"] = "auto"
    RESEND_API_KEY: str | None = None
    RESEND_API_BASE_URL: str = "https://api.resend.com"
    EMAIL_FROM: str | None = None
    EMAIL_FROM_NAME: str = "ScholarPal"
    EMAIL_REPLY_TO: str | None = None
    EMAIL_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=30.0)
    EMAIL_INLINE_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=15.0)
    EMAIL_BATCH_LIMIT: int = Field(default=25, ge=1, le=200)
    EMAIL_DAILY_LIMIT: int = Field(default=80, ge=1, le=10000)
    EMAIL_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM_EMAIL: str = "no-reply@scholarpal.local"
    SMTP_USE_TLS: bool = True

    # Auth Rate Limiting (in-memory; see rate_limiter.py for single-worker assumption)
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    REGISTER_RATE_LIMIT_MAX_ATTEMPTS: int = 10
    REGISTER_RATE_LIMIT_WINDOW_SECONDS: int = 300
    PASSWORD_RESET_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS: int = 300
    REFRESH_RATE_LIMIT_MAX_ATTEMPTS: int = 30
    REFRESH_RATE_LIMIT_WINDOW_SECONDS: int = 60
    CHANGE_PASSWORD_RATE_LIMIT_MAX_ATTEMPTS: int = 5
    CHANGE_PASSWORD_RATE_LIMIT_WINDOW_SECONDS: int = 300
    TRUSTED_PROXIES: list[str] = [
        "127.0.0.1",
        "::1",
        "localhost",
        "nginx",
        "frontend",
    ]

    # External AI Providers (LLM + Jev)
    LLM_API_KEY: str | None = None
    LLM_MODEL: str = "gemini-2.5-flash"
    LLM_API_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    LLM_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    LLM_OLLAMA_FALLBACK_ENABLED: bool = False
    HYBRID_EXTRACTION_ENABLED: bool = True
    JEV_API_KEY: str | None = None
    TYPESAFE_API_KEY: str | None = None
    TYPESAFE_SYSTEM_ONE_URL: str = "https://api.typesafe.ai/v1/systemone"
    TYPESAFE_SYSTEM_ONE_MODEL: str = "system-one"
    TYPESAFE_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    AI_CIRCUIT_BREAKER_THRESHOLD: int = Field(default=3, ge=1)
    AI_CIRCUIT_BREAKER_COOLDOWN_SECONDS: float = Field(default=60.0, gt=0)
    EVIDENCE_VERIFIER_PROVIDER: Literal[
        "gemini_decision", "gemini_flash", "ollama", "local_nli", "jev", "deterministic_only"
    ] = "gemini_decision"
    GEMINI_DECISION_MODEL: str = "gemini-decision-1"
    EVIDENCE_VERIFIER_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    AUTO_EXTRACT_ON_INGEST: bool = True
    AUTO_VERIFY_ON_EXTRACT: bool = True

    @property
    def resolved_typesafe_api_key(self) -> str | None:
        placeholders = {
            "your-typesafe-ai-jev-key-here",
            "your-typesafe-api-key-here",
            "changeme",
        }
        for candidate in (self.TYPESAFE_API_KEY, self.JEV_API_KEY):
            key = (candidate or "").strip()
            if key and key.lower() not in placeholders:
                return key
        return None

    @property
    def resolved_gemini_api_key(self) -> str | None:
        for candidate in (self.GEMINI_API_KEY, self.LLM_API_KEY):
            key = (candidate or "").strip()
            if key and key != "your-llm-api-key-here":
                return key
        return None

    # Conversational assistant (opt-in; never reuses the extraction client).
    CHAT_ENABLED: bool = False
    CHAT_PROVIDER_ORDER: str = "ollama,gemini"
    OLLAMA_BASE_URL: str = "http://host.docker.internal:11434"
    OLLAMA_MODEL: str = "qwen2.5:3b-instruct"
    OLLAMA_KEEP_ALIVE: str = "30m"
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"
    CHAT_ALLOW_EXTERNAL_LLM: bool = False
    CHAT_MAX_MESSAGE_CHARS: int = Field(default=500, ge=1, le=5000)
    CHAT_HISTORY_TURNS: int = Field(default=3, ge=0, le=20)
    CHAT_RATE_PER_MIN: int = Field(default=10, ge=1)
    CHAT_RATE_PER_DAY: int = Field(default=200, ge=1)
    CHAT_LLM_TIMEOUT_S: float = Field(default=15.0, gt=0)
    CHAT_REQUEST_TIMEOUT_S: float = Field(default=20.0, gt=0)
    CHAT_SESSION_TTL_S: int = Field(default=1800, ge=60)

    @property
    def is_dev_or_test(self) -> bool:
        """True only when ENVIRONMENT explicitly selects a local dev or test runtime."""
        return self.ENVIRONMENT.strip().lower() in {"development", "dev", "test", "testing"}

    @property
    def resolved_resend_api_key(self) -> str | None:
        placeholders = {
            "your-resend-api-key",
            "re_your_api_key",
            "re_placeholder",
            "changeme",
        }
        key = (self.RESEND_API_KEY or "").strip()
        if not key or key.lower() in placeholders or key.lower().startswith("your-"):
            return None
        return key

    @property
    def resolved_email_from(self) -> str:
        candidate = (self.EMAIL_FROM or self.SMTP_FROM_EMAIL or "").strip()
        return candidate or "no-reply@scholarpal.local"

    @property
    def resolved_email_provider(self) -> Literal["resend", "smtp", "console", "disabled"]:
        if self.EMAIL_PROVIDER != "auto":
            return self.EMAIL_PROVIDER
        if self.resolved_resend_api_key:
            return "resend"
        if (self.SMTP_HOST or "").strip():
            return "smtp"
        return "console" if self.is_dev_or_test else "disabled"

    @field_validator(
        "BACKEND_CORS_ORIGINS",
        "BACKEND_CORS_ALLOW_METHODS",
        "BACKEND_CORS_ALLOW_HEADERS",
        "TRUSTED_PROXIES",
        mode="before",
    )
    @classmethod
    def assemble_cors_origins(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    @model_validator(mode="after")
    def validate_secret_key(self) -> Settings:
        # Automatically permit Vercel deployment origins for same-project requests
        vercel_public_host: str | None = None
        for vercel_host in (self.VERCEL_PROJECT_PRODUCTION_URL, self.VERCEL_URL):
            host = (vercel_host or "").strip().removeprefix("https://").removeprefix("http://")
            if host:
                if vercel_public_host is None:
                    vercel_public_host = host
                origin = f"https://{host}"
                if origin not in self.BACKEND_CORS_ORIGINS:
                    self.BACKEND_CORS_ORIGINS.append(origin)

        if vercel_public_host and self.FRONTEND_BASE_URL == "http://localhost:5173":
            self.FRONTEND_BASE_URL = f"https://{vercel_public_host}"

        # Derive production OAuth callbacks cleanly from FRONTEND_BASE_URL when left at default
        frontend_clean = (self.FRONTEND_BASE_URL or "").strip().rstrip("/")
        if frontend_clean and not frontend_clean.startswith(
            ("http://localhost", "http://127.0.0.1")
        ):
            if not (self.GOOGLE_REDIRECT_URI or "").strip() or (
                self.GOOGLE_REDIRECT_URI
                == "http://localhost:9000/api/v1/auth/oauth/google/callback"
            ):
                self.GOOGLE_REDIRECT_URI = f"{frontend_clean}/api/v1/auth/oauth/google/callback"
            if not (self.APPLE_REDIRECT_URI or "").strip() or (
                self.APPLE_REDIRECT_URI == "http://localhost:9000/api/v1/auth/oauth/apple/callback"
            ):
                self.APPLE_REDIRECT_URI = f"{frontend_clean}/api/v1/auth/oauth/apple/callback"

        samesite_clean = self.REFRESH_COOKIE_SAMESITE.strip().lower()
        if samesite_clean not in {"lax", "strict", "none"}:
            raise ValueError("REFRESH_COOKIE_SAMESITE must be one of: lax, strict, none")
        self.REFRESH_COOKIE_SAMESITE = samesite_clean
        if samesite_clean == "none":
            self.REFRESH_COOKIE_SECURE = True

        if self.is_dev_or_test:
            return self

        # Always enforce Secure refresh cookies outside dev/test
        self.REFRESH_COOKIE_SECURE = True

        if self.ACCESS_TOKEN_EXPIRE_MINUTES > 60:
            logger.warning(
                "ACCESS_TOKEN_EXPIRE_MINUTES=%s exceeds recommended short-lived limit "
                "(15-60 mins) in %s; set ACCESS_TOKEN_EXPIRE_MINUTES=15.",
                self.ACCESS_TOKEN_EXPIRE_MINUTES,
                self.ENVIRONMENT,
            )

        weak_markers = (
            "change-this",
            "placeholder",
            "example",
            "dev-internal",
            "your-secret",
            "super-secret-key",
            "changeme",
        )
        required_secrets = (
            (
                "SECRET_KEY",
                self.SECRET_KEY,
                "change-this-in-production-super-secret-key-at-least-32-bytes-long",
            ),
            (
                "INGESTION_API_KEY",
                self.INGESTION_API_KEY,
                "dev-internal-ingestion-key",
            ),
        )
        for name, value, placeholder in required_secrets:
            lowered = (value or "").strip().lower()
            if (
                not lowered
                or value == placeholder
                or len(value) < 32
                or len(set(value)) < 8
                or any(marker in lowered for marker in weak_markers)
            ):
                raise ValueError(
                    f"{name} must be a deployment-specific secret of at least "
                    "32 characters in non-development environments."
                )

        if self.SECRET_KEY == self.INGESTION_API_KEY:
            raise ValueError(
                "SECRET_KEY and INGESTION_API_KEY must be distinct secrets in "
                "non-development environments."
            )
        cron_clean = (self.CRON_SECRET or "").strip()
        if cron_clean and cron_clean in {self.SECRET_KEY, self.INGESTION_API_KEY}:
            raise ValueError(
                "CRON_SECRET must be distinct from SECRET_KEY and INGESTION_API_KEY "
                "in non-development environments."
            )
        light_cron = (self.LIGHTWEIGHT_CRON_SECRET or "").strip()
        if light_cron:
            lowered_light = light_cron.lower()
            if (
                len(light_cron) < 32
                or len(set(light_cron)) < 8
                or any(marker in lowered_light for marker in weak_markers)
            ):
                raise ValueError(
                    "LIGHTWEIGHT_CRON_SECRET must be a deployment-specific secret of at least "
                    "32 characters in non-development environments."
                )
            if light_cron in {self.SECRET_KEY, self.INGESTION_API_KEY, cron_clean}:
                raise ValueError(
                    "LIGHTWEIGHT_CRON_SECRET must be distinct from SECRET_KEY, "
                    "INGESTION_API_KEY, and CRON_SECRET in non-development environments."
                )
        return self

    @model_validator(mode="before")
    @classmethod
    def assemble_database_url(cls, values: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(values, dict):
            return values

        server = (values.get("POSTGRES_SERVER") or "").strip() or None
        raw_db_url = (values.get("DATABASE_URL") or "").strip()

        # Normalize standard postgres:// or postgresql:// connection strings (e.g. Supabase)
        if raw_db_url.startswith("postgres://"):
            raw_db_url = "postgresql+asyncpg://" + raw_db_url[len("postgres://") :]
        elif raw_db_url.startswith("postgresql://"):
            raw_db_url = "postgresql+asyncpg://" + raw_db_url[len("postgresql://") :]

        is_default = (not raw_db_url) or (raw_db_url == DEFAULT_DATABASE_URL)
        is_localhost = False
        if raw_db_url and not is_default:
            try:
                parsed_existing = make_url(raw_db_url)
                is_localhost = parsed_existing.host in ("localhost", "127.0.0.1")
            except Exception:
                pass

        # Only synthesize from POSTGRES_* when DATABASE_URL is unset/default/localhost.
        # An explicit remote DATABASE_URL (such as Supabase) always takes precedence.
        if server and (is_default or is_localhost):
            user = values.get("POSTGRES_USER") or "postgres"
            pwd = values.get("POSTGRES_PASSWORD") or "postgres"
            port = values.get("POSTGRES_PORT") or 5432
            db = values.get("POSTGRES_DB") or "postgres"
            url = URL.create(
                drivername="postgresql+asyncpg",
                username=user,
                password=pwd,
                host=server,
                port=int(port) if port else None,
                database=db,
            )
            raw_db_url = url.render_as_string(hide_password=False)

        # Strip asyncpg-incompatible query params (?sslmode=..., ?pgbouncer=true) into settings
        if raw_db_url and raw_db_url.startswith("postgresql+asyncpg://"):
            try:
                parsed = make_url(raw_db_url)
                query = dict(parsed.query)
                changed = False
                if "sslmode" in query:
                    raw_ssl = str(query.pop("sslmode")).strip().lower()
                    if raw_ssl in {"disable", "require", "verify-ca", "verify-full"} and not (
                        values.get("DB_SSL_MODE") and values.get("DB_SSL_MODE") != "auto"
                    ):
                        values["DB_SSL_MODE"] = raw_ssl
                    changed = True
                if "pgbouncer" in query:
                    raw_pgb = str(query.pop("pgbouncer")).strip().lower()
                    if raw_pgb in {"1", "true", "yes"}:
                        values["DB_USE_PGBOUNCER"] = True
                    changed = True
                if changed:
                    raw_db_url = parsed.set(query=query).render_as_string(hide_password=False)
            except Exception:
                pass

        if raw_db_url:
            values["DATABASE_URL"] = raw_db_url

        return values


settings = Settings()
