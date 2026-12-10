"""add offer ownership and price verification audit

Revision ID: a812c09fa10e
Revises: 0c1ec886fc34
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a812c09fa10e"
down_revision: str | None = "0c1ec886fc34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("flight_offers", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_flight_offers_user_id_users",
        "flight_offers",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_flight_offers_user_id", "flight_offers", ["user_id"])
    op.add_column("hotel_offers", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_hotel_offers_user_id_users",
        "hotel_offers",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_hotel_offers_user_id", "hotel_offers", ["user_id"])
    op.create_table(
        "price_verifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("flight_offer_id", sa.Uuid(), nullable=True),
        sa.Column("hotel_offer_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("offer_type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("original_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("original_currency", sa.String(3), nullable=False),
        sa.Column("verified_price", sa.Numeric(14, 4), nullable=True),
        sa.Column("verified_currency", sa.String(3), nullable=True),
        sa.Column("price_difference", sa.Numeric(14, 4), nullable=True),
        sa.Column("percentage_difference", sa.Numeric(14, 6), nullable=True),
        sa.Column("original_expiry", sa.DateTime(timezone=True), nullable=True),
        sa.Column("new_expiry", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_reference", sa.String(240), nullable=True),
        sa.Column("availability_status", sa.String(24), nullable=False),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "provider_details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("failure_reason", sa.String(240), nullable=True),
        sa.Column("superseded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("approval_status", sa.String(16), server_default="not_required", nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_price", sa.Numeric(14, 4), nullable=True),
        sa.Column("approved_currency", sa.String(3), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(flight_offer_id IS NOT NULL AND hotel_offer_id IS NULL) OR "
            "(flight_offer_id IS NULL AND hotel_offer_id IS NOT NULL)",
            name="ck_price_verifications_one_offer",
        ),
        sa.CheckConstraint("original_price >= 0", name="ck_price_verifications_original_price"),
        sa.CheckConstraint(
            "verified_price IS NULL OR verified_price >= 0",
            name="ck_price_verifications_verified_price",
        ),
        sa.CheckConstraint(
            "status IN ('verified', 'price_changed', 'unavailable', 'expired', 'failed')",
            name="price_verification_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["flight_offer_id"], ["flight_offers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["hotel_offer_id"], ["hotel_offers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_price_verifications_user_created", "price_verifications", ["user_id", "created_at"]
    )
    op.create_index(
        "ix_price_verifications_flight_offer",
        "price_verifications",
        ["flight_offer_id", "created_at"],
    )
    op.create_index(
        "ix_price_verifications_hotel_offer",
        "price_verifications",
        ["hotel_offer_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("price_verifications")
    op.drop_index("ix_hotel_offers_user_id", table_name="hotel_offers")
    op.drop_constraint("fk_hotel_offers_user_id_users", "hotel_offers", type_="foreignkey")
    op.drop_column("hotel_offers", "user_id")
    op.drop_index("ix_flight_offers_user_id", table_name="flight_offers")
    op.drop_constraint("fk_flight_offers_user_id_users", "flight_offers", type_="foreignkey")
    op.drop_column("flight_offers", "user_id")
