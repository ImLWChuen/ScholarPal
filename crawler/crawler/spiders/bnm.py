"""
Bank Negara Malaysia (BNM) scholarship spider.

Starts at the shared BNM scholarship portal (`https://www.bnm.gov.my/careers/scholarships`),
separates each Kijang scholarship tab panel into an isolated programme snapshot with a
stable `programme_id`, preserves programme-scoped PDF attachment links, and appends
shared BNM overview context (such as eligible fields of study) without mixing criteria
across programmes.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import ClassVar

from bs4 import BeautifulSoup, Tag

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    clean_portal_title,
    collapse_node_text,
    extract_pdf_urls_from_node,
    slugify_programme_id,
)

_TITLE_SUFFIXES = (
    " | Bank Negara Malaysia",
    " - Bank Negara Malaysia",
)
_STATUS_TAG_RE = re.compile(
    r"\s*\((?:apply\s+now|applications?\s+(?:open|closed)|open|closed|now\s+open)\)\s*",
    re.IGNORECASE,
)
_MONTH_PATTERN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_TRAILING_DATE_RANGE_RE = re.compile(
    rf"\s*(?:\d{{1,2}}\s+{_MONTH_PATTERN}(?:\s+20\d{{2}})?\s*[-–—]\s*)?"
    rf"\d{{1,2}}\s+{_MONTH_PATTERN}\s+20\d{{2}}\s*$",
    re.IGNORECASE,
)
_MIN_OVERVIEW_CHARS = 80


@dataclass(frozen=True)
class _BnmProgrammeSection:
    programme_id: str
    title: str
    raw_heading: str
    body_html: str
    attachment_urls: list[str]


class BnmSpider(BaseScholarshipSpider):
    """Scrapy spider for Bank Negara Malaysia (BNM) Kijang scholarship programmes."""

    name = "bnm"
    provider_name = "Bank Negara Malaysia"
    default_source_id = "src-bank-negara-malaysia"
    allowed_domains: ClassVar[list[str]] = [
        "www.bnm.gov.my",
        "bnm.gov.my",
    ]
    start_urls: ClassVar[list[str]] = ["https://www.bnm.gov.my/careers/scholarships"]

    def _clean_programme_title(self, raw_title: str) -> str:
        """Normalize title and strip transient application-window/status suffixes."""
        cleaned = clean_portal_title(raw_title, suffixes=_TITLE_SUFFIXES)
        cleaned = _STATUS_TAG_RE.sub(" ", cleaned)
        cleaned = _TRAILING_DATE_RANGE_RE.sub("", cleaned)
        return " ".join(cleaned.split()).strip(" -–—|")

    def _extract_shared_overview_html(self, root: Tag | BeautifulSoup, first_panel: Tag) -> str:
        """
        Extract shared BNM overview paragraphs (including eligible fields of study)
        that precede the programme tab container, excluding short intro labels.
        """
        parts: list[str] = []
        seen_texts: set[str] = set()

        for block in root.select('[data-content-element-type-alias="richtextBlock"]'):
            if block.find(attrs={"data-tab-panel": True}) is not None:
                continue
            # Stop once we reach or pass the tabs container
            if first_panel in block.descendants:
                break
            text = collapse_node_text(block)
            if len(text) >= _MIN_OVERVIEW_CHARS and text not in seen_texts:
                # Only keep blocks that appear before the programme tabs in document order
                if self._precedes_in_dom(root, block, first_panel):
                    seen_texts.add(text)
                    parts.append(str(block))

        return "\n".join(parts)

    @staticmethod
    def _precedes_in_dom(root: Tag | BeautifulSoup, node_a: Tag, node_b: Tag) -> bool:
        for element in root.descendants:
            if element is node_a:
                return True
            if element is node_b:
                return False
        return False

    @staticmethod
    def _extract_panel_heading(panel: Tag, root: Tag | BeautifulSoup) -> tuple[str, Tag | None]:
        """Find the programme heading inside a tab panel, falling back to its tab trigger."""
        for selector in (".text-h3", "h1", "h2", "h3", "h4"):
            heading = panel.select_one(selector)
            if heading is not None:
                text = collapse_node_text(heading)
                if text:
                    return text, heading

        panel_idx = panel.get("data-tab-panel")
        if panel_idx is not None:
            trigger = root.select_one(f'[data-tab-index="{panel_idx}"]')
            if trigger is not None:
                # Prefer the trigger heading over any nested mobile accordion copy.
                trigger_heading = trigger.select_one(".text-h4, .text-h3, span, p")
                text = collapse_node_text(trigger_heading or trigger)
                if text:
                    return text, None

        panel_id = panel.get("id")
        if panel_id:
            trigger = root.select_one(f'[aria-controls="{panel_id}"], a[href="#{panel_id}"]')
            if trigger is not None:
                text = collapse_node_text(trigger)
                if text:
                    return text, None

        return "", None

    def _extract_programme_sections(self, response) -> tuple[list[_BnmProgrammeSection], str]:
        """
        Parse BNM's shared scholarship page into distinct per-programme sections
        plus the shared overview HTML.
        """
        soup = BeautifulSoup(response.text, "html.parser")
        root: Tag | BeautifulSoup = soup.find("main") or soup.body or soup

        panels = root.select("[data-tab-panel]")
        if not panels:
            panels = root.select('.tab-pane, [role="tabpanel"]')
        if not panels:
            return [], ""

        overview_html = self._extract_shared_overview_html(root, panels[0])
        sections: list[_BnmProgrammeSection] = []
        seen_ids: set[str] = set()

        for panel in panels:
            raw_heading, heading_node = self._extract_panel_heading(panel, root)
            if not raw_heading:
                continue

            clean_title = self._clean_programme_title(raw_heading)
            programme_id = slugify_programme_id(clean_title)
            if not programme_id or programme_id in seen_ids:
                continue

            prose = panel.select_one(".prose")
            if prose is not None:
                body_html = str(prose)
            else:
                body_clone = BeautifulSoup(str(panel), "html.parser")
                if heading_node is not None:
                    first_h = body_clone.find(heading_node.name)
                    if first_h is not None:
                        first_h.decompose()
                body_html = str(body_clone)

            if not BeautifulSoup(body_html, "html.parser").get_text(" ", strip=True):
                continue

            seen_ids.add(programme_id)
            sections.append(
                _BnmProgrammeSection(
                    programme_id=programme_id,
                    title=clean_title,
                    raw_heading=raw_heading,
                    body_html=body_html,
                    attachment_urls=extract_pdf_urls_from_node(panel, response.url),
                )
            )

        return sections, overview_html

    @staticmethod
    def _compose_programme_html(section: _BnmProgrammeSection, overview_html: str) -> str:
        """Wrap an individual BNM programme section into clean standalone HTML."""
        parts = [f"<h1>{html.escape(section.title)}</h1>"]
        if section.raw_heading and section.raw_heading != section.title:
            parts.append(f"<p>{html.escape(section.raw_heading)}</p>")
        parts.append(section.body_html)
        if overview_html:
            parts.append(f"<section><h2>Programme Overview</h2>{overview_html}</section>")
        return f"<html><body><main>{''.join(parts)}</main></body></html>"

    def parse(self, response):
        """Split BNM's shared scholarship page into one RawScholarshipItem per programme."""
        sections, overview_html = self._extract_programme_sections(response)
        if not sections:
            item = self.build_fallback_page_item(response, title_suffixes=_TITLE_SUFFIXES)
            item["extracted_title"] = self._clean_programme_title(item["extracted_title"])
            yield item
            return

        for section in sections:
            section_html = self._compose_programme_html(section, overview_html)
            yield self.build_raw_item(
                response,
                source_url=response.url,
                title=section.title,
                programme_id=section.programme_id,
                raw_html=section_html,
                attachment_urls=section.attachment_urls,
            )
