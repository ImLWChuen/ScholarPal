"""
JPA Penajaan (eSila) scholarship spider.

Starts at the JPA portal hub (`https://penajaan.jpa.gov.my`), follows student and
in-service programme hubs and standard query pagination (`?start=`, `?page=`),
crawls each programme detail page, and fetches linked PDF circulars/instructions
while keeping failed or unreadable PDFs flagged rather than dropping the programme.
"""

from __future__ import annotations

from typing import ClassVar
from urllib.parse import parse_qs, urljoin, urlparse

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    canonicalize_http_url,
    clean_portal_title,
    collect_unique_pdf_urls,
    extract_programme_id_from_url,
)

_PROGRAMME_DETAIL_PREFIXES = (
    "/info-penajaan/latihan-sebelum-perkhidmatan/program-pelajar/",
    "/info-penajaan/latihan-dalam-perkhidmatan-ldp/program-penjawat-awam/",
)
_HUB_PATHS = frozenset(
    {
        "/program-pelajar.html",
        "/info-penajaan/latihan-sebelum-perkhidmatan/program-pelajar.html",
        "/program-penjawat-awam.html",
        "/info-penajaan/latihan-dalam-perkhidmatan-ldp/program-penjawat-awam.html",
    }
)
_PAGINATION_QUERY_KEYS = frozenset({"start", "page", "limitstart"})
_TITLE_PREFIXES = ("Penajaan JPA - ", "Penajaan JPA | ")
_TITLE_SUFFIXES = (" - Penajaan JPA", " | Penajaan JPA")


class JpaSpider(BaseScholarshipSpider):
    """Scrapy spider for Jabatan Perkhidmatan Awam (JPA Penajaan) scholarships."""

    name = "jpa"
    provider_name = "JPA Penajaan (eSila)"
    default_source_id = "src-jpa-penajaan"
    allowed_domains: ClassVar[list[str]] = [
        "penajaan.jpa.gov.my",
        "docs.jpa.gov.my",
    ]
    start_urls: ClassVar[list[str]] = ["https://penajaan.jpa.gov.my"]

    def __init__(
        self,
        *args,
        source_id: str | None = None,
        listing_url: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, source_id=source_id, listing_url=listing_url, **kwargs)
        self._seen_hub_urls: set[str] = set()
        self._seen_programme_urls: set[str] = set()

    def _clean_programme_title(self, raw_title: str) -> str:
        return clean_portal_title(raw_title, prefixes=_TITLE_PREFIXES, suffixes=_TITLE_SUFFIXES)

    def _extract_links(self, response) -> tuple[list[str], list[str]]:
        """Discover unseen hub/pagination URLs and programme detail URLs from a JPA page."""
        hub_urls: list[str] = []
        programme_urls: list[str] = []

        current_canonical = canonicalize_http_url(response.url, preserve_query=True)
        if current_canonical:
            self._seen_hub_urls.add(current_canonical)

        pagination_hrefs = set(
            response.css(
                "ul.pagination a[href]::attr(href), "
                "ul.uk-pagination a[href]::attr(href), "
                ".pagination a[href]::attr(href), "
                'a[rel="next"]::attr(href)'
            ).getall()
        )

        for raw_href in response.css("a[href]::attr(href)").getall():
            href = raw_href.strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            absolute_url = urljoin(response.url, href)
            parsed = urlparse(absolute_url)
            if parsed.netloc not in {"penajaan.jpa.gov.my"}:
                continue

            lower_path = parsed.path.lower()
            if lower_path.endswith(".pdf"):
                continue

            normalized_path = parsed.path.rstrip("/")
            if normalized_path.lower().endswith("-menu.html"):
                continue
            if normalized_path.startswith(_PROGRAMME_DETAIL_PREFIXES) and (
                normalized_path not in _HUB_PATHS
            ):
                detail_url = canonicalize_http_url(absolute_url, preserve_query=False)
                if detail_url and detail_url not in self._seen_programme_urls:
                    self._seen_programme_urls.add(detail_url)
                    programme_urls.append(detail_url)
                continue

            query_keys = set(parse_qs(parsed.query).keys())
            is_pagination = (
                bool(query_keys & _PAGINATION_QUERY_KEYS) or raw_href in pagination_hrefs
            )
            is_hub = normalized_path in _HUB_PATHS or is_pagination
            if not is_hub:
                continue

            hub_url = canonicalize_http_url(absolute_url, preserve_query=is_pagination)
            if hub_url and hub_url not in self._seen_hub_urls:
                self._seen_hub_urls.add(hub_url)
                hub_urls.append(hub_url)

        return hub_urls, programme_urls

    def _extract_pdf_urls(self, response) -> list[str]:
        """Extract unique PDF attachment URLs scoped strictly to programme content."""
        main_containers = response.css("#tm-main, main, article")
        if main_containers:
            hrefs = main_containers.css("a[href]::attr(href)").getall()
        else:
            hrefs = response.xpath(
                "//body//a[@href and not("
                "ancestor::header or ancestor::nav or ancestor::footer "
                "or ancestor::*[contains(concat(' ', normalize-space(@class), ' '), "
                "' tm-header ')] "
                "or ancestor::*[contains(concat(' ', normalize-space(@class), ' '), "
                "' tm-header-mobile ')]"
                ")]/@href"
            ).getall()

        return collect_unique_pdf_urls(hrefs, response.url)

    def parse(self, response):
        """Traverse JPA programme hubs/pagination and follow each programme detail page."""
        hub_urls, programme_urls = self._extract_links(response)
        for hub_url in hub_urls:
            yield response.follow(
                hub_url,
                callback=self.parse,
                errback=self.handle_request_error,
            )
        for detail_url in programme_urls:
            yield response.follow(
                detail_url,
                callback=self.parse_programme,
                errback=self.handle_request_error,
            )

    def parse_programme(self, response):
        """Parse a JPA programme detail page and fetch any linked programme PDF circulars."""
        raw_title = self.extract_title_from_response(
            response,
            selectors=(
                "#tm-main h1",
                "main h1",
                "article h1",
                'meta[property="og:title"]::attr(content)',
                "title",
                "h1",
            ),
        )
        title = self._clean_programme_title(raw_title)
        programme_id = extract_programme_id_from_url(response.url, strip_html_ext=True)
        secondary_html, discovered_pdfs = self.discover_secondary_sources_from_response(
            response,
            excluded_urls=self._seen_programme_urls | self._seen_hub_urls,
        )
        pdf_urls = list(dict.fromkeys([*self._extract_pdf_urls(response), *discovered_pdfs]))
        yield from self.emit_with_secondary_sources(
            response,
            title=title,
            programme_id=programme_id,
            pdf_urls=pdf_urls,
            secondary_html_sources=secondary_html,
        )
