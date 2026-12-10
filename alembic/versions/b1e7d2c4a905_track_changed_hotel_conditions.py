"""track changed hotel rate conditions during verification

Revision ID: b1e7d2c4a905
Revises: a812c09fa10e
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b1e7d2c4a905"
down_revision: str | None = "a812c09fa10e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "price_verifications",
        sa.Column(
            "conditions_changed", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("price_verifications", "conditions_changed")
