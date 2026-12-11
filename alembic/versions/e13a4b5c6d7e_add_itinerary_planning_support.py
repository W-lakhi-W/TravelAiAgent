"""add trip planning metadata and itinerary versions

Revision ID: e13a4b5c6d7e
Revises: d2f7a913c840
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e13a4b5c6d7e"
down_revision: str | None = "d2f7a913c840"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "trips",
        sa.Column(
            "planning_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "trips",
        sa.Column(
            "budget_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "trips",
        sa.Column(
            "source_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "itineraries",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "itineraries",
        sa.Column(
            "considerations",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.drop_constraint("uq_itineraries_trip_day", "itineraries", type_="unique")
    op.create_unique_constraint(
        "uq_itineraries_trip_day_version", "itineraries", ["trip_id", "day_number", "version"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_itineraries_trip_day_version", "itineraries", type_="unique")
    op.execute(
        sa.text(
            "DELETE FROM itineraries older USING itineraries newer "
            "WHERE older.trip_id = newer.trip_id "
            "AND older.day_number = newer.day_number "
            "AND older.version < newer.version"
        )
    )
    op.create_unique_constraint("uq_itineraries_trip_day", "itineraries", ["trip_id", "day_number"])
    op.drop_column("itineraries", "considerations")
    op.drop_column("itineraries", "version")
    op.drop_column("trips", "source_metadata")
    op.drop_column("trips", "budget_summary")
    op.drop_column("trips", "planning_data")
