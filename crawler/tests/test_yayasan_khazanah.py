"""Unit tests for the Yayasan Khazanah spider and cleaning fixture."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

import httpx
from crawler.pipelines import BackendSyncPipeline, ContentCleaningPipeline, compute_content_hash
from crawler.spiders.yayasan_khazanah import YayasanKhazanahSpider
from scrapy.http import HtmlResponse, Request
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
LISTING_URL = "https://www.yayasankhazanah.com.my/scholarship-programmes"
GLOBAL_DETAIL_URL = (
    "https://www.yayasankhazanah.com.my/scholarship-programmes/"
    "khazanah-global-scholarship-programme"
)


def _html_response(url: str, body: str, status: int = 200) -> HtmlResponse:
    return HtmlResponse(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        encoding="utf-8",
        request=Request(url=url),
    )


def test_extract_programme_urls_combines_links_and_xtopia_json():
    spider = YayasanKhazanahSpider()
    listing_html = (
        """
    <html>
      <body>
        <a href="/scholarship-programmes">Self</a>
        <a href="/scholarship-programmes/khazanah-global-scholarship-programme">Global</a>
        <a href=\""""
        + GLOBAL_DETAIL_URL
        + """/">Global Dup</a>
        <script>
          window.__DATA = [
            {"url": "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-watan-scholarship-programme"},
            {"url": "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-lestari-scholarship-programme"}
          ];
        </script>
      </body>
    </html>
    """
    )
    requests = list(spider.parse(_html_response(LISTING_URL, listing_html)))
    urls = [req.url for req in requests]

    assert urls == [
        GLOBAL_DETAIL_URL,
        "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-watan-scholarship-programme",
        "https://www.yayasankhazanah.com.my/scholarship-programmes/khazanah-lestari-scholarship-programme",
    ]


def test_parse_programme_and_clean_fixture():
    spider = YayasanKhazanahSpider()
    fixture_html = (FIXTURES_DIR / "yayasan_khazanah_global.html").read_text(encoding="utf-8")
    expected_cleaned = (FIXTURES_DIR / "yayasan_khazanah_global_cleaned.txt").read_text(
        encoding="utf-8"
    )

    items = list(spider.parse_programme(_html_response(GLOBAL_DETAIL_URL, fixture_html)))
    assert len(items) == 1

    item = items[0]
    assert item["source_url"] == GLOBAL_DETAIL_URL
    assert item["provider_name"] == "Yayasan Khazanah"
    assert item["programme_id"] == "khazanah-global-scholarship-programme"
    assert item["extracted_title"] == "Khazanah Global Scholarship Programme"
    assert item["http_status"] == 200
    assert item["freshness"] == "fresh"
    assert item["raw_html"] == fixture_html
    assert datetime.fromisoformat(item["crawled_at"]).tzinfo is not None

    cleaned_item = ContentCleaningPipeline().process_item(item)
    assert cleaned_item["extracted_text"] == expected_cleaned
    assert cleaned_item["content_hash"] is not None
    assert "CGPA 3.50 / 4.00" in cleaned_item["extracted_text"]
    assert "minimum CGPA of 3.50" in cleaned_item["extracted_text"]
    assert "Application Cycle" in cleaned_item["extracted_text"]
    assert "Privacy Policy" not in cleaned_item["extracted_text"]


def test_cleaning_preserves_table_and_list_associations():
    html = """
    <html>
      <body>
        <nav><a href="/home">Home</a><a href="/about">About</a></nav>
        <main>
          <h1>Yayasan Khazanah Watan Scholarship</h1>
          <h2>Eligibility Requirements</h2>
          <table>
            <tr><th>Condition</th><th>Value</th></tr>
            <tr><td>Minimum CGPA</td><td>3.50</td></tr>
            <tr><td>Citizenship</td><td>Malaysian</td></tr>
          </table>
          <ul>
            <li>Certified true copy of MyKad</li>
            <li>Official academic transcript</li>
          </ul>
        </main>
        <footer>Copyright 2026</footer>
      </body>
    </html>
    """
    item = next(
        YayasanKhazanahSpider().parse_programme(
            _html_response(
                "https://www.yayasankhazanah.com.my/scholarship-programmes/watan",
                html,
            )
        )
    )
    cleaned = ContentCleaningPipeline().process_item(item)
    text = cleaned["extracted_text"]

    assert cleaned["retrieval_status"] == "success"
    assert "| Minimum CGPA | 3.50 |" in text
    assert "Certified true copy of MyKad" in text
    assert "Copyright 2026" not in text


def test_cleaning_treats_empty_and_menu_only_pages_as_parsing_failures():
    spider = YayasanKhazanahSpider(source_id="src-yayasan-khazanah")
    cleaner = ContentCleaningPipeline()

    empty_item = next(spider.parse_programme(_html_response(GLOBAL_DETAIL_URL, "   ")))
    cleaned_empty = cleaner.process_item(empty_item)
    assert cleaned_empty["retrieval_status"] == "failed"
    assert cleaned_empty["freshness"] == "uncertain"
    assert cleaned_empty["extracted_text"] == ""
    assert "Parsing failed" in cleaned_empty["error"]

    menu_only_html = """
    <html>
      <body>
        <header id="main-header">
          <nav>
            <a href="/">Home</a>
            <a href="/about">About Us</a>
            <a href="/contact">Contact</a>
          </nav>
        </header>
        <footer>Privacy Policy</footer>
      </body>
    </html>
    """
    menu_item = next(spider.parse_programme(_html_response(GLOBAL_DETAIL_URL, menu_only_html)))
    cleaned_menu = cleaner.process_item(menu_item)
    assert cleaned_menu["retrieval_status"] == "failed"
    assert cleaned_menu["freshness"] == "uncertain"
    assert cleaned_menu["extracted_text"] == ""
    assert "Parsing failed" in cleaned_menu["error"]


def test_handle_request_error_captures_timeout_and_http_errors():
    spider = YayasanKhazanahSpider(source_id="src-yayasan-khazanah")

    timeout_failure = Failure(TimeoutError("Request timed out after 15s"))
    timeout_failure.request = Request(url=GLOBAL_DETAIL_URL)
    timeout_items = list(spider.handle_request_error(timeout_failure))
    assert len(timeout_items) == 1
    assert timeout_items[0]["source_id"] == "src-yayasan-khazanah"
    assert timeout_items[0]["source_url"] == GLOBAL_DETAIL_URL
    assert timeout_items[0]["retrieval_status"] == "failed"
    assert timeout_items[0]["freshness"] == "uncertain"
    assert timeout_items[0]["http_status"] is None
    assert "TimeoutError" in timeout_items[0]["error"]

    err_response = HtmlResponse(url=GLOBAL_DETAIL_URL, status=503, body=b"Service Unavailable")
    http_failure = Failure(HttpError(err_response, "Ignoring non-200 response"))
    http_failure.request = Request(url=GLOBAL_DETAIL_URL)
    http_items = list(spider.handle_request_error(http_failure))
    assert len(http_items) == 1
    assert http_items[0]["http_status"] == 503
    assert http_items[0]["retrieval_status"] == "failed"
    assert "503" in http_items[0]["error"]


def test_cleaning_and_backend_sync_pipeline_posts_success_and_failure():
    spider = YayasanKhazanahSpider(source_id="src-yayasan-khazanah")
    fixture_html = (FIXTURES_DIR / "yayasan_khazanah_global.html").read_text(encoding="utf-8")
    success_item = next(spider.parse_programme(_html_response(GLOBAL_DETAIL_URL, fixture_html)))
    failed_item = spider.build_failed_item(
        url=GLOBAL_DETAIL_URL,
        error="TimeoutError: simulated timeout",
        http_status=None,
    )

    recorded_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"id": "ret-1"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cleaner = ContentCleaningPipeline()
    syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=client,
    )

    syncer.process_item(cleaner.process_item(success_item))
    cleaned_failed = cleaner.process_item(failed_item)
    assert cleaned_failed["extracted_text"] == ""
    syncer.process_item(cleaned_failed)

    assert len(recorded_payloads) == 2
    assert recorded_payloads[0]["source_id"] == "src-yayasan-khazanah"
    assert recorded_payloads[0]["url"] == GLOBAL_DETAIL_URL
    assert recorded_payloads[0]["status"] == "success"
    assert recorded_payloads[0]["http_status_code"] == 200
    assert recorded_payloads[0]["content_hash"]
    assert "CGPA 3.50 / 4.00" in str(recorded_payloads[0]["cleaned_snapshot"])
    assert recorded_payloads[1]["status"] == "failed"
    assert recorded_payloads[1]["error"] == "TimeoutError: simulated timeout"
    assert recorded_payloads[1]["http_status_code"] is None
    assert "cleaned_snapshot" not in recorded_payloads[1]


class _DummyStats:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def inc_value(self, key: str, count: int = 1) -> None:
        self.values[key] = int(self.values.get(key, 0)) + count

    def set_value(self, key: str, value: object) -> None:
        self.values[key] = value


class _DummyCrawler:
    def __init__(self) -> None:
        self.stats = _DummyStats()


def test_backend_sync_pipeline_sends_token_idempotency_and_replays_spool(tmp_path: Path):
    spider = YayasanKhazanahSpider(source_id="src-yayasan-khazanah")
    fixture_html = (FIXTURES_DIR / "yayasan_khazanah_global.html").read_text(encoding="utf-8")
    raw_item = next(spider.parse_programme(_html_response(GLOBAL_DETAIL_URL, fixture_html)))
    cleaned = ContentCleaningPipeline().process_item(raw_item)
    assert cleaned["content_hash"] == compute_content_hash(cleaned["extracted_text"])

    captured_headers: list[str | None] = []
    captured_payloads: list[dict[str, object]] = []
    should_fail = True

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(request.headers.get("X-Ingestion-Token"))
        if should_fail:
            return httpx.Response(503, json={"detail": "temporarily unavailable"})
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"id": "ret-spooled"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    crawler = _DummyCrawler()
    spool_file = tmp_path / "sync_spool.jsonl"
    syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=client,
        ingestion_token="secret-sync-token",
        spool_path=spool_file,
        max_retries=1,
        retry_backoff_seconds=0.0,
        crawler=crawler,
    )

    syncer.process_item(cleaned)
    syncer.close_spider()
    assert len(captured_headers) == 2
    assert all(hdr == "secret-sync-token" for hdr in captured_headers)
    assert syncer.failed_deliveries == 1
    assert crawler.stats.values["finish_reason_error"] is True
    assert spool_file.exists()

    # Backend recovers; open_spider replays spooled payload idempotently and clears spool
    should_fail = False
    replay_syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=client,
        ingestion_token="secret-sync-token",
        spool_path=spool_file,
        max_retries=0,
        retry_backoff_seconds=0.0,
        crawler=_DummyCrawler(),
    )
    replay_syncer.open_spider()
    assert not spool_file.exists()
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["title"] == "Khazanah Global Scholarship Programme"
    assert captured_payloads[0]["programme_key"] == "khazanah-global-scholarship-programme"
    assert len(str(captured_payloads[0]["idempotency_key"])) == 64


def test_base_spider_start_helpers_yield_requests_with_errback():
    spider = YayasanKhazanahSpider(source_id="src-yayasan-khazanah")
    sync_reqs = list(spider._iter_initial_requests())
    assert len(sync_reqs) == 1
    assert sync_reqs[0].url == spider.start_urls[0]
    assert sync_reqs[0].errback == spider.handle_request_error

    async def collect_start():
        return [req async for req in spider.start()]

    async_reqs = asyncio.run(collect_start())
    assert [req.url for req in async_reqs] == spider.start_urls


def test_backend_sync_pipeline_does_not_spool_409_and_skips_non_retryable_on_replay(
    tmp_path: Path,
):
    spider = YayasanKhazanahSpider(source_id="src-yayasan-khazanah")
    fixture_html = (FIXTURES_DIR / "yayasan_khazanah_global.html").read_text(encoding="utf-8")
    raw_item = next(spider.parse_programme(_html_response(GLOBAL_DETAIL_URL, fixture_html)))
    cleaned = ContentCleaningPipeline().process_item(raw_item)

    # 1. Live 409 Conflict is treated as non-retryable and never spooled.
    def conflict_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": "ambiguous scholarship match"})

    spool_file = tmp_path / "sync_spool.jsonl"
    live_syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=httpx.Client(transport=httpx.MockTransport(conflict_handler)),
        spool_path=spool_file,
        max_retries=2,
        retry_backoff_seconds=0.0,
        crawler=_DummyCrawler(),
    )
    live_syncer.process_item(cleaned)
    assert live_syncer.failed_deliveries == 1
    assert not spool_file.exists()

    # 2. Spool replay drops a 409 record and continues to replay subsequent valid records.
    conflict_rec = {
        "source_id": "src-1",
        "url": "https://example.test/conflict",
        "status": "success",
    }
    valid_rec = {
        "source_id": "src-1",
        "url": "https://example.test/valid",
        "status": "success",
    }
    spool_file.write_text(
        json.dumps(conflict_rec) + "\n" + json.dumps(valid_rec) + "\n",
        encoding="utf-8",
    )
    seen_urls: list[str] = []

    def mixed_replay_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_urls.append(body["url"])
        if body["url"].endswith("/conflict"):
            return httpx.Response(409, json={"detail": "ambiguous"})
        return httpx.Response(201, json={"id": "ret-ok"})

    replay_syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=httpx.Client(transport=httpx.MockTransport(mixed_replay_handler)),
        spool_path=spool_file,
        max_retries=0,
        retry_backoff_seconds=0.0,
        crawler=_DummyCrawler(),
    )
    replayed, remaining = replay_syncer.replay_spool()
    assert replayed == 1
    assert remaining == 0
    assert replay_syncer.failed_deliveries == 1
    assert seen_urls == ["https://example.test/conflict", "https://example.test/valid"]
    assert not spool_file.exists()

    # 3. Spool replay halts and retains records on 401 auth errors to avoid mass dropping.
    spool_file.write_text(
        json.dumps(conflict_rec) + "\n" + json.dumps(valid_rec) + "\n",
        encoding="utf-8",
    )

    def auth_error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "missing token"})

    auth_syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=httpx.Client(transport=httpx.MockTransport(auth_error_handler)),
        spool_path=spool_file,
        max_retries=0,
        retry_backoff_seconds=0.0,
        crawler=_DummyCrawler(),
    )
    auth_replayed, auth_remaining = auth_syncer.replay_spool()
    assert auth_replayed == 0
    assert auth_remaining == 2
    assert auth_syncer.failed_deliveries == 1
    assert spool_file.exists()
