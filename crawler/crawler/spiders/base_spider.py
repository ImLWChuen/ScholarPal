"""
Base spider template for Malaysian scholarship portals.
"""

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import unquote, urljoin, urlparse

import scrapy
from scrapy.spidermiddlewares.httperror import HttpError

from crawler.items import RawScholarshipItem

_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_MAX_PDF_REDIRECTS = 5


def slugify_programme_id(title: str) -> str:
    """Convert a canonical programme title into a stable lowercase ASCII slug."""
    return _NON_SLUG_RE.sub("-", title.lower()).strip("-")


def collapse_node_text(node: Any) -> str:
    """Extract single-line whitespace-normalized text from a BeautifulSoup node."""
    return " ".join(node.get_text(" ", strip=True).split())


def canonicalize_http_url(raw_url: str, *, preserve_query: bool = False) -> str | None:
    """Normalize an HTTP(S) URL by stripping fragments and non-root trailing slashes."""
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    if preserve_query and parsed.query:
        return f"{parsed.scheme}://{parsed.netloc}{path}?{parsed.query}"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def collect_unique_pdf_urls(raw_hrefs: Iterable[str], base_url: str) -> list[str]:
    """Resolve, validate, and deduplicate HTTP(S) PDF URLs from raw anchor href strings."""
    seen: set[str] = set()
    pdf_urls: list[str] = []
    for raw_href in raw_hrefs:
        href = str(raw_href or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url, href)
        if not urlparse(abs_url).path.lower().endswith(".pdf"):
            continue
        canonical = canonicalize_http_url(abs_url, preserve_query=True)
        if canonical and canonical not in seen:
            seen.add(canonical)
            pdf_urls.append(canonical)
    return pdf_urls


def extract_pdf_urls_from_node(node: Any, base_url: str) -> list[str]:
    """Extract unique HTTP(S) PDF attachment URLs from anchor tags inside a DOM node."""
    return collect_unique_pdf_urls(
        (str(anchor.get("href") or "") for anchor in node.select("a[href]")),
        base_url,
    )


def clean_portal_title(
    raw_title: str,
    *,
    prefixes: tuple[str, ...] = (),
    suffixes: tuple[str, ...] = (),
) -> str:
    """Normalize whitespace and strip boilerplate portal prefixes/suffixes."""
    cleaned = " ".join(raw_title.split())
    for prefix in prefixes:
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
    for suffix in suffixes:
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
    return cleaned


def extract_programme_id_from_url(
    url: str,
    *,
    strip_html_ext: bool = False,
) -> str | None:
    """Derive a stable canonical slug identifier from a programme detail URL."""
    path = urlparse(url).path.strip("/")
    if not path:
        return None
    slug = unquote(path.rsplit("/", 1)[-1]).strip().lower()
    if strip_html_ext:
        for ext in (".html", ".htm"):
            if slug.endswith(ext):
                slug = slug[: -len(ext)]
    return slug or None


