"""
Base spider template for Malaysian scholarship portals.
"""

import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse

import scrapy
from bs4 import BeautifulSoup
from scrapy.http import TextResponse
from scrapy.spidermiddlewares.httperror import HttpError

from crawler.items import RawScholarshipItem

_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_MAX_PDF_REDIRECTS = 5
_MAX_SECONDARY_HTML = 4
_MAX_SECONDARY_PDFS = 5
_SECONDARY_ALLOWLIST_RE = re.compile(
    r"(?:\b(?:faqs?|frequently[-_\s]?asked|q[-_&\s]?a|soalan[-_\s]?lazim|"
    r"terms?|t[-_&\s]?c|syarat|guidelines?|panduan|brochures?|circulars?|pekeliling|"
    r"eligib(?:le|ility)|kelayakan|universit(?:y|ies)|bonds?|ikatan|how[-_\s]?to[-_\s]?apply)\b|"
    r"常见问题|常见问答|申请条件)",
    re.IGNORECASE,
)
_TRACKING_QUERY_PARAMS = frozenset(
    {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}
)
_SECONDARY_DENY_PATH_RE = re.compile(
    r"(?:^|/)(?:news|press|media|blog|events?|gallery|careers?|about(?:-us)?|"
    r"contact(?:-us)?|privacy|cookie|login|signin|sign-in|register|wp-login\.php|"
    r"apply-portal)(?:/|$)",
    re.IGNORECASE,
)
_FAQ_TYPE_RE = re.compile(
    r"(?:\b(?:faq|frequently[-_\s]?asked|q[-_&\s]?a|soalan[-_\s]?lazim)\b|常见问题|常见问答)",
    re.IGNORECASE,
)
_TC_TYPE_RE = re.compile(r"\b(?:terms|t[-_&\s]?c|bond|ikatan|syarat)\b", re.IGNORECASE)
_SOCIAL_HOST_SUFFIXES = (
    "facebook.com",
    "fb.com",
    "linkedin.com",
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "whatsapp.com",
    "wa.me",
    "t.me",
)
_DISALLOWED_BINARY_EXTS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".mp4",
    ".mp3",
    ".mov",
    ".avi",
    ".zip",
    ".rar",
    ".7z",
    ".exe",
    ".dmg",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
)
_SECONDARY_STRIP_SELECTORS = (
    "header",
    "nav",
    "footer",
    ".other-programmes",
    ".tm-header",
    ".tm-header-mobile",
    "[role='navigation']",
)


def classify_secondary_source_type(url: str, anchor_text: str = "") -> str:
    """Classify a secondary URL into pdf_attachment, faq_html, tc_html, or guideline_html."""
    path = urlparse(url).path.lower()
    if path.endswith(".pdf"):
        return "pdf_attachment"
    combined = f"{path} {anchor_text}"
    if _FAQ_TYPE_RE.search(combined):
        return "faq_html"
    if _TC_TYPE_RE.search(combined):
        return "tc_html"
    return "guideline_html"


def _is_social_host(hostname: str) -> bool:
    host = hostname.rstrip(".").lower()
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in _SOCIAL_HOST_SUFFIXES)


