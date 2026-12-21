"""Admin Manual Snapshot Import service (URL fetch, pasted HTML/text, and PDF upload).

Routes all imported snapshots cleanly through `ingestion_service.ingest_and_process_retrieval`
with `retrieval_origin="manual_import"` so they always enter the human review queue as drafts
and are NEVER auto-published.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from io import BytesIO
from urllib.parse import urljoin

import httpx
import trafilatura
from bs4 import BeautifulSoup
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.url_safety import UnsafeURLError, canonicalize_url, validate_public_http_url
from app.domain.extraction_review.schemas import MAX_EXTRACTED_TEXT_CHARS
from app.domain.scholarship_discovery.schemas import (
    ManualImportResponse,
    RetrievalIngestRequest,
)
from app.domain.shared_enums import CrawlOutcome, RetrievalStatus
from app.services.ingestion import compute_content_hash, ingestion_service

MAX_URL_FETCH_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_PDF_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_PDF_PAGES = 100
MAX_REDIRECT_HOPS = 3
ALLOWED_FETCH_MIME_TYPES = frozenset(
    {"text/html", "application/xhtml+xml", "text/plain", "application/pdf"}
)
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_NOISE_SELECTORS = ("script", "style", "noscript", "svg", "nav", "header", "footer")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


class ManualImportError(ValueError):
    """Domain error with explicit HTTP status code for manual import failures."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


def _normalize_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    return _MULTI_BLANK_RE.sub("\n\n", "\n".join(lines).strip())


def clean_html_snapshot(raw_html: str) -> str:
    """Clean raw HTML with BeautifulSoup + Trafilatura matching crawler pipeline behavior."""
    soup = BeautifulSoup(raw_html, "html.parser")
    for selector in _NOISE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()

    sanitized_html = str(soup)
    extracted = trafilatura.extract(
        sanitized_html,
        include_links=False,
        include_tables=True,
        favor_recall=True,
        output_format="markdown",
    )
    if extracted and len(extracted.strip()) >= 25:
        return _normalize_text(extracted)

    root = soup.find("main") or soup.body or soup
    fallback = _normalize_text(root.get_text(separator="\n", strip=True))
    return fallback


def extract_pdf_snapshot(raw_bytes: bytes, *, max_bytes: int = MAX_PDF_UPLOAD_BYTES) -> str:
    """Validate PDF magic bytes, size, encryption, and extract selectable text via pypdf."""
    if not raw_bytes:
        raise ManualImportError("Uploaded PDF file is empty.", status_code=422)
    if len(raw_bytes) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise ManualImportError(
            f"PDF exceeds maximum allowed size ({limit_mb} MB).",
            status_code=413,
        )
    if not raw_bytes.startswith(b"%PDF-"):
        raise ManualImportError(
            "Invalid PDF file: missing %PDF- header signature.",
            status_code=422,
        )

    try:
        reader = PdfReader(BytesIO(raw_bytes))
        if reader.is_encrypted:
            raise ManualImportError(
                "Encrypted or password-protected PDFs cannot be extracted automatically.",
                status_code=422,
            )
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ManualImportError(
                f"PDF exceeds maximum allowed page limit ({MAX_PDF_PAGES} pages).",
                status_code=422,
            )
        pages = [_normalize_text(page.extract_text() or "") for page in reader.pages]
    except ManualImportError:
        raise
    except Exception as exc:
        raise ManualImportError(
            f"Could not read PDF file (corrupt or unsupported format): {exc}",
            status_code=422,
        ) from exc

    combined = _normalize_text("\n\n".join(part for part in pages if part))
    if len(combined) < 20:
        raise ManualImportError(
            "PDF contains no extractable text (it may be scanned or image-only).",
            status_code=422,
        )
    return combined


def extract_uploaded_file_snapshot(
    raw_bytes: bytes,
    *,
    filename: str,
) -> tuple[str, str, str]:
    """
    Validate and extract cleaned text from an admin-uploaded file (.pdf, .html/.htm, .txt/.md).
    Returns `(cleaned_text, source_type, content_hash)`.
    """
    lowered = (filename or "").strip().lower()
    if lowered.endswith(".pdf"):
        cleaned = extract_pdf_snapshot(raw_bytes, max_bytes=MAX_PDF_UPLOAD_BYTES)
        source_type = "pdf_attachment"
    elif lowered.endswith((".html", ".htm", ".txt", ".md")):
        is_html = lowered.endswith((".html", ".htm"))
        kind_label = "HTML" if is_html else "text"
        if not raw_bytes:
            raise ManualImportError(f"Uploaded {kind_label} file is empty.", status_code=422)
        if len(raw_bytes) > MAX_URL_FETCH_BYTES:
            limit_mb = MAX_URL_FETCH_BYTES // (1024 * 1024)
            raise ManualImportError(
                f"{kind_label.capitalize()} file exceeds maximum allowed size ({limit_mb} MB).",
                status_code=413,
            )
        decoded = raw_bytes.decode("utf-8", errors="replace")
        cleaned = clean_html_snapshot(decoded) if is_html else _normalize_text(decoded)
        source_type = "guideline_html"
    else:
        raise ManualImportError(
            "Unsupported file type. Upload a .pdf, .txt, .md, or .html file.",
            status_code=422,
        )

    normalized = _normalize_text(cleaned)[:MAX_EXTRACTED_TEXT_CHARS]
    if len(normalized) < 25:
        raise ManualImportError(
            "Extracted content is too short (< 25 characters) to extract scholarship details.",
            status_code=422,
        )
    return normalized, source_type, compute_content_hash(normalized)


