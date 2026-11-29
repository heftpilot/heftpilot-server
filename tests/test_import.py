import pytest
from sqlalchemy import func, select

from heftpilot_server.importer import ImportFehler, importieren
from heftpilot_server.models import (Dokument, DokumentVersion, Ereignis, Karte,
                                     Klasse, Medium, Vokabel, uuid7)


def anzahl(s, tabelle):
    return s.scalar(select(func.count()).select_from(tabelle))


def test_import_baut_struktur_und_inhalte(s, inhalte):
    e = importieren(s, inhalte)
    assert e.klassen == ["gap-2026-27-5c"] and e.neu == 2

    k = s.scalar(select(Klasse))
    assert k.schule.kuerzel == "gap" and k.zugang == "familie" and k.schuljahr == "2026/27"
    assert k.stundenplan[0]["Mo"] == "Englisch"

    vok = s.scalar(select(Dokument).where(Dokument.art == "vokabeln"))
    assert vok.schluessel == "englisch/vokabeln-s01" and vok.heftseite == 1
    assert [v.fremd for v in vok.vokabeln] == ["Welcome", "they"]
    assert vok.vokabeln[1].hinweis == "mehrere Personen"

    geo = s.scalar(select(Dokument).where(Dokument.fach_id == "geographie"))
    assert [c.frage for c in geo.karten][0] == "Was zeigt ein Luftbild?"
    assert geo.karten[1].antwort == "Schräg.\nMan sieht Wände."
    assert geo.karten[1].medien[0].medium.art == "bild"
    assert geo.karten[2].medien[0].medium.youtube_id == "V5k3aKdhpYk"
    blatt = geo.arbeitsblaetter[0]
    assert blatt.recht == "selbst" and blatt.medium.art == "pdf"
    assert blatt.medium.ablage == "server" and blatt.medium.groesse == len(b"%PDF-1.4 test")


def test_zweiter_import_aendert_nichts(s, inhalte):
    importieren(s, inhalte)
    e = importieren(s, inhalte)
    assert (e.neu, e.geaendert, e.unveraendert, e.entfernt) == (0, 0, 2, 0)
    assert anzahl(s, DokumentVersion) == 2
    assert anzahl(s, Medium) == 3   # image, YouTube, worksheet