def discover_secondary_source_links(
    raw_html: str,
    base_url: str,
    *,
    is_allowed_host: Callable[[str], bool],
    excluded_urls: Iterable[str] = (),
    max_html: int = _MAX_SECONDARY_HTML,
    max_pdfs: int = _MAX_SECONDARY_PDFS,
) -> tuple[list[dict[str, str]], list[str]]:
    """
    Safely discover high-signal secondary HTML pages (FAQs, T&Cs, guidelines,
    approved universities) and PDF brochures/circulars strictly inside main
    content containers while excluding navigation, sibling programmes, social
    hosts, noise paths, and media binaries.
    """
    soup = BeautifulSoup(raw_html, "html.parser")
    containers = soup.select("main, article, #tm-main, .tab-content")
    if containers:
        scoped_html = "".join(str(node) for node in containers)
        root = BeautifulSoup(scoped_html, "html.parser")
    else:
        root = soup.body or soup

    for selector in _SECONDARY_STRIP_SELECTORS:
        for node in root.select(selector):
            node.decompose()

    excluded_canonical: set[str] = set()
    base_canon = canonicalize_http_url(base_url, preserve_query=True)
    if base_canon:
        excluded_canonical.add(base_canon)
    base_no_q = canonicalize_http_url(base_url, preserve_query=False)
    if base_no_q:
        excluded_canonical.add(base_no_q)
    for ex_url in excluded_urls:
        ex_canon = canonicalize_http_url(ex_url, preserve_query=True)
        if ex_canon:
            excluded_canonical.add(ex_canon)
        ex_no_q = canonicalize_http_url(ex_url, preserve_query=False)
        if ex_no_q:
            excluded_canonical.add(ex_no_q)

    seen_html: set[str] = set()
    seen_pdfs: set[str] = set()
    html_sources: list[dict[str, str]] = []
    pdf_urls: list[str] = []

    for anchor in root.select("a[href]"):
        raw_href = str(anchor.get("href") or "").strip()
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url, raw_href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        hostname = (parsed.hostname or "").lower()
        if _is_social_host(hostname) or not is_allowed_host(abs_url):
            continue

        lower_path = parsed.path.lower()
        if lower_path.endswith(_DISALLOWED_BINARY_EXTS):
            continue

        if lower_path.endswith(".pdf"):
            pdf_canon = canonicalize_http_url(abs_url, preserve_query=True)
            if pdf_canon and pdf_canon not in seen_pdfs and len(pdf_urls) < max_pdfs:
                seen_pdfs.add(pdf_canon)
                pdf_urls.append(pdf_canon)
            continue

        html_canon = canonicalize_http_url(abs_url, preserve_query=True)
        if not html_canon or html_canon in excluded_canonical or html_canon in seen_html:
            continue
        if _SECONDARY_DENY_PATH_RE.search(lower_path):
            continue

        anchor_text = collapse_node_text(anchor)
        signal = f"{lower_path} {anchor_text}"
        if not _SECONDARY_ALLOWLIST_RE.search(signal):
            continue

        if len(html_sources) < max_html:
            seen_html.add(html_canon)
            html_sources.append(
                {
                    "url": html_canon,
                    "source_type": classify_secondary_source_type(html_canon, anchor_text),
                    "anchor_text": anchor_text,
                }
            )

    return html_sources, pdf_urls


def slugify_programme_id(title: str) -> str:
    """Convert a canonical programme title into a stable lowercase ASCII slug."""
    return _NON_SLUG_RE.sub("-", title.lower()).strip("-")


def collapse_node_text(node: Any) -> str:
    """Extract single-line whitespace-normalized text from a BeautifulSoup node."""
    return " ".join(node.get_text(" ", strip=True).split())


