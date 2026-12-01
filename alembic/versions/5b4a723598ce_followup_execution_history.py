"""Persist follow-up runs and fenced execution attempts.

Revision ID: 5b4a723598ce
Revises: 8e716aa0c540
"""

import sqlalchemy as sa
from alembic import op


revision = "5b4a723598ce"
down_revision = "8e716aa0c540"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_followup_expired_lease", "followup_jobs", ["lease_expires_at"],
                    postgresql_where=sa.text("status = 'leased'"))
    op.create_table(
        "followup_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("request_key", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "followup_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("followup_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("followup_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(100)),
        sa.Column("retry_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("job_id", "attempt_no", name="uq_followup_job_attempt"),
        sa.UniqueConstraint("run_id", "job_id", name="uq_followup_run_job"),
        sa.CheckConstraint("attempt_no > 0", name="ck_followup_attempt_positive"),
        sa.CheckConstraint("status IN ('leased','succeeded','retry','failed','cancelled','expired')",
                           name="ck_followup_attempt_status"),
    )


def downgrade():
    op.drop_table("followup_attempts")
    op.drop_table("followup_runs")
    op.drop_index("ix_followup_expired_lease", table_name="followup_jobs")
