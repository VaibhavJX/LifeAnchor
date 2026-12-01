"""Persist an optional manual follow-up query hint."""

import sqlalchemy as sa
from alembic import op

revision = "8e716aa0c540"
down_revision = "6235696266a3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("followup_jobs", sa.Column("query_hint", sa.String(length=80), nullable=True))


def downgrade():
    op.drop_column("followup_jobs", "query_hint")
