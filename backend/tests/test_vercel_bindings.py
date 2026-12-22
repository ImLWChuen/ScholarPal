from __future__ import annotations

import json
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


def test_vercel_json_services_rewrites_and_bindings():
    assert VERCEL_JSON_PATH.is_file(), "Root vercel.json must exist"
    config = json.loads(VERCEL_JSON_PATH.read_text(encoding="utf-8"))

    assert DISALLOWED_TOP_LEVEL_KEYS.isdisjoint(config.keys())

    services = config["services"]
    assert set(services.keys()) == {"backend", "crawler", "frontend"}
    assert services["backend"]["root"] == "backend"
    assert services["backend"]["framework"] == "fastapi"
    assert services["crawler"]["root"] == "crawler"
    assert services["crawler"]["runtime"] == "python"
    assert services["frontend"]["root"] == "frontend"
    assert services["frontend"]["framework"] == "vite"
    assert services["frontend"]["rewrites"] == [{"source": "/(.*)", "destination": "/index.html"}]

    # Validate bindings schema and targets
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
    assert crawler_bindings == {}  # Acyclic DAG: no circular crawler -> backend binding

    # Validate rewrites: specific before catch-all, crawler stays internal
    rewrites = config["rewrites"]
    assert rewrites[-1] == {"source": "/(.*)", "destination": {"service": "frontend"}}
    targeted_services = {r["destination"]["service"] for r in rewrites}
    assert "crawler" not in targeted_services
    assert {"source": "/api/(.*)", "destination": {"service": "backend"}} in rewrites
    assert {"source": "/health", "destination": {"service": "backend"}} in rewrites

    # Validate Fluid Compute, co-located region, and MYT Vercel Schedules
    assert config["fluid"] is True
    assert config["regions"] == ["dub1"]
    schedules = config["schedules"]
    assert schedules["freshness-and-reminders"]["timezone"] == "Asia/Kuala_Lumpur"
    assert schedules["freshness-and-reminders"]["path"] == "/api/v1/internal/scheduler/tick"
    assert schedules["daily-portal-crawl"]["timezone"] == "Asia/Kuala_Lumpur"
    assert (
        schedules["daily-portal-crawl"]["path"]
        == "/api/v1/internal/scheduler/tick?run_crawler=true"
    )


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
async def test_launch_scrapy_spider_uses_runtime_crawler_url_binding(monkeypatch):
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

    captured: dict[str, object] = {}

    async def fake_post(self, url, *, json=None, headers=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return httpx.Response(200, json={"exit_code": 0, "error": None})

    with patch.object(httpx.AsyncClient, "post", new=fake_post):
        result = await launch_scrapy_spider(source)

    assert result.exit_code == 0
    assert result.error is None
    assert captured["url"] == "https://crawler.internal.vercel.local/crawl"
    assert captured["json"] == {
        "source_id": "src-kuok",
        "spider_name": "generic_malaysia",
        "listing_url": "https://kuokfoundation.com/study-awards/",
        "portal_key": "kuok_foundation",
    }
    assert isinstance(captured["headers"], dict)
    assert "X-Ingestion-Token" in captured["headers"]


@pytest.mark.asyncio
async def test_launch_scrapy_spider_handles_remote_crawler_http_and_network_errors(monkeypatch):
    monkeypatch.setenv("CRAWLER_URL", "https://crawler.internal.vercel.local")

    source = Source(
        id="src-yk",
        name="Yayasan Khazanah",
        base_url="https://www.yayasankhazanah.com.my/",
        spider_name="yayasan_khazanah",
        config={},
    )

    error_resp = httpx.Response(500, json={"exit_code": 2, "error": "Spider crashed"})
    with patch.object(httpx.AsyncClient, "post", new=AsyncMock(return_value=error_resp)):
        result = await launch_scrapy_spider(source)
    assert result.exit_code == 2
    assert "HTTP 500" in (result.error or "")
    assert "Spider crashed" in (result.error or "")

    with patch.object(
        httpx.AsyncClient,
        "post",
        new=AsyncMock(side_effect=httpx.ConnectError("connection refused")),
    ):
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
async def test_internal_scheduler_tick_auth_and_execution(monkeypatch):
    transport = ASGITransport(app=app)

    # 1. Fail closed (503) when CRON_SECRET is unset
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.setattr("app.api.v1.endpoints.internal_scheduler.settings.CRON_SECRET", None)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp_503 = await client.post("/api/v1/internal/scheduler/tick")
        assert resp_503.status_code == 503

        # 2. Reject invalid bearer token (401)
        monkeypatch.setenv("CRON_SECRET", "super-secret-cron-token-123456")
        resp_401 = await client.post(
            "/api/v1/internal/scheduler/tick",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp_401.status_code == 401

        # 3. Valid bearer token executes maintenance jobs (without crawler by default)
        with (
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
            assert body["run_crawler"] is False
            assert body["crawled_sources"] == []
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
