from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import pool

from app.core.config import Settings
from app.core.db import create_scholar_async_engine
from app.domain.scholarship_discovery.models import Source
from app.jobs.scheduler import launch_scrapy_spider
from app.main import app
from app.services.portal_registry import bundled_portal_registry_path, load_yaml_portals

REPO_ROOT = Path(__file__).resolve().parents[2]
VERCEL_JSON_PATH = REPO_ROOT / "vercel.json"

DISALLOWED_TOP_LEVEL_KEYS = {
    "functions",
    "installCommand",
    "buildCommand",
    "devCommand",
    "ignoreCommand",
    "outputDirectory",
    "framework",
}


class _FakeStreamResponse:
    def __init__(
        self,
        status_code: int,
        *,
        headers: dict[str, str] | None = None,
        lines: list[str] | None = None,
        json_body: dict | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = httpx.Headers(headers or {"content-type": "application/json"})
        self._lines = lines or []
        self._raw = json.dumps(json_body).encode("utf-8") if json_body is not None else b""

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self) -> bytes:
        return self._raw


def _patch_stream(fake_resp: _FakeStreamResponse, captured: dict | None = None):
    @asynccontextmanager
    async def _fake_stream(self, method, url, *, json=None, headers=None, **kwargs):
        if captured is not None:
            captured["method"] = method
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
        yield fake_resp

    return patch.object(httpx.AsyncClient, "stream", new=_fake_stream)


def test_vercel_json_services_rewrites_and_bindings():
    assert VERCEL_JSON_PATH.is_file(), "Root vercel.json must exist"
    config = json.loads(VERCEL_JSON_PATH.read_text(encoding="utf-8"))

    assert DISALLOWED_TOP_LEVEL_KEYS.isdisjoint(config.keys())

    services = config["services"]
    assert set(services.keys()) == {"backend", "crawler", "frontend"}
    assert services["backend"]["root"] == "backend"
    assert services["backend"]["framework"] == "fastapi"
    assert services["backend"]["functions"]["app/main.py"]["maxDuration"] == 300
    assert services["crawler"]["root"] == "crawler"
    assert services["crawler"]["runtime"] == "python"
    assert services["crawler"]["functions"]["service.py"]["maxDuration"] == 300
    assert services["frontend"]["root"] == "frontend"
    assert services["frontend"]["framework"] == "vite"
    assert services["frontend"]["rewrites"] == [{"source": "/(.*)", "destination": "/index.html"}]

    # Validate bindings schema and targets (acyclic DAG)
    for service_name, svc in services.items():
        for binding in svc.get("bindings", []):
            assert set(binding.keys()) == {"type", "service", "format", "env"}
            assert binding["type"] == "service"
            assert binding["format"] == "url"
            assert binding["service"] in services
            assert binding["service"] != service_name
            assert isinstance(binding["env"], str) and binding["env"].strip()

    backend_bindings = {b["env"]: b["service"] for b in services["backend"]["bindings"]}
    crawler_bindings = {b["env"]: b["service"] for b in services["crawler"].get("bindings", [])}
    assert backend_bindings == {"CRAWLER_URL": "crawler"}
    assert crawler_bindings == {}

    # Validate rewrites: specific before catch-all, crawler stays internal
    rewrites = config["rewrites"]
    assert rewrites[-1] == {"source": "/(.*)", "destination": {"service": "frontend"}}
    targeted_services = {r["destination"]["service"] for r in rewrites}
    assert "crawler" not in targeted_services
    assert {"source": "/api/(.*)", "destination": {"service": "backend"}} in rewrites
    assert {"source": "/health", "destination": {"service": "backend"}} in rewrites

    # Validate Fluid Compute, co-located region, and aligned hourly MYT schedule
    assert config["fluid"] is True
    assert config["regions"] == ["dub1"]
    schedules = config["schedules"]
    assert schedules["freshness-and-reminders"]["schedule"] == "0 * * * *"
    assert schedules["freshness-and-reminders"]["timezone"] == "Asia/Kuala_Lumpur"
    assert (
        schedules["freshness-and-reminders"]["path"]
        == "/api/v1/internal/scheduler/tick?run_crawler=true"
    )


