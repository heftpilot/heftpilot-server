"""Parts of a spot: several photos of one entry in their order (an entry
over two pages); pages with the same part stay stands of the same page.
"""
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scan_seite", sa.Column("teil", sa.Integer(), nullable=False,
                                          server_default="1"))


def downgrade():
    op.drop_column("scan_seite", "teil")
