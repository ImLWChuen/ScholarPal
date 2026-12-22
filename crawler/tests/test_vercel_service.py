from __future__ import annotations

import asyncio
import json
from typing import Any

import service as crawler_service
from crawler.pipelines import BackendSyncPipeline, resolve_backend_ingestion_url


async def _call_asgi(
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    raw_headers = [
        (k.lower().encode("latin1"), v.encode("latin1")) for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": raw_headers,
    }
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    messages: list[dict[str, Any]] = []

    async def send(msg: dict[str, Any]) -> None:
        messages.append(msg)

    await crawler_service.app(scope, receive, send)
    start = next(m for m in messages if m["type"] == "http.response.start")
    payload_bytes = b"".join(
        m.get("body", b"") for m in messages if m["type"] == "http.response.body"
    )
    return int(start["status"]), json.loads(payload_bytes.decode("utf-8"))


def test_resolve_backend_ingestion_url_priority(monkeypatch):
    monkeypatch.delenv("BACKEND_INGESTION_URL", raising=False)
    monkeypatch.delenv("BACKEND_URL", raising=False)

    assert resolve_backend_ingestion_url() is None

    # Falls back to Vercel BACKEND_URL service binding
    monkeypatch.setenv("BACKEND_URL", "https://backend.internal.vercel.local")
    assert (
        resolve_backend_ingestion_url()
        == "https://backend.internal.vercel.local/api/v1/ingestion/retrievals"
    )
    pipeline = BackendSyncPipeline()
    assert (
        pipeline.ingestion_url
        == "https://backend.internal.vercel.local/api/v1/ingestion/retrievals"
    )

    # Explicit BACKEND_INGESTION_URL takes precedence over BACKEND_URL
    monkeypatch.setenv("BACKEND_INGESTION_URL", "http://localhost:9000/api/v1/ingestion/retrievals")
    assert resolve_backend_ingestion_url() == "http://localhost:9000/api/v1/ingestion/retrievals"

    # Explicit argument takes highest precedence
    assert (
        resolve_backend_ingestion_url("https://custom.example/ingest")
        == "https://custom.example/ingest"
    )


def test_crawler_service_health_reports_ok():
    status, data = asyncio.run(_call_asgi("GET", "/health"))
    assert status == 200
    assert data == {"status": "ok", "service": "crawler"}


def test_backend_sync_pipeline_captures_payloads_to_jsonl(tmp_path):
    capture_file = tmp_path / "capture.jsonl"
    pipeline = BackendSyncPipeline(ingestion_url="", capture_path=capture_file)
    pipeline.process_item(
        {
            "source_id": "src-kuok",
            "source_url": "https://kuokfoundation.com/study-awards/",
            "retrieval_status": "success",
            "http_status": 200,
            "extracted_text": "Malaysian students eligible",
            "content_hash": "abc123",
        }
    )
    lines = capture_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["source_id"] == "src-kuok"
    assert record["content_hash"] == "abc123"


def test_crawler_service_crawl_auth_and_validation(monkeypatch):
    # No token configured -> 503 fail closed
    monkeypatch.delenv("BACKEND_INGESTION_TOKEN", raising=False)
    monkeypatch.delenv("INGESTION_API_KEY", raising=False)
    status, data = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "yayasan_khazanah"}).encode(),
        )
    )
    assert status == 503

    # Token configured, invalid header -> 401
    monkeypatch.setenv("INGESTION_API_KEY", "test-secret-token")
    status, data = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "yayasan_khazanah"}).encode(),
            headers={"X-Ingestion-Token": "wrong-token"},
        )
    )
    assert status == 401

    # Disallowed spider -> 400
    status, data = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "evil_spider"}).encode(),
            headers={"X-Ingestion-Token": "test-secret-token"},
        )
    )
    assert status == 400
    assert "not allowed" in data["error"]


def test_crawler_service_dispatches_allowed_spider(monkeypatch):
    monkeypatch.setenv("INGESTION_API_KEY", "test-secret-token")
    monkeypatch.setenv("BACKEND_URL", "https://backend.internal.vercel.local")

    called: dict[str, Any] = {}

    async def fake_run_spider(**kwargs):
        called.update(kwargs)
        return (
            0,
            None,
            [{"source_id": "src-kuok", "url": "https://kuokfoundation.com/study-awards/"}],
        )

    monkeypatch.setattr(crawler_service, "run_spider_subprocess", fake_run_spider)

    status, data = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps(
                {
                    "source_id": "src-kuok",
                    "spider_name": "generic_malaysia",
                    "listing_url": "https://kuokfoundation.com/study-awards/",
                    "portal_key": "kuok_foundation",
                }
            ).encode(),
            headers={"X-Ingestion-Token": "test-secret-token"},
        )
    )
    assert status == 200
    assert data["exit_code"] == 0
    assert len(data["retrievals"]) == 1
    assert called == {
        "source_id": "src-kuok",
        "spider_name": "generic_malaysia",
        "listing_url": "https://kuokfoundation.com/study-awards/",
        "portal_key": "kuok_foundation",
    }
