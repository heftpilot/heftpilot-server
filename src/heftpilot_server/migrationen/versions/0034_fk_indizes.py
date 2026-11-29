"""An index on every foreign key that had none (Plan-Schritt 5, Befund 29),
except those to fach (a fixed list, never deleted). Deleting a person or a
class looks these columns up; without an index each is a full scan.
Same list as models._fk_ohne_index() on 18.10.2026.
"""
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

SPALTEN = [
    ("arbeitsblatt", "dokument_id"), ("arbeitsblatt", "medium_id"),
    ("dienst", "eingetragen_von"),
    ("dokument", "erstellt_von"), ("dokument", "geprueft_von"),
    ("dokument_original", "original_id"),
    ("dokument_version", "geaendert_von"),
    ("einladung", "eingeladen_von"),
    ("entwurf", "entschieden_von"), ("entwurf", "erstellt_von"), ("entwurf", "geloescht_von"),
    ("fachpate", "eingetragen_von"),
    ("heft", "angelegt_von"),
    ("hervorhebung", "erstellt_von"),
    ("hervorhebung_ziel", "dokument_id"), ("hervorhebung_ziel", "thema_id"),
    ("karte_medium", "medium_id"),
    ("klassengruppe", "schule_id"),
    ("klassenleitung", "klasse_id"),
    ("lehrauftrag", "klasse_id"),
    ("mcp_verbindung", "client_id"),
    ("medium", "erstellt_von"),
    ("oauth_anfrage", "client_id"),
    ("oauth_code", "verbindung_id"),
    ("original", "gesperrt_von"), ("original", "heft_id"), ("original", "hochgeladen_von"),
    ("original", "sichtbar_fuer"),
    ("paket", "klasse_id"),
    ("rollenzuweisung", "gruppe_id"), ("rollenzuweisung", "schule_id"),
    ("scan_seite", "zugeordnet_von"),
    ("upload_link", "heft_id"), ("upload_link", "klasse_id"),
]


def upgrade():
    for tabelle, spalte in SPALTEN:
        op.create_index(f"ix_{tabelle}_{spalte}", tabelle, [spalte])


def downgrade():
    for tabelle, spalte in reversed(SPALTEN):
        op.drop_index(f"ix_{tabelle}_{spalte}", tabelle)
