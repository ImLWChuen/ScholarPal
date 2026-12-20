"""
Config-driven generic spider for smaller Malaysia-only scholarship portals.

Backed by `crawler/crawler/portal_registry.yaml`, reuses `BaseScholarshipSpider`
domain guards, depth-1 secondary FAQ/T&C/PDF harvesting (`emit_with_secondary_sources`),
shared per-run FAQ cache, and zero-item failure telemetry.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urljoin, urlparse

import yaml
from bs4 import BeautifulSoup

from crawler.spiders.base_spider import (
    BaseScholarshipSpider,
    canonicalize_http_url,
    clean_portal_title,
    extract_programme_id_from_url,
)

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().parents[1] / "portal_registry.yaml"


def load_portal_registry(registry_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load portal configurations keyed by `key` from `portal_registry.yaml`."""
    path = registry_path or DEFAULT_REGISTRY_PATH
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = dict(data.get("defaults") or {})
    portals: dict[str, dict[str, Any]] = {}
    for entry in data.get("portals") or []:
        if not isinstance(entry, dict) or not entry.get("key"):
            continue
        merged = {**defaults, **entry}
        portals[str(entry["key"])] = merged
    return portals


class GenericMalaysiaPortalSpider(BaseScholarshipSpider):
    """Config-driven Scrapy spider for smaller Malaysian scholarship portals."""

    name = "generic_malaysia"
    provider_name = "Malaysia Scholarship Portal"
    default_source_id: str | None = None
    allowed_domains: ClassVar[list[str]] = []
    start_urls: ClassVar[list[str]] = []

    def __init__(
        self,
        *args,
        portal_key: str | None = None,
        source_id: str | None = None,
        listing_url: str | None = None,
        registry_path: str | None = None,
        **kwargs,
    ) -> None:
        registry = load_portal_registry(Path(registry_path) if registry_path else None)
        if not portal_key:
            raise ValueError(
                "GenericMalaysiaPortalSpider requires -a portal_key=<key>. "
                f"Available keys: {', '.join(sorted(registry))}"
            )
        if portal_key not in registry:
            raise ValueError(
                f"Unknown portal_key '{portal_key}'. "
                f"Available keys: {', '.join(sorted(registry))}"
            )

        cfg = registry[portal_key]
        self.portal_key = portal_key
        self.portal_config = cfg
        self.provider_name = str(cfg.get("provider_name") or self.provider_name)
        self.default_source_id = str(cfg.get("source_id") or "") or None
        self.allowed_domains = list(cfg.get("allowed_domains") or [])
        self.start_urls = list(cfg.get("start_urls") or [])
        self.mode = str(cfg.get("mode") or "single_page")
        self.link_scope_selector = str(
            cfg.get("link_scope_selector") or "main, article, .entry-content"
        )
        self.include_patterns = [
            re.compile(pat, re.IGNORECASE) for pat in (cfg.get("include_path_patterns") or [])
        ]
        self.exclude_patterns = [
            re.compile(pat, re.IGNORECASE) for pat in (cfg.get("exclude_path_patterns") or [])
        ]
        self.title_suffixes = tuple(str(s) for s in (cfg.get("title_suffixes") or ()))
        self.harvest_secondary_sources = bool(cfg.get("harvest_secondary_sources", True))
        self.secondary_seed_urls: list[dict[str, str]] = [
            dict(entry)
            for entry in (cfg.get("secondary_seed_urls") or [])
            if isinstance(entry, dict) and entry.get("url")
        ]
        self.configured_programme_id: str | None = cfg.get("programme_id") or None
        self._known_programme_urls: set[str] = set()

        super().__init__(
            *args,
            source_id=source_id or self.default_source_id,
            listing_url=listing_url,
            **kwargs,
        )

    def _discover_detail_urls(self, response) -> list[str]:
        """Extract internal programme detail URLs matching portal include/exclude rules."""
        soup = BeautifulSoup(response.text, "html.parser")
        roots = soup.select(self.link_scope_selector)
        if not roots:
            roots = [soup.find("main") or soup.body or soup]

        current_canon = canonicalize_http_url(response.url, preserve_query=False)
        seen: set[str] = set()
        urls: list[str] = []

        for root in roots:
            for anchor in root.select("a[href]"):
                raw_href = str(anchor.get("href") or "").strip()
                if not raw_href or raw_href.startswith(("#", "mailto:", "tel:", "javascript:")):
                    continue
                abs_url = urljoin(response.url, raw_href)
                if not self.is_allowed_host(abs_url):
                    continue
                parsed = urlparse(abs_url)
                if parsed.path.lower().endswith(".pdf"):
                    continue
                canon = canonicalize_http_url(abs_url, preserve_query=False)
                if not canon or canon == current_canon or canon in seen:
                    continue
                path = parsed.path or "/"
                if self.exclude_patterns and any(pat.search(path) for pat in self.exclude_patterns):
                    continue
                if self.include_patterns and not any(
                    pat.search(path) for pat in self.include_patterns
                ):
                    continue
                seen.add(canon)
                urls.append(canon)
        return urls

    def _emit_page(self, response, *, programme_id: str | None = None):
        raw_title = self.extract_title_from_response(
            response,
            selectors=(
                "main h1",
                "article h1",
                "h1",
                'meta[property="og:title"]::attr(content)',
                "title",
            ),
        )
        title = (
            clean_portal_title(raw_title, suffixes=self.title_suffixes)
            or self.provider_name
        )
        resolved_pid = (
            programme_id
            or self.configured_programme_id
            or extract_programme_id_from_url(response.url, strip_html_ext=True)
            or self.portal_key
        )

        if self.harvest_secondary_sources:
            secondary_html, pdf_urls = self.discover_secondary_sources_from_response(
                response,
                excluded_urls=self._known_programme_urls,
            )
            yield from self.emit_with_secondary_sources(
                response,
                title=title,
                programme_id=resolved_pid,
                pdf_urls=pdf_urls,
                secondary_html_sources=secondary_html,
                secondary_seed_urls=self.secondary_seed_urls,
            )
            return

        yield self.build_raw_item(
            response,
            title=title,
            programme_id=resolved_pid,
        )

    def parse(self, response):
        """Crawl single-page or hub-and-details portal according to registry config."""
        if self.mode == "hub_and_details":
            detail_urls = self._discover_detail_urls(response)
            if detail_urls:
                self._known_programme_urls.update(detail_urls)
                for url in detail_urls:
                    yield response.follow(
                        url,
                        callback=self.parse_programme,
                        errback=self.handle_request_error,
                    )
                return

        yield from self._emit_page(response)

    def parse_programme(self, response):
        """Parse an individual programme detail page discovered from a hub."""
        pid = extract_programme_id_from_url(response.url, strip_html_ext=True)
        yield from self._emit_page(response, programme_id=pid)
