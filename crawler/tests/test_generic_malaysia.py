"""Unit tests for GenericMalaysiaPortalSpider, portal_registry.yaml, and zero-item telemetry."""

from __future__ import annotations

import json

import httpx
import pytest
from crawler.pipelines import BackendSyncPipeline
from crawler.spiders.generic_malaysia import (
    GenericMalaysiaPortalSpider,
    load_portal_registry,
)
from crawler.spiders.yayasan_sarawak import YayasanSarawakSpider
from scrapy.http import HtmlResponse, Request


def _html_response(url: str, body: str, status: int = 200) -> HtmlResponse:
    return HtmlResponse(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        encoding="utf-8",
        request=Request(url=url),
    )


def test_portal_registry_loads_six_malaysia_portals():
    registry = load_portal_registry()
    expected = {
        "kuok_foundation",
        "penang_future_foundation",
        "ytar",
        "yayasan_gamuda",
        "huazong_education_fund",
        "sin_chew_edu_fund",
    }
    assert expected <= set(registry)
    assert registry["sin_chew_edu_fund"]["is_active"] is False
    assert registry["kuok_foundation"]["is_active"] is True


def test_generic_spider_requires_valid_portal_key():
    with pytest.raises(ValueError, match="portal_key"):
        GenericMalaysiaPortalSpider()
    with pytest.raises(ValueError, match="Unknown portal_key"):
        GenericMalaysiaPortalSpider(portal_key="nonexistent")


def test_generic_spider_hub_and_details_filters_and_harvests_secondary_sources():
    spider = GenericMalaysiaPortalSpider(portal_key="huazong_education_fund")
    hub_html = """
    <html><body><main>
      <h1>基金申请</h1>
      <a href="/educationfund">华总教育基金</a>
      <a href="/culturalfund">华总文化基金</a>
    </main></body></html>
    """
    reqs = list(spider.parse(_html_response("https://www.dama-huazong.com/fund", hub_html)))
    assert len(reqs) == 1
    assert isinstance(reqs[0], Request)
    assert reqs[0].url == "https://www.dama-huazong.com/educationfund"

    detail_html = """
    <html><head><title>华总教育基金 | 华总 Huazong</title></head>
    <body><main>
      <h1>华总教育基金</h1>
      <p>马来西亚公民，年龄不超过25岁。</p>
      <a href="/faq">常见问题 FAQ</a>
    </main></body></html>
    """
    out = list(
        spider.parse_programme(
            _html_response("https://www.dama-huazong.com/educationfund", detail_html)
        )
    )
    assert len(out) == 1
    assert isinstance(out[0], Request)
    assert out[0].url == "https://www.dama-huazong.com/faq"


def test_generic_spider_single_page_merges_secondary_seed_urls():
    spider = GenericMalaysiaPortalSpider(portal_key="penang_future_foundation")
    html = """
    <html><head><title>PFF 2026 Scholarship – Penang Future Foundation</title></head>
    <body><main>
      <h1>PFF 2026 Scholarship &amp; Eligibility</h1>
      <p>Penang Scholar and Mutiara Scholar for Malaysian citizens.</p>
    </main></body></html>
    """
    out = list(
        spider.parse(
            _html_response("https://penangfuturefoundation.my/scholarship-eligibility/", html)
        )
    )
    assert len(out) == 1
    assert isinstance(out[0], Request)
    assert out[0].url == "https://penangfuturefoundation.my/faq"


def test_yayasan_sarawak_parses_inline_biasiswa_sections():
    spider = YayasanSarawakSpider()
    assert spider.start_urls == ["https://yayasansarawak.org.my/en/biasiswa/"]
    html = """
    <html><body><main>
      <h1>Scholarship</h1>
      <div>
        <h2>Sarawak Foundation Tun Taib Scholarship (BYSTT)</h2>
        <p>Full scholarship for high-achieving Sarawakian students pursuing STEM degrees.</p>
        <a href="/wp-content/uploads/bystt-form.pdf">Download Form</a>
      </div>
      <div>
        <h2>BP40 Bursary</h2>
        <p>Financial assistance bursary for B40 Sarawakian students at local institutions.</p>
      </div>
    </main></body></html>
    """
    outputs = list(spider.parse(_html_response("https://yayasansarawak.org.my/en/biasiswa/", html)))
    assert len(outputs) == 2
    assert isinstance(outputs[0], Request)
    assert outputs[0].url == "https://yayasansarawak.org.my/wp-content/uploads/bystt-form.pdf"
    assert outputs[1]["programme_id"] == "bp40-bursary"


def test_backend_sync_pipeline_emits_failed_telemetry_on_zero_items():
    posted: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"id": "ret-zero"})

    spider = GenericMalaysiaPortalSpider(portal_key="ytar")

    class _DummyStats:
        def set_value(self, _k, _v):
            pass

    class _DummyCrawler:
        def __init__(self, sp):
            self.spider = sp
            self.stats = _DummyStats()

    syncer = BackendSyncPipeline(
        ingestion_url="http://testserver/api/v1/ingestion/retrievals",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        crawler=_DummyCrawler(spider),
    )
    # Scrapy 2.14+ calls close_spider() without an explicit spider argument
    syncer.close_spider()
    assert len(posted) == 1
    assert posted[0]["source_id"] == "src-ytar"
    assert posted[0]["status"] == "failed"
    assert "0 yielded scholarship items" in str(posted[0]["error"])
