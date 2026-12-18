"""create triage runs"""

import sqlalchemy as sa
from alembic import op

revision: str = "e5de82eaa964"
down_revision: str | None = "d05b74b858f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "triage_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), server_default="queued", nullable=False),
        sa.Column("issue_title", sa.String(), nullable=False),
        sa.Column("issue_body", sa.String(), nullable=True),
        sa.Column("commit_sha", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("confidence", sa.Double(), nullable=True),
        sa.Column("duplicate_of_number", sa.Integer(), nullable=True),
        sa.Column("reasoning", sa.String(), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "category IN ('bug', 'feature', 'question', 'duplicate')",
            name=op.f("ck_triage_runs_category"),
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR category IS NOT NULL",
            name=op.f("ck_triage_runs_completed_has_category"),
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR error IS NOT NULL", name=op.f("ck_triage_runs_failed_has_error")
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name=op.f("ck_triage_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["issue_id"], ["issues.id"], name=op.f("fk_triage_runs_issue_id_issues")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_triage_runs")),
    )
    op.create_index(op.f("ix_triage_runs_issue_id"), "triage_runs", ["issue_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_triage_runs_issue_id"), table_name="triage_runs")
    op.drop_table("triage_runs")
