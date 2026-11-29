"""Weekly plan: an occasion marked as a plan lists topics and entries in a
fixed order; the app goes through them one after the other.
"""
import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("hervorhebung", sa.Column("plan", sa.Boolean(), nullable=False,
                                            server_default=sa.false()))
    op.add_column("hervorhebung_ziel", sa.Column("position", sa.Integer(), nullable=False,
                                                 server_default="0"))


def downgrade():
    op.drop_column("hervorhebung_ziel", "position")
    op.drop_column("hervorhebung", "plan")
