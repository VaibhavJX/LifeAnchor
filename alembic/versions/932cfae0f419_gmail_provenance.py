"""Keep observed Gmail provenance separate from extracted claims."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "932cfae0f419"
down_revision = "5b4a723598ce"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("evidence_items", sa.Column("gmail_provenance", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("evidence_items", "gmail_provenance")
