from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from heftpilot_server.models import Basis


@pytest.fixture(autouse=True)
def _keine_mail_spaeter(monkeypatch):
    """No timer threads in tests: due mails are sent by calling
    `benachrichtigung.faellige_senden` (test_mail_buendeln)."""
    from heftpilot_server import benachrichtigung
    monkeypatch.setattr(benachrichtigung, "spaeter_senden", lambda sekunden=None: None)


@pytest.fixture(autouse=True)
def _kein_youtube(monkeypatch):
    """No requests to YouTube in tests: oEmbed answers „not reachable“
    unless a test sets its own answers (test_videos)."""
    from heftpilot_server import videos
    monkeypatch.setattr(videos, "_abrufen", lambda youtube_id: None)


@pytest.fixture(autouse=True)
def _medienablage(monkeypatch, tmp_path):
    """Media store in the test folder, nothing from Commons, videos converted
    at once (test_medien sets its own answers)."""
    from heftpilot_server import medien, vorschau
    monkeypatch.setenv("HEFTPILOT_MEDIEN", str(tmp_path / "medienablage"))
    monkeypatch.setattr(vorschau, "_zwischenablage", lambda: tmp_path / "vorschau-cache")
    monkeypatch.setattr(medien, "IM_HINTERGRUND", False)

    def kein_netz(*_a, **_k):
        raise medien.MedienFehler("Wikimedia Commons ist gerade nicht erreichbar.")
    monkeypatch.setattr(medien, "_api", kein_netz)
    monkeypatch.setattr(medien, "_laden", kein_netz)

# smallest valid JPEG (1×1 px)
JPG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c"
    "140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27"
    "393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000"
    "000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300"
    "041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a"
    "25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475"
    "767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9ba"
    "c2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda"
    "0008010100003f00fbd3ffd9")

KLASSE_MD = """---
art: klasse
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
schule: gap
zugang: familie
---

# Klasse 5c

| Std. | Mo | Di |
|---|---|---|
| 1 | Englisch | Mathe |
"""

VOKABELN_MD = """---
fach: englisch
art: vokabeln
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
heftseite: 1
datum: 2026-09-22
titel: Begrüßung
---

| Englisch | Deutsch | Hinweis |
|---|---|---|
| Welcome | Willkommen |  |
| they | sie | mehrere Personen |
"""

EINTRAG_MD = """---
fach: geographie
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-02
titel: Luftbilder
---

# Luftbilder

Text des Hefteintrags.

## Arbeitsblätter

- server:blatt.pdf "Luftbilder" "Quelle: selbst erstellt" recht: selbst

## Karten

- F: Was zeigt ein Luftbild?
  A: Einen Blick von oben auf die Erde.
- F: Schräg oder senkrecht?
  B: medien/bild.jpg "Quelle: Wikimedia Commons, CC0"
  A: Schräg.
    Man sieht Wände.
- F: Wie wird aus einem Luftbild eine Karte?
  V: youtube:V5k3aKdhpYk "Quelle: YouTube"
  A: Nachzeichnen.
"""


@pytest.fixture
def inhalte(tmp_path) -> Path:
    """A small class repo in tmp_path (data only, no tools/)."""
    wurzel = tmp_path / "inhalte"
    k = wurzel / "2026-27" / "5" / "5c"
    (k / "englisch").mkdir(parents=True)
    (k / "geographie" / "medien").mkdir(parents=True)
    (k / "klasse.md").write_text(KLASSE_MD, encoding="utf-8")
    (k / "englisch" / "vokabeln-s01.md").write_text(VOKABELN_MD, encoding="utf-8")
    (k / "geographie" / "2026-10-02-luftbilder.md").write_text(EINTRAG_MD, encoding="utf-8")
    (k / "geographie" / "medien" / "bild.jpg").write_bytes(JPG)
    server = wurzel / "server-medien" / "gap-2026-27-5c" / "5" / "geographie"
    server.mkdir(parents=True)
    (server / "blatt.pdf").write_bytes(b"%PDF-1.4 test")
    return wurzel


@pytest.fixture
def s():
    # one shared in-memory connection (the API test client uses another thread)
    engine = create_engine("sqlite://", future=True, poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(verbindung, _):
        verbindung.execute("PRAGMA foreign_keys=ON")

    Basis.metadata.create_all(engine)
    sitzung = sessionmaker(engine, expire_on_commit=False)()
    yield sitzung
    sitzung.close()
