"""Startschema Phase 0 (konzept-plattform.md, Abschnitt 15.2).

Eingefroren als SQL, erzeugt mit tools/startschema_erzeugen.py.
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

BEFEHLE = [
    'CREATE TABLE ereignis (\n\tid BIGSERIAL NOT NULL, \n\tzeit TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tperson_id UUID, \n\taktion TEXT NOT NULL, \n\tobjekt TEXT NOT NULL, \n\tobjekt_id UUID, \n\tdaten JSONB, \n\tPRIMARY KEY (id)\n)',
    'CREATE TABLE fach (\n\tid VARCHAR(40) NOT NULL, \n\tname TEXT NOT NULL, \n\tfarbe VARCHAR(9), \n\tPRIMARY KEY (id)\n)',
    'CREATE TABLE person (\n\tid UUID NOT NULL, \n\tanzeigename TEXT NOT NULL, \n\temail TEXT, \n\tPRIMARY KEY (id), \n\tUNIQUE (email)\n)',
    'CREATE TABLE schule (\n\tid UUID NOT NULL, \n\tkuerzel VARCHAR(10) NOT NULL, \n\tname TEXT, \n\terstellt TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (kuerzel)\n)',
    "CREATE TABLE klasse (\n\tid UUID NOT NULL, \n\tschule_id UUID, \n\tschuljahr VARCHAR(7) NOT NULL, \n\tjahrgang INTEGER NOT NULL, \n\tname VARCHAR(20) NOT NULL, \n\tordner VARCHAR(40) NOT NULL, \n\tzugang VARCHAR(10) NOT NULL, \n\tstundenplan JSONB, \n\tPRIMARY KEY (id), \n\tUNIQUE (schule_id, schuljahr, name), \n\tCONSTRAINT klasse_zugang CHECK (zugang in ('familie','klasse','schule')), \n\tFOREIGN KEY(schule_id) REFERENCES schule (id), \n\tUNIQUE (ordner)\n)",
    "CREATE TABLE medium (\n\tid UUID NOT NULL, \n\tsha256 VARCHAR(64) NOT NULL, \n\tart VARCHAR(10) NOT NULL, \n\tmime TEXT, \n\tgroesse BIGINT, \n\tyoutube_id VARCHAR(11), \n\tablage VARCHAR(10) NOT NULL, \n\tpfad_alt TEXT, \n\tquelle TEXT NOT NULL, \n\trecht VARCHAR(10), \n\terstellt_von UUID, \n\tPRIMARY KEY (id), \n\tCONSTRAINT medium_art CHECK (art in ('bild','ton','video','pdf','youtube')), \n\tCONSTRAINT medium_ablage CHECK (ablage in ('paket','server','extern')), \n\tCONSTRAINT medium_recht CHECK (recht is null or recht in ('selbst','frei','lehrkraft','privat')), \n\tUNIQUE (sha256), \n\tFOREIGN KEY(erstellt_von) REFERENCES person (id)\n)",
    "CREATE TABLE dokument (\n\tid UUID NOT NULL, \n\tklasse_id UUID NOT NULL, \n\tfach_id VARCHAR(40) NOT NULL, \n\tschluessel TEXT NOT NULL, \n\tart VARCHAR(10) NOT NULL, \n\ttitel TEXT NOT NULL, \n\tdatum DATE, \n\theftseite INTEGER, \n\tnummer INTEGER, \n\tsprache VARCHAR(20), \n\tquelle_art VARCHAR(15), \n\therkunft VARCHAR(25) NOT NULL, \n\tki_unterstuetzt BOOLEAN NOT NULL, \n\tki_modell TEXT, \n\tstatus VARCHAR(15) NOT NULL, \n\terstellt_von UUID, \n\tgeprueft_von UUID, \n\tgeprueft_am TIMESTAMP WITH TIME ZONE, \n\trumpf_markdown TEXT NOT NULL, \n\tquelle_system VARCHAR(3) NOT NULL, \n\tgit_pfad TEXT, \n\tgit_commit VARCHAR(40), \n\tinhalt_sha256 VARCHAR(64) NOT NULL, \n\tversion INTEGER NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (klasse_id, schluessel), \n\tCONSTRAINT dokument_art CHECK (art in ('eintrag','vokabeln')), \n\tCONSTRAINT dokument_quelle CHECK (quelle_art is null or quelle_art in ('heft','tafel','arbeitsblatt')), \n\tCONSTRAINT dokument_herkunft CHECK (herkunft in ('abschrift','lehrkraft','arbeitsblatt-inhalt','ki-entwurf','frei')), \n\tCONSTRAINT dokument_status CHECK (status in ('entwurf','in_pruefung','freigegeben','gesperrt')), \n\tCONSTRAINT dokument_quelle_system CHECK (quelle_system in ('git','db')), \n\tFOREIGN KEY(klasse_id) REFERENCES klasse (id), \n\tFOREIGN KEY(fach_id) REFERENCES fach (id), \n\tFOREIGN KEY(erstellt_von) REFERENCES person (id), \n\tFOREIGN KEY(geprueft_von) REFERENCES person (id)\n)",
    'CREATE TABLE lehrauftrag (\n\tperson_id UUID NOT NULL, \n\tklasse_id UUID NOT NULL, \n\tfach_id VARCHAR(40) NOT NULL, \n\tPRIMARY KEY (person_id, klasse_id, fach_id), \n\tFOREIGN KEY(person_id) REFERENCES person (id), \n\tFOREIGN KEY(klasse_id) REFERENCES klasse (id), \n\tFOREIGN KEY(fach_id) REFERENCES fach (id)\n)',
    "CREATE TABLE original (\n\tid UUID NOT NULL, \n\tklasse_id UUID, \n\tsha256 VARCHAR(64) NOT NULL, \n\tablage VARCHAR(6) NOT NULL, \n\tpfad TEXT NOT NULL, \n\tdateiname TEXT, \n\taufgenommen TIMESTAMP WITH TIME ZONE, \n\tfach_id VARCHAR(40), \n\tsichtbar_fuer UUID, \n\tPRIMARY KEY (id), \n\tCONSTRAINT original_ablage CHECK (ablage in ('nas','objekt')), \n\tFOREIGN KEY(klasse_id) REFERENCES klasse (id), \n\tUNIQUE (sha256), \n\tFOREIGN KEY(fach_id) REFERENCES fach (id), \n\tFOREIGN KEY(sichtbar_fuer) REFERENCES person (id)\n)",
    'CREATE TABLE paket (\n\tid UUID NOT NULL, \n\tklasse_id UUID NOT NULL, \n\tfach_id TEXT NOT NULL, \n\tversion TEXT NOT NULL, \n\tdatei TEXT NOT NULL, \n\tsha256 VARCHAR(64) NOT NULL, \n\tgroesse BIGINT, \n\tgebaut TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(klasse_id) REFERENCES klasse (id)\n)',
    "CREATE TABLE rollenzuweisung (\n\tid UUID NOT NULL, \n\tperson_id UUID NOT NULL, \n\trolle VARCHAR(20) NOT NULL, \n\tschule_id UUID, \n\tklasse_id UUID, \n\tPRIMARY KEY (id), \n\tCONSTRAINT rollenzuweisung_eindeutig UNIQUE NULLS NOT DISTINCT (person_id, rolle, schule_id, klasse_id), \n\tCONSTRAINT rolle_bekannt CHECK (rolle in ('instanz_admin','schul_admin','lehrkraft','moderator','eltern')), \n\tCONSTRAINT rolle_bereich CHECK ((rolle = 'instanz_admin' and schule_id is null and klasse_id is null) or (rolle = 'schul_admin' and schule_id is not null) or (rolle in ('moderator','eltern') and klasse_id is not null) or rolle = 'lehrkraft'), \n\tFOREIGN KEY(person_id) REFERENCES person (id), \n\tFOREIGN KEY(schule_id) REFERENCES schule (id), \n\tFOREIGN KEY(klasse_id) REFERENCES klasse (id)\n)",
    "CREATE TABLE arbeitsblatt (\n\tid UUID NOT NULL, \n\tdokument_id UUID NOT NULL, \n\tmedium_id UUID NOT NULL, \n\ttitel TEXT NOT NULL, \n\tquelle TEXT NOT NULL, \n\trecht VARCHAR(10) NOT NULL, \n\tPRIMARY KEY (id), \n\tCONSTRAINT arbeitsblatt_recht CHECK (recht in ('selbst','frei','lehrkraft','privat')), \n\tFOREIGN KEY(dokument_id) REFERENCES dokument (id) ON DELETE CASCADE, \n\tFOREIGN KEY(medium_id) REFERENCES medium (id)\n)",
    'CREATE TABLE dokument_original (\n\tdokument_id UUID NOT NULL, \n\toriginal_id UUID NOT NULL, \n\tseiten TEXT, \n\tPRIMARY KEY (dokument_id, original_id), \n\tFOREIGN KEY(dokument_id) REFERENCES dokument (id) ON DELETE CASCADE, \n\tFOREIGN KEY(original_id) REFERENCES original (id)\n)',
    'CREATE TABLE dokument_version (\n\tdokument_id UUID NOT NULL, \n\tversion INTEGER NOT NULL, \n\tmarkdown_komplett TEXT NOT NULL, \n\tgit_commit VARCHAR(40), \n\tgeaendert_von UUID, \n\tgeaendert_am TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (dokument_id, version), \n\tFOREIGN KEY(dokument_id) REFERENCES dokument (id) ON DELETE CASCADE, \n\tFOREIGN KEY(geaendert_von) REFERENCES person (id)\n)',
    "CREATE TABLE karte (\n\tid UUID NOT NULL, \n\tdokument_id UUID NOT NULL, \n\tpos INTEGER NOT NULL, \n\ttyp VARCHAR(10) NOT NULL, \n\tfrage TEXT NOT NULL, \n\tantwort TEXT NOT NULL, \n\textra JSONB, \n\tschluessel VARCHAR(64) NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (dokument_id, pos), \n\tCONSTRAINT karte_typ CHECK (typ in ('frage','auswahl','luecke','vokabel','schreiben')), \n\tFOREIGN KEY(dokument_id) REFERENCES dokument (id) ON DELETE CASCADE\n)",
    'CREATE TABLE vokabel (\n\tid UUID NOT NULL, \n\tdokument_id UUID NOT NULL, \n\tpos INTEGER NOT NULL, \n\tfremd TEXT NOT NULL, \n\tdeutsch TEXT NOT NULL, \n\thinweis TEXT, \n\tsprache VARCHAR(20), \n\tschluessel TEXT NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (dokument_id, pos), \n\tFOREIGN KEY(dokument_id) REFERENCES dokument (id) ON DELETE CASCADE\n)',
    "CREATE TABLE karte_medium (\n\tkarte_id UUID NOT NULL, \n\tseite VARCHAR(6) NOT NULL, \n\tpos INTEGER NOT NULL, \n\tmedium_id UUID NOT NULL, \n\tPRIMARY KEY (karte_id, seite, pos), \n\tCONSTRAINT karte_medium_seite CHECK (seite in ('vorne','hinten')), \n\tFOREIGN KEY(karte_id) REFERENCES karte (id) ON DELETE CASCADE, \n\tFOREIGN KEY(medium_id) REFERENCES medium (id)\n)",
]

LOESCHEN = [
    'DROP TABLE IF EXISTS karte_medium CASCADE',
    'DROP TABLE IF EXISTS vokabel CASCADE',
    'DROP TABLE IF EXISTS karte CASCADE',
    'DROP TABLE IF EXISTS dokument_version CASCADE',
    'DROP TABLE IF EXISTS dokument_original CASCADE',
    'DROP TABLE IF EXISTS arbeitsblatt CASCADE',
    'DROP TABLE IF EXISTS rollenzuweisung CASCADE',
    'DROP TABLE IF EXISTS paket CASCADE',
    'DROP TABLE IF EXISTS original CASCADE',
    'DROP TABLE IF EXISTS lehrauftrag CASCADE',
    'DROP TABLE IF EXISTS dokument CASCADE',
    'DROP TABLE IF EXISTS medium CASCADE',
    'DROP TABLE IF EXISTS klasse CASCADE',
    'DROP TABLE IF EXISTS schule CASCADE',
    'DROP TABLE IF EXISTS person CASCADE',
    'DROP TABLE IF EXISTS fach CASCADE',
    'DROP TABLE IF EXISTS ereignis CASCADE',
]


def upgrade():
    for befehl in BEFEHLE:
        op.execute(befehl)


def downgrade():
    for befehl in LOESCHEN:
        op.execute(befehl)
