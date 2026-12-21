"""Phase 4: source health metadata, locking columns, and granular retrieval outcomes

Revision ID: 0017_source_health_and_outcomes
Revises: 0016_persistent_refresh_sessions
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017_source_health_and_outcomes"
down_revision: str | None = "0016_persistent_refresh_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _derive_portal_key(source_id: str, config: dict) -> str:
    cfg_key = config.get("portal_key")
    if isinstance(cfg_key, str) and cfg_key.strip():
        return cfg_key.strip().lower()
    spider = config.get("spider_name")
    if isinstance(spider, str) and spider.strip() and spider.strip() != "generic_malaysia":
        return spider.strip().lower()
    return source_id.removeprefix("src-").replace("-", "_").lower()[:64]


def upgrade() -> None:
    # 1. Extend sources with health, crawl_mode, portal_key, seed_urls, and single-run lease columns
    op.add_column("sources", sa.Column("portal_key", sa.String(length=64), nullable=True))
    op.add_column("sources", sa.Column("seed_urls", sa.JSON(), nullable=True))
    op.add_column("sources", sa.Column("spider_name", sa.String(length=64), nullable=True))
    op.add_column(
        "sources",
        sa.Column(
            "crawl_mode",
            sa.String(length=32),
            nullable=False,
            server_default="automated",
        ),
    )
    op.add_column(
        "sources",
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "sources", sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "sources", sa.Column("last_successful_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("sources", sa.Column("last_outcome", sa.String(length=32), nullable=True))
    op.add_column("sources", sa.Column("last_http_status", sa.Integer(), nullable=True))
    op.add_column("sources", sa.Column("last_error_summary", sa.Text(), nullable=True))
    op.add_column("sources", sa.Column("last_item_count", sa.Integer(), nullable=True))
    op.add_column("sources", sa.Column("admin_notes", sa.Text(), nullable=True))
    op.add_column("sources", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sources", sa.Column("lock_token", sa.String(length=64), nullable=True))
    op.add_column("sources", sa.Column("active_run_id", sa.String(length=64), nullable=True))

    op.create_index("ix_sources_portal_key", "sources", ["portal_key"], unique=True)

    # 2. Extend retrievals with granular outcome taxonomy, origin, and item_count
    op.add_column("retrievals", sa.Column("outcome", sa.String(length=32), nullable=True))
    op.add_column(
        "retrievals",
        sa.Column(
            "retrieval_origin",
            sa.String(length=32),
            nullable=False,
            server_default="automated_crawl",
        ),
    )
    op.add_column("retrievals", sa.Column("item_count", sa.Integer(), nullable=True))
    op.create_index("ix_retrievals_outcome", "retrievals", ["outcome"], unique=False)

    # 3. Backfill existing source rows safely without clobbering existing data
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, base_url, config, last_retrieved_at FROM sources")
    ).fetchall()
    used_keys: set[str] = set()
    for row in rows:
        source_id = row[0]
        base_url = row[1]
        raw_cfg = row[2]
        if isinstance(raw_cfg, str):
            try:
                cfg = json.loads(raw_cfg)
            except Exception:
                cfg = {}
        elif isinstance(raw_cfg, dict):
            cfg = raw_cfg
        else:
            cfg = {}

        base_key = _derive_portal_key(source_id, cfg)
        portal_key = base_key
        suffix = 2
        while portal_key in used_keys:
            portal_key = f"{base_key[:58]}_{suffix}"
            suffix += 1
        used_keys.add(portal_key)

        spider_name = cfg.get("spider_name") if isinstance(cfg.get("spider_name"), str) else None
        listing_url = cfg.get("listing_url") if isinstance(cfg.get("listing_url"), str) else None
        seeds = [listing_url] if listing_url else ([base_url] if base_url else [])
        conn.execute(
            sa.text(
                "UPDATE sources SET portal_key = :pk, spider_name = :sn, seed_urls = :seeds, "
                "last_attempted_at = :lra WHERE id = :sid"
            ),
            {
                "pk": portal_key,
                "sn": spider_name,
                "seeds": json.dumps(seeds),
                "lra": row[3],
                "sid": source_id,
            },
        )

    # Backfill outcome for historical retrieval rows
    conn.execute(
        sa.text(
            "UPDATE retrievals SET outcome = 'success_with_items' "
            "WHERE status = 'success' AND outcome IS NULL"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE retrievals SET outcome = 'blocked_403' "
            "WHERE status = 'failed' AND outcome IS NULL AND http_status_code IN (403, 429)"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE retrievals SET outcome = 'timeout' "
            "WHERE status = 'failed' AND outcome IS NULL "
            "AND (http_status_code IN (408, 504) OR LOWER(COALESCE(error, '')) LIKE '%timeout%')"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE retrievals SET outcome = 'network_error' "
            "WHERE status = 'failed' AND outcome IS NULL"
        )
    )


def downgrade() -> None:
    op.drop_index("ix_retrievals_outcome", table_name="retrievals")
    op.drop_column("retrievals", "item_count")
    op.drop_column("retrievals", "retrieval_origin")
    op.drop_column("retrievals", "outcome")

    op.drop_index("ix_sources_portal_key", table_name="sources")
    op.drop_column("sources", "active_run_id")
    op.drop_column("sources", "lock_token")
    op.drop_column("sources", "locked_until")
    op.drop_column("sources", "admin_notes")
    op.drop_column("sources", "last_item_count")
    op.drop_column("sources", "last_error_summary")
    op.drop_column("sources", "last_http_status")
    op.drop_column("sources", "last_outcome")
    op.drop_column("sources", "last_successful_at")
    op.drop_column("sources", "last_attempted_at")
    op.drop_column("sources", "consecutive_failures")
    op.drop_column("sources", "crawl_mode")
    op.drop_column("sources", "spider_name")
    op.drop_column("sources", "seed_urls")
    op.drop_column("sources", "portal_key")
