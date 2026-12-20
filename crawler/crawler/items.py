"""
Scrapy Item definitions for crawled scholarship documents.
"""

import scrapy


class RawScholarshipItem(scrapy.Item):
    source_id = scrapy.Field()
    source_url = scrapy.Field()
    provider_name = scrapy.Field()
    programme_id = scrapy.Field()
    raw_html = scrapy.Field()
    extracted_text = scrapy.Field()
    extracted_title = scrapy.Field()
    content_hash = scrapy.Field()
    attachment_urls = scrapy.Field()
    attachments = scrapy.Field()
    attachment_warnings = scrapy.Field()
    secondary_documents = scrapy.Field()
    source_documents = scrapy.Field()
    crawled_at = scrapy.Field()
    http_status = scrapy.Field()
    freshness = scrapy.Field()  # "fresh" or "uncertain"
    retrieval_status = scrapy.Field()  # "success" or "failed"
    error = scrapy.Field()
