"""
JPA Penajaan (eSila) scholarship spider.

Starts at the JPA portal hub (`https://penajaan.jpa.gov.my`), follows student and
in-service programme hubs and standard query pagination (`?start=`, `?page=`),
crawls each programme detail page, and fetches linked PDF circulars/instructions
while keeping failed or unreadable PDFs flagged rather than dropping the programme.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import parse_qs, urljoin, urlparse

import scrapy

from crawler.spiders.base_spider import BaseScholarshipSpider, extract_programme_id_from_url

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
        cleaned = " ".join(raw_title.split())
        for prefix in _TITLE_PREFIXES:
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix) :].strip()
        for suffix in _TITLE_SUFFIXES:
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)].strip()
        return cleaned

    def _canonicalize_url(self, raw_url: str, *, preserve_query: bool) -> str | None:
        parsed = urlparse(raw_url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        path = parsed.path or "/"
        if path != "/":
            path = path.rstrip("/")
        if preserve_query and parsed.query:
            return f"{parsed.scheme}://{parsed.netloc}{path}?{parsed.query}"
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    def _extract_links(self, response) -> tuple[list[str], list[str]]:
        """Discover unseen hub/pagination URLs and programme detail URLs from a JPA page."""
        hub_urls: list[str] = []
        programme_urls: list[str] = []

        current_canonical = self._canonicalize_url(response.url, preserve_query=True)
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
            if normalized_path.startswith(_PROGRAMME_DETAIL_PREFIXES) and (
                normalized_path not in _HUB_PATHS
            ):
                detail_url = self._canonicalize_url(absolute_url, preserve_query=False)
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

            hub_url = self._canonicalize_url(absolute_url, preserve_query=is_pagination)
            if hub_url and hub_url not in self._seen_hub_urls:
                self._seen_hub_urls.add(hub_url)
                hub_urls.append(hub_url)

        return hub_urls, programme_urls

    def _extract_pdf_urls(self, response) -> list[str]:
        """Extract unique PDF attachment URLs inside the programme main content area."""
        hrefs = response.css(
            "#tm-main a[href]::attr(href), main a[href]::attr(href), article a[href]::attr(href)"
        ).getall()
        if not hrefs:
            hrefs = response.css("body a[href]::attr(href)").getall()

        seen: set[str] = set()
        pdf_urls: list[str] = []
        for raw_href in hrefs:
            href = raw_href.strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            abs_url = urljoin(response.url, href)
            parsed = urlparse(abs_url)
            if parsed.scheme not in {"http", "https"}:
                continue
            if not parsed.path.lower().endswith(".pdf"):
                continue
            canonical = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            if parsed.query:
                canonical = f"{canonical}?{parsed.query}"
            if canonical not in seen:
                seen.add(canonical)
                pdf_urls.append(canonical)
        return pdf_urls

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

    def _next_pdf_request(self, ctx: dict[str, Any]):
        pending: list[str] = ctx["pending_pdfs"]
        if not pending:
            yield self.build_raw_item(
                source_url=ctx["source_url"],
                title=ctx["title"],
                programme_id=ctx["programme_id"],
                raw_html=ctx["raw_html"],
                http_status=ctx["http_status"],
                crawled_at=ctx["crawled_at"],
                attachment_urls=ctx["attachment_urls"],
                attachments=ctx["attachments"],
            )
            return

        next_pdf_url = pending.pop(0)
        yield scrapy.Request(
            url=next_pdf_url,
            callback=self._parse_pdf_attachment,
            errback=self._handle_pdf_error,
            dont_filter=True,
            cb_kwargs={"ctx": ctx, "pdf_url": next_pdf_url},
        )

    def _parse_pdf_attachment(self, response, ctx: dict[str, Any], pdf_url: str):
        ctx["attachments"].append(
            {
                "url": pdf_url,
                "raw_bytes": response.body,
                "http_status": response.status,
                "error": None,
            }
        )
        yield from self._next_pdf_request(ctx)

    def _handle_pdf_error(self, failure):
        request = getattr(failure, "request", None)
        cb_kwargs = getattr(request, "cb_kwargs", {}) if request is not None else {}
        ctx = cb_kwargs.get("ctx")
        pdf_url = cb_kwargs.get("pdf_url") or (request.url if request is not None else "")
        _, http_status, error_reason = self.extract_failure_details(failure)
        if ctx is None:
            self.logger.error(f"PDF retrieval failed for {pdf_url}: {error_reason}")
            return

        ctx["attachments"].append(
            {
                "url": pdf_url,
                "raw_bytes": b"",
                "http_status": http_status,
                "error": error_reason,
            }
        )
        yield from self._next_pdf_request(ctx)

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
        programme_id = extract_programme_id_from_url(response.url)
        pdf_urls = self._extract_pdf_urls(response)

        if not pdf_urls:
            yield self.build_raw_item(
                response,
                title=title,
                programme_id=programme_id,
                attachment_urls=[],
                attachments=[],
            )
            return

        ctx: dict[str, Any] = {
            "source_url": response.url,
            "raw_html": response.text,
            "title": title,
            "programme_id": programme_id,
            "attachment_urls": list(pdf_urls),
            "pending_pdfs": list(pdf_urls),
            "attachments": [],
            "crawled_at": datetime.now(UTC).isoformat(),
            "http_status": response.status,
        }
        yield from self._next_pdf_request(ctx)
