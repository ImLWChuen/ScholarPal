"""Idempotent portal registry synchronization from YAML/core defaults into PostgreSQL.

DB overrides edited by administrators (`is_active`, `schedule`, `crawl_mode`,
`admin_notes`, and non-empty `seed_urls`) ALWAYS take precedence over YAML defaults
so container restarts never reset admin choices.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.scholarship_discovery.models import Source
from app.domain.shared_enums import CrawlMode

logger = logging.getLogger(__name__)

# Dedicated Scrapy spider portals (not routed through generic_malaysia)
CORE_DEDICATED_PORTALS: tuple[dict[str, Any], ...] = (
    {
        "portal_key": "yayasan_khazanah",
        "source_id": "src-yayasan-khazanah",
        "name": "Yayasan Khazanah",
        "base_url": "https://www.yayasankhazanah.com.my",
        "seed_urls": ["https://www.yayasankhazanah.com.my/scholarship-programmes"],
        "spider_name": "yayasan_khazanah",
        "crawl_mode": CrawlMode.AUTOMATED.value,
        "schedule": "0 2 * * *",
        "is_active": True,
        "config": {
            "spider_name": "yayasan_khazanah",
            "portal_key": "yayasan_khazanah",
            "listing_url": "https://www.yayasankhazanah.com.my/scholarship-programmes",
            "crawl_delay": 2,
            "timeout": 15,
        },
    },
    {
        "portal_key": "jpa",
        "source_id": "src-jpa-penajaan",
        "name": "JPA Penajaan (eSila)",
        "base_url": "https://penajaan.jpa.gov.my",
        "seed_urls": ["https://penajaan.jpa.gov.my"],
        "spider_name": "jpa",
        "crawl_mode": CrawlMode.AUTOMATED.value,
        "schedule": "0 3 * * *",
        "is_active": True,
        "config": {
            "spider_name": "jpa",
            "portal_key": "jpa",
            "listing_url": "https://penajaan.jpa.gov.my",
            "crawl_delay": 3,
            "timeout": 20,
        },
    },
    {
        "portal_key": "petronas",
        "source_id": "src-yayasan-petronas",
        "name": "PETRONAS",
        "base_url": "https://www.petronas.com/careers/students-graduates",
        "seed_urls": ["https://www.petronas.com/careers/students-graduates"],
        "spider_name": "petronas",
        "crawl_mode": CrawlMode.AUTOMATED.value,
        "schedule": "0 5 * * *",
        "is_active": True,
        "config": {
            "spider_name": "petronas",
            "portal_key": "petronas",
            "listing_url": "https://www.petronas.com/careers/students-graduates",
            "crawl_delay": 2,
            "timeout": 15,
        },
    },
    {
        "portal_key": "yayasan_sarawak",
        "source_id": "src-yayasan-sarawak",
        "name": "Yayasan Sarawak",
        "base_url": "https://yayasansarawak.org.my",
        "seed_urls": ["https://yayasansarawak.org.my/en/biasiswa/"],
        "spider_name": "yayasan_sarawak",
        "crawl_mode": CrawlMode.AUTOMATED.value,
        "schedule": "0 6 * * *",
        "is_active": True,
        "config": {
            "spider_name": "yayasan_sarawak",
            "portal_key": "yayasan_sarawak",
            "listing_url": "https://yayasansarawak.org.my/en/biasiswa/",
            "crawl_delay": 3,
            "timeout": 20,
        },
    },
)

# Official portals blocked by Cloudflare/WAF 403 -> retained as manual-import-only
# so administrators keep visibility and can ingest snapshots manually (HTML/PDF/URL).
MANUAL_ONLY_PORTALS: tuple[dict[str, Any], ...] = (
    {
        "portal_key": "bnm",
        "source_id": "src-bnm",
        "name": "Bank Negara Malaysia (BNM)",
        "base_url": "https://www.bnm.gov.my/careers/scholarships",
        "seed_urls": ["https://www.bnm.gov.my/careers/scholarships"],
        "spider_name": None,
        "crawl_mode": CrawlMode.MANUAL_IMPORT_ONLY.value,
        "schedule": "0 4 * * *",
        "is_active": False,
        "admin_notes": (
            "Cloudflare/WAF returns HTTP 403 to automated crawlers. "
            "Use Manual Import (HTML/PDF) when new cycles open."
        ),
        "config": {"portal_key": "bnm"},
    },
    {
        "portal_key": "sin_chew_edu_fund",
        "source_id": "src-sin-chew-edu-fund",
        "name": "Sin Chew Daily Education Fund",
        "base_url": "https://scedufund.sinchew.com.my",
        "seed_urls": ["https://scedufund.sinchew.com.my/en/index.php"],
        "spider_name": None,
        "crawl_mode": CrawlMode.MANUAL_IMPORT_ONLY.value,
        "schedule": "0 9 * * *",
        "is_active": False,
        "admin_notes": (
            "WAF/bot protection blocks automated crawling (HTTP 403). "
            "Use Manual Import (HTML/PDF) for annual updates."
        ),
        "config": {"portal_key": "sin_chew_edu_fund"},
    },
)


def bundled_portal_registry_path() -> Path:
    """Backend-local copy of `portal_registry.yaml` for standalone deployments (e.g. Vercel)."""
    return Path(__file__).resolve().parents[1] / "data" / "portal_registry.yaml"


def default_portal_registry_path() -> Path:
    crawler_path = Path(settings.CRAWLER_WORKDIR) / "crawler" / "portal_registry.yaml"
    if crawler_path.is_file():
        return crawler_path
    return bundled_portal_registry_path()


def load_yaml_portals(registry_path: Path | None = None) -> list[dict[str, Any]]:
    """Read portal definitions from `crawler/crawler/portal_registry.yaml`."""
    path = registry_path or default_portal_registry_path()
    if not path.is_file():
        logger.warning("Portal registry YAML not found at %s", path)
        return []

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = dict(raw.get("defaults") or {})
    entries: list[dict[str, Any]] = []
    for item in raw.get("portals") or []:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        merged = {**defaults, **item}
        portal_key = str(merged["key"]).strip().lower()
        source_id = str(merged.get("source_id") or f"src-{portal_key.replace('_', '-')}")
        start_urls = [str(u).strip() for u in (merged.get("start_urls") or []) if str(u).strip()]
        base_url = str(merged.get("base_url") or (start_urls[0] if start_urls else "")).strip()
        crawl_mode = str(merged.get("crawl_mode") or CrawlMode.AUTOMATED.value).strip().lower()
        if crawl_mode not in {CrawlMode.AUTOMATED.value, CrawlMode.MANUAL_IMPORT_ONLY.value}:
            crawl_mode = CrawlMode.AUTOMATED.value
        entries.append(
            {
                "portal_key": portal_key,
                "source_id": source_id,
                "name": str(merged.get("provider_name") or portal_key),
                "base_url": base_url,
                "seed_urls": start_urls or ([base_url] if base_url else []),
                "spider_name": (
                    None if crawl_mode == CrawlMode.MANUAL_IMPORT_ONLY.value else "generic_malaysia"
                ),
                "crawl_mode": crawl_mode,
                "schedule": str(merged.get("schedule") or "0 7 * * *"),
                "is_active": bool(merged.get("is_active", True))
                and crawl_mode == CrawlMode.AUTOMATED.value,
                "admin_notes": merged.get("admin_notes"),
                "config": {
                    "spider_name": (
                        None
                        if crawl_mode == CrawlMode.MANUAL_IMPORT_ONLY.value
                        else "generic_malaysia"
                    ),
                    "portal_key": portal_key,
                    "listing_url": start_urls[0] if start_urls else base_url,
                    "crawl_delay": merged.get("crawl_delay", 2),
                    "timeout": merged.get("timeout", 20),
                },
            }
        )
    return entries


async def sync_portal_registry_to_db(
    db: AsyncSession,
    *,
    registry_path: Path | None = None,
    include_core_portals: bool = True,
    include_manual_portals: bool = True,
) -> dict[str, int]:
    """
    Idempotently seed new portal definitions into `sources` WITHOUT overwriting
    admin-edited DB values (`is_active`, `schedule`, `crawl_mode`, `admin_notes`,
    or existing `seed_urls`).
    """
    definitions: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    if include_core_portals:
        for entry in CORE_DEDICATED_PORTALS:
            definitions.append(entry)
            seen_keys.add(entry["portal_key"])

    for entry in load_yaml_portals(registry_path):
        if entry["portal_key"] not in seen_keys:
            definitions.append(entry)
            seen_keys.add(entry["portal_key"])

    if include_manual_portals:
        for entry in MANUAL_ONLY_PORTALS:
            if entry["portal_key"] not in seen_keys:
                definitions.append(entry)
                seen_keys.add(entry["portal_key"])

    inserted = 0
    preserved = 0
    for item in definitions:
        existing = await db.scalar(
            select(Source).where(
                or_(Source.id == item["source_id"], Source.portal_key == item["portal_key"])
            )
        )
        if existing is None:
            db.add(
                Source(
                    id=item["source_id"],
                    portal_key=item["portal_key"],
                    name=item["name"],
                    base_url=item["base_url"],
                    seed_urls=list(item.get("seed_urls") or []),
                    spider_name=item.get("spider_name"),
                    crawl_mode=item.get("crawl_mode", CrawlMode.AUTOMATED.value),
                    config=dict(item.get("config") or {}),
                    schedule=item.get("schedule", "0 7 * * *"),
                    is_active=bool(item.get("is_active", True)),
                    admin_notes=item.get("admin_notes"),
                )
            )
            inserted += 1
        else:
            # Preserve admin overrides: only backfill NULL structural metadata
            if not existing.portal_key:
                existing.portal_key = item["portal_key"]
            if not existing.spider_name and item.get("spider_name"):
                existing.spider_name = item["spider_name"]
            if not existing.seed_urls and item.get("seed_urls"):
                existing.seed_urls = list(item["seed_urls"])
            preserved += 1

    await db.commit()
    return {"inserted": inserted, "preserved": preserved}
