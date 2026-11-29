"""Date with its origin and the connection check (plan-heftkalender.md,
steps K3 and K4).

- heftstelle.datum_herkunft: where the date of a spot in a binder comes
  from – 'heft' (written on the page), 'bestaetigt' (set or confirmed by a
  moderator), 'geschaetzt' (estimated by the AI within the time window of
  the upload, shown as „ca.“); empty for spots from before: as confirmed.
- heftstelle.anschluss / anschluss_notiz: does the spot follow on from the
  one before it ('schliesst_an' | 'luecke' | 'unklar'), with the evidence.
- original.datum_vorschlag: „Aus der Stunde am …“, given by whoever
  uploaded it (optional) – a suggestion for placing it.
"""
import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("heftstelle", sa.Column("datum_herkunft", sa.String(12), nullable=True))
    op.add_column("heftstelle", sa.Column("anschluss", sa.String(12), nullable=True))
    op.add_column("heftstelle", sa.Column("anschluss_notiz", sa.Text(), nullable=True))
    op.add_column("original", sa.Column("datum_vorschlag", sa.Date(), nullable=True))


def downgrade():
    op.drop_column("original", "datum_vorschlag")
    op.drop_column("heftstelle", "anschluss_notiz")
    op.drop_column("heftstelle", "anschluss")
    op.drop_column("heftstelle", "datum_herkunft")
