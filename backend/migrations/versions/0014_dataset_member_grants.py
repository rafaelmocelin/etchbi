from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0014_dataset_member_grants"
down_revision = "0013_workspace_invitations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dataset_members",
        sa.Column("dataset_id", UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "can_view",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "can_chat",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("granted_by", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "can_chat = false OR can_view = true",
            name="dataset_member_chat_requires_view",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_dataset_members_dataset_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["users.id"],
            name=op.f("fk_dataset_members_granted_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_dataset_members_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_dataset_members_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "dataset_id",
            "user_id",
            name=op.f("pk_dataset_members"),
        ),
    )
    op.create_index(
        "ix_dataset_members_workspace_id_user_id",
        "dataset_members",
        ["workspace_id", "user_id"],
        unique=False,
    )
    op.execute(
        sa.text(
            """
            INSERT INTO dataset_members (
                dataset_id,
                user_id,
                workspace_id,
                can_view,
                can_chat
            )
            SELECT
                datasets.id,
                workspace_members.user_id,
                datasets.workspace_id,
                true,
                workspace_members.role = 'member'
            FROM datasets
            JOIN workspace_members
              ON workspace_members.workspace_id = datasets.workspace_id
            WHERE workspace_members.role <> 'admin'
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_dataset_members_workspace_id_user_id", table_name="dataset_members"
    )
    op.drop_table("dataset_members")
