"""The app's web view signs in with the app access: the session knows its
access (one day only), the access whether its device is confirmed for
moderator functions.
"""
import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("app_zugang", sa.Column("bestaetigt", sa.DateTime(timezone=True),
                                          nullable=True))
    op.add_column("sitzung", sa.Column("app_zugang_id", sa.Uuid(),
                                       sa.ForeignKey("app_zugang.id", ondelete="CASCADE"),
                                       nullable=True))
    op.create_index("ix_sitzung_app_zugang_id", "sitzung", ["app_zugang_id"])


def downgrade():
    op.drop_index("ix_sitzung_app_zugang_id", table_name="sitzung")
    op.drop_column("sitzung", "app_zugang_id")
    op.drop_column("app_zugang", "bestaetigt")
