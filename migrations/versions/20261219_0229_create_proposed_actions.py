"""create proposed actions"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "6ba26ba1169a"
down_revision: str | None = "fcc2100d4747"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "proposed_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_url", sa.String(), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (decided_by IS NULL AND decided_at IS NULL)",
            name=op.f("ck_proposed_actions_decided_has_who_and_when"),
        ),
        sa.CheckConstraint(
            "action_type IN ('add_labels', 'post_reply', 'open_fix_plan_pr')",
            name=op.f("ck_proposed_actions_action_type"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'executing', 'succeeded', 'failed')",
            name=op.f("ck_proposed_actions_status"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["triage_runs.id"], name=op.f("fk_proposed_actions_run_id_triage_runs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_proposed_actions")),
        sa.UniqueConstraint("run_id", "action_type", name="uq_proposed_actions_run_id_action_type"),
    )


def downgrade() -> None:
    op.drop_table("proposed_actions")
