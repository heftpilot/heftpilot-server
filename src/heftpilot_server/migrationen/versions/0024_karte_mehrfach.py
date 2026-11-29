"""Format 10: cards with several right answers (multiple choice, `R:`) get
`typ = 'mehrfach'` (entwurf-app-gliederung.md, S4).
"""
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("karte_typ", "karte", type_="check")
    op.create_check_constraint(
        "karte_typ", "karte", "typ in ('frage','auswahl','luecke','vokabel','schreiben','mehrfach')")


def downgrade():
    op.execute("UPDATE karte SET typ = 'frage' WHERE typ = 'mehrfach'")
    op.drop_constraint("karte_typ", "karte", type_="check")
    op.create_check_constraint(
        "karte_typ", "karte", "typ in ('frage','auswahl','luecke','vokabel','schreiben')")
