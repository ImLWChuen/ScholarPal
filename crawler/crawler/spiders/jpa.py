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

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    clean_portal_title,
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
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_MAX_PDF_REDIRECTS = 5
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

        seen: set[str] = set()
        pdf_urls: list[str] = []
        for raw_href in hrefs:
            href = raw_href.strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            abs_url = urljoin(response.url, href)
            if not urlparse(abs_url).path.lower().endswith(".pdf"):
                continue
            canonical = self._canonicalize_url(abs_url, preserve_query=True)
            if canonical and canonical not in seen:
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

    def _build_pdf_request(
        self,
        url: str,
        *,
        ctx: dict[str, Any],
        pdf_url: str,
        redirects: int = 0,
    ) -> scrapy.Request:
        return scrapy.Request(
            url=url,
            callback=self._parse_pdf_attachment,
            errback=self._handle_pdf_error,
            dont_filter=True,
            meta={
                "dont_redirect": True,
                "handle_httpstatus_list": list(_REDIRECT_STATUSES),
                "enforce_allowed_domains": True,
            },
            cb_kwargs={"ctx": ctx, "pdf_url": pdf_url, "redirects": redirects},
        )

    @staticmethod
    def _record_attachment(
        ctx: dict[str, Any],
        *,
        url: str,
        raw_bytes: bytes = b"",
        http_status: int | None = None,
        error: str | None = None,
    ) -> None:
        ctx["attachments"].append(
            {
                "url": url,
                "raw_bytes": raw_bytes,
                "http_status": http_status,
                "error": error,
            }
        )

    def _next_pdf_request(self, ctx: dict[str, Any]):
        pending: list[str] = ctx["pending_pdfs"]
        while pending:
            next_pdf_url = pending.pop(0)
            if not self.is_allowed_host(next_pdf_url):
                host = urlparse(next_pdf_url).hostname or next_pdf_url
                self._record_attachment(
                    ctx,
                    url=next_pdf_url,
                    error=f"Blocked off-domain PDF host: {host}",
                )
                continue
            yield self._build_pdf_request(next_pdf_url, ctx=ctx, pdf_url=next_pdf_url)
            return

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

    def _parse_pdf_attachment(
        self,
        response,
        ctx: dict[str, Any],
        pdf_url: str,
        redirects: int = 0,
    ):
        if response.status in _REDIRECT_STATUSES:
            raw_location = response.headers.get(b"Location") or response.headers.get("Location")
            location = (
                raw_location.decode("utf-8", errors="replace").strip()
                if isinstance(raw_location, bytes)
                else str(raw_location or "").strip()
            )
            if not location:
                self._record_attachment(
                    ctx,
                    url=pdf_url,
                    http_status=response.status,
                    error=f"HTTP {response.status} redirect missing Location header",
                )
                yield from self._next_pdf_request(ctx)
                return

            if redirects >= _MAX_PDF_REDIRECTS:
                self._record_attachment(
                    ctx,
                    url=pdf_url,
                    http_status=response.status,
                    error=f"Exceeded maximum PDF redirects ({_MAX_PDF_REDIRECTS})",
                )
                yield from self._next_pdf_request(ctx)
                return

            target_url = urljoin(response.url, location)
            if not self.is_allowed_host(target_url):
                host = urlparse(target_url).hostname or target_url
                self._record_attachment(
                    ctx,
                    url=pdf_url,
                    http_status=response.status,
                    error=f"Blocked off-domain PDF redirect to {host}",
                )
                yield from self._next_pdf_request(ctx)
                return

            yield self._build_pdf_request(
                target_url,
                ctx=ctx,
                pdf_url=pdf_url,
                redirects=redirects + 1,
            )
            return

        self._record_attachment(
            ctx,
            url=pdf_url,
            raw_bytes=response.body,
            http_status=response.status,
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

        self._record_attachment(
            ctx,
            url=pdf_url,
            http_status=http_status,
            error=error_reason,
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
        programme_id = extract_programme_id_from_url(response.url, strip_html_ext=True)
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