def test_bundled_portal_registry_matches_crawler_registry():
    bundled = bundled_portal_registry_path()
    crawler_yaml = REPO_ROOT / "crawler" / "crawler" / "portal_registry.yaml"
    assert bundled.is_file()
    assert bundled.read_text(encoding="utf-8") == crawler_yaml.read_text(encoding="utf-8")
    portals = load_yaml_portals(bundled)
    assert len(portals) >= 5


def test_settings_auto_registers_vercel_origins_and_frontend_base_url():
    s = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        VERCEL_URL="scholarpal-preview-123.vercel.app",
        VERCEL_PROJECT_PRODUCTION_URL="scholarpal.vercel.app",
    )
    assert "https://scholarpal.vercel.app" in s.BACKEND_CORS_ORIGINS
    assert "https://scholarpal-preview-123.vercel.app" in s.BACKEND_CORS_ORIGINS
    assert s.FRONTEND_BASE_URL == "https://scholarpal.vercel.app"

    explicit = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        VERCEL_URL="scholarpal-preview-123.vercel.app",
        FRONTEND_BASE_URL="https://custom.scholarpal.my",
    )
    assert explicit.FRONTEND_BASE_URL == "https://custom.scholarpal.my"


@pytest.mark.asyncio
async def test_launch_scrapy_spider_streams_ndjson_and_calls_ingest_and_process(monkeypatch):
    monkeypatch.setenv("CRAWLER_URL", "https://crawler.internal.vercel.local")

    source = Source(
        id="src-kuok",
        name="Kuok Foundation",
        base_url="https://kuokfoundation.com/study-awards/",
        portal_key="kuok_foundation",
        spider_name="generic_malaysia",
        seed_urls=["https://kuokfoundation.com/study-awards/"],
        config={},
    )

    sample_retrieval = {
        "source_id": "src-kuok",
        "url": "https://kuokfoundation.com/study-awards/",
        "status": "success",
        "http_status_code": 200,
        "cleaned_snapshot": "Kuok Foundation Study Awards for Malaysian students",
    }
    fake_resp = _FakeStreamResponse(
        200,
        headers={"content-type": "application/x-ndjson"},
        lines=[
            json.dumps({"type": "heartbeat"}),
            json.dumps({"type": "retrieval", "payload": sample_retrieval}),
            json.dumps({"type": "done", "exit_code": 0, "error": None}),
        ],
    )
    captured: dict[str, object] = {}
    mock_ingest = AsyncMock(return_value=(None, None))

    @asynccontextmanager
    async def _fake_session():
        yield object()

    with (
        _patch_stream(fake_resp, captured),
        patch("app.jobs.scheduler.AsyncSessionLocal", new=_fake_session),
        patch(
            "app.jobs.scheduler.ingestion_service.ingest_and_process_retrieval",
            new=mock_ingest,
        ),
    ):
        result = await launch_scrapy_spider(source)

    assert result.exit_code == 0
    assert result.error is None
    assert captured["url"] == "https://crawler.internal.vercel.local/crawl"
    assert captured["json"]["source_id"] == "src-kuok"
    assert captured["json"]["spider_name"] == "generic_malaysia"
    assert captured["json"]["stream"] is True
    assert captured["json"]["max_runtime_seconds"] <= 240
    assert "X-Ingestion-Token" in captured["headers"]
    mock_ingest.assert_awaited_once()
    called_req = mock_ingest.await_args.args[1]
    assert called_req.source_id == "src-kuok"