async def fetch_public_url_safely(
    url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    resolve_dns: bool = True,
    max_bytes: int = MAX_URL_FETCH_BYTES,
    max_redirects: int = MAX_REDIRECT_HOPS,
) -> tuple[str, int, str, bytes]:
    """
    Fetch a public HTTP(S) URL with SSRF validation on the initial URL AND every
    redirect hop (`follow_redirects=False`), strict MIME check, timeout, and body-size cap.
    Returns `(final_url, http_status, mime_type, raw_bytes)`.
    """
    try:
        current_url = validate_public_http_url(url, resolve_dns=resolve_dns)
    except UnsafeURLError as exc:
        raise ManualImportError(str(exc), status_code=400) from exc

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(10.0, read=20.0),
        headers={
            "User-Agent": "ScholarPal-AdminImport/1.0 (+https://scholarpal.my/bot)",
            "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.8",
        },
    )

    try:
        for _hop in range(max_redirects + 1):
            try:
                async with client.stream("GET", current_url, follow_redirects=False) as resp:
                    if resp.status_code in _REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        if not location:
                            raise ManualImportError(
                                f"Redirect response ({resp.status_code}) missing Location header.",
                                status_code=422,
                            )
                        next_url = urljoin(current_url, location.strip())
                        try:
                            current_url = validate_public_http_url(
                                next_url, resolve_dns=resolve_dns
                            )
                        except UnsafeURLError as exc:
                            raise ManualImportError(
                                f"Blocked unsafe redirect target: {exc}",
                                status_code=400,
                            ) from exc
                        continue

                    if resp.status_code >= 400:
                        raise ManualImportError(
                            f"Remote server returned HTTP {resp.status_code}.",
                            status_code=502 if resp.status_code >= 500 else 422,
                        )

                    raw_ct = resp.headers.get("content-type", "")
                    mime_type = raw_ct.split(";", 1)[0].strip().lower()
                    if mime_type not in ALLOWED_FETCH_MIME_TYPES:
                        raise ManualImportError(
                            f"Unsupported content type '{mime_type or 'unknown'}'; "
                            "only HTML, plain text, and PDF are accepted.",
                            status_code=415,
                        )

                    content_length = resp.headers.get("content-length")
                    if content_length and content_length.isdigit():
                        if int(content_length) > max_bytes:
                            raise ManualImportError(
                                f"Response exceeds maximum allowed size "
                                f"({max_bytes // (1024 * 1024)} MB).",
                                status_code=413,
                            )

                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise ManualImportError(
                                f"Response body exceeds maximum allowed size "
                                f"({max_bytes // (1024 * 1024)} MB).",
                                status_code=413,
                            )

                    return current_url, resp.status_code, mime_type, bytes(buf)
            except ManualImportError:
                raise
            except httpx.TimeoutException as exc:
                raise ManualImportError("Remote URL fetch timed out.", status_code=504) from exc
            except httpx.HTTPError as exc:
                raise ManualImportError(
                    f"Network error fetching URL: {exc}", status_code=502
                ) from exc

        raise ManualImportError(
            f"Too many redirects (exceeded maximum of {max_redirects} hops).",
            status_code=422,
        )
    finally:
        if owns_client:
            await client.aclose()


async def ingest_manual_snapshot(
    db: AsyncSession,
    *,
    source_id: str,
    url: str,
    cleaned_text: str,
    source_type: str = "main_html",
    http_status_code: int | None = 200,
    title: str | None = None,
    application_cycle: str | None = None,
) -> ManualImportResponse:
    """Ingest cleaned snapshot through the standard review pipeline (never auto-published)."""
    normalized_text = _normalize_text(cleaned_text)
    if len(normalized_text) < 25:
        raise ManualImportError(
            "Extracted content is too short (< 25 characters) to form a valid snapshot.",
            status_code=422,
        )

    canon_url = canonicalize_url(url) or url
    content_hash = compute_content_hash(normalized_text)
    manifest = [
        {
            "doc_id": "doc_main",
            "source_type": source_type,
            "url": canon_url,
            "title": title,
            "http_status": http_status_code,
            "content_hash": content_hash,
            "char_start": 0,
            "char_end": len(normalized_text),
            "warnings": [],
        }
    ]
    payload = RetrievalIngestRequest(
        source_id=source_id,
        url=canon_url,
        status=RetrievalStatus.SUCCESS,
        outcome=CrawlOutcome.SUCCESS_WITH_ITEMS,
        retrieval_origin="manual_import",
        item_count=1,
        http_status_code=http_status_code,
        content_hash=content_hash,
        cleaned_snapshot=normalized_text,
        source_documents=manifest,
        retrieved_at=datetime.now(UTC),
        title=title,
        application_cycle=application_cycle,
    )
    retrieval, result = await ingestion_service.ingest_and_process_retrieval(db, payload)
    resolved_outcome = (
        CrawlOutcome(retrieval.outcome) if retrieval.outcome else CrawlOutcome.SUCCESS_WITH_ITEMS
    )
    return ManualImportResponse(
        retrieval_id=retrieval.id,
        source_id=source_id,
        url=retrieval.url,
        outcome=resolved_outcome,
        content_hash=retrieval.content_hash or content_hash,
        claim_status=result.claim_status if result else "recorded",
        created_version_ids=[v.id for v in (result.created_versions if result else [])],
        clarification_ids=[c.id for c in (result.clarifications if result else [])],
        extracted_chars=len(normalized_text),
    )
