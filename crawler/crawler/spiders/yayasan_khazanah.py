"""
Yayasan Khazanah scholarship spider.

Starts at the programme listing page, discovers individual programme detail URLs
(from static anchor links and embedded XTOPIA CMS programme JSON), follows each
detail page, and yields RawScholarshipItem records.
"""

from __future__ import annotations

import re
from typing import ClassVar
from urllib.parse import urljoin, urlparse

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    canonicalize_http_url,
    clean_portal_title,
    extract_programme_id_from_url,
)

_XTOPIA_PROGRAMME_URL_RE = re.compile(
    r"https://www\.yayasankhazanah\.com\.my/scholarship-programmes/([A-Za-z0-9%\-_]+)"
)
_TITLE_SUFFIXES = (
    " - Scholarship Programmes | Yayasan Khazanah",
    " - Scholarship Programmes",
    " | Yayasan Khazanah",
)


class YayasanKhazanahSpider(BaseScholarshipSpider):
    """Scrapy spider for Yayasan Khazanah official scholarship programmes."""

    name = "yayasan_khazanah"
    provider_name = "Yayasan Khazanah"
    default_source_id = "src-yayasan-khazanah"
    allowed_domains: ClassVar[list[str]] = [
        "www.yayasankhazanah.com.my",
        "yayasankhazanah.com.my",
    ]
    start_urls: ClassVar[list[str]] = ["https://www.yayasankhazanah.com.my/scholarship-programmes"]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._known_programme_urls: set[str] = set()

    def _extract_programme_urls(self, response) -> list[str]:
        """Collect unique programme detail URLs from CSS links and XTOPIA JSON."""
        listing_path = urlparse(response.url).path.rstrip("/")
        candidates: list[str] = []

        # 1. Standard anchor links in HTML (covers static HTML and test fixtures)
        for href in response.css('a[href*="/scholarship-programmes/"]::attr(href)').getall():
            candidates.append(urljoin(response.url, href.strip()))

        # 2. XTOPIA CMS embeds full card data as JSON inside <script> tags
        for match in _XTOPIA_PROGRAMME_URL_RE.finditer(response.text):
            candidates.append(match.group(0))

        seen: set[str] = set()
        unique_urls: list[str] = []
        for url in candidates:
            canonical = canonicalize_http_url(url, preserve_query=False)
            if not canonical:
                continue
            normalized_path = urlparse(canonical).path.rstrip("/")
            if not normalized_path or normalized_path == listing_path:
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
        self._known_programme_urls.update(detail_urls)
        for detail_url in detail_urls:
            yield response.follow(
                detail_url,
                callback=self.parse_programme,
                errback=self.handle_request_error,
            )

    def parse_programme(self, response):
        """Parse a Yayasan Khazanah programme detail page and harvest linked FAQ/T&C/PDFs."""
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
        secondary_html, pdf_urls = self.discover_secondary_sources_from_response(
            response,
            excluded_urls=self._known_programme_urls,
        )
        yield from self.emit_with_secondary_sources(
            response,
            source_url=response.url,
            title=title,
            programme_id=programme_id,
            raw_html=response.text,
            secondary_html_sources=secondary_html,
            pdf_urls=pdf_urls,
        )