def test_geaendert_neue_version_und_entfernt(s, inhalte):
    importieren(s, inhalte)
    vok = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    vok.write_text(vok.read_text(encoding="utf-8") + "| blue | blau |  |\n", encoding="utf-8")
    (inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-02-luftbilder.md").unlink()

    e = importieren(s, inhalte)
    assert (e.geaendert, e.entfernt) == (1, 1)
    d = s.scalar(select(Dokument))
    assert d.version == 2 and len(d.vokabeln) == 3
    assert anzahl(s, Karte) == 0 and anzahl(s, Vokabel) == 3
    aktionen = [a for (a,) in s.execute(select(Ereignis.aktion))]
    assert "dokument_geaendert" in aktionen and "dokument_entfernt" in aktionen


def test_fehler_im_repo_bricht_ab(s, inhalte):
    kaputt = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s02.md"
    kaputt.write_text("ohne Kopf", encoding="utf-8")
    with pytest.raises(ImportFehler) as f:
        importieren(s, inhalte)
    assert any("Kopf" in z for z in f.value.fehler)
    assert anzahl(s, Dokument) == 0


def _aendern(inhalte, datei, alt, neu):
    p = inhalte / "2026-27" / "5" / "5c" / datei
    text = p.read_text(encoding="utf-8")
    assert alt in text
    p.write_text(text.replace(alt, neu), encoding="utf-8")


def test_tippfehler_in_frage_mit_id_behaelt_karte(s, inhalte):
    _aendern(inhalte, "geographie/2026-10-02-luftbilder.md",
             "- F: Was zeigt ein Luftbild?\n", "- F: Was zeigt ein Luftbld?\n  id: luftbild\n")
    importieren(s, inhalte)
    vorher = s.scalar(select(Karte).where(Karte.schluessel == "luftbild"))
    andere = {k.schluessel: k.id for k in s.scalars(select(Karte))}

    _aendern(inhalte, "geographie/2026-10-02-luftbilder.md", "Luftbld", "Luftbild")
    e = importieren(s, inhalte)
    assert e.geaendert == 1
    nachher = s.scalar(select(Karte).where(Karte.schluessel == "luftbild"))
    assert nachher.id == vorher.id and nachher.frage == "Was zeigt ein Luftbild?"
    # the other cards (no id, question unchanged) keep their ids too
    assert {k.schluessel: k.id for k in s.scalars(select(Karte))} == andere


def test_umstellen_behaelt_ids_und_medien(s, inhalte):
    importieren(s, inhalte)
    ids = {k.frage: k.id for k in s.scalars(select(Karte))}
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-02-luftbilder.md"
    kopf = datei.read_text(encoding="utf-8").split("## Karten\n")[0]
    datei.write_text(kopf + """## Karten

- F: Wie wird aus einem Luftbild eine Karte?
  V: youtube:V5k3aKdhpYk "Quelle: YouTube"
  A: Nachzeichnen.
- F: Schräg oder senkrecht?
  B: medien/bild.jpg "Quelle: Wikimedia Commons, CC0"
  A: Schräg.
    Man sieht Wände.
- F: Was zeigt ein Luftbild?
  A: Einen Blick von oben auf die Erde.
""", encoding="utf-8")

    importieren(s, inhalte)
    geo = s.scalar(select(Dokument).where(Dokument.fach_id == "geographie"))
    assert [k.frage for k in geo.karten][0] == "Wie wird aus einem Luftbild eine Karte?"
    assert {k.frage: k.id for k in geo.karten} == ids
    schraeg = next(k for k in geo.karten if k.frage.startswith("Schräg"))
    assert schraeg.pos == 2 and schraeg.medien[0].medium.art == "bild"


def test_sie_she_und_sie_they_sind_zwei_vokabeln(s, inhalte):
    _aendern(inhalte, "englisch/vokabeln-s01.md", "| they | sie | mehrere Personen |",
             "| they | sie | mehrere Personen |\n| she | sie | eine Person |")
    importieren(s, inhalte)
    schl = sorted(v.schluessel for v in s.scalars(select(Vokabel)))
    assert schl == ["she=sie", "they=sie", "welcome=willkommen"]


def test_vokabel_bleibt_bei_neuer_zeile_erhalten(s, inhalte):
    importieren(s, inhalte)
    they = s.scalar(select(Vokabel).where(Vokabel.fremd == "they")).id
    _aendern(inhalte, "englisch/vokabeln-s01.md", "| Welcome | Willkommen |  |\n",
             "| hello | hallo |  |\n")
    e = importieren(s, inhalte)
    assert e.geaendert == 1
    assert s.scalar(select(Vokabel).where(Vokabel.fremd == "they")).id == they
    assert sorted(v.fremd for v in s.scalars(select(Vokabel))) == ["hello", "they"]
    entfernt = [d for (d,) in s.execute(select(Ereignis.daten)) if d and "entfernt" in d]
    assert entfernt[-1]["entfernt"] == ["welcome=willkommen"]


def test_luecke_und_auswahl_in_extra(s, inhalte):
    _aendern(inhalte, "geographie/2026-10-02-luftbilder.md", "  A: Nachzeichnen.",
             "  A: [Nachzeichnen].\n  X: Abmalen | Ausschneiden")
    importieren(s, inhalte)
    k = s.scalar(select(Karte).where(Karte.frage.like("Wie wird%")))
    assert k.antwort == "Nachzeichnen."
    assert k.extra == {"luecken": ["Nachzeichnen"], "falsch": ["Abmalen", "Ausschneiden"]}
    assert s.scalar(select(Karte).where(Karte.frage.like("Was zeigt%"))).extra is None


def test_code_aus_dem_klassen_repo_wird_nicht_ausgefuehrt(s, inhalte):
    # a pull request could change tools/bauen.py; the server must not run it
    marke = inhalte / "ausgefuehrt"
    (inhalte / "tools").mkdir()
    (inhalte / "tools" / "bauen.py").write_text(
        f"from pathlib import Path\nPath({str(marke)!r}).touch()\nraise SystemExit(1)\n",
        encoding="utf-8")
    e = importieren(s, inhalte)
    assert e.neu == 2 and not marke.exists()


def test_uuid7_sortiert_nach_zeit():
    a, b = uuid7(), uuid7()
    assert a.version == 7 and a.int >> 80 <= b.int >> 80
