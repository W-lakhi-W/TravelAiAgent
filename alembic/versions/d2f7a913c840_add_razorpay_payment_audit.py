"""add Razorpay payment state, refund, and webhook audit data

Revision ID: d2f7a913c840
Revises: c711b6d420a0
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d2f7a913c840"
down_revision: str | None = "c711b6d420a0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("razorpay_order_id", sa.String(240), nullable=True))
    op.add_column(
        "payments",
        sa.Column("verification_status", sa.String(20), server_default="pending", nullable=False),
    )
    op.add_column("payments", sa.Column("idempotency_key", sa.String(160), nullable=True))
    op.add_column("payments", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "payments",
        sa.Column(
            "reconciliation_required",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column("payments", sa.Column("refund_reference", sa.String(240), nullable=True))
    op.add_column(
        "payments",
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_payments_verification_status",
        "payments",
        "verification_status IN ('pending', 'verified', 'failed')",
    )
    op.create_unique_constraint(
        "uq_payments_provider_order", "payments", ["provider", "razorpay_order_id"]
    )
    op.create_unique_constraint(
        "uq_payments_user_idempotency", "payments", ["user_id", "idempotency_key"]
    )

    op.create_table(
        "payment_refunds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("provider_refund_id", sa.String(240), nullable=True),
        sa.Column("idempotency_key", sa.String(160), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "reconciliation_required", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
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
        sa.CheckConstraint("amount > 0", name="ck_payment_refunds_amount"),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("payment_id", "idempotency_key", name="uq_payment_refunds_idempotency"),
        sa.UniqueConstraint(
            "provider", "provider_refund_id", name="uq_payment_refunds_provider_ref"
        ),
    )
    op.create_index(
        "ix_payment_refunds_payment_created", "payment_refunds", ["payment_id", "created_at"]
    )

    op.create_table(
        "payment_status_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("previous_status", sa.String(24), nullable=True),
        sa.Column("new_status", sa.String(24), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(240), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_payment_status_history_payment_created",
        "payment_status_history",
        ["payment_id", "created_at"],
    )

    op.create_table(
        "payment_webhook_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("event_id", sa.String(240), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("subject_id", sa.String(240), nullable=True),
        sa.Column("processing_status", sa.String(24), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "event_id", name="uq_payment_webhook_provider_event"),
    )
    op.create_index("ix_payment_webhook_events_created", "payment_webhook_events", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    has_payment_audit_data = bind.execute(
        sa.text("""
            SELECT EXISTS (
                SELECT 1 FROM payments
                WHERE razorpay_order_id IS NOT NULL OR idempotency_key IS NOT NULL
                  OR verification_status <> 'pending' OR completed_at IS NOT NULL
                  OR reconciliation_required OR refund_reference IS NOT NULL
                  OR metadata <> '{}'::jsonb
            )
            OR EXISTS (SELECT 1 FROM payment_refunds)
            OR EXISTS (SELECT 1 FROM payment_status_history)
            OR EXISTS (SELECT 1 FROM payment_webhook_events)
        """)
    ).scalar_one()
    if has_payment_audit_data:
        raise RuntimeError("Cannot downgrade payment schema while Phase 12 audit data exists")

    op.drop_index("ix_payment_webhook_events_created", table_name="payment_webhook_events")
    op.drop_table("payment_webhook_events")
    op.drop_index("ix_payment_status_history_payment_created", table_name="payment_status_history")
    op.drop_table("payment_status_history")
    op.drop_index("ix_payment_refunds_payment_created", table_name="payment_refunds")
    op.drop_table("payment_refunds")
    op.drop_constraint("uq_payments_user_idempotency", "payments", type_="unique")
    op.drop_constraint("uq_payments_provider_order", "payments", type_="unique")
    op.drop_constraint("ck_payments_verification_status", "payments", type_="check")
    for column in (
        "metadata",
        "refund_reference",
        "reconciliation_required",
        "completed_at",
        "idempotency_key",
        "verification_status",
        "razorpay_order_id",
    ):
        op.drop_column("payments", column)