@pytest.mark.asyncio
async def test_launch_scrapy_spider_ingests_partial_retrievals_on_http_error_and_reports_failures(
    monkeypatch,
):
    monkeypatch.setenv("CRAWLER_URL", "https://crawler.internal.vercel.local")

    source = Source(
        id="src-yk",
        name="Yayasan Khazanah",
        base_url="https://www.yayasankhazanah.com.my/",
        spider_name="yayasan_khazanah",
        config={},
    )

    partial_item = {
        "source_id": "src-yk",
        "url": "https://www.yayasankhazanah.com.my/scholarship-programmes/global",
        "status": "success",
        "http_status_code": 200,
        "cleaned_snapshot": "Partial captured page before later failure",
    }

    # 1. HTTP 500 with partial retrievals -> ingests captured item AND preserves failure
    error_resp = _FakeStreamResponse(
        500,
        json_body={
            "exit_code": 2,
            "error": "Spider crashed on page 2",
            "retrievals": [partial_item],
        },
    )
    mock_ingest = AsyncMock(return_value=(None, None))

    @asynccontextmanager
    async def _fake_session():
        yield object()

    with (
        _patch_stream(error_resp),
        patch("app.jobs.scheduler.AsyncSessionLocal", new=_fake_session),
        patch(
            "app.jobs.scheduler.ingestion_service.ingest_and_process_retrieval",
            new=mock_ingest,
        ),
    ):
        result = await launch_scrapy_spider(source)

    assert result.exit_code == 2
    assert "HTTP 500" in (result.error or "")
    assert "Spider crashed on page 2" in (result.error or "")
    mock_ingest.assert_awaited_once()

    # 2. Exit 0 from crawler, but DB ingestion fails -> returns nonzero error (never silent success)
    ok_resp = _FakeStreamResponse(
        200,
        json_body={"exit_code": 0, "error": None, "retrievals": [partial_item]},
    )
    with (
        _patch_stream(ok_resp),
        patch("app.jobs.scheduler.AsyncSessionLocal", new=_fake_session),
        patch(
            "app.jobs.scheduler.ingestion_service.ingest_and_process_retrieval",
            new=AsyncMock(side_effect=RuntimeError("db write failed")),
        ),
    ):
        ingest_fail = await launch_scrapy_spider(source)

    assert ingest_fail.exit_code == 1
    assert "Failed to persist 1 retrieval(s)" in (ingest_fail.error or "")

    # 3. Network error
    @asynccontextmanager
    async def _raise_connect(self, *args, **kwargs):
        raise httpx.ConnectError("connection refused")
        yield  # pragma: no cover

    with patch.object(httpx.AsyncClient, "stream", new=_raise_connect):
        net_result = await launch_scrapy_spider(source)
    assert net_result.exit_code == 1
    assert "Remote crawler service request failed" in (net_result.error or "")