class BaseScholarshipSpider(scrapy.Spider):
    name = "base_scholarship"
    allowed_domains: ClassVar[list[str]] = ["example.com.my"]
    start_urls: ClassVar[list[str]] = ["https://example.com.my/scholarships"]
    provider_name = "Example Provider"
    default_source_id: str | None = None

    def __init__(
        self,
        source_id: str | None = None,
        listing_url: str | None = None,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.source_id = source_id or self.default_source_id
        if listing_url:
            self.start_urls = [listing_url]

    def _iter_initial_requests(self):
        """Build initial start URL requests with the shared error handler attached."""
        for url in self.start_urls:
            yield scrapy.Request(
                url=url,
                callback=self.parse,
                errback=self.handle_request_error,
                dont_filter=True,
            )

    async def start(self):
        """Issue initial start URL requests with the shared error handler attached."""
        for request in self._iter_initial_requests():
            yield request

    if not hasattr(scrapy.Spider, "start"):

        def start_requests(self):
            """Fallback entrypoint for Scrapy versions prior to 2.13."""
            return self._iter_initial_requests()

    def is_allowed_host(self, url: str) -> bool:
        """Return True when url's hostname matches allowed_domains (exact or subdomain)."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return False
        hostname = (parsed.hostname or "").rstrip(".").lower()
        if not hostname:
            return False
        for domain in self.allowed_domains:
            normalized = domain.strip().rstrip(".").lower()
            if normalized and (hostname == normalized or hostname.endswith(f".{normalized}")):
                return True
        return False

    def extract_title_from_response(
        self,
        response,
        selectors: tuple[str, ...] = (
            "h1",
            'meta[property="og:title"]::attr(content)',
            "title",
        ),
    ) -> str:
        """Return a cleaned page title, including text inside nested heading elements."""
        for selector in selectors:
            if "::attr(" in selector or "::text" in selector:
                raw = " ".join(response.css(selector).get(default="").split())
                if raw:
                    return raw
                continue
            for node in response.css(selector):
                raw = " ".join(" ".join(node.css("::text").getall()).split())
                if raw:
                    return raw
        return ""

    def build_raw_item(
        self,
        response=None,
        *,
        source_url: str | None = None,
        title: str | None = None,
        programme_id: str | None = None,
        raw_html: str | None = None,
        http_status: int | None = None,
        crawled_at: str | None = None,
        freshness: str = "fresh",
        attachment_urls: list[str] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        attachment_warnings: list[str] | None = None,
    ) -> RawScholarshipItem:
        """Assemble a common RawScholarshipItem payload from a Scrapy response or snapshot."""
        resolved_url = source_url if source_url is not None else response.url
        resolved_html = (
            response.text if raw_html is None and response is not None else (raw_html or "")
        )
        resolved_title = (
            title.strip()
            if title is not None
            else (self.extract_title_from_response(response) if response is not None else "")
        )
        resolved_status = (
            http_status
            if http_status is not None
            else (response.status if response is not None else None)
        )
        item = RawScholarshipItem()
        item["source_id"] = self.source_id
        item["source_url"] = resolved_url
        item["provider_name"] = self.provider_name
        item["programme_id"] = programme_id
        item["raw_html"] = resolved_html
        item["extracted_title"] = resolved_title
        if attachment_urls is not None:
            item["attachment_urls"] = attachment_urls
        if attachments is not None:
            item["attachments"] = attachments
        if attachment_warnings is not None:
            item["attachment_warnings"] = attachment_warnings
        item["crawled_at"] = crawled_at or datetime.now(UTC).isoformat()
        item["http_status"] = resolved_status
        item["freshness"] = freshness
        item["retrieval_status"] = "success"
        item["error"] = None
        return item

    def build_failed_item(
        self,
        *,
        url: str,
        error: str,
        http_status: int | None = None,
    ) -> RawScholarshipItem:
        """Assemble a failed retrieval item for timeouts, DNS failures, or HTTP errors."""
        item = RawScholarshipItem()
        item["source_id"] = self.source_id
        item["source_url"] = url
        item["provider_name"] = self.provider_name
        item["programme_id"] = None
        item["raw_html"] = ""
        item["extracted_text"] = ""
        item["extracted_title"] = ""
        item["crawled_at"] = datetime.now(UTC).isoformat()
        item["http_status"] = http_status
        item["freshness"] = "uncertain"
        item["retrieval_status"] = "failed"
        item["error"] = error
        return item

    def extract_failure_details(self, failure) -> tuple[str, int | None, str]:
        """Extract (url, http_status, error_reason) from a Twisted Failure."""
        request = getattr(failure, "request", None)
        url = request.url if request is not None else ""
        http_status: int | None = None

        if failure.check(HttpError):
            response = failure.value.response
            url = response.url
            http_status = response.status
            error_reason = f"HTTP {http_status} error for {url}"
        else:
            exc_type = failure.type.__name__ if getattr(failure, "type", None) else "RequestError"
            error_msg = failure.getErrorMessage() or "Request failed"
            error_reason = f"{exc_type}: {error_msg}"

        return url, http_status, error_reason

    def handle_request_error(self, failure):
        """Capture timeouts, transport failures, and HTTP 4xx/5xx errors into retrieval history."""
        url, http_status, error_reason = self.extract_failure_details(failure)
        self.logger.error(f"Retrieval failed for {url}: {error_reason}")
        yield self.build_failed_item(
            url=url,
            error=error_reason,
            http_status=http_status,
        )

    def build_fallback_page_item(
        self,
        response,
        *,
        title_prefixes: tuple[str, ...] = (),
        title_suffixes: tuple[str, ...] = (),
    ) -> RawScholarshipItem:
        """Build a whole-page fallback RawScholarshipItem when structured sections are absent."""
        raw_title = self.extract_title_from_response(
            response,
            selectors=(
                "main h1",
                "h1",
                'meta[property="og:title"]::attr(content)',
                "title",
            ),
        )
        return self.build_raw_item(
            response,
            title=clean_portal_title(raw_title, prefixes=title_prefixes, suffixes=title_suffixes),
            programme_id=extract_programme_id_from_url(response.url),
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

    def emit_with_pdf_attachments(
        self,
        response,
        *,
        title: str,
        programme_id: str | None,
        pdf_urls: list[str],
        source_url: str | None = None,
        raw_html: str | None = None,
    ):
        """
        Yield a RawScholarshipItem immediately when no PDF attachments exist, or
        sequentially fetch programme-scoped PDFs (preserving failures as warnings)
        before emitting the item so PDF text contributes to change detection.
        """
        resolved_url = source_url if source_url is not None else response.url
        resolved_html = response.text if raw_html is None else raw_html

        if not pdf_urls:
            yield self.build_raw_item(
                response,
                source_url=resolved_url,
                title=title,
                programme_id=programme_id,
                raw_html=resolved_html,
                attachment_urls=[],
                attachments=[],
            )
            return

        ctx: dict[str, Any] = {
            "source_url": resolved_url,
            "raw_html": resolved_html,
            "title": title,
            "programme_id": programme_id,
            "attachment_urls": list(pdf_urls),
            "pending_pdfs": list(pdf_urls),
            "attachments": [],
            "crawled_at": datetime.now(UTC).isoformat(),
            "http_status": response.status,
        }
        yield from self._next_pdf_request(ctx)

    def parse(self, response):
        yield self.build_raw_item(response)
