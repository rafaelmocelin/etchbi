"""Job error signatures, manual retries, cancellation, worker heartbeats.

Backs the Jobs page redesign: failures carry a fingerprint so nine rows with
one cause collapse into one incident, a manual retry stops burning the queue's
own attempt budget, an admin can cancel queued work, and the page can finally
answer "is a worker even alive?".
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0035_job_incidents"
down_revision = "0034_connection_health"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("error_code", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "jobs",
        sa.Column("error_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "jobs",
        sa.Column(
            "manual_retries",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )

    # `cancelled` is a new terminal state: queued work an admin stopped before
    # a worker ever claimed it. The CHECK has to be dropped and rebuilt — there
    # is no in-place "add a value" for a string constraint the way there is for
    # a native enum.
    # The metadata naming convention renders this as `ck_jobs_job_state`, so
    # pass the bare constraint name — passing the rendered one gets prefixed
    # a second time.
    op.drop_constraint("job_state", "jobs", type_="check")
    op.create_check_constraint(
        "job_state",
        "jobs",
        "state IN ('pending', 'claimed', 'done', 'failed', 'cancelled')",
    )

    # Incidents are looked up by fingerprint across failed rows only, so the
    # index stays small. The predicate is immutable, as Postgres requires.
    op.create_index(
        "ix_jobs_error_fingerprint",
        "jobs",
        ["error_fingerprint"],
        postgresql_where=sa.text("state = 'failed'"),
    )

    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(length=255), primary_key=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        # No FK to jobs on purpose — see the note in models/schema.py. It
        # would force every `TRUNCATE jobs` and every soft-delete purge to
        # cascade here, and a stale id is harmless.
        sa.Column("claimed_job_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )


def downgrade() -> None:
    op.drop_table("worker_heartbeats")
    op.drop_index("ix_jobs_error_fingerprint", table_name="jobs")

    # Any cancelled rows would violate the narrowed constraint; fold them back
    # into `failed`, which is the closest pre-existing terminal state.
    op.execute(sa.text("UPDATE jobs SET state = 'failed' WHERE state = 'cancelled'"))
    # The metadata naming convention renders this as `ck_jobs_job_state`, so
    # pass the bare constraint name — passing the rendered one gets prefixed
    # a second time.
    op.drop_constraint("job_state", "jobs", type_="check")
    op.create_check_constraint(
        "job_state",
        "jobs",
        "state IN ('pending', 'claimed', 'done', 'failed')",
    )

    op.drop_column("jobs", "manual_retries")
    op.drop_column("jobs", "error_fingerprint")
    op.drop_column("jobs", "error_code")
