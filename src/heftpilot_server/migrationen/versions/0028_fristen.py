"""Retention (Datenschutz-Paket, Löschkonzept, fristen.py): reminder before
an unused account is deleted, contribution conditions confirmed per person,
scan photos deleted at the end of their school year (the row stays), day of
the last use of an app access (an app-only family is not unused).
"""
import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("person", sa.Column("erinnert", sa.DateTime(timezone=True), nullable=True))
    op.add_column("person", sa.Column("bedingungen", sa.DateTime(timezone=True), nullable=True))
    op.add_column("person", sa.Column("bedingungen_fassung", sa.String(10), nullable=True))
    op.add_column("original", sa.Column("datei_geloescht", sa.DateTime(timezone=True),
                                        nullable=True))
    op.add_column("app_zugang", sa.Column("zuletzt_genutzt", sa.Date(), nullable=True))


def downgrade():
    op.drop_column("app_zugang", "zuletzt_genutzt")
    op.drop_column("original", "datei_geloescht")
    op.drop_column("person", "bedingungen_fassung")
    op.drop_column("person", "bedingungen")
    op.drop_column("person", "erinnert")
