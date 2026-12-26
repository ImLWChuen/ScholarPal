"""Normalize comparison_sets with comparison_set_items bridge entity and Supabase RLS

Revision ID: 0021_comparison_set_items
Revises: 0020_email_notifications
Create Date: 2026-12-26 23:55:00.000000
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa

from alembic import context, op

revision: str = "0021_comparison_set_items"
down_revision: str | None = "0020_email_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OFFER_PREFIX = "offer:"

_PG_BACKFILL_SQL = """
WITH raw_tokens AS (
    SELECT
        cs.id AS comparison_set_id,
        btrim(elem.val #>> '{}') AS token,
        elem.ord
    FROM public.comparison_sets cs
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE
            WHEN cs.scholarship_ids IS NOT NULL
                 AND jsonb_typeof(cs.scholarship_ids::jsonb) = 'array'
            THEN cs.scholarship_ids::jsonb
            ELSE '[]'::jsonb
        END
    ) WITH ORDINALITY AS elem(val, ord)
    WHERE jsonb_typeof(elem.val) = 'string'
      AND btrim(elem.val #>> '{}') <> ''
),
parsed AS (
    SELECT
        comparison_set_id,
        CASE
            WHEN token LIKE 'offer:%' THEN 'award_offer'
            ELSE 'scholarship'
        END AS item_type,
        CASE
            WHEN token LIKE 'offer:%' THEN btrim(substr(token, 7))
            ELSE token
        END AS item_ref_id,
        ord
    FROM raw_tokens
),
deduped AS (
    SELECT
        comparison_set_id,
        item_type,
        item_ref_id,
        MIN(ord) AS first_ord
    FROM parsed
    WHERE item_ref_id <> ''
    GROUP BY comparison_set_id, item_type, item_ref_id
),
numbered AS (
    SELECT
        comparison_set_id,
        item_type,
        item_ref_id,
        (
            ROW_NUMBER() OVER (
                PARTITION BY comparison_set_id ORDER BY first_ord ASC
            ) - 1
        )::integer AS position
    FROM deduped
)
INSERT INTO public.comparison_set_items (
    id,
    comparison_set_id,
    scholarship_id,
    award_offer_id,
    item_type,
    item_ref_id,
    position
)
SELECT
    'cmpi_' || substr(
        md5(n.comparison_set_id || ':' || n.item_type || ':' || n.item_ref_id),
        1,
        24
    ),
    n.comparison_set_id,
    CASE
        WHEN n.item_type = 'scholarship'
             AND EXISTS (SELECT 1 FROM public.scholarships s WHERE s.id = n.item_ref_id)
        THEN n.item_ref_id
        ELSE NULL
    END,
    CASE
        WHEN n.item_type = 'award_offer'
             AND EXISTS (SELECT 1 FROM public.award_offers ao WHERE ao.id = n.item_ref_id)
        THEN n.item_ref_id
        ELSE NULL
    END,
    n.item_type,
    n.item_ref_id,
    n.position
FROM numbered n
"""

_PG_DOWNGRADE_RESTORE_SQL = """
UPDATE public.comparison_sets cs
SET scholarship_ids = COALESCE(
    (
        SELECT json_agg(
            CASE
                WHEN csi.item_type = 'award_offer' THEN 'offer:' || csi.item_ref_id
                ELSE csi.item_ref_id
            END
            ORDER BY csi.position ASC
        )
        FROM public.comparison_set_items csi
        WHERE csi.comparison_set_id = cs.id
    ),
    '[]'::json
)
"""


def _parse_tokens(raw_value: object) -> list[str]:
    if isinstance(raw_value, list):
        return [tok for tok in raw_value if isinstance(tok, str)]
    if isinstance(raw_value, str):
        try:
            decoded = json.loads(raw_value)
        except json.JSONDecodeError:
            return []
        if isinstance(decoded, list):
            return [tok for tok in decoded if isinstance(tok, str)]
    return []


def _create_comparison_set_items_table() -> None:
    op.create_table(
        "comparison_set_items",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("comparison_set_id", sa.String(), nullable=False),
        sa.Column("scholarship_id", sa.String(), nullable=True),
        sa.Column("award_offer_id", sa.String(), nullable=True),
        sa.Column("item_type", sa.String(length=32), nullable=False),
        sa.Column("item_ref_id", sa.String(length=128), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "item_type IN ('scholarship', 'award_offer')",
            name="ck_comparison_set_items_type",
        ),
        sa.CheckConstraint(
            "NOT (scholarship_id IS NOT NULL AND award_offer_id IS NOT NULL)",
            name="ck_comparison_set_items_exclusive_target",
        ),
        sa.CheckConstraint(
            "position >= 0",
            name="ck_comparison_set_items_position_nonneg",
        ),
        sa.ForeignKeyConstraint(
            ["comparison_set_id"],
            ["comparison_sets.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scholarship_id"],
            ["scholarships.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["award_offer_id"],
            ["award_offers.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "comparison_set_id",
            "position",
            name="uq_comparison_set_items_set_pos",
        ),
        sa.UniqueConstraint(
            "comparison_set_id",
            "item_type",
            "item_ref_id",
            name="uq_comparison_set_items_set_ref",
        ),
    )
    op.create_index(
        "ix_comparison_set_items_comparison_set_id",
        "comparison_set_items",
        ["comparison_set_id"],
    )
    op.create_index(
        "ix_comparison_set_items_scholarship_id",
        "comparison_set_items",
        ["scholarship_id"],
    )
    op.create_index(
        "ix_comparison_set_items_award_offer_id",
        "comparison_set_items",
        ["award_offer_id"],
    )


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        # Exclude concurrent writers on comparison_sets for the entire transaction so no
        # legacy write can land between reading scholarship_ids and dropping the column.
        # Pure set-based SQL also guarantees offline (--sql) scripts preserve all items.
        op.execute("LOCK TABLE public.comparison_sets IN ACCESS EXCLUSIVE MODE")
        op.execute(
            "DELETE FROM public.comparison_sets "
            "WHERE student_id NOT IN (SELECT id FROM public.users)"
        )
        _create_comparison_set_items_table()
        op.execute(_PG_BACKFILL_SQL)
        op.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'fk_comparison_sets_student_id'
                    AND conrelid = 'public.comparison_sets'::regclass
                ) THEN
                    ALTER TABLE public.comparison_sets
                    ADD CONSTRAINT fk_comparison_sets_student_id
                    FOREIGN KEY (student_id) REFERENCES public.users(id) ON DELETE CASCADE;
                END IF;
            END $$
            """
        )
        op.drop_column("comparison_sets", "scholarship_ids")

        # Mandatory Supabase RLS hardening matching 0019 & 0020
        op.execute('ALTER TABLE IF EXISTS public."comparison_set_items" ENABLE ROW LEVEL SECURITY')
        op.execute(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    EXECUTE 'REVOKE ALL ON TABLE public."comparison_set_items" FROM anon';
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    EXECUTE 'REVOKE ALL ON TABLE public."comparison_set_items" FROM authenticated';
                END IF;
            END $$
            """
        )
        return

    if context.is_offline_mode():
        raise RuntimeError(
            "Offline SQL generation for 0021_comparison_set_items is only supported on PostgreSQL."
        )

    # SQLite / non-PostgreSQL online path: read into memory before batch_alter_table so
    # SQLite's table rebuild cannot trigger ON DELETE CASCADE on newly inserted bridge rows.
    bind.execute(
        sa.text("DELETE FROM comparison_sets WHERE student_id NOT IN (SELECT id FROM users)")
    )
    valid_scholarships = {
        row[0] for row in bind.execute(sa.text("SELECT id FROM scholarships")).fetchall()
    }
    valid_offers = {
        row[0] for row in bind.execute(sa.text("SELECT id FROM award_offers")).fetchall()
    }
    boards = bind.execute(sa.text("SELECT id, scholarship_ids FROM comparison_sets")).fetchall()

    backfill_rows: list[dict[str, object]] = []
    for board_id, raw_tokens in boards:
        seen: set[tuple[str, str]] = set()
        pos = 0
        for token in _parse_tokens(raw_tokens):
            cleaned = token.strip()
            if not cleaned:
                continue
            if cleaned.startswith(_OFFER_PREFIX):
                item_type = "award_offer"
                ref_id = cleaned.removeprefix(_OFFER_PREFIX).strip()
                if not ref_id or (item_type, ref_id) in seen:
                    continue
                scholarship_fk = None
                offer_fk = ref_id if ref_id in valid_offers else None
            else:
                item_type = "scholarship"
                ref_id = cleaned
                if (item_type, ref_id) in seen:
                    continue
                scholarship_fk = ref_id if ref_id in valid_scholarships else None
                offer_fk = None
            seen.add((item_type, ref_id))
            backfill_rows.append(
                {
                    "id": f"cmpi_{uuid4().hex}",
                    "comparison_set_id": board_id,
                    "scholarship_id": scholarship_fk,
                    "award_offer_id": offer_fk,
                    "item_type": item_type,
                    "item_ref_id": ref_id,
                    "position": pos,
                }
            )
            pos += 1

    with op.batch_alter_table("comparison_sets") as batch_op:
        batch_op.create_foreign_key(
            "fk_comparison_sets_student_id",
            "users",
            ["student_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.drop_column("scholarship_ids")

    _create_comparison_set_items_table()

    if backfill_rows:
        insert_stmt = sa.text(
            "INSERT INTO comparison_set_items ("
            "  id, comparison_set_id, scholarship_id, award_offer_id, "
            "  item_type, item_ref_id, position"
            ") VALUES ("
            "  :id, :comparison_set_id, :scholarship_id, :award_offer_id, "
            "  :item_type, :item_ref_id, :position"
            ")"
        )
        for row_params in backfill_rows:
            bind.execute(insert_stmt, row_params)


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        # Exclude concurrent writers on both tables until bridge items are restored to JSON.
        op.execute(
            "LOCK TABLE public.comparison_sets, public.comparison_set_items "
            "IN ACCESS EXCLUSIVE MODE"
        )
        op.execute(
            "ALTER TABLE public.comparison_sets "
            "DROP CONSTRAINT IF EXISTS fk_comparison_sets_student_id"
        )
        op.add_column(
            "comparison_sets",
            sa.Column(
                "scholarship_ids",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'[]'::json"),
            ),
        )
        op.execute(_PG_DOWNGRADE_RESTORE_SQL)
        op.alter_column("comparison_sets", "scholarship_ids", server_default=None)
        op.execute('ALTER TABLE IF EXISTS public."comparison_set_items" DISABLE ROW LEVEL SECURITY')
        op.drop_index("ix_comparison_set_items_award_offer_id", table_name="comparison_set_items")
        op.drop_index("ix_comparison_set_items_scholarship_id", table_name="comparison_set_items")
        op.drop_index(
            "ix_comparison_set_items_comparison_set_id",
            table_name="comparison_set_items",
        )
        op.drop_table("comparison_set_items")
        return

    if context.is_offline_mode():
        raise RuntimeError(
            "Offline SQL generation for 0021_comparison_set_items is only supported on PostgreSQL."
        )

    rows = bind.execute(
        sa.text(
            "SELECT comparison_set_id, item_type, item_ref_id "
            "FROM comparison_set_items "
            "ORDER BY comparison_set_id, position ASC"
        )
    ).fetchall()
    grouped: dict[str, list[str]] = {}
    for board_id, item_type, item_ref_id in rows:
        tok = f"{_OFFER_PREFIX}{item_ref_id}" if item_type == "award_offer" else item_ref_id
        grouped.setdefault(board_id, []).append(tok)

    op.drop_index("ix_comparison_set_items_award_offer_id", table_name="comparison_set_items")
    op.drop_index("ix_comparison_set_items_scholarship_id", table_name="comparison_set_items")
    op.drop_index("ix_comparison_set_items_comparison_set_id", table_name="comparison_set_items")
    op.drop_table("comparison_set_items")

    with op.batch_alter_table("comparison_sets") as batch_op:
        batch_op.drop_constraint("fk_comparison_sets_student_id", type_="foreignkey")
        batch_op.add_column(
            sa.Column(
                "scholarship_ids",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'[]'"),
            )
        )

    for board_id, tokens in grouped.items():
        bind.execute(
            sa.text("UPDATE comparison_sets SET scholarship_ids = :tokens WHERE id = :board_id"),
            {"tokens": json.dumps(tokens), "board_id": board_id},
        )
