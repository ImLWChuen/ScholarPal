"""
Middleware components for ScholarPal crawler.
"""

from scrapy import signals
from scrapy.exceptions import IgnoreRequest


class ScholarPalSpiderMiddleware:
    @classmethod
    def from_crawler(cls, crawler):
        s = cls()
        crawler.signals.connect(s.spider_opened, signal=signals.spider_opened)
        return s

    def spider_opened(self, spider):
        spider.logger.info(f"Spider opened: {spider.name}")


class ScholarPalDownloaderMiddleware:
    @classmethod
    def from_crawler(cls, crawler):
        s = cls()
        crawler.signals.connect(s.spider_opened, signal=signals.spider_opened)
        return s

    def process_request(self, request, spider):
        if (
            request.meta.get("enforce_allowed_domains")
            and hasattr(spider, "is_allowed_host")
            and not spider.is_allowed_host(request.url)
        ):
            raise IgnoreRequest(f"Blocked off-domain request: {request.url}")
        return None

    def spider_opened(self, spider):
        spider.logger.info(f"Downloader opened: {spider.name}")
