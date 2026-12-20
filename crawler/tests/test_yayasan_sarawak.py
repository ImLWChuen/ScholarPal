"""Unit tests for the Yayasan Sarawak scholarship spider."""

from __future__ import annotations

from crawler.spiders.yayasan_sarawak import YayasanSarawakSpider
from scrapy.http import HtmlResponse, Request, Response

LISTING_HTML = """
<html>
  <head><title>Scholarships | Yayasan Sarawak</title></head>
  <body>
    <main>
      <a href="/en/scholarships/tunku-abdul-rahman-sarawak-scholarship/">Tunku Abdul Rahman Sarawak Scholarship</a>
      <a href="/biasiswa/biasiswa-pinjaman-pendidikan-sarawak/">Biasiswa Pinjaman Pendidikan Sarawak</a>
      <a href="/en/contact-us/">Contact Us</a>
      <a href="https://example.org/scholarship/external">External</a>
    </main>
  </body>
</html>
"""

DETAIL_HTML = """
<html>
  <head>
    <title>Tunku Abdul Rahman Sarawak Scholarship | Yayasan Sarawak</title>
  </head>
  <body>
    <main>
      <h1>Tunku Abdul Rahman Sarawak Scholarship</h1>
      <p>Open to Sarawakian undergraduate students pursuing full-time degrees.</p>
      <a href="/docs/tar-scholarship-guide.pdf">Download Guidelines (PDF)</a>
    </main>
  </body>
</html>
"""


def test_yayasan_sarawak_discovers_only_internal_programme_urls() -> None:
    spider = YayasanSarawakSpider()
    response = HtmlResponse(
        url="https://yayasansarawak.org.my/en/scholarships/",
        body=LISTING_HTML.encode("utf-8"),
    )
    urls = spider._extract_programme_urls(response)
    assert urls == [
        "https://yayasansarawak.org.my/en/scholarships/tunku-abdul-rahman-sarawak-scholarship/",
        "https://yayasansarawak.org.my/biasiswa/biasiswa-pinjaman-pendidikan-sarawak/",
    ]


def test_yayasan_sarawak_parses_programme_detail_and_cleans_title() -> None:
    spider = YayasanSarawakSpider()
    response = HtmlResponse(
        url="https://yayasansarawak.org.my/en/scholarships/tunku-abdul-rahman-sarawak-scholarship/",
        body=DETAIL_HTML.encode("utf-8"),
    )
    outputs = list(spider.parse_programme(response))
    assert len(outputs) == 1
    pdf_req = outputs[0]
    assert isinstance(pdf_req, Request)
    assert pdf_req.url == "https://yayasansarawak.org.my/docs/tar-scholarship-guide.pdf"
    items = list(
        spider._parse_secondary_source(
            Response(url=pdf_req.url, status=200, body=b"%PDF-1.4", request=pdf_req),
            **pdf_req.cb_kwargs,
        )
    )
    assert len(items) == 1
    first = items[0]
    assert first["extracted_title"] == "Tunku Abdul Rahman Sarawak Scholarship"
    assert first["provider_name"] == "Yayasan Sarawak"
    assert first["source_id"] == "src-yayasan-sarawak"
    assert first["programme_id"] == "tunku-abdul-rahman-sarawak-scholarship"
