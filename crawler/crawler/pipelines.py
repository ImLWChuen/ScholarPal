"""
Item pipelines for ScholarPal crawler.
Cleans crawled documents using Trafilatura and BeautifulSoup.
Rule 4: Failed retrieval keeps the last known record and flags uncertain freshness;
it never marks a scholarship closed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
from contextlib import nullcontext
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
import trafilatura
from bs4 import BeautifulSoup, Tag
from pypdf import PdfReader

logger = logging.getLogger(__name__)

_NOISE_SELECTORS = (
    "script",
    "style",
    "noscript",
    "svg",
    "nav",
    "header",
    "footer",
    "[role='navigation']",
    "[aria-label='Breadcrumb']",
    ".uk-breadcrumb",
    ".tm-header",
    ".tm-header-mobile",
    "#main-header",
    "#scrolled-header",
    ".main-notice",
    ".preloader",
    ".generic_popup",
)
_MIN_MEANINGFUL_CHARS = 25
_MAX_PDF_BYTES = 15 * 1024 * 1024
_MAX_PDF_PAGES = 100
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_JSON_ARRAY_LINE_RE = re.compile(
    r'^(?P<prefix>\s*(?:-\s*)?)(?P<arr>\\?\[(?:\s*"(?:[^"\\]|\\.)*"\s*(?:,\s*)?)+\\?\])\s*$'
)
_FOOTNOTE_LINE_RE = re.compile(r"^\s*(?:\\\*|\*(?!\*))\s*(?P<body>.{12,})$")
_TRAILING_DISCLAIMER_RE = re.compile(
    r"^\s*#{0,6}\s*(?:Disclaimer|Penafian|Other\s+Scholarship\s+Programmes)\s*$",
    re.IGNORECASE,
)
_COPYRIGHT_FOOTER_RE = re.compile(
    r"^\s*(?:©|&copy;|copyright\s*©?)\s*20\d{2}\b.*$|^\s*Ready\s+To\s+Join\s+Yayasan\s+Khazanah\??\s*$",
    re.IGNORECASE,
)


def _clean_snapshot_artifacts(text: str) -> str:
    """
    Improve readability of cleaned HTML snapshots by:
    1. Converting raw JSON string arrays (e.g. CMS-embedded Subject Areas lists)
       into readable comma-separated text.
    2. Deduplicating repeated identical footnote lines (e.g. UiTM/UUM notes).
    3. Stripping trailing legal disclaimer blocks and copyright footer lines so
       boilerplate never pollutes LLM extraction or triggers false document rules.
    """
    cleaned_lines: list[str] = []
    seen_footnotes: set[str] = set()
    kept_chars = 0

    for line in text.replace("\r\n", "\n").splitlines():
        if kept_chars >= 150 and _TRAILING_DISCLAIMER_RE.match(line):
            break
        if _COPYRIGHT_FOOTER_RE.match(line):
            continue

        arr_match = _JSON_ARRAY_LINE_RE.match(line)
        if arr_match:
            prefix = arr_match.group("prefix")
            raw_arr = arr_match.group("arr").replace(r"\[", "[").replace(r"\]", "]")
            try:
                parsed = json.loads(raw_arr)
            except ValueError:
                parsed = None
            if isinstance(parsed, list) and parsed and all(isinstance(x, str) for x in parsed):
                items = [x.strip() for x in parsed if x.strip()]
                if items:
                    formatted = f"{prefix}{', '.join(items)}"
                    cleaned_lines.append(formatted)
                    kept_chars += len(formatted)
                    continue

        fn_match = _FOOTNOTE_LINE_RE.match(line)
        if fn_match:
            normalized_fn = " ".join(fn_match.group("body").split()).lower()
            if normalized_fn in seen_footnotes:
                continue
            seen_footnotes.add(normalized_fn)

        cleaned_lines.append(line)
        kept_chars += len(line)

    return _normalize_text("\n".join(cleaned_lines))


def _extract_pdf_text(raw_bytes: bytes) -> tuple[str | None, str | None]:
    """Extract text from PDF bytes using pypdf; return (text, warning_reason)."""
    if not raw_bytes:
        return None, "empty PDF payload"
    if len(raw_bytes) > _MAX_PDF_BYTES:
        return None, f"PDF exceeds maximum size limit ({_MAX_PDF_BYTES // (1024 * 1024)} MB)"
    try:
        reader = PdfReader(BytesIO(raw_bytes))
        if len(reader.pages) > _MAX_PDF_PAGES:
            return None, f"PDF exceeds maximum page limit ({_MAX_PDF_PAGES} pages)"
        pages_text = [_normalize_text(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:
        return None, f"corrupt or unsupported PDF ({exc})"

    combined = _normalize_text("\n\n".join(part for part in pages_text if part))
    if not combined:
        return None, "scanned or image-only PDF with no selectable text"
    return combined, None


def _normalize_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    joined = "\n".join(lines).strip()
    return _MULTI_BLANK_RE.sub("\n\n", joined)


def compute_content_hash(cleaned_text: str) -> str:
    """Compute canonical SHA-256 hash matching backend ingestion canonicalization."""
    return hashlib.sha256(_normalize_text(cleaned_text).encode("utf-8")).hexdigest()


def compute_bundle_content_hash(source_documents: list[dict[str, Any]]) -> str:
    """
    Compute a deterministic SHA-256 manifest hash over ordered (doc_id, content_hash).
    For a single main_html document, equals its direct content_hash for 100% legacy parity.
    """
    valid = [doc for doc in source_documents if doc.get("content_hash")]
    if not valid:
        return hashlib.sha256(b"").hexdigest()
    if len(valid) == 1 and valid[0].get("source_type") == "main_html":
        return str(valid[0]["content_hash"])
    manifest_lines = "\n".join(f"{doc['doc_id']}:{doc['content_hash']}" for doc in valid)
    return hashlib.sha256(manifest_lines.encode("utf-8")).hexdigest()


def build_source_document_bundle(
    cleaned_docs: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], str]:
    """
    Assemble already-cleaned per-document entries into a bundled snapshot with
    explicit `<<<SOURCE_DOC ...>>>` boundary markers, exact character offsets
    (`char_start`..`char_end`), and a deterministic manifest content_hash.

    Each input entry should carry:
      {doc_id, source_type, url, title, http_status, text, warnings}
    """
    readable_docs = [d for d in cleaned_docs if (d.get("text") or "").strip()]
    use_markers = len(readable_docs) > 1 or any(
        d.get("source_type") != "main_html" for d in readable_docs
    )

    chunks: list[str] = []
    manifest: list[dict[str, Any]] = []
    cursor = 0

    for doc in cleaned_docs:
        body = _normalize_text(str(doc.get("text") or ""))
        doc_warnings = list(doc.get("warnings") or [])
        if not body:
            manifest.append(
                {
                    "doc_id": doc["doc_id"],
                    "source_type": doc["source_type"],
                    "url": doc.get("url") or "",
                    "title": doc.get("title") or None,
                    "http_status": doc.get("http_status"),
                    "content_hash": None,
                    "char_start": None,
                    "char_end": None,
                    "warnings": doc_warnings,
                }
            )
            continue

        doc_hash = compute_content_hash(body)
        if chunks:
            chunks.append("\n\n")
            cursor += 2

        if use_markers:
            safe_url = str(doc.get("url") or "").replace('"', "%22")
            header = (
                f'<<<SOURCE_DOC hash="{doc_hash}" id="{doc["doc_id"]}" '
                f'type="{doc["source_type"]}" url="{safe_url}">>>\n'
            )
            chunks.append(header)
            cursor += len(header)

        char_start = cursor
        chunks.append(body)
        cursor += len(body)
        char_end = cursor

        manifest.append(
            {
                "doc_id": doc["doc_id"],
                "source_type": doc["source_type"],
                "url": doc.get("url") or "",
                "title": doc.get("title") or None,
                "http_status": doc.get("http_status"),
                "content_hash": doc_hash,
                "char_start": char_start,
                "char_end": char_end,
                "warnings": doc_warnings,
            }
        )

    bundled_text = "".join(chunks)
    overall_hash = compute_bundle_content_hash(manifest)
    return bundled_text, manifest, overall_hash


def _sanitize_html_to_soup(raw_html: str) -> BeautifulSoup:
    """Strip navigation/boilerplate and normalize structural containers before extraction."""
    soup = BeautifulSoup(raw_html, "html.parser")
    for selector in _NOISE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()

    # Promote XTOPIA accordion headers to semantic headings
    for header in soup.select(".accordian-header"):
        header.name = "h2"

    # XTOPIA wraps entire tab sections inside <ul class="item-content-list"><li>...</li></ul>;
    # convert those section wrappers to <div> so inner bullet lists stay distinct.
    for section_list in soup.select("ul.item-content-list"):
        section_list.name = "div"
        for child in section_list.find_all("li", recursive=False):
            child.name = "div"

    # Prevent adjacent leaf <div> elements (such as numbered markers) from gluing words together
    for div in soup.find_all("div"):
        if div.find(["p", "ul", "ol", "table", "h1", "h2", "h3", "h4", "div"]) is None:
            txt = div.get_text(strip=True)
            if txt.isdigit() and len(txt) <= 2:
                div.string = f"{txt}. "
            elif txt:
                div.insert_after(" ")

    return soup


def _extract_with_bs4_fallback(soup: BeautifulSoup) -> str:
    """Fallback extractor preserving headings, lists, and table rows."""
    lines: list[str] = []
    root: Tag | BeautifulSoup = soup.find("main") or soup.body or soup

    for table in root.find_all("table"):
        row_lines: list[str] = []
        for tr in table.find_all("tr"):
            cells = [
                " ".join(cell.get_text(" ", strip=True).split())
                for cell in tr.find_all(["th", "td"])
            ]
            cells = [c for c in cells if c]
            if cells:
                row_lines.append(" | ".join(cells))
        replacement = soup.new_tag("p")
        replacement.string = "\n".join(row_lines)
        table.replace_with(replacement)

    for li in root.find_all("li"):
        if li.find(["ul", "ol", "table", "h1", "h2", "h3", "h4"]) is None:
            txt = " ".join(li.get_text(" ", strip=True).split())
            if txt:
                li.string = f"- {txt}"

    for heading in root.find_all(["h1", "h2", "h3", "h4"]):
        txt = " ".join(heading.get_text(" ", strip=True).split())
        if txt:
            prefix = "#" * int(heading.name[1])
            heading.string = f"{prefix} {txt}"

    raw_text = root.get_text(separator="\n", strip=True)
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if cleaned:
            lines.append(cleaned)
    return _normalize_text("\n".join(lines))


class ContentCleaningPipeline:
    """Clean retrieved HTML into structured text and flag empty/menu-only parsing failures."""

    def clean_html(self, raw_html: str) -> str:
        soup = _sanitize_html_to_soup(raw_html)
        sanitized_html = str(soup)

        extracted = trafilatura.extract(
            sanitized_html,
            include_links=False,
            include_tables=True,
            favor_recall=True,
            output_format="markdown",
        )
        if extracted:
            cleaned = _clean_snapshot_artifacts(_normalize_text(extracted))
            if len(cleaned) >= _MIN_MEANINGFUL_CHARS:
                return cleaned

        return _clean_snapshot_artifacts(_extract_with_bs4_fallback(soup))

    def _mark_parsing_failure(self, item, reason: str) -> None:
        item["extracted_text"] = ""
        item["content_hash"] = None
        item["retrieval_status"] = "failed"
        item["freshness"] = "uncertain"
        item["error"] = reason

    def _process_attachments(
        self,
        item: Any,
    ) -> tuple[list[str], list[dict[str, Any]], list[str]]:
        """
        Extract readable text from linked PDF attachments, keeping attachment URLs
        and unreadable/download warnings separate from readable cycle-detection text.
        Returns (attachment_urls, pdf_doc_entries, warnings).
        """
        attachments = list(item.get("attachments") or [])
        seen_urls: set[str] = set()
        attachment_urls: list[str] = []
        pdf_docs: list[dict[str, Any]] = []
        warnings: list[str] = list(item.get("attachment_warnings") or [])

        for pre_url in item.get("attachment_urls") or []:
            if isinstance(pre_url, str) and pre_url and pre_url not in seen_urls:
                seen_urls.add(pre_url)
                attachment_urls.append(pre_url)

        pdf_idx = 0
        for att in attachments:
            att_url = str(att.get("url") or "").strip()
            if att_url and att_url not in seen_urls:
                seen_urls.add(att_url)
                attachment_urls.append(att_url)

            if att.get("error"):
                warnings.append(f"Failed to download PDF ({att_url}): {att['error']}")
                continue

            raw_text = att.get("text")
            if isinstance(raw_text, str):
                normalized_override = _clean_snapshot_artifacts(_normalize_text(raw_text))
                if normalized_override:
                    pdf_text, warn = normalized_override, None
                else:
                    pdf_text, warn = None, "scanned or image-only PDF with no selectable text"
            else:
                raw_bytes = att.get("raw_bytes") or b""
                pdf_text, warn = _extract_pdf_text(raw_bytes)
                if pdf_text is not None:
                    pdf_text = _clean_snapshot_artifacts(pdf_text)

            if pdf_text is not None:
                pdf_idx += 1
                pdf_docs.append(
                    {
                        "doc_id": f"doc_pdf_{pdf_idx}",
                        "source_type": "pdf_attachment",
                        "url": att_url,
                        "title": att_url.rsplit("/", 1)[-1] if att_url else f"PDF {pdf_idx}",
                        "http_status": att.get("http_status"),
                        "text": pdf_text,
                        "warnings": [],
                    }
                )
            elif warn:
                warnings.append(f"Unreadable PDF ({att_url}): {warn}")

        return attachment_urls, pdf_docs, warnings

    def _process_secondary_html_documents(self, item: Any) -> list[dict[str, Any]]:
        """Clean each fetched secondary HTML page (FAQ/T&C/Guideline) independently."""
        secondary_docs: list[dict[str, Any]] = []
        counters: dict[str, int] = {}

        for raw_sec in item.get("secondary_documents") or []:
            source_type = str(raw_sec.get("source_type") or "guideline_html")
            prefix = (
                "doc_faq"
                if source_type == "faq_html"
                else ("doc_tc" if source_type == "tc_html" else "doc_guide")
            )
            counters[prefix] = counters.get(prefix, 0) + 1
            doc_id = f"{prefix}_{counters[prefix]}"
            sec_url = str(raw_sec.get("url") or "").strip()
            sec_title = str(raw_sec.get("title") or "").strip() or None
            http_status = raw_sec.get("http_status")

            if raw_sec.get("error"):
                secondary_docs.append(
                    {
                        "doc_id": doc_id,
                        "source_type": source_type,
                        "url": sec_url,
                        "title": sec_title,
                        "http_status": http_status,
                        "text": "",
                        "warnings": [str(raw_sec["error"])],
                    }
                )
                continue

            if isinstance(raw_sec.get("text"), str):
                cleaned_sec = _clean_snapshot_artifacts(_normalize_text(raw_sec["text"]))
            else:
                sec_html = str(raw_sec.get("raw_html") or "")
                cleaned_sec = self.clean_html(sec_html) if sec_html.strip() else ""

            doc_warnings: list[str] = []
            if len(cleaned_sec) < _MIN_MEANINGFUL_CHARS:
                doc_warnings.append("Secondary page contained minimal or empty readable text.")
                cleaned_sec = ""

            secondary_docs.append(
                {
                    "doc_id": doc_id,
                    "source_type": source_type,
                    "url": sec_url,
                    "title": sec_title,
                    "http_status": http_status,
                    "text": cleaned_sec,
                    "warnings": doc_warnings,
                }
            )

        return secondary_docs

    @staticmethod
    def _finalize_attachment_fields(
        item: Any,
        attachment_urls: list[str],
        att_warnings: list[str],
    ) -> None:
        if "attachments" in item:
            item["attachments"] = [
                {
                    "url": str(att.get("url") or ""),
                    "http_status": att.get("http_status"),
                    "error": att.get("error"),
                }
                for att in (item.get("attachments") or [])
            ]
        if "secondary_documents" in item and item.get("secondary_documents") is not None:
            item["secondary_documents"] = [
                {
                    "url": str(sec.get("url") or ""),
                    "source_type": sec.get("source_type"),
                    "http_status": sec.get("http_status"),
                    "error": sec.get("error"),
                }
                for sec in (item.get("secondary_documents") or [])
            ]
        if attachment_urls:
            item["attachment_urls"] = attachment_urls
        if att_warnings:
            item["attachment_warnings"] = att_warnings

    def process_item(self, item):
        if item.get("retrieval_status") == "failed":
            item["extracted_text"] = ""
            item["content_hash"] = None
            return item

        raw_html = item.get("raw_html")
        cleaned_html = self.clean_html(str(raw_html)) if raw_html and str(raw_html).strip() else ""
        attachment_urls, pdf_docs, att_warnings = self._process_attachments(item)
        secondary_html_docs = self._process_secondary_html_documents(item)

        bundle_inputs: list[dict[str, Any]] = []
        if cleaned_html:
            bundle_inputs.append(
                {
                    "doc_id": "doc_main",
                    "source_type": "main_html",
                    "url": str(item.get("source_url") or ""),
                    "title": str(item.get("extracted_title") or "").strip() or None,
                    "http_status": item.get("http_status"),
                    "text": cleaned_html,
                    "warnings": [],
                }
            )
        bundle_inputs.extend(secondary_html_docs)
        bundle_inputs.extend(pdf_docs)

        total_readable_chars = sum(len(d["text"]) for d in bundle_inputs)
        if total_readable_chars < _MIN_MEANINGFUL_CHARS:
            reason = (
                "Parsing failed: empty or menu-only content"
                if raw_html and str(raw_html).strip()
                else "Parsing failed: empty HTML response"
            )
            self._mark_parsing_failure(item, reason)
            self._finalize_attachment_fields(item, attachment_urls, att_warnings)
            return item

        bundled_text, manifest, bundle_hash = build_source_document_bundle(bundle_inputs)
        item["extracted_text"] = bundled_text
        item["source_documents"] = manifest
        item["content_hash"] = bundle_hash
        self._finalize_attachment_fields(item, attachment_urls, att_warnings)
        return item


def resolve_backend_ingestion_url(explicit_url: str | None = None) -> str | None:
    """
    Resolve the backend ingestion endpoint URL in priority order:
    1. Explicit `ingestion_url` argument / Scrapy setting
    2. `BACKEND_INGESTION_URL` environment variable (local dev / Docker Compose)
    3. `BACKEND_URL` Vercel service binding -> `{BACKEND_URL}/api/v1/ingestion/retrievals`
    """
    if explicit_url is not None:
        cleaned = explicit_url.strip()
        return cleaned or None
    env_ingestion = (os.getenv("BACKEND_INGESTION_URL") or "").strip()
    if env_ingestion:
        return env_ingestion
    backend_base = (os.getenv("BACKEND_URL") or "").strip()
    if backend_base:
        return urljoin(backend_base.rstrip("/") + "/", "api/v1/ingestion/retrievals")
    return None


class BackendSyncPipeline:
    """
    Persists retrieval attempt outcomes to the backend ingestion API with service auth,
    transient retries, local JSONL spool replay, and non-zero failure signaling.
    """

    def __init__(
        self,
        ingestion_url: str | None = None,
        http_client: httpx.Client | None = None,
        *,
        ingestion_token: str | None = None,
        spool_path: str | Path | None = None,
        capture_path: str | Path | None = None,
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
        crawler: Any = None,
    ) -> None:
        self.ingestion_url = resolve_backend_ingestion_url(ingestion_url)
        resolved_token = (
            ingestion_token
            if ingestion_token is not None
            else (os.getenv("BACKEND_INGESTION_TOKEN") or os.getenv("INGESTION_API_KEY"))
        )
        self.ingestion_token = resolved_token or None
        self._http_client = http_client
        default_spool = os.getenv("BACKEND_SYNC_SPOOL_PATH") or str(
            Path(tempfile.gettempdir()) / "scholarpal_ingestion_spool.jsonl"
        )
        self.spool_path = Path(spool_path) if spool_path is not None else Path(default_spool)
        raw_capture = (
            capture_path if capture_path is not None else os.getenv("CRAWLER_CAPTURE_PATH")
        )
        self.capture_path: Path | None = (
            Path(raw_capture) if raw_capture and str(raw_capture).strip() else None
        )
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self._crawler = crawler
        self.failed_deliveries = 0
        self.items_seen = 0

    def _append_capture(self, payload: dict[str, Any]) -> None:
        """Append retrieval payload to JSONL capture file for direct RPC return to backend."""
        if self.capture_path is None:
            return
        self.capture_path.parent.mkdir(parents=True, exist_ok=True)
        with self.capture_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, sort_keys=True) + "\n")

    @classmethod
    def from_crawler(cls, crawler) -> BackendSyncPipeline:
        return cls(
            ingestion_url=crawler.settings.get("BACKEND_INGESTION_URL"),
            ingestion_token=crawler.settings.get("BACKEND_INGESTION_TOKEN"),
            spool_path=crawler.settings.get("BACKEND_SYNC_SPOOL_PATH"),
            crawler=crawler,
        )

    def open_spider(self) -> None:
        """Replay previously spooled failed deliveries when backend sync is configured."""
        if self.ingestion_url:
            self.replay_spool()

    def close_spider(self, spider: Any = None) -> None:
        """
        Emit failed-retrieval telemetry when a spider finishes with 0 yielded items
        (silent selector break / anti-bot block), and mark run failed on delivery errors.
        """
        active_spider = spider or (
            getattr(self._crawler, "spider", None) if self._crawler is not None else None
        )
        if (
            active_spider is not None
            and self.items_seen == 0
            and (self.ingestion_url or self.capture_path is not None)
            and getattr(active_spider, "source_id", None)
        ):
            start_urls = getattr(active_spider, "start_urls", None) or []
            target_url = str(start_urls[0]) if start_urls else f"spider://{active_spider.name}"
            reason = (
                f"Crawl completed with 0 yielded scholarship items for spider "
                f"'{active_spider.name}' (possible selector break, URL change, or anti-bot block)"
            )
            logger.warning(reason)
            zero_item = {
                "source_id": active_spider.source_id,
                "source_url": target_url,
                "retrieval_status": "failed",
                "http_status": None,
                "error": reason,
                "crawled_at": datetime.now(UTC).isoformat(),
            }
            payload = self.build_retrieval_payload(zero_item)
            if self.capture_path is not None:
                self._append_capture(payload)
            if self.ingestion_url:
                ok, retryable, _ = self._post_with_retry(payload)
                if not ok:
                    if retryable:
                        self._append_spool(payload)
                    self._record_delivery_failure()

        if self._crawler is not None and self.failed_deliveries > 0:
            self._crawler.stats.set_value("finish_reason_error", True)

    def build_retrieval_payload(self, item) -> dict[str, Any]:
        """Build the backend RetrievalIngestRequest JSON payload from a scraped item."""
        status = item.get("retrieval_status") or ("failed" if item.get("error") else "success")
        idempotency_raw = "|".join(
            [
                str(item.get("source_id") or ""),
                str(item.get("source_url") or ""),
                status,
                str(item.get("crawled_at") or ""),
                str(item.get("content_hash") or ""),
                str(item.get("error") or ""),
                ";".join(item.get("attachment_warnings") or []),
            ]
        )
        payload: dict[str, Any] = {
            "source_id": item.get("source_id"),
            "url": item.get("source_url"),
            "status": status,
            "http_status_code": item.get("http_status"),
            "error": item.get("error"),
            "retrieved_at": item.get("crawled_at"),
            "idempotency_key": hashlib.sha256(idempotency_raw.encode("utf-8")).hexdigest(),
        }
        if item.get("content_hash"):
            payload["content_hash"] = item["content_hash"]
        if item.get("extracted_text"):
            payload["cleaned_snapshot"] = item["extracted_text"]
        if item.get("extracted_title"):
            payload["title"] = item["extracted_title"]
        if item.get("programme_id"):
            payload["programme_key"] = item["programme_id"]
        if item.get("attachment_urls"):
            payload["attachment_urls"] = list(item["attachment_urls"])
        if item.get("attachment_warnings"):
            payload["attachment_warnings"] = list(item["attachment_warnings"])
        if item.get("source_documents"):
            payload["source_documents"] = list(item["source_documents"])
        return payload

    def _request_headers(self) -> dict[str, str]:
        if self.ingestion_token:
            return {"X-Ingestion-Token": self.ingestion_token}
        return {}

    def _post_payload(self, payload: dict[str, Any]) -> None:
        assert self.ingestion_url is not None
        client_cm = (
            nullcontext(self._http_client)
            if self._http_client is not None
            else httpx.Client(timeout=10.0)
        )
        with client_cm as client:
            response = client.post(
                self.ingestion_url,
                json=payload,
                headers=self._request_headers() or None,
            )
            response.raise_for_status()

    @staticmethod
    def _is_retryable_error(exc: httpx.HTTPError) -> bool:
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            return code == 429 or code >= 500
        return True

    def _post_with_retry(self, payload: dict[str, Any]) -> tuple[bool, bool, int | None]:
        """
        Attempt delivery with bounded backoff on transient failures.
        Returns (succeeded, retryable_failure, status_code).
        """
        last_retryable = False
        last_status_code: int | None = None
        for attempt in range(self.max_retries + 1):
            try:
                self._post_payload(payload)
                return True, False, None
            except httpx.HTTPError as exc:
                last_retryable = self._is_retryable_error(exc)
                last_status_code = (
                    exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                )
                if not last_retryable or attempt >= self.max_retries:
                    logger.error(
                        f"Failed to sync retrieval for {payload.get('url')} "
                        f"to {self.ingestion_url}: {exc}"
                    )
                    return False, last_retryable, last_status_code
                if self.retry_backoff_seconds > 0:
                    time.sleep(self.retry_backoff_seconds * (2**attempt))
        return False, last_retryable, last_status_code

    def _load_spool(self) -> list[dict[str, Any]]:
        if not self.spool_path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in self.spool_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                logger.warning(f"Ignoring corrupt spool entry in {self.spool_path}")
                continue
            if isinstance(parsed, dict):
                records.append(parsed)
        return records

    def _write_spool(self, records: list[dict[str, Any]]) -> None:
        if not records:
            if self.spool_path.exists():
                self.spool_path.unlink()
            return
        self.spool_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.spool_path.with_name(f"{self.spool_path.name}.tmp")
        tmp_path.write_text(
            "\n".join(json.dumps(rec, sort_keys=True) for rec in records) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(self.spool_path)

    def _append_spool(self, payload: dict[str, Any]) -> None:
        existing = self._load_spool()
        key = payload.get("idempotency_key")
        if key and any(rec.get("idempotency_key") == key for rec in existing):
            return
        existing.append(payload)
        self._write_spool(existing)

    def replay_spool(self) -> tuple[int, int]:
        """Replay spooled retrieval payloads; returns (replayed_count, remaining_count)."""
        pending = self._load_spool()
        if not pending or not self.ingestion_url:
            return 0, len(pending)

        replayed = 0
        remaining: list[dict[str, Any]] = []
        for idx, record in enumerate(pending):
            ok, retryable, status_code = self._post_with_retry(record)
            if ok:
                replayed += 1
            elif retryable or status_code in (401, 403):
                remaining.extend(pending[idx:])
                self._record_delivery_failure()
                break
            else:
                logger.error(
                    f"Skipping non-retryable spooled retrieval for {record.get('url')} "
                    f"(HTTP {status_code})."
                )
                self._record_delivery_failure()
        self._write_spool(remaining)
        return replayed, len(remaining)

    def _record_delivery_failure(self) -> None:
        self.failed_deliveries += 1
        if self._crawler is not None:
            self._crawler.stats.inc_value("backend_sync/failed_deliveries", 1)
            self._crawler.stats.set_value("finish_reason_error", True)

    def process_item(self, item):
        self.items_seen += 1
        source_url = item.get("source_url")
        status = item.get("retrieval_status") or ("failed" if item.get("error") else "success")
        logger.info(f"Processed {status} retrieval from {source_url}")

        if not self.ingestion_url and self.capture_path is None:
            return item

        if not item.get("source_id"):
            logger.warning(f"Skipping backend sync for {source_url}: missing source_id.")
            return item

        payload = self.build_retrieval_payload(item)
        if self.capture_path is not None:
            self._append_capture(payload)
        if self.ingestion_url:
            ok, retryable, _status_code = self._post_with_retry(payload)
            if not ok:
                if retryable:
                    self._append_spool(payload)
                self._record_delivery_failure()
        return item
