"""add idempotent booking workflow and passenger contact metadata

Revision ID: c711b6d420a0
Revises: b1e7d2c4a905
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c711b6d420a0"
down_revision: str | None = "b1e7d2c4a905"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_booking_status_history_new_status", "booking_status_history", type_="check"
    )
    op.create_check_constraint(
        "ck_booking_status_history_new_status",
        "booking_status_history",
        "new_status IN ('pending', 'price_verification', 'payment_pending', "
        "'booking_in_progress', 'confirmed', 'failed', 'cancellation_pending', "
        "'cancelled', 'modification_pending', 'reconciliation_required')",
    )
    op.drop_constraint(
        "ck_booking_status_history_previous_status", "booking_status_history", type_="check"
    )
    op.create_check_constraint(
        "ck_booking_status_history_previous_status",
        "booking_status_history",
        "previous_status IS NULL OR previous_status IN ('pending', 'price_verification', "
        "'payment_pending', 'booking_in_progress', 'confirmed', 'failed', "
        "'cancellation_pending', 'cancelled', 'modification_pending', "
        "'reconciliation_required')",
    )
    for table in ("flight_bookings", "hotel_bookings"):
        op.add_column(table, sa.Column("verification_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_{table}_verification_id_price_verifications",
            table,
            "price_verifications",
            ["verification_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.add_column(table, sa.Column("request_fingerprint", sa.String(64), nullable=True))
        op.add_column(
            table,
            sa.Column(
                "reconciliation_required",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            ),
        )
        op.add_column(
            table,
            sa.Column(
                "cancellation_status", sa.String(24), server_default="not_requested", nullable=False
            ),
        )
        op.add_column(
            table,
            sa.Column(
                "metadata",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'{}'::jsonb"),
                nullable=False,
            ),
        )
        op.add_column(table, sa.Column("failure_reason", sa.String(240), nullable=True))

    op.alter_column("passengers", "flight_booking_id", nullable=True)
    op.add_column("passengers", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_passengers_user_id_users",
        "passengers",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        "UPDATE passengers SET user_id = flight_bookings.user_id "
        "FROM flight_bookings WHERE passengers.flight_booking_id = flight_bookings.id"
    )
    op.create_index("ix_passengers_user_id", "passengers", ["user_id"])
    op.add_column("passengers", sa.Column("title", sa.String(12), nullable=True))
    op.add_column("passengers", sa.Column("gender", sa.String(1), nullable=True))
    op.add_column("passengers", sa.Column("email", sa.String(320), nullable=True))
    op.add_column("passengers", sa.Column("phone_number", sa.String(40), nullable=True))
    op.add_column("hotel_guests", sa.Column("email", sa.String(320), nullable=True))
    op.add_column("hotel_guests", sa.Column("phone_number", sa.String(40), nullable=True))
    op.add_column("hotel_guests", sa.Column("occupancy_number", sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    has_workflow_data = bind.execute(
        sa.text("""
            SELECT
              EXISTS (
                SELECT 1 FROM flight_bookings
                WHERE verification_id IS NOT NULL OR request_fingerprint IS NOT NULL
                  OR reconciliation_required OR metadata <> '{}'::jsonb
              )
              OR EXISTS (
                SELECT 1 FROM hotel_bookings
                WHERE verification_id IS NOT NULL OR request_fingerprint IS NOT NULL
                  OR reconciliation_required OR metadata <> '{}'::jsonb
              )
              OR EXISTS (
                SELECT 1 FROM passengers
                WHERE flight_booking_id IS NULL AND user_id IS NOT NULL
              )
        """)
    ).scalar_one()
    if has_workflow_data:
        raise RuntimeError(
            "Cannot downgrade booking workflow schema while Phase 11 booking or passenger "
            "data exists"
        )
    op.drop_constraint(
        "ck_booking_status_history_new_status", "booking_status_history", type_="check"
    )
    op.create_check_constraint(
        "ck_booking_status_history_new_status",
        "booking_status_history",
        "new_status IN ('pending', 'price_verification', 'payment_pending', "
        "'booking_in_progress', 'confirmed', 'failed', 'cancellation_pending', "
        "'cancelled', 'modification_pending')",
    )
    op.drop_constraint(
        "ck_booking_status_history_previous_status", "booking_status_history", type_="check"
    )
    op.create_check_constraint(
        "ck_booking_status_history_previous_status",
        "booking_status_history",
        "previous_status IS NULL OR previous_status IN ('pending', 'price_verification', "
        "'payment_pending', 'booking_in_progress', 'confirmed', 'failed', "
        "'cancellation_pending', 'cancelled', 'modification_pending')",
    )
    op.drop_column("hotel_guests", "occupancy_number")
    op.drop_column("hotel_guests", "phone_number")
    op.drop_column("hotel_guests", "email")
    for column in ("phone_number", "email", "gender", "title"):
        op.drop_column("passengers", column)
    op.drop_index("ix_passengers_user_id", table_name="passengers")
    op.drop_constraint("fk_passengers_user_id_users", "passengers", type_="foreignkey")
    op.drop_column("passengers", "user_id")
    op.alter_column("passengers", "flight_booking_id", nullable=False)
    for table in ("hotel_bookings", "flight_bookings"):
        op.drop_column(table, "failure_reason")
        op.drop_column(table, "metadata")
        op.drop_column(table, "cancellation_status")
        op.drop_column(table, "reconciliation_required")
        op.drop_column(table, "request_fingerprint")
        op.drop_constraint(
            f"fk_{table}_verification_id_price_verifications", table, type_="foreignkey"
        )
        op.drop_column(table, "verification_id")
