"""Export to Anki (S2): an .apkg with a deck per entry, vocabulary in both
directions, cards with pictures and their source; stable note ids; teachers
only their subjects; only readers of the class."""
import io
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from sqlalchemy import select

from heftpilot_server import anki, konten
from heftpilot_server.models import Klasse, Vokabel

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als


def _inhalt(daten: bytes):
    z = zipfile.ZipFile(io.BytesIO(daten))
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "c.anki2"
        db.write_bytes(z.read("collection.anki2"))
        con = sqlite3.connect(db)
        notizen = con.execute("select guid, flds from notes").fetchall()
        decks = con.execute("select decks from col").fetchone()[0]
        con.close()
    return z.namelist(), notizen, decks


def test_paket(app_mit_konto):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    namen, notizen, decks = _inhalt(anki.paket(s, k))
    assert "collection.anki2" in namen and "Heftpilot::Klasse 5c::Englisch" in decks
    felder = [n[1] for n in notizen]
    v = s.scalar(select(Vokabel))
    assert any(v.fremd in f and v.deutsch in f for f in felder)     # vocabulary
    # the same export twice: the same note ids (Anki updates instead of doubling)
    _, wieder, _ = _inhalt(anki.paket(s, k))
    assert sorted(n[0] for n in notizen) == sorted(n[0] for n in wieder)
    # the card with a picture: file in the package, source on the back
    import json
    z = zipfile.ZipFile(io.BytesIO(anki.paket(s, k)))
    medien = json.loads(z.read("media"))
    assert any(n.startswith("heftpilot-") and n.endswith(".jpg") for n in medien.values())
    assert any("<img src=" in f and "Wikimedia Commons, CC0" in f for f in felder)
    # only one subject
    _, nur_geo, decks_geo = _inhalt(anki.paket(s, k, {"geographie"}))
    assert "Englisch" not in decks_geo and 0 < len(nur_geo) < len(notizen)


def test_herunterladen_nur_fuer_leser(app_mit_konto, post):
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get(f"/konto/anki/?klasse={KLASSE}").text
    assert "Alle Fächer herunterladen" in seite and "Geographie" in seite
    r = c.get(f"/konto/anki/heftpilot-{KLASSE}.apkg?fach=geographie")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "attachment" in r.headers["content-disposition"]
    assert "Nach Anki" in c.get("/konto/").text
    # another class: no
    assert c.get("/konto/anki/heftpilot-gap-2026-27-5a.apkg").status_code == 404
    konten.loeschen(s, MAIL)
