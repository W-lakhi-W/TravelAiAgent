"""add user-approved conversation memory and summaries

Revision ID: f14a7c9e2b31
Revises: e13a4b5c6d7e
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f14a7c9e2b31"
down_revision: str | None = "e13a4b5c6d7e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversation_summaries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("summarized_message_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["summarized_message_id"], ["messages.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id", name="uq_conversation_summaries_conversation"),
    )
    op.create_index(
        "ix_conversation_summaries_user_updated",
        "conversation_summaries",
        ["user_id", "updated_at"],
    )

    op.create_table(
        "memory_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("memory_type", sa.String(length=40), nullable=False),
        sa.Column("memory_key", sa.String(length=80), nullable=False),
        sa.Column("proposed_value", sa.String(length=1000), nullable=False),
        sa.Column("evidence", sa.String(length=1500), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'revoked')",
            name="ck_memory_candidates_status",
        ),
        sa.CheckConstraint("length(trim(memory_key)) > 0", name="ck_memory_candidates_key"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_memory_candidates_pending_key",
        "memory_candidates",
        ["user_id", "memory_key"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_memory_candidates_user_status",
        "memory_candidates",
        ["user_id", "status", "created_at"],
    )

    op.create_table(
        "user_memories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("memory_type", sa.String(length=40), nullable=False),
        sa.Column("memory_key", sa.String(length=80), nullable=False),
        sa.Column("memory_value", sa.String(length=1000), nullable=False),
        sa.Column("source_conversation_id", sa.Uuid(), nullable=True),
        sa.Column("source_candidate_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column(
            "approved_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("status IN ('active', 'revoked')", name="ck_user_memories_status"),
        sa.CheckConstraint("length(trim(memory_key)) > 0", name="ck_user_memories_key"),
        sa.ForeignKeyConstraint(
            ["source_candidate_id"], ["memory_candidates.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["source_conversation_id"], ["conversations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_candidate_id", name="uq_user_memories_source_candidate"),
    )
    op.create_index(
        "uq_user_memories_active_key",
        "user_memories",
        ["user_id", "memory_key"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index("ix_user_memories_user_expiry", "user_memories", ["user_id", "expires_at"])

    op.create_table(
        "memory_settings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "long_term_memory_enabled", sa.Boolean(), server_default=sa.true(), nullable=False
        ),
        sa.Column(
            "conversation_summarization_enabled",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column(
            "memory_extraction_enabled", sa.Boolean(), server_default=sa.true(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("memory_settings")
    op.drop_index("ix_user_memories_user_expiry", table_name="user_memories")
    op.drop_index("uq_user_memories_active_key", table_name="user_memories")
    op.drop_table("user_memories")
    op.drop_index("ix_memory_candidates_user_status", table_name="memory_candidates")
    op.drop_index("uq_memory_candidates_pending_key", table_name="memory_candidates")
    op.drop_table("memory_candidates")
    op.drop_index("ix_conversation_summaries_user_updated", table_name="conversation_summaries")
    op.drop_table("conversation_summaries")
