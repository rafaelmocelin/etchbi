"""Keep approval codes and rotating MCP grants with their original client."""

import sqlalchemy as sa
from alembic import op

revision = "0077_mcp_web_clients"
down_revision = "0076_membership_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mcp_consents", sa.Column("oauth_client", sa.Text()))
    op.add_column("mcp_tokens", sa.Column("oauth_client", sa.Text()))
    # ChatGPT was the only registered client before this revision.
    op.execute("UPDATE mcp_consents SET oauth_client='ChatGPT'")
    op.execute(
        "UPDATE mcp_tokens SET oauth_client='ChatGPT' WHERE oauth_resource IS NOT NULL"
    )
    op.alter_column("mcp_consents", "oauth_client", nullable=False)
    op.create_check_constraint(
        "ck_mcp_consent_client", "mcp_consents", "oauth_client IN ('ChatGPT','Claude')"
    )
    op.create_check_constraint(
        "ck_mcp_token_client",
        "mcp_tokens",
        "(oauth_resource IS NULL AND oauth_client IS NULL) OR "
        "(oauth_resource IS NOT NULL AND oauth_client IS NOT NULL "
        "AND oauth_client IN ('ChatGPT','Claude'))",
    )


def downgrade() -> None:
    # A client-blind release must never accept a Claude grant as ChatGPT.
    op.execute("DELETE FROM mcp_consents WHERE oauth_client='Claude'")
    op.execute("DELETE FROM mcp_tokens WHERE oauth_client='Claude'")
    op.drop_constraint("ck_mcp_consent_client", "mcp_consents", type_="check")
    op.drop_constraint("ck_mcp_token_client", "mcp_tokens", type_="check")
    op.drop_column("mcp_consents", "oauth_client")
    op.drop_column("mcp_tokens", "oauth_client")