def canonicalize_http_url(raw_url: str, *, preserve_query: bool = False) -> str | None:
    """Normalize an HTTP(S) URL by stripping fragments, tracking params, and trailing slashes."""
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    if preserve_query and parsed.query:
        filtered = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_PARAMS
        ]
        if filtered:
            return f"{parsed.scheme}://{parsed.netloc}{path}?{urlencode(filtered)}"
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
            slug = slug.removesuffix(ext)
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
        # Per-run in-memory cache of fetched secondary FAQ/T&C/PDF payloads by canonical URL
        # so shared portal FAQs linked by many programmes are fetched over HTTP only once.
        self._secondary_doc_cache: dict[str, dict[str, Any]] = {}
        self._items_emitted: int = 0

    def closed(self, reason: str = "finished") -> None:
        """Log a clear warning when a spider completes without yielding any items."""
        if self._items_emitted == 0:
            self.logger.warning(
                "Spider '%s' (source_id=%s) finished with 0 yielded scholarship items "
                "(reason=%s). Possible selector break, URL change, or anti-bot block.",
                self.name,
                self.source_id,
                reason,
            )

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
        secondary_documents: list[dict[str, Any]] | None = None,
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
        if secondary_documents is not None:
            item["secondary_documents"] = secondary_documents
        item["crawled_at"] = crawled_at or datetime.now(UTC).isoformat()
        item["http_status"] = resolved_status
        item["freshness"] = freshness
        item["retrieval_status"] = "success"
        item["error"] = None
        self._items_emitted += 1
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
        self._items_emitted += 1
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

    def discover_secondary_sources_from_response(
        self,
        response,
        *,
        excluded_urls: Iterable[str] = (),
        max_html: int = _MAX_SECONDARY_HTML,
        max_pdfs: int = _MAX_SECONDARY_PDFS,
    ) -> tuple[list[dict[str, str]], list[str]]:
        """Discover capped, domain-checked secondary HTML pages and PDFs from a detail page."""
        return discover_secondary_source_links(
            response.text,
            response.url,
            is_allowed_host=self.is_allowed_host,
            excluded_urls=excluded_urls,
            max_html=max_html,
            max_pdfs=max_pdfs,
        )

    def _build_secondary_request(
        self,
        url: str,
        *,
        ctx: dict[str, Any],
        entry: dict[str, str],
        redirects: int = 0,
    ) -> scrapy.Request:
        return scrapy.Request(
            url=url,
            callback=self._parse_secondary_source,
            errback=self._handle_secondary_error,
            dont_filter=True,
            meta={
                "dont_redirect": True,
                "handle_httpstatus_list": list(_REDIRECT_STATUSES),
                "enforce_allowed_domains": True,
                "secondary_depth": 1,
            },
            cb_kwargs={"ctx": ctx, "entry": entry, "redirects": redirects},
        )

    @staticmethod
    def _record_secondary_result(
        ctx: dict[str, Any],
        *,
        entry: dict[str, str],
        raw_bytes: bytes = b"",
        raw_html: str = "",
        title: str = "",
        http_status: int | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        source_type = entry["source_type"]
        url = entry["url"]
        if source_type == "pdf_attachment":
            rec = {
                "url": url,
                "raw_bytes": raw_bytes,
                "http_status": http_status,
                "error": error,
            }
            ctx["attachments"].append(rec)
            return rec
        rec = {
            "url": url,
            "source_type": source_type,
            "title": title or entry.get("anchor_text") or "",
            "raw_html": raw_html,
            "http_status": http_status,
            "error": error,
        }
        ctx["secondary_documents"].append(rec)
        return rec

    def _next_secondary_request(self, ctx: dict[str, Any]):
        pending: list[dict[str, str]] = ctx["pending_sources"]
        while pending:
            entry = pending.pop(0)
            url = entry["url"]
            source_type = entry["source_type"]

            cached = (
                self._secondary_doc_cache.get(url)
                if source_type != "pdf_attachment"
                else None
            )
            if cached is not None:
                merged = dict(cached)
                merged["source_type"] = source_type
                ctx["secondary_documents"].append(merged)
                continue

            if not self.is_allowed_host(url):
                host = urlparse(url).hostname or url
                label = "PDF" if source_type == "pdf_attachment" else "secondary source"
                self._record_secondary_result(
                    ctx,
                    entry=entry,
                    error=f"Blocked off-domain {label} host: {host}",
                )
                continue

            yield self._build_secondary_request(url, ctx=ctx, entry=entry)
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
            secondary_documents=ctx["secondary_documents"] or None,
        )

    def _parse_secondary_source(
        self,
        response,
        ctx: dict[str, Any],
        entry: dict[str, str],
        redirects: int = 0,
    ):
        # Strict depth=1 invariant: never discover or follow links inside secondary pages.
        url = entry["url"]
        source_type = entry["source_type"]
        if response.status in _REDIRECT_STATUSES:
            raw_location = response.headers.get(b"Location") or response.headers.get("Location")
            location = (
                raw_location.decode("utf-8", errors="replace").strip()
                if isinstance(raw_location, bytes)
                else str(raw_location or "").strip()
            )
            if not location:
                self._record_secondary_result(
                    ctx,
                    entry=entry,
                    http_status=response.status,
                    error=f"HTTP {response.status} redirect missing Location header",
                )
                yield from self._next_secondary_request(ctx)
                return

            if redirects >= _MAX_PDF_REDIRECTS:
                self._record_secondary_result(
                    ctx,
                    entry=entry,
                    http_status=response.status,
                    error=f"Exceeded maximum redirects ({_MAX_PDF_REDIRECTS})",
                )
                yield from self._next_secondary_request(ctx)
                return

            target_url = urljoin(response.url, location)
            if not self.is_allowed_host(target_url):
                host = urlparse(target_url).hostname or target_url
                label = "PDF" if source_type == "pdf_attachment" else "secondary source"
                self._record_secondary_result(
                    ctx,
                    entry=entry,
                    http_status=response.status,
                    error=f"Blocked off-domain {label} redirect to {host}",
                )
                yield from self._next_secondary_request(ctx)
                return

            yield self._build_secondary_request(
                target_url,
                ctx=ctx,
                entry=entry,
                redirects=redirects + 1,
            )
            return

        raw_ct = response.headers.get(b"Content-Type") or response.headers.get("Content-Type") or b""
        content_type = (
            raw_ct.decode("utf-8", errors="replace").lower()
            if isinstance(raw_ct, bytes)
            else str(raw_ct).lower()
        )
        is_pdf_response = (
            source_type == "pdf_attachment"
            or "application/pdf" in content_type
            or (response.body or b"").lstrip()[:5] == b"%PDF-"
        )
        if is_pdf_response:
            pdf_entry = {**entry, "source_type": "pdf_attachment"}
            if url not in ctx["attachment_urls"]:
                ctx["attachment_urls"].append(url)
            self._record_secondary_result(
                ctx,
                entry=pdf_entry,
                raw_bytes=response.body,
                http_status=response.status,
            )
            yield from self._next_secondary_request(ctx)
            return

        if not isinstance(response, TextResponse):
            self._record_secondary_result(
                ctx,
                entry=entry,
                http_status=response.status,
                error=f"Unsupported non-HTML secondary response ({content_type or 'binary'})",
            )
            yield from self._next_secondary_request(ctx)
            return

        page_title = self.extract_title_from_response(response) or entry.get("anchor_text", "")
        rec = self._record_secondary_result(
            ctx,
            entry=entry,
            raw_html=response.text,
            title=page_title,
            http_status=response.status,
        )
        self._secondary_doc_cache[url] = dict(rec)
        yield from self._next_secondary_request(ctx)

    def _handle_secondary_error(self, failure):
        request = getattr(failure, "request", None)
        cb_kwargs = getattr(request, "cb_kwargs", {}) if request is not None else {}
        ctx = cb_kwargs.get("ctx")
        entry = cb_kwargs.get("entry") or {
            "url": request.url if request is not None else "",
            "source_type": "pdf_attachment",
            "anchor_text": "",
        }
        _, http_status, error_reason = self.extract_failure_details(failure)
        if ctx is None:
            self.logger.error(f"Secondary retrieval failed for {entry['url']}: {error_reason}")
            return

        rec = self._record_secondary_result(
            ctx,
            entry=entry,
            http_status=http_status,
            error=error_reason,
        )
        if entry["source_type"] != "pdf_attachment":
            self._secondary_doc_cache[entry["url"]] = dict(rec)
        yield from self._next_secondary_request(ctx)

    def _parse_pdf_attachment(self, response, ctx: dict[str, Any], **kwargs: Any):
        """Backward-compatible wrapper around _parse_secondary_source for PDF attachments."""
        entry = kwargs.pop("entry", None)
        if entry is None:
            pdf_url = kwargs.pop("pdf_url", getattr(response, "url", ""))
            entry = {"url": pdf_url, "source_type": "pdf_attachment", "anchor_text": ""}
        yield from self._parse_secondary_source(response, ctx=ctx, entry=entry, **kwargs)

    def _handle_pdf_error(self, failure):
        """Backward-compatible wrapper around _handle_secondary_error for PDF attachments."""
        yield from self._handle_secondary_error(failure)

    def emit_with_secondary_sources(
        self,
        response,
        *,
        title: str,
        programme_id: str | None,
        pdf_urls: list[str] | None = None,
        secondary_html_sources: list[dict[str, str]] | None = None,
        secondary_seed_urls: list[dict[str, str]] | None = None,
        source_url: str | None = None,
        raw_html: str | None = None,
    ):
        """
        Yield a RawScholarshipItem immediately when no secondary sources exist, or
        sequentially fetch depth-1 programme-scoped secondary HTML pages (FAQs, T&Cs,
        guidelines) and PDFs with domain checks and per-run caching before emitting.
        """
        resolved_url = source_url if source_url is not None else response.url
        resolved_html = response.text if raw_html is None else raw_html
        capped_pdfs = list(dict.fromkeys(pdf_urls or []))[:_MAX_SECONDARY_PDFS]

        merged_html: list[dict[str, str]] = []
        seen_html_urls: set[str] = set()
        for item in [*(secondary_seed_urls or []), *(secondary_html_sources or [])]:
            raw_u = str(item.get("url") or "").strip()
            canon = canonicalize_http_url(raw_u, preserve_query=True)
            if not canon or canon in seen_html_urls or not self.is_allowed_host(canon):
                continue
            seen_html_urls.add(canon)
            merged_html.append(
                {
                    "url": canon,
                    "source_type": item.get("source_type")
                    or classify_secondary_source_type(canon, item.get("anchor_text", "")),
                    "anchor_text": item.get("anchor_text", ""),
                }
            )
            if len(merged_html) >= _MAX_SECONDARY_HTML:
                break
        capped_html = merged_html

        if not capped_pdfs and not capped_html:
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

        pending: list[dict[str, str]] = [
            {
                "url": item["url"],
                "source_type": item.get("source_type")
                or classify_secondary_source_type(item["url"], item.get("anchor_text", "")),
                "anchor_text": item.get("anchor_text", ""),
            }
            for item in capped_html
        ] + [
            {"url": pdf_url, "source_type": "pdf_attachment", "anchor_text": ""}
            for pdf_url in capped_pdfs
        ]

        ctx: dict[str, Any] = {
            "source_url": resolved_url,
            "raw_html": resolved_html,
            "title": title,
            "programme_id": programme_id,
            "attachment_urls": list(capped_pdfs),
            "pending_sources": pending,
            "attachments": [],
            "secondary_documents": [],
            "crawled_at": datetime.now(UTC).isoformat(),
            "http_status": response.status,
        }
        yield from self._next_secondary_request(ctx)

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
        """Backward-compatible wrapper fetching only programme-scoped PDF attachments."""
        yield from self.emit_with_secondary_sources(
            response,
            title=title,
            programme_id=programme_id,
            pdf_urls=pdf_urls,
            secondary_html_sources=[],
            source_url=source_url,
            raw_html=raw_html,
        )

    def parse(self, response):
        yield self.build_raw_item(response)
