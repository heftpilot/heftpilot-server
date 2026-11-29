"""Drafts in the wastebasket and with several authors (step 5 of
entwurf-themen.md): `geloescht` (when, by whom) – the status stays, so
restoring brings it back as it was; `mitautoren` – moderators who edited
someone else's draft in the browser (they took it over, the author stays).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("entwurf", sa.Column("geloescht", sa.DateTime(timezone=True), nullable=True))
    op.add_column("entwurf", sa.Column("geloescht_von", sa.Uuid(), nullable=True))
    op.create_foreign_key("entwurf_geloescht_von_fkey", "entwurf", "person", ["geloescht_von"],
                          ["id"], ondelete="SET NULL")
    op.add_column("entwurf", sa.Column("mitautoren", sa.JSON().with_variant(JSONB(), "postgresql"),
                                       nullable=True))


def downgrade():
    op.drop_column("entwurf", "mitautoren")
    op.drop_constraint("entwurf_geloescht_von_fkey", "entwurf", type_="foreignkey")
    op.drop_column("entwurf", "geloescht_von")
    op.drop_column("entwurf", "geloescht")
