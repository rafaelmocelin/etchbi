"""Keep Dataset and named Report access within one workspace membership."""

from alembic import op

revision = "0076_membership_grants"
down_revision = "0075_mcp_chatgpt_consent"
branch_labels = None
depends_on = None

_TABLES = ("dataset_members", "dashboard_members")


def upgrade() -> None:
    # The old grants reference users and workspaces independently. A former
    # member may even have rejoined since a grant was originally issued.
    for table in _TABLES:
        op.execute(f"""
            DELETE FROM {table} g
            WHERE NOT EXISTS (
                SELECT 1 FROM workspace_members m
                WHERE m.workspace_id = g.workspace_id AND m.user_id = g.user_id
                  AND m.created_at <= g.created_at
            )
        """)  # noqa: S608
        op.create_foreign_key(
            f"fk_{table}_membership",
            table,
            "workspace_members",
            ["workspace_id", "user_id"],
            ["workspace_id", "user_id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    # Never resurrect a removed grant during a rollback.
    for table in reversed(_TABLES):
        op.drop_constraint(f"fk_{table}_membership", table, type_="foreignkey")
