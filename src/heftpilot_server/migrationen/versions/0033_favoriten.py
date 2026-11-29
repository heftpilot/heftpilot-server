"""Favourite tiles on the overview (/konto/), per person."""
import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("person", sa.Column("favoriten", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("person", "favoriten")
