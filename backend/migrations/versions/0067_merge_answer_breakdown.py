"""Merge complete-answer saving and report-breakdown migration branches.

Both branch histories stay intact so databases upgraded along either feature
receive the other feature's schema before reaching the single merged head.
"""

from __future__ import annotations

revision = "0067_merge_answer_breakdown"
down_revision = ("0066_chat_submission_report", "0064_pin_breakdown")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
