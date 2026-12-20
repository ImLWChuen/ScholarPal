"""
PETRONAS Education Sponsorship Programme (PESP) spider.

Crawls the official PETRONAS Students & Graduates portal
(`https://www.petronas.com/careers/students-graduates`), isolates education
sponsorship tab section(s) from non-scholarship tabs (such as Internship, GEES,
and institutional TVET/VISTA), extracts a concise list of eligible disciplines
without bloating the snapshot with career-role modal popups, and yields clean
RawScholarshipItem records.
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
    discover_secondary_source_links,
    extract_pdf_urls_from_node,
    slugify_programme_id,
)

_TITLE_SUFFIXES = (
    " | PETRONAS Global",
    " - PETRONAS Global",
    " | PETRONAS",
    " - PETRONAS",
)
_SPONSORSHIP_HEADING_RE = re.compile(
    r"\b(?:education\s+sponsorship|scholarship|pesp)\b",
    re.IGNORECASE,
)
_NON_SCHOLARSHIP_TAB_RE = re.compile(
    r"\b(?:internship|gees|tvet|vista)\b",
    re.IGNORECASE,
)
_POPUP_NOISE_SELECTORS = (
    ".JgeneralPopupContainer",
    ".JawardsSlideBodyOuter",
    ".JprivacySlide",
)


@dataclass(frozen=True)
class _PetronasProgrammeSection:
    programme_id: str
    title: str
    core_html: str
    disciplines: list[str]
    attachment_urls: list[str]


class PetronasSpider(BaseScholarshipSpider):
    """Scrapy spider for PETRONAS Education Sponsorship Programme (PESP)."""

    name = "petronas"
    provider_name = "PETRONAS"
    default_source_id = "src-yayasan-petronas"
    allowed_domains: ClassVar[list[str]] = [
        "www.petronas.com",
        "petronas.com",
        "educationsponsorship.petronas.com.my",
    ]
    start_urls: ClassVar[list[str]] = ["https://www.petronas.com/careers/students-graduates"]

    def _clean_programme_title(self, raw_title: str) -> str:
        cleaned = clean_portal_title(raw_title, suffixes=_TITLE_SUFFIXES)
        if not cleaned:
            return ""
        if not cleaned.lower().startswith("petronas"):
            cleaned = f"PETRONAS {cleaned}"
        return cleaned

    @staticmethod
    def _is_sponsorship_heading(heading_text: str) -> bool:
        if not heading_text:
            return False
        if _NON_SCHOLARSHIP_TAB_RE.search(heading_text):
            return False
        return bool(_SPONSORSHIP_HEADING_RE.search(heading_text))

    @staticmethod
    def _extract_disciplines(tab_node: Tag) -> list[str]:
        seen: set[str] = set()
        disciplines: list[str] = []
        for heading in tab_node.select(".JgeneralPopupContainer h2, .JgeneralPopupContainer h3"):
            name = collapse_node_text(heading)
            if name and name not in seen:
                seen.add(name)
                disciplines.append(name)
        return disciplines

    @staticmethod
    def _first_heading_text(node: Tag) -> str:
        for heading_node in node.select(
            ".paragraph--type--inner-two-column h2, .paragraph--type--inner-two-column h3, "
            "h2, h3, h4"
        ):
            candidate_text = collapse_node_text(heading_node)
            if candidate_text:
                return candidate_text
        return ""

    @classmethod
    def _is_shared_programme_ancestor(cls, container: Tag) -> bool:
        """
        Return True when a fallback <section>/<article> wraps nested programme
        containers (e.g. a Sponsorship article alongside an Internship article),
        while keeping sponsorship articles that contain ordinary subsections.
        """
        for nested in container.select("section, article"):
            heading = cls._first_heading_text(nested)
            if not heading:
                continue
            if cls._is_sponsorship_heading(heading) or _NON_SCHOLARSHIP_TAB_RE.search(heading):
                return True
        return False

    def _extract_sponsorship_sections(self, response) -> list[_PetronasProgrammeSection]:
        soup = BeautifulSoup(response.text, "html.parser")
        root: Tag | BeautifulSoup = soup.find("main") or soup.body or soup

        candidates = root.select(".paragraph--type--page-tabs-item")
        if not candidates:
            candidates = [
                cand
                for cand in root.select("section, article")
                if not self._is_shared_programme_ancestor(cand)
            ]

        sections: list[_PetronasProgrammeSection] = []
        seen_ids: set[str] = set()

        for tab in candidates:
            raw_heading = self._first_heading_text(tab)
            if not raw_heading:
                continue
            if not self._is_sponsorship_heading(raw_heading):
                continue

            title = self._clean_programme_title(raw_heading)
            programme_id = slugify_programme_id(title)
            if not programme_id or programme_id in seen_ids:
                continue

            disciplines = self._extract_disciplines(tab)
            attachment_urls = extract_pdf_urls_from_node(tab, response.url)

            core_clone = BeautifulSoup(str(tab), "html.parser")
            for selector in _POPUP_NOISE_SELECTORS:
                for noise in core_clone.select(selector):
                    noise.decompose()
            for heading in core_clone.find_all(["h2", "h3", "h4"]):
                if collapse_node_text(heading) == raw_heading:
                    heading.decompose()
                    break

            core_html = str(core_clone)
            if not core_clone.get_text(" ", strip=True):
                continue

            seen_ids.add(programme_id)
            sections.append(
                _PetronasProgrammeSection(
                    programme_id=programme_id,
                    title=title,
                    core_html=core_html,
                    disciplines=disciplines,
                    attachment_urls=attachment_urls,
                )
            )

        return sections

    @staticmethod
    def _compose_programme_html(section: _PetronasProgrammeSection) -> str:
        parts = [f"<h1>{html.escape(section.title)}</h1>", section.core_html]
        if section.disciplines:
            items_html = "".join(f"<li>{html.escape(name)}</li>" for name in section.disciplines)
            parts.append(f"<section><h2>Eligible Disciplines</h2><ul>{items_html}</ul></section>")
        return f"<html><body><main>{''.join(parts)}</main></body></html>"

    def parse(self, response):
        """Extract PETRONAS education sponsorship section(s) into RawScholarshipItem records."""
        sections = self._extract_sponsorship_sections(response)
        if not sections:
            yield self.build_failed_item(
                url=response.url,
                http_status=response.status,
                error="Parsing failed: no education sponsorship section found",
            )
            return

        for section in sections:
            section_html = self._compose_programme_html(section)
            section_secondary_html, _ = discover_secondary_source_links(
                section_html,
                response.url,
                is_allowed_host=self.is_allowed_host,
            )
            yield from self.emit_with_secondary_sources(
                response,
                source_url=response.url,
                title=section.title,
                programme_id=section.programme_id,
                raw_html=section_html,
                pdf_urls=section.attachment_urls,
                secondary_html_sources=section_secondary_html,
            )
