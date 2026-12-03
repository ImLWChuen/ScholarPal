"""
Item pipelines for ScholarPal crawler.
Cleans crawled documents using Trafilatura and BeautifulSoup.
Rule 4: Failed retrieval keeps the last known record and flags uncertain freshness;
it never marks a scholarship closed.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import Any

import httpx
import trafilatura
from bs4 import BeautifulSoup, Tag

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
    "#main-header",
    "#scrolled-header",
    ".main-notice",
    ".preloader",
    ".generic_popup",
)
_MIN_MEANINGFUL_CHARS = 25
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def _normalize_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    joined = "\n".join(lines).strip()
    return _MULTI_BLANK_RE.sub("\n\n", joined)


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

    def process_item(self, item):
        if item.get("retrieval_status") == "failed":
            item["extracted_text"] = ""
            item["content_hash"] = None
            return item

        raw_html = item.get("raw_html")
        if not raw_html or not str(raw_html).strip():
            self._mark_parsing_failure(item, "Parsing failed: empty HTML response")
            return item

        cleaned = self.clean_html(str(raw_html))
        if len(cleaned) < _MIN_MEANINGFUL_CHARS:
            self._mark_parsing_failure(item, "Parsing failed: empty or menu-only content")
            return item

        item["extracted_text"] = cleaned
        item["content_hash"] = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        return item


class BackendSyncPipeline:
    """Persists retrieval attempt outcomes (success and failure) to backend ingestion API."""

    def __init__(
        self,
        ingestion_url: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.ingestion_url = (
            ingestion_url if ingestion_url is not None else os.getenv("BACKEND_INGESTION_URL")
        )
        self._http_client = http_client

    @classmethod
    def from_crawler(cls, crawler) -> BackendSyncPipeline:
        ingestion_url = crawler.settings.get("BACKEND_INGESTION_URL") or os.getenv(
            "BACKEND_INGESTION_URL"
        )
        return cls(ingestion_url=ingestion_url)

    def build_retrieval_payload(self, item) -> dict[str, Any]:
        """Build the backend RetrievalIngestRequest JSON payload from a scraped item."""
        status = item.get("retrieval_status") or ("failed" if item.get("error") else "success")
        payload: dict[str, Any] = {
            "source_id": item.get("source_id"),
            "url": item.get("source_url"),
            "status": status,
            "http_status_code": item.get("http_status"),
            "error": item.get("error"),
            "retrieved_at": item.get("crawled_at"),
        }
        if item.get("content_hash"):
            payload["content_hash"] = item["content_hash"]
        if item.get("extracted_text"):
            payload["cleaned_snapshot"] = item["extracted_text"]
        return payload

    def _post_payload(self, payload: dict[str, Any]) -> None:
        assert self.ingestion_url is not None
        if self._http_client is not None:
            response = self._http_client.post(self.ingestion_url, json=payload)
            response.raise_for_status()
            return

        with httpx.Client(timeout=10.0) as client:
            response = client.post(self.ingestion_url, json=payload)
            response.raise_for_status()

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
        try:
            self._post_payload(payload)
        except httpx.HTTPError as exc:
            logger.error(
                f"Failed to sync retrieval for {source_url} to {self.ingestion_url}: {exc}"
            )
        return item
