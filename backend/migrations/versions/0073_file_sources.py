"""Record versioned file provenance and guard the managed table lifecycle."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0073_file_sources"
down_revision = "0072_connection_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_sources",
        sa.Column("dataset_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column("source", JSONB, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_file_sources_dataset",
        ),
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM file_sources) THEN
            RAISE EXCEPTION 'Remove managed file Datasets before downgrading.';
          END IF;
        END $$;
    """)
    op.drop_table("file_sources")
