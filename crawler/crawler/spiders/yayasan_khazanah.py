"""
Yayasan Khazanah scholarship spider.

Starts at the programme listing page, discovers individual programme detail URLs
(from static anchor links and embedded XTOPIA CMS programme JSON), follows each
detail page, and yields RawScholarshipItem records.
"""

from __future__ import annotations

import re
from typing import ClassVar
from urllib.parse import unquote, urljoin, urlparse

from crawler.spiders.base_spider import BaseScholarshipSpider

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
            parsed = urlparse(url)
            normalized_path = parsed.path.rstrip("/")
            if not normalized_path or normalized_path == listing_path:
                continue
            canonical = f"{parsed.scheme}://{parsed.netloc}{normalized_path}"
            if canonical not in seen:
                seen.add(canonical)
                unique_urls.append(canonical)
        return unique_urls

    def _clean_programme_title(self, raw_title: str) -> str:
        """Strip boilerplate portal suffixes from the extracted page title."""
        cleaned = " ".join(raw_title.split())
        for suffix in _TITLE_SUFFIXES:
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].strip()
        return cleaned

    def _extract_programme_id(self, url: str) -> str | None:
        """Derive a stable slug identifier from the programme detail URL."""
        path = urlparse(url).path.strip("/")
        if not path:
            return None
        slug = unquote(path.rsplit("/", 1)[-1]).strip().lower()
        return slug or None

    def parse(self, response):
        """Discover programme detail URLs on the listing page and follow them."""
        for detail_url in self._extract_programme_urls(response):
            yield response.follow(
                detail_url,
                callback=self.parse_programme,
                errback=self.handle_request_error,
            )

    def parse_programme(self, response):
        """Parse a Yayasan Khazanah programme detail page into RawScholarshipItem."""
        raw_title = (
            response.css('meta[property="og:title"]::attr(content)').get()
            or response.css("h1::text").get()
            or response.css("title::text").get(default="")
        )
        title = self._clean_programme_title(raw_title)
        programme_id = self._extract_programme_id(response.url)
        yield self.build_raw_item(
            response,
            title=title,
            programme_id=programme_id,
        )
