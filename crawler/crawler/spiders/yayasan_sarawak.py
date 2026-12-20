"""
Yayasan Sarawak scholarship spider.

Starts at the live Yayasan Sarawak scholarship page (`https://yayasansarawak.org.my/en/biasiswa/`),
handles both separate programme detail links (EN/BM) and inline programme accordion/heading
sections on `/en/biasiswa/`, and yields RawScholarshipItem records with programme-scoped PDF
brochures and secondary FAQ/T&C sources preserved.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    canonicalize_http_url,
    clean_portal_title,
    collapse_node_text,
    discover_secondary_source_links,
    extract_pdf_urls_from_node,
    extract_programme_id_from_url,
    slugify_programme_id,
)

_TITLE_SUFFIXES = (
    " | Yayasan Sarawak",
    " - Yayasan Sarawak",
    " – Yayasan Sarawak",
)
_PROGRAMME_PATH_KEYWORDS = (
    "scholarship",
    "biasiswa",
    "bursary",
    "loan",
    "pinjaman",
    "tajaan",
    "penajaan",
    "grant",
    "aid",
)
_EXCLUDED_PATH_SEGMENTS = {
    "",
    "en",
    "ms",
    "bm",
    "my",
    "scholarships",
    "biasiswa",
    "pinjaman",
    "bayaran-balik-pinjaman-2",
    "contact",
    "contact-us",
    "about",
    "about-us",
    "news",
    "gallery",
    "login",
    "wp-login.php",
}
_INLINE_PROGRAMME_RE = re.compile(
    r"\b(?:scholarship|biasiswa|bursary|assistance|i-gps|tun\s+taib|tunku\s+abdul\s+rahman|"
    r"medical\s+program|bp40|btys|bystt|ybstar)\b",
    re.IGNORECASE,
)
_INLINE_SKIP_RE = re.compile(
    r"^(?:welcome\s+to|sarawak\s+foundation$|scholarship$|our\s+services|your\s+opinion|"
    r"newsletter|staff\s+services|tender|latest\s+job|contact|quick\s+links)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _InlineProgrammeSection:
    programme_id: str
    title: str
    body_html: str
    pdf_urls: list[str]


class YayasanSarawakSpider(BaseScholarshipSpider):
    """Scrapy spider for Yayasan Sarawak official scholarship programmes."""

    name = "yayasan_sarawak"
    provider_name = "Yayasan Sarawak"
    default_source_id = "src-yayasan-sarawak"
    allowed_domains: ClassVar[list[str]] = [
        "yayasansarawak.org.my",
        "www.yayasansarawak.org.my",
    ]
    start_urls: ClassVar[list[str]] = [
        "https://yayasansarawak.org.my/en/biasiswa/",
    ]

    def __init__(
        self,
        *args,
        source_id: str | None = None,
        listing_url: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, source_id=source_id, listing_url=listing_url, **kwargs)
        self._known_programme_urls: set[str] = set()

    def _extract_programme_urls(self, response) -> list[str]:
        """Collect unique programme detail URLs from the listing page."""
        listing_path = urlparse(response.url).path.rstrip("/")
        seen: set[str] = set()
        unique_urls: list[str] = []

        for href in response.css("a[href]::attr(href)").getall():
            raw_href = href.strip()
            if not raw_href or raw_href.startswith(
                ("#", "mailto:", "tel:", "javascript:")
            ):
                continue
            absolute = urljoin(response.url, raw_href)
            parsed = urlparse(absolute)
            if parsed.scheme not in {"http", "https"}:
                continue
            if parsed.netloc.lower() not in self.allowed_domains:
                continue
            path = parsed.path.rstrip("/")
            if not path or path == listing_path:
                continue
            if path.lower().endswith(".pdf"):
                continue
            segments = [seg.lower() for seg in path.split("/") if seg]
            if not segments or segments[-1] in _EXCLUDED_PATH_SEGMENTS:
                continue
            if "category" in segments:
                continue
            path_lower = path.lower()
            if not any(kw in path_lower for kw in _PROGRAMME_PATH_KEYWORDS):
                continue
            normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            if normalized not in seen:
                seen.add(normalized)
                unique_urls.append(normalized)
        return unique_urls

    def _extract_inline_programmes(self, response) -> list[_InlineProgrammeSection]:
        """
        Parse inline scholarship blocks on `/en/biasiswa/` (WordPress / Elementor
        accordions or heading-delimited programme cards) into isolated programme HTML.
        """
        soup = BeautifulSoup(response.text, "html.parser")
        root: Tag | BeautifulSoup = soup.find("main") or soup.body or soup
        for noise in root.select("header, nav, footer"):
            noise.decompose()

        sections: list[_InlineProgrammeSection] = []
        seen_ids: set[str] = set()

        for heading in root.find_all(["h2", "h3", "h4"]):
            title = self._clean_programme_title(collapse_node_text(heading))
            if not title or len(title) < 6 or len(title) > 140:
                continue
            if _INLINE_SKIP_RE.match(title) or not _INLINE_PROGRAMME_RE.search(title):
                continue

            programme_id = slugify_programme_id(title)
            if not programme_id or programme_id in seen_ids:
                continue

            # Collect content from enclosing accordion/card container or following siblings
            container = heading.parent
            body_parts: list[str] = []
            pdf_urls: list[str] = []

            if isinstance(container, Tag) and container.name in {"div", "section", "article"}:
                sibling_headings = [
                    h for h in container.find_all(["h2", "h3", "h4"]) if h is not heading
                ]
                container_text = collapse_node_text(container)
                if not sibling_headings and len(container_text) > len(title) + 40:
                    body_parts.append(str(container))
                    pdf_urls.extend(extract_pdf_urls_from_node(container, response.url))

            if not body_parts:
                for sib in heading.find_next_siblings():
                    if isinstance(sib, Tag):
                        if sib.name in {"h1", "h2", "h3", "h4"}:
                            break
                        nested_programme_heading = any(
                            _INLINE_PROGRAMME_RE.search(collapse_node_text(nh))
                            and not _INLINE_SKIP_RE.match(
                                self._clean_programme_title(collapse_node_text(nh))
                            )
                            for nh in sib.find_all(["h1", "h2", "h3", "h4"])
                        )
                        if nested_programme_heading:
                            break
                        body_parts.append(str(sib))
                        pdf_urls.extend(extract_pdf_urls_from_node(sib, response.url))

            body_html = "".join(body_parts)
            plain_len = len(BeautifulSoup(body_html, "html.parser").get_text(" ", strip=True))
            if plain_len < 40:
                continue

            seen_ids.add(programme_id)
            sections.append(
                _InlineProgrammeSection(
                    programme_id=programme_id,
                    title=title,
                    body_html=body_html,
                    pdf_urls=list(dict.fromkeys(pdf_urls)),
                )
            )

        return sections

    def _clean_programme_title(self, raw_title: str) -> str:
        """Strip boilerplate portal suffixes from the extracted page title."""
        return clean_portal_title(raw_title, suffixes=_TITLE_SUFFIXES)

    def _extract_programme_id(self, url: str) -> str | None:
        """Derive a stable slug identifier from the programme detail URL."""
        return extract_programme_id_from_url(url)

    def parse(self, response):
        """Discover programme detail URLs or inline programme sections on Yayasan Sarawak."""
        detail_urls = self._extract_programme_urls(response)
        if detail_urls:
            for detail_url in detail_urls:
                canon = canonicalize_http_url(detail_url, preserve_query=False)
                if canon:
                    self._known_programme_urls.add(canon)
            for detail_url in detail_urls:
                yield response.follow(
                    detail_url,
                    callback=self.parse_programme,
                    errback=self.handle_request_error,
                )
            return

        inline_sections = self._extract_inline_programmes(response)
        if inline_sections:
            for section in inline_sections:
                wrapped = (
                    f"<html><body><main><h1>{html.escape(section.title)}</h1>"
                    f"{section.body_html}</main></body></html>"
                )
                sec_html_links, sec_pdfs = discover_secondary_source_links(
                    wrapped,
                    response.url,
                    is_allowed_host=self.is_allowed_host,
                )
                yield from self.emit_with_secondary_sources(
                    response,
                    source_url=response.url,
                    title=section.title,
                    programme_id=section.programme_id,
                    raw_html=wrapped,
                    pdf_urls=list(dict.fromkeys([*section.pdf_urls, *sec_pdfs])),
                    secondary_html_sources=sec_html_links,
                )
            return

        secondary_html, page_pdfs = self.discover_secondary_sources_from_response(response)

        # Clean single-page fallback preserving page PDFs & secondary links
        raw_title = self.extract_title_from_response(
            response,
            selectors=('meta[property="og:title"]::attr(content)', "h1", "title"),
        )
        title = self._clean_programme_title(raw_title) or "Yayasan Sarawak Scholarships"
        yield from self.emit_with_secondary_sources(
            response,
            source_url=response.url,
            title=title,
            programme_id=self._extract_programme_id(response.url) or "yayasan-sarawak-biasiswa",
            raw_html=response.text,
            pdf_urls=page_pdfs,
            secondary_html_sources=secondary_html,
        )

    def parse_programme(self, response):
        """Parse a Yayasan Sarawak programme detail page into RawScholarshipItem."""
        raw_title = self.extract_title_from_response(
            response,
            selectors=(
                'meta[property="og:title"]::attr(content)',
                "h1",
                "title",
            ),
        )
        title = self._clean_programme_title(raw_title)
        programme_id = self._extract_programme_id(response.url)
        soup = BeautifulSoup(response.text, "html.parser")
        root = soup.find("main") or soup.body or soup
        secondary_html, discovered_pdfs = self.discover_secondary_sources_from_response(
            response,
            excluded_urls=self._known_programme_urls,
        )
        pdf_urls = list(
            dict.fromkeys([*extract_pdf_urls_from_node(root, response.url), *discovered_pdfs])
        )
        yield from self.emit_with_secondary_sources(
            response,
            title=title,
            programme_id=programme_id,
            pdf_urls=pdf_urls,
            secondary_html_sources=secondary_html,
        )
