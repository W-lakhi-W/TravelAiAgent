"""enforce owner-consistent conversation memory references

Revision ID: f15b2d8a6c40
Revises: f14a7c9e2b31
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f15b2d8a6c40"
down_revision: str | None = "f14a7c9e2b31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    conversation_unique = {
        item["name"] for item in inspector.get_unique_constraints("conversations")
    }
    if "uq_conversations_user_id_id" not in conversation_unique:
        op.create_unique_constraint(
            "uq_conversations_user_id_id", "conversations", ["user_id", "id"]
        )

    summary_checks = {
        item["name"] for item in inspector.get_check_constraints("conversation_summaries")
    }
    if "ck_conversation_summaries_version" not in summary_checks:
        op.create_check_constraint(
            "ck_conversation_summaries_version", "conversation_summaries", "version > 0"
        )
    summary_fks = {item["name"] for item in inspector.get_foreign_keys("conversation_summaries")}
    if "fk_conversation_summaries_owner_conversation" not in summary_fks:
        op.create_foreign_key(
            "fk_conversation_summaries_owner_conversation",
            "conversation_summaries",
            "conversations",
            ["user_id", "conversation_id"],
            ["user_id", "id"],
            ondelete="CASCADE",
        )

    candidate_unique = {
        item["name"] for item in inspector.get_unique_constraints("memory_candidates")
    }
    if "uq_memory_candidates_user_id_id" not in candidate_unique:
        op.create_unique_constraint(
            "uq_memory_candidates_user_id_id", "memory_candidates", ["user_id", "id"]
        )
    candidate_fks = {item["name"] for item in inspector.get_foreign_keys("memory_candidates")}
    if "fk_memory_candidates_owner_conversation" not in candidate_fks:
        op.create_foreign_key(
            "fk_memory_candidates_owner_conversation",
            "memory_candidates",
            "conversations",
            ["user_id", "conversation_id"],
            ["user_id", "id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    op.drop_constraint(
        "fk_memory_candidates_owner_conversation", "memory_candidates", type_="foreignkey"
    )
    op.drop_constraint("uq_memory_candidates_user_id_id", "memory_candidates", type_="unique")
    op.drop_constraint(
        "fk_conversation_summaries_owner_conversation",
        "conversation_summaries",
        type_="foreignkey",
    )
    op.drop_constraint("ck_conversation_summaries_version", "conversation_summaries", type_="check")
    op.drop_constraint("uq_conversations_user_id_id", "conversations", type_="unique")
