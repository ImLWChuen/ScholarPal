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
) -> tuple[int, dict[str, str], bytes]:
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
    resp_headers = {
        k.decode("latin1").lower(): v.decode("latin1") for k, v in start.get("headers", [])
    }
    payload_bytes = b"".join(
        m.get("body", b"") for m in messages if m["type"] == "http.response.body"
    )
    return int(start["status"]), resp_headers, payload_bytes


def test_resolve_backend_ingestion_url_priority(monkeypatch):
    monkeypatch.delenv("BACKEND_INGESTION_URL", raising=False)
    monkeypatch.delenv("BACKEND_URL", raising=False)

    assert resolve_backend_ingestion_url() is None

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

    monkeypatch.setenv("BACKEND_INGESTION_URL", "http://localhost:9000/api/v1/ingestion/retrievals")
    assert resolve_backend_ingestion_url() == "http://localhost:9000/api/v1/ingestion/retrievals"

    assert (
        resolve_backend_ingestion_url("https://custom.example/ingest")
        == "https://custom.example/ingest"
    )


def test_crawler_service_health_reports_ok():
    status, _headers, raw = asyncio.run(_call_asgi("GET", "/health"))
    assert status == 200
    assert json.loads(raw.decode("utf-8")) == {"status": "ok", "service": "crawler"}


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


def test_crawler_service_crawl_auth_including_non_ascii_and_validation(monkeypatch):
    # No token configured -> 503 fail closed
    monkeypatch.delenv("BACKEND_INGESTION_TOKEN", raising=False)
    monkeypatch.delenv("INGESTION_API_KEY", raising=False)
    status, _h, _raw = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "yayasan_khazanah"}).encode(),
        )
    )
    assert status == 503

    # Token configured, invalid ASCII header -> 401
    monkeypatch.setenv("INGESTION_API_KEY", "test-secret-token")
    status, _h, _raw = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "yayasan_khazanah"}).encode(),
            headers={"X-Ingestion-Token": "wrong-token"},
        )
    )
    assert status == 401

    # Non-ASCII token (latin1 header value 'tokén') -> 401 (never TypeError)
    status, _h, _raw = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "yayasan_khazanah"}).encode(),
            headers={"X-Ingestion-Token": "tok\xe9n"},
        )
    )
    assert status == 401

    # Disallowed spider -> 400
    status, _h, raw = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "evil_spider"}).encode(),
            headers={"X-Ingestion-Token": "test-secret-token"},
        )
    )
    assert status == 400
    assert "not allowed" in json.loads(raw.decode("utf-8"))["error"]

    # Production environment rejects dev placeholder / weak INGESTION_API_KEY with 503
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("INGESTION_API_KEY", "dev-internal-ingestion-key")
    status, _h, raw = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps({"source_id": "s1", "spider_name": "yayasan_khazanah"}).encode(),
            headers={"X-Ingestion-Token": "dev-internal-ingestion-key"},
        )
    )
    assert status == 503
    assert "strong production secret" in json.loads(raw.decode("utf-8"))["error"]


def test_crawler_service_streams_ndjson_events_incrementally(monkeypatch):
    monkeypatch.setenv("INGESTION_API_KEY", "test-secret-token")

    called: dict[str, Any] = {}

    async def fake_stream_events(**kwargs):
        called.update(kwargs)
        yield {
            "type": "retrieval",
            "payload": {
                "source_id": "src-kuok",
                "url": "https://kuokfoundation.com/study-awards/",
            },
        }
        yield {"type": "done", "exit_code": 0, "error": None}

    monkeypatch.setattr(crawler_service, "stream_spider_events", fake_stream_events)

    status, headers, raw = asyncio.run(
        _call_asgi(
            "POST",
            "/crawl",
            body=json.dumps(
                {
                    "source_id": "src-kuok",
                    "spider_name": "generic_malaysia",
                    "listing_url": "https://kuokfoundation.com/study-awards/",
                    "portal_key": "kuok_foundation",
                    "max_runtime_seconds": 180,
                }
            ).encode(),
            headers={"X-Ingestion-Token": "test-secret-token"},
        )
    )
    assert status == 200
    assert headers["content-type"] == "application/x-ndjson"
    events = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    assert events[0]["type"] == "retrieval"
    assert events[1]["type"] == "done"
    assert events[1]["exit_code"] == 0
    assert called == {
        "source_id": "src-kuok",
        "spider_name": "generic_malaysia",
        "listing_url": "https://kuokfoundation.com/study-awards/",
        "portal_key": "kuok_foundation",
        "max_runtime_seconds": 180,
    }


def test_build_scrapy_cmd_includes_closespider_timeout():
    cmd = crawler_service._build_scrapy_cmd(
        source_id="src-kuok",
        spider_name="generic_malaysia",
        portal_key="kuok_foundation",
        max_runtime_seconds=200,
    )
    assert "CLOSESPIDER_TIMEOUT=200" in cmd


def test_stream_spider_events_kills_and_reaps_child_before_unlink(monkeypatch):
    killed = False
    waited = False

    class _FakeProc:
        returncode = None
        stdout = None
        stderr = None

        def kill(self):
            nonlocal killed
            killed = True
            self.returncode = -9

        async def wait(self):
            nonlocal waited
            if not killed:
                await asyncio.sleep(10)
            waited = True
            return self.returncode

    async def fake_exec(*args, **kwargs):
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    async def run_and_cancel():
        gen = crawler_service.stream_spider_events(
            source_id="src-yk",
            spider_name="yayasan_khazanah",
        )
        task = asyncio.create_task(gen.__anext__())
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await gen.aclose()

    asyncio.run(run_and_cancel())
    assert killed is True
    assert waited is True
