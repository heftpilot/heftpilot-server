"""Stable keys for words and cards: unique per document.

Words: 'fremd=deutsch' (both sides, normalised) instead of the foreign word
alone; cards: the `id:` from the Markdown, else the hash of the question.
The import keeps rows by these keys, so their ids survive changes.

Rows from an import before this version carry old word keys; there were
none in use (the database on the Pi was set up afterwards). If there are:
empty the content tables and import again – the class repo is the source.
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("vokabel_schluessel_eindeutig", "vokabel",
                                ["dokument_id", "schluessel"])
    op.create_unique_constraint("karte_schluessel_eindeutig", "karte",
                                ["dokument_id", "schluessel"])


def downgrade():
    op.drop_constraint("karte_schluessel_eindeutig", "karte", type_="unique")
    op.drop_constraint("vokabel_schluessel_eindeutig", "vokabel", type_="unique")
