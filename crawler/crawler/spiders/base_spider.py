"""
Base spider template for Malaysian scholarship portals.
"""

from datetime import UTC, datetime
from typing import ClassVar

import scrapy

from crawler.items import RawScholarshipItem


class BaseScholarshipSpider(scrapy.Spider):
    name = "base_scholarship"
    allowed_domains: ClassVar[list[str]] = ["example.com.my"]
    start_urls: ClassVar[list[str]] = ["https://example.com.my/scholarships"]
    provider_name = "Example Provider"

    def extract_title_from_response(self, response) -> str:
        """Return a cleaned page title from common HTML title elements."""
        for selector in (
            "h1::text",
            'meta[property="og:title"]::attr(content)',
            "title::text",
        ):
            raw = response.css(selector).get(default="").strip()
            if raw:
                return raw
        return ""

    def build_raw_item(
        self,
        response,
        *,
        title: str | None = None,
        programme_id: str | None = None,
        raw_html: str | None = None,
        freshness: str = "fresh",
    ) -> RawScholarshipItem:
        """Assemble a common RawScholarshipItem payload from a Scrapy response."""
        item = RawScholarshipItem()
        item["source_url"] = response.url
        item["provider_name"] = self.provider_name
        item["programme_id"] = programme_id
        item["raw_html"] = response.text if raw_html is None else raw_html
        item["extracted_title"] = (
            title.strip() if title is not None else self.extract_title_from_response(response)
        )
        item["crawled_at"] = datetime.now(UTC).isoformat()
        item["http_status"] = response.status
        item["freshness"] = freshness
        return item

    def parse(self, response):
        yield self.build_raw_item(response)
