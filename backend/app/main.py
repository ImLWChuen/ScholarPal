from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.v1.endpoints.auth import dev_auth_router
from app.api.v1.endpoints.chat import provider_router as chat_provider_router
from app.api.v1.router import api_router
from app.clients.jev.client import close_shared_jev_client
from app.core.config import settings
from app.domain.schemas import ALL_DOMAIN_ENUMS, ALL_DOMAIN_SCHEMAS


class SecurityHeadersMiddleware:
    """Pure ASGI middleware adding baseline HTTP security headers without breaking dev Swagger."""

    _BASE_HEADERS: tuple[tuple[bytes, bytes], ...] = (
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    )
    _HSTS_HEADER: tuple[bytes, bytes] = (
        b"strict-transport-security",
        b"max-age=31536000; includeSubDomains",
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        is_https = scope.get("scheme") == "https"
        enable_hsts = (not settings.is_dev_or_test) or is_https

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing_keys = {k.lower() for k, _ in headers}
                for key, value in self._BASE_HEADERS:
                    if key not in existing_keys:
                        headers.append((key, value))
                if enable_hsts and self._HSTS_HEADER[0] not in existing_keys:
                    headers.append(self._HSTS_HEADER)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


@asynccontextmanager
async def _lifespan(_application: FastAPI):
    configured_chat_providers = [
        name.strip().lower() for name in settings.CHAT_PROVIDER_ORDER.split(",") if name.strip()
    ]
    if settings.CHAT_ENABLED and "ollama" in configured_chat_providers:
        chat_provider_router.start_warmup()
    try:
        yield
    finally:
        await chat_provider_router.stop_warmup()
        await close_shared_jev_client()


def create_application() -> FastAPI:
    application = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        openapi_url=f"{settings.API_V1_STR}/openapi.json",
        lifespan=_lifespan,
    )

    application.add_middleware(SecurityHeadersMiddleware)

    if settings.BACKEND_CORS_ORIGINS:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=[str(origin) for origin in settings.BACKEND_CORS_ORIGINS],
            allow_credentials=True,
            allow_methods=list(settings.BACKEND_CORS_ALLOW_METHODS),
            allow_headers=list(settings.BACKEND_CORS_ALLOW_HEADERS),
            expose_headers=["X-Has-More", "X-Next-Offset"],
        )

    # API v1 routes
    application.include_router(api_router, prefix=settings.API_V1_STR)

    # Mount dev/test-only role-probe routes strictly when ENVIRONMENT is dev/test
    if settings.is_dev_or_test:
        application.include_router(
            dev_auth_router,
            prefix=f"{settings.API_V1_STR}/auth",
            tags=["Authentication"],
        )

    # Direct /api/health and /health convenience routes
    @application.get("/health", tags=["Health"])
    @application.get("/api/health", tags=["Health"])
    async def root_health():
        return {"status": "ok"}

    def custom_openapi():
        if application.openapi_schema:
            return application.openapi_schema

        openapi_schema = get_openapi(
            title=application.title,
            version=application.version,
            openapi_version=application.openapi_version,
            description=application.description,
            routes=application.routes,
        )

        components = openapi_schema.setdefault("components", {})
        schemas = components.setdefault("schemas", {})

        # 1. Register shared domain enums
        for enum_cls in ALL_DOMAIN_ENUMS:
            schemas[enum_cls.__name__] = {
                "type": "string",
                "title": enum_cls.__name__,
                "description": (enum_cls.__doc__ or "").strip(),
                "enum": [item.value for item in enum_cls],
            }

        # 2. Register all Pydantic v2 domain schemas
        for model in ALL_DOMAIN_SCHEMAS:
            s = model.model_json_schema(ref_template="#/components/schemas/{model}")
            defs = s.pop("$defs", {})
            for def_name, def_schema in defs.items():
                if def_name not in schemas:
                    schemas[def_name] = def_schema
            name = model.__name__
            if name not in schemas:
                schemas[name] = s

        application.openapi_schema = openapi_schema
        return application.openapi_schema

    application.openapi = custom_openapi
    return application


app = create_application()
