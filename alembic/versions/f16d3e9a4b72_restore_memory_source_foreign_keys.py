"""ensure base conversation foreign keys remain alongside owner constraints

Revision ID: f16d3e9a4b72
Revises: f15b2d8a6c40
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f16d3e9a4b72"
down_revision: str | None = "f15b2d8a6c40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("conversation_summaries", "memory_candidates"):
        has_direct_conversation_fk = any(
            item["constrained_columns"] == ["conversation_id"]
            and item["referred_table"] == "conversations"
            and item["referred_columns"] == ["id"]
            for item in inspector.get_foreign_keys(table)
        )
        if not has_direct_conversation_fk:
            op.create_foreign_key(
                f"{table}_conversation_id_fkey",
                table,
                "conversations",
                ["conversation_id"],
                ["id"],
                ondelete="CASCADE",
            )


def downgrade() -> None:
    # These single-column constraints are part of the base memory table revision.
    # Keep them after downgrade because that earlier schema requires them.
    pass
