"""Web page of a school; its name (column exists since 0001) is now set and
shown: pages name a class as „5c · Städtische Gesamtschule am Park ·
Schuljahr 2026/27“ instead of only „5c“ (one account can be in several
classes, the demo class among them).
"""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("schule", sa.Column("webseite", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("schule", "webseite")
