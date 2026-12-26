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


def upgrade() -> None:
    bind = op.get_bind()
    backfill_rows: list[dict[str, object]] = []

    if not context.is_offline_mode():
        # Prune orphan comparison_sets whose student_id does not exist in users before adding FK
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

    # Alter comparison_sets BEFORE creating/populating comparison_set_items so SQLite's
    # table rebuild cannot trigger ON DELETE CASCADE on newly inserted bridge rows.
    if bind.dialect.name == "postgresql":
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
            END $$;
            """
        )
        op.drop_column("comparison_sets", "scholarship_ids")
    else:
        with op.batch_alter_table("comparison_sets") as batch_op:
            batch_op.create_foreign_key(
                "fk_comparison_sets_student_id",
                "users",
                ["student_id"],
                ["id"],
                ondelete="CASCADE",
            )
            batch_op.drop_column("scholarship_ids")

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

    if backfill_rows and not context.is_offline_mode():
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

    # Mandatory Supabase RLS hardening matching 0019 & 0020
    if bind.dialect.name == "postgresql":
        op.execute('ALTER TABLE IF EXISTS public."comparison_set_items" ENABLE ROW LEVEL SECURITY;')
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
            END $$;
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    grouped: dict[str, list[str]] = {}
    if not context.is_offline_mode():
        rows = bind.execute(
            sa.text(
                "SELECT comparison_set_id, item_type, item_ref_id "
                "FROM comparison_set_items "
                "ORDER BY comparison_set_id, position ASC"
            )
        ).fetchall()
        for board_id, item_type, item_ref_id in rows:
            tok = f"{_OFFER_PREFIX}{item_ref_id}" if item_type == "award_offer" else item_ref_id
            grouped.setdefault(board_id, []).append(tok)

    if bind.dialect.name == "postgresql":
        op.execute(
            'ALTER TABLE IF EXISTS public."comparison_set_items" DISABLE ROW LEVEL SECURITY;'
        )

    op.drop_index("ix_comparison_set_items_award_offer_id", table_name="comparison_set_items")
    op.drop_index("ix_comparison_set_items_scholarship_id", table_name="comparison_set_items")
    op.drop_index("ix_comparison_set_items_comparison_set_id", table_name="comparison_set_items")
    op.drop_table("comparison_set_items")

    if bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE public.comparison_sets "
            "DROP CONSTRAINT IF EXISTS fk_comparison_sets_student_id;"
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
    else:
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

    if grouped and not context.is_offline_mode():
        for board_id, tokens in grouped.items():
            bind.execute(
                sa.text(
                    "UPDATE comparison_sets SET scholarship_ids = :tokens WHERE id = :board_id"
                ),
                {"tokens": json.dumps(tokens), "board_id": board_id},
            )

    if bind.dialect.name == "postgresql":
        op.alter_column("comparison_sets", "scholarship_ids", server_default=None)
