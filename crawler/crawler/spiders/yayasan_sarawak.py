"""
Yayasan Sarawak scholarship spider.

Starts at the Yayasan Sarawak scholarship listing page, discovers individual
programme detail URLs (English and Bahasa Melayu paths), follows each detail
page, and yields RawScholarshipItem records with any programme-scoped PDF
brochure links preserved.
"""

from __future__ import annotations

from typing import ClassVar
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    canonicalize_http_url,
    clean_portal_title,
    extract_pdf_urls_from_node,
    extract_programme_id_from_url,
)

_TITLE_SUFFIXES = (
    " | Yayasan Sarawak",
    " - Yayasan Sarawak",
    " – Yayasan Sarawak",
)
_PROGRAMME_PATH_KEYWORDS = (
    "scholarship",
    "biasiswa",
    "bursary",
    "loan",
    "pinjaman",
    "tajaan",
    "penajaan",
    "grant",
    "aid",
)
_EXCLUDED_PATH_SEGMENTS = {
    "",
    "en",
    "ms",
    "bm",
    "scholarships",
    "biasiswa",
    "contact",
    "contact-us",
    "about",
    "about-us",
    "news",
    "gallery",
    "login",
    "wp-login.php",
}


class YayasanSarawakSpider(BaseScholarshipSpider):
    """Scrapy spider for Yayasan Sarawak official scholarship programmes."""

    name = "yayasan_sarawak"
    provider_name = "Yayasan Sarawak"
    default_source_id = "src-yayasan-sarawak"
    allowed_domains: ClassVar[list[str]] = [
        "yayasansarawak.org.my",
        "www.yayasansarawak.org.my",
    ]
    start_urls: ClassVar[list[str]] = [
        "https://yayasansarawak.org.my/en/scholarships/",
    ]

    def _extract_programme_urls(self, response) -> list[str]:
        """Collect unique programme detail URLs from the listing page."""
        listing_path = urlparse(response.url).path.rstrip("/")
        seen: set[str] = set()
        unique_urls: list[str] = []

        for href in response.css("a[href]::attr(href)").getall():
            raw_href = href.strip()
            if not raw_href or raw_href.startswith(
                ("#", "mailto:", "tel:", "javascript:")
            ):
                continue
            absolute = urljoin(response.url, raw_href)
            canonical = canonicalize_http_url(absolute, preserve_query=False)
            if not canonical:
                continue
            parsed = urlparse(canonical)
            if parsed.netloc.lower() not in self.allowed_domains:
                continue
            path = parsed.path.rstrip("/")
            if not path or path == listing_path:
                continue
            if path.lower().endswith(".pdf"):
                continue
            segments = [seg.lower() for seg in path.split("/") if seg]
            if not segments or segments[-1] in _EXCLUDED_PATH_SEGMENTS:
                continue
            path_lower = path.lower()
            if not any(kw in path_lower for kw in _PROGRAMME_PATH_KEYWORDS):
                continue
            if canonical not in seen:
                seen.add(canonical)
                unique_urls.append(canonical)
        return unique_urls

    def _clean_programme_title(self, raw_title: str) -> str:
        """Strip boilerplate portal suffixes from the extracted page title."""
        return clean_portal_title(raw_title, suffixes=_TITLE_SUFFIXES)

    def _extract_programme_id(self, url: str) -> str | None:
        """Derive a stable slug identifier from the programme detail URL."""
        return extract_programme_id_from_url(url)

    def parse(self, response):
        """Discover programme detail URLs on the listing page and follow them."""
        detail_urls = self._extract_programme_urls(response)
        if not detail_urls:
            item = self.build_fallback_page_item(
                response, title_suffixes=_TITLE_SUFFIXES
            )
            item["extracted_title"] = self._clean_programme_title(
                item["extracted_title"]
            )
            yield item
            return

        for detail_url in detail_urls:
            yield response.follow(
                detail_url,
                callback=self.parse_programme,
                errback=self.handle_request_error,
            )

    def parse_programme(self, response):
        """Parse a Yayasan Sarawak programme detail page into RawScholarshipItem."""
        raw_title = self.extract_title_from_response(
            response,
            selectors=(
                'meta[property="og:title"]::attr(content)',
                "h1",
                "title",
            ),
        )
        title = self._clean_programme_title(raw_title)
        programme_id = self._extract_programme_id(response.url)
        soup = BeautifulSoup(response.text, "html.parser")
        root = soup.find("main") or soup.body or soup
        pdf_urls = extract_pdf_urls_from_node(root, response.url)
        yield from self.emit_with_pdf_attachments(
            response,
            source_url=response.url,
            title=title,
            programme_id=programme_id,
            raw_html=response.text,
            pdf_urls=pdf_urls,
        )
