"""create audit events"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "69bc82bb36dc"
down_revision: str | None = "6ba26ba1169a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("action_id", sa.Integer(), nullable=True),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("old_status", sa.String(), nullable=False),
        sa.Column("new_status", sa.String(), nullable=False),
        sa.Column(
            "details", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(event_type = 'action_status_changed') = (action_id IS NOT NULL)",
            name=op.f("ck_audit_events_action_events_name_the_action"),
        ),
        sa.CheckConstraint(
            "event_type IN ('run_status_changed', 'action_status_changed')",
            name=op.f("ck_audit_events_event_type"),
        ),
        sa.ForeignKeyConstraint(
            ["action_id"],
            ["proposed_actions.id"],
            name=op.f("fk_audit_events_action_id_proposed_actions"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["triage_runs.id"], name=op.f("fk_audit_events_run_id_triage_runs")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index(op.f("ix_audit_events_action_id"), "audit_events", ["action_id"], unique=False)
    op.create_index(op.f("ix_audit_events_run_id"), "audit_events", ["run_id"], unique=False)

    # Autogenerate can't see triggers, so these are written by hand.
    op.execute("""
        CREATE FUNCTION refuse_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION '% rows are insert-only', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER audit_events_insert_only
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION refuse_change()
    """)
    # Approval covers exactly this content, so it may never change once drafted.
    op.execute("""
        CREATE FUNCTION refuse_payload_change() RETURNS trigger AS $$
        BEGIN
            IF NEW.payload IS DISTINCT FROM OLD.payload THEN
                RAISE EXCEPTION 'proposed action % payload is frozen', OLD.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER proposed_actions_payload_frozen
        BEFORE UPDATE ON proposed_actions
        FOR EACH ROW EXECUTE FUNCTION refuse_payload_change()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER proposed_actions_payload_frozen ON proposed_actions")
    op.execute("DROP FUNCTION refuse_payload_change()")
    op.execute("DROP TRIGGER audit_events_insert_only ON audit_events")
    op.execute("DROP FUNCTION refuse_change()")
    op.drop_index(op.f("ix_audit_events_run_id"), table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_action_id"), table_name="audit_events")
    op.drop_table("audit_events")