def test_db_engine_uses_null_pool_on_vercel(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    engine = create_scholar_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    try:
        assert isinstance(engine.sync_engine.pool, pool.NullPool)
    finally:
        engine.sync_engine.dispose()


@pytest.mark.asyncio
async def test_internal_scheduler_tick_auth_non_ascii_and_execution(monkeypatch):
    transport = ASGITransport(app=app)

    # 1. Fail closed (503) when CRON_SECRET is unset
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.setattr("app.api.v1.endpoints.internal_scheduler.settings.CRON_SECRET", None)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp_503 = await client.post("/api/v1/internal/scheduler/tick")
        assert resp_503.status_code == 503

        # 2. Reject invalid ASCII and non-ASCII bearer tokens cleanly with 401 (never TypeError)
        monkeypatch.setenv("CRON_SECRET", "super-secret-cron-token-123456")
        resp_401 = await client.post(
            "/api/v1/internal/scheduler/tick",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp_401.status_code == 401

        resp_non_ascii = await client.post(
            "/api/v1/internal/scheduler/tick",
            headers=[(b"authorization", b"Bearer tok\xe9n")],
        )
        assert resp_non_ascii.status_code == 401

        # 3. Valid bearer token syncs portal registry + runs maintenance jobs
        @asynccontextmanager
        async def _fake_session():
            yield object()

        with (
            patch(
                "app.api.v1.endpoints.internal_scheduler.AsyncSessionLocal",
                new=_fake_session,
            ),
            patch(
                "app.api.v1.endpoints.internal_scheduler.sync_portal_registry_to_db",
                new=AsyncMock(return_value={"inserted": 0, "preserved": 11}),
            ) as mock_sync,
            patch(
                "app.api.v1.endpoints.internal_scheduler.audit_freshness_job",
                new=AsyncMock(),
            ) as mock_fresh,
            patch(
                "app.api.v1.endpoints.internal_scheduler.reconcile_unreassessed_versions_job",
                new=AsyncMock(),
            ) as mock_reassess,
            patch(
                "app.api.v1.endpoints.internal_scheduler.process_reminders_job",
                new=AsyncMock(),
            ) as mock_rem,
            patch(
                "app.api.v1.endpoints.internal_scheduler.trigger_crawler_sync_job",
                new=AsyncMock(return_value=["src-1"]),
            ) as mock_crawl,
        ):
            resp_ok = await client.post(
                "/api/v1/internal/scheduler/tick",
                headers={
                    "Authorization": "Bearer super-secret-cron-token-123456",
                    "x-vercel-schedule-execution-id": "exec-abc",
                    "x-vercel-schedule-name": "freshness-and-reminders",
                },
            )
            assert resp_ok.status_code == 200
            body = resp_ok.json()
            assert body["status"] == "ok"
            assert body["execution_id"] == "exec-abc"
            assert body["registry_sync"] == {"inserted": 0, "preserved": 11}
            assert body["run_crawler"] is False
            mock_sync.assert_awaited_once()
            mock_fresh.assert_awaited_once()
            mock_reassess.assert_awaited_once()
            mock_rem.assert_awaited_once()
            mock_crawl.assert_not_awaited()

            # 4. With run_crawler=true, also dispatches crawler sync
            resp_crawl = await client.post(
                "/api/v1/internal/scheduler/tick?run_crawler=true",
                headers={"Authorization": "Bearer super-secret-cron-token-123456"},
            )
            assert resp_crawl.status_code == 200
            assert resp_crawl.json()["crawled_sources"] == ["src-1"]
            mock_crawl.assert_awaited_once()


@pytest.mark.asyncio
async def test_admin_crawl_run_status_falls_back_to_persisted_db_last_crawl_run(async_db):
    from app.core.security import create_access_token, get_password_hash
    from app.domain.profile_preparation.models import User
    from app.domain.shared_enums import CrawlMode, UserRole
    from app.jobs.scheduler import _crawl_runs

    async with async_db() as db:
        db.add(
            User(
                id="adm-vercel-poll",
                email="adm.poll@example.test",
                hashed_password=get_password_hash("StrongPass123!"),
                full_name="Poll Admin",
                role=UserRole.ADMINISTRATOR.value,
                is_active=True,
                is_verified=True,
            )
        )
        db.add(
            Source(
                id="src-poll-test",
                portal_key="poll_test",
                name="Poll Test Portal",
                base_url="https://example.org",
                spider_name="yayasan_khazanah",
                crawl_mode=CrawlMode.AUTOMATED.value,
                schedule="0 2 * * *",
                is_active=True,
                active_run_id=None,
                config={
                    "last_crawl_run": {
                        "run_id": "run_crossworker1",
                        "status": "completed",
                        "outcome": "success_with_items",
                        "error": None,
                        "started_at": "2026-12-22T01:00:00+00:00",
                        "finished_at": "2026-12-22T01:00:45+00:00",
                    }
                },
            )
        )
        await db.commit()

    _crawl_runs.pop("run_crossworker1", None)
    token = create_access_token("adm-vercel-poll", role=UserRole.ADMINISTRATOR.value)
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/admin/sources/src-poll-test/runs/run_crossworker1",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["run_id"] == "run_crossworker1"
    assert data["status"] == "completed"
    assert data["outcome"] == "success_with_items"
