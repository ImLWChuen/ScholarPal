"""Unit tests for the Yayasan Khazanah spider and cleaning fixture."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from crawler.pipelines import ContentCleaningPipeline
from crawler.spiders.yayasan_khazanah import YayasanKhazanahSpider
from scrapy.http import HtmlResponse, Request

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
