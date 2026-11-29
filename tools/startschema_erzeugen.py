"""Write migration 0001 as frozen PostgreSQL DDL from the current model.

Only used once, for the start schema. Later changes are separate Alembic
migrations (`alembic revision --autogenerate` against a real database).
"""
from pathlib import Path

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from heftpilot_server.models import Basis

dialekt = postgresql.dialect()
befehle = []
for tabelle in Basis.metadata.sorted_tables:
    befehle.append(str(CreateTable(tabelle).compile(dialect=dialekt)).strip())
    for index in tabelle.indexes:
        befehle.append(str(CreateIndex(index).compile(dialect=dialekt)).strip())
drop = [f"DROP TABLE IF EXISTS {t.name} CASCADE"
        for t in reversed(Basis.metadata.sorted_tables)]

ziel = (Path(__file__).resolve().parent.parent / "src" / "heftpilot_server"
        / "migrationen" / "versions" / "0001_startschema.py")
ziel.parent.mkdir(parents=True, exist_ok=True)
text = '"""Startschema Phase 0 (konzept-plattform.md, Abschnitt 15.2).\n\n'
text += 'Eingefroren als SQL, erzeugt mit tools/startschema_erzeugen.py.\n"""\n'
text += "from alembic import op\n\nrevision = \"0001\"\ndown_revision = None\n"
text += "branch_labels = None\ndepends_on = None\n\n"
text += "BEFEHLE = [\n" + "".join(f"    {b!r},\n" for b in befehle) + "]\n\n"
text += "LOESCHEN = [\n" + "".join(f"    {d!r},\n" for d in drop) + "]\n\n\n"
text += "def upgrade():\n    for befehl in BEFEHLE:\n        op.execute(befehl)\n\n\n"
text += "def downgrade():\n    for befehl in LOESCHEN:\n        op.execute(befehl)\n"
ziel.write_text(text, encoding="utf-8", newline="\n")
print(ziel, len(befehle), "Befehle")
