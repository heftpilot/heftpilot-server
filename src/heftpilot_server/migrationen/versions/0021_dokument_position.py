"""Entries sorted by hand within their topic (step 4 of entwurf-themen.md);
empty = by page number or date as before.
"""
import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("dokument", sa.Column("position", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("dokument", "position")
