"""Katalog format 2 (entwurf-app-gliederung.md, S1–S2): the catalogue names
notebooks and topics, every list its place; vocabulary as one list per
notebook and topic."""
import json
import zipfile
from datetime import date

import heftpilot_format as fmt
from sqlalchemy import select

from heftpilot_server.importer import importieren
from heftpilot_server.models import Dokument, Heft, Thema
from heftpilot_server.pakete import bauen

KLASSE = "gap-2026-27-5c"
HEUTE = date(2026, 10, 9)
KOPF = "fach: {fach}\nart: {art}\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5c\n"


def _vokabeln(seite, thema=""):
    return (f"---\n{KOPF.format(fach='englisch', art='vokabeln')}heftseite: {seite}\n"
            f"{thema}titel: Seite {seite}\n---\n\n| Englisch | Deutsch | Hinweis |\n"
            f"|---|---|---|\n| word{seite} | Wort{seite} |  |\n")


def _eintrag(datum, titel, thema=""):
    return (f"---\n{KOPF.format(fach='geographie', art='eintrag')}datum: {datum}\n{thema}"
            f"titel: {titel}\n---\n\n# {titel}\n\nText.\n\n## Karten\n\n"
            f"- F: Frage zu {titel}?\n  id: frage-{datum}\n  A: Antwort.\n")


def _klasse(inhalte):
    k = inhalte / "2026-27" / "5" / "5c"
    unit = "themanummer: 1\nthema: Unit 1\n"
    (k / "englisch" / "vokabeln-s02.md").write_text(_vokabeln(2, unit), encoding="utf-8")
    (k / "englisch" / "vokabeln-s03.md").write_text(_vokabeln(3, unit), encoding="utf-8")
    erde = "themanummer: I.2\nthema: Die Erde\n"
    (k / "geographie" / "2026-10-05-kontinente.md").write_text(
        _eintrag("2026-10-05", "Kontinente", erde), encoding="utf-8")
    (k / "geographie" / "2026-10-07-ozeane.md").write_text(
        _eintrag("2026-10-07", "Ozeane", erde), encoding="utf-8")
    return inhalte


def _gebaut(ordner):
    with zipfile.ZipFile(ordner / "heftpilot-import.zip") as z:
        listen = {n: json.loads(z.read(n)) for n in z.namelist() if n.endswith(".json")}
    return json.loads((ordner / "katalog.json").read_text(encoding="utf-8")), listen


def test_aus_den_koepfen(inhalte, tmp_path):
    """Without a database (bauen.py): notebooks and topics from the headers."""
    _klasse(inhalte)
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)
    assert b.fehler == []
    fmt.pakete_bauen(inhalte, eintraege, tmp_path, b, HEUTE)
    katalog, listen = _gebaut(tmp_path / "2026-27" / "5c")
    assert katalog["format"] == 2 and katalog["hervorgehoben"] == []
    englisch = next(p for p in katalog["pakete"] if p["id"] == "englisch")
    assert englisch["hefte"] == [{"nummer": 1, "name": "Heft 1", "ordnung": "seite"}]
    assert [t["anzeige"] for t in englisch["themen"]] == ["1 Unit 1"]
    unit = listen["englisch-h1-1-unit-1-deutsch.json"]
    assert unit["title"] == "Englisch → Deutsch: 1 Unit 1" and unit["art"] == "vokabeln"
    assert [t["titel"] for t in unit["subsets"]] == ["Heft S. 2", "Heft S. 3"]
    assert unit["ort"]["thema"] == englisch["themen"][0]["id"]
    ohne = listen["deutsch-englisch-h1-ohne-thema.json"]
    assert ohne["title"] == "Deutsch → Englisch" and ohne["ort"]["thema"] is None
    # entries: by date within their topic
    geo = {l["title"]: l["ort"] for l in listen.values() if l["art"] == "eintrag"}
    assert geo["Geographie: Kontinente"]["reihenfolge"] == 1
    assert geo["Geographie: Ozeane"]["reihenfolge"] == 2
    assert geo["Geographie: Luftbilder"]["thema"] is None


def test_aus_der_datenbank(s, inhalte, tmp_path):
    """From the database: names of the notebooks, topic ids, the order sorted
    by hand on the notebook page."""
    importieren(s, _klasse(inhalte))
    h = s.scalar(select(Heft).where(Heft.fach_id == "geographie"))
    h.name = "Hefter"
    ozeane = s.scalar(select(Dokument).where(Dokument.titel == "Ozeane"))
    kontinente = s.scalar(select(Dokument).where(Dokument.titel == "Kontinente"))
    ozeane.position, kontinente.position = 1, 2                  # sorted by hand
    t = s.scalar(select(Thema).where(Thema.name == "Die Erde"))
    s.commit()
    ordner = bauen(s, KLASSE, inhalte, tmp_path, HEUTE)
    katalog, listen = _gebaut(ordner)
    geo = next(p for p in katalog["pakete"] if p["id"] == "geographie")
    assert geo["hefte"][0]["name"] == "Hefter"
    assert geo["themen"] == [{"id": f"t-{t.id}", "heft": 1, "nummer": "I.2",
                              "name": "Die Erde", "anzeige": "I.2 Die Erde"}]
    ort = {l["title"]: l["ort"] for l in listen.values() if l["art"] == "eintrag"}
    assert ort["Geographie: Ozeane"] == {"heft": 1, "thema": f"t-{t.id}", "reihenfolge": 1,
                                         "heftseite": None, "datum": "2026-10-07"}
    assert ort["Geographie: Kontinente"]["reihenfolge"] == 2
    # the packages on the content server carry the same
    with zipfile.ZipFile(ordner / "pakete" / "geographie.zip") as z:
        assert all("ort" in json.loads(z.read(n)) for n in z.namelist() if n.endswith(".json"))


def test_themen_natuerlich_sortiert():
    reihe = sorted([("1.10", "a"), ("1.2", "b"), ("IX", "c"), ("IV", "d"), (None, "e")],
                   key=lambda x: fmt.thema_sortierung(*x))
    assert [x[0] for x in reihe] == ["1.2", "1.10", "IV", "IX", None]
