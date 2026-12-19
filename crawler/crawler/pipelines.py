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
from io import BytesIO
from pathlib import Path
from typing import Any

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
            cleaned = _normalize_text(extracted)
            if len(cleaned) >= _MIN_MEANINGFUL_CHARS:
                return cleaned

        return _extract_with_bs4_fallback(soup)

    def _mark_parsing_failure(self, item, reason: str) -> None:
        item["extracted_text"] = ""
        item["content_hash"] = None
        item["retrieval_status"] = "failed"
        item["freshness"] = "uncertain"
        item["error"] = reason

    def _process_attachments(
        self,
        item: Any,
    ) -> tuple[list[str], list[str], list[str]]:
        """
        Extract readable text from linked PDF attachments, keeping attachment URLs
        and unreadable/download warnings separate from readable cycle-detection text.
        Returns (attachment_urls, readable_pdf_texts, warnings).
        """
        attachments = list(item.get("attachments") or [])
        seen_urls: set[str] = set()
        attachment_urls: list[str] = []
        readable_pdf_texts: list[str] = []
        warnings: list[str] = list(item.get("attachment_warnings") or [])

        for pre_url in item.get("attachment_urls") or []:
            if isinstance(pre_url, str) and pre_url and pre_url not in seen_urls:
                seen_urls.add(pre_url)
                attachment_urls.append(pre_url)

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
                normalized_override = _normalize_text(raw_text)
                if normalized_override:
                    pdf_text, warn = normalized_override, None
                else:
                    pdf_text, warn = None, "scanned or image-only PDF with no selectable text"
            else:
                raw_bytes = att.get("raw_bytes") or b""
                pdf_text, warn = _extract_pdf_text(raw_bytes)

            if pdf_text is not None:
                readable_pdf_texts.append(pdf_text)
            elif warn:
                warnings.append(f"Unreadable PDF ({att_url}): {warn}")

        return attachment_urls, readable_pdf_texts, warnings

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
        attachment_urls, readable_pdf_texts, att_warnings = self._process_attachments(item)

        parts: list[str] = []
        if cleaned_html:
            parts.append(cleaned_html)
        parts.extend(readable_pdf_texts)
        combined_readable = _normalize_text("\n\n".join(parts))

        if len(combined_readable) < _MIN_MEANINGFUL_CHARS:
            reason = (
                "Parsing failed: empty or menu-only content"
                if raw_html and str(raw_html).strip()
                else "Parsing failed: empty HTML response"
            )
            self._mark_parsing_failure(item, reason)
            self._finalize_attachment_fields(item, attachment_urls, att_warnings)
            return item

        item["extracted_text"] = combined_readable
        item["content_hash"] = compute_content_hash(item["extracted_text"])
        self._finalize_attachment_fields(item, attachment_urls, att_warnings)
        return item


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
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
        crawler: Any = None,
    ) -> None:
        self.ingestion_url = (
            ingestion_url if ingestion_url is not None else os.getenv("BACKEND_INGESTION_URL")
        )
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
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self._crawler = crawler
        self.failed_deliveries = 0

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

    def close_spider(self) -> None:
        """Mark Scrapy run failed if any delivery remained unsynced."""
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
        source_url = item.get("source_url")
        status = item.get("retrieval_status") or ("failed" if item.get("error") else "success")
        logger.info(f"Processed {status} retrieval from {source_url}")

        if not self.ingestion_url:
            return item

        if not item.get("source_id"):
            logger.warning(f"Skipping backend sync for {source_url}: missing source_id.")
            return item

        payload = self.build_retrieval_payload(item)
        ok, retryable, _status_code = self._post_with_retry(payload)
        if not ok:
            if retryable:
                self._append_spool(payload)
            self._record_delivery_failure()
        return item
