"""Reading existing scans into the archive (MCP part M2c)."""

import pytest
from PIL import Image
from sqlalchemy import select

from heftpilot_server import cli, einlesen, konten
from heftpilot_server.importer import importieren
from heftpilot_server.models import Heft, Klasse, Original, Person, ScanSeite

from test_seiten import heftseite, pdf_aus

KLASSE = "gap-2026-27-5c"
MAIL = "elternteil@example.org"


@pytest.fixture
def klasse(s, inhalte):
    importieren(s, inhalte)
    konten.anlegen(s, MAIL, "Elternteil", KLASSE)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    p = s.scalar(select(Person).where(Person.email == MAIL))
    return k, p


def test_dateiname_und_seiten():
    zeit, fach = einlesen.aus_dateiname("2026-10-03 10-16 Geographie, zweiter Hefteintrag.pdf")
    assert fach == "geographie" and zeit.strftime("%d.%m.%Y %H:%M") == "03.10.2026 10:16"
    assert einlesen.aus_dateiname("2026-10-03 10-16 Französisch Heft.pdf")[1] == "franzoesisch"
    assert einlesen.aus_dateiname("Scan 12.pdf") == (None, None)
    assert einlesen.seiten_waehlen("1-2,4", 4) == [1, 2, 4]
    assert einlesen.seiten_waehlen(None, 3) == [1, 2, 3]
    with pytest.raises(einlesen.EinleseFehler):
        einlesen.seiten_waehlen("3-5", 4)


def test_einlesen_nur_gewaehlte_seiten_ohne_kopf_und_namen(s, klasse, tmp_path):
    k, p = klasse
    datei = tmp_path / "2026-09-25 07-27 geographie Heft S. 1-2 Max Muster.pdf"
    datei.write_bytes(pdf_aus(heftseite(1), heftseite(2), heftseite(3), heftseite(4)))
    wurzel = tmp_path / "scans"

    # without --ausfuehren: nothing stored, pages in the preview folder
    heft, liste = einlesen.einlesen(s, wurzel, datei, k, p, auswahl="1-2", ohne_kopf="1",
                                    vorschau=tmp_path / "vorschau")
    assert heft is None and [x.nr for x in liste] == [1, 2]
    assert s.scalars(select(Original)).all() == [] and not wurzel.exists()
    eins, zwei = sorted((tmp_path / "vorschau").iterdir())
    with Image.open(eins) as a, Image.open(zwei) as b:
        assert a.height < b.height                      # header cut off on page 1

    heft, liste = einlesen.einlesen(s, wurzel, datei, k, p, auswahl="1-2", ohne_kopf="1",
                                    ausfuehren=True)
    assert [x.ergebnis for x in liste] == ["eingelesen", "eingelesen"]
    assert (heft.fach_id, heft.nummer, heft.ordnung) == ("geographie", 1, "datum")
    o1, o2 = s.scalars(select(Original).order_by(Original.dateiname)).all()
    assert o1.dateiname == "eingelesen 2026-09-25 geographie, Seite 1.jpg"
    assert "Max" not in o1.dateiname + o2.dateiname     # no names from the NAS
    assert o1.aufgenommen.strftime("%d.%m. %H:%M") == "25.09. 07:27"
    assert o1.hochgeladen_von == p.id and o1.zustimmung is not None
    assert o1.zustimmung_fassung == "2026-10-11"
    assert len(s.scalars(select(ScanSeite)).all()) == 2

    # again: recognised; a newer photo of page 2 is found as the same page
    _, liste = einlesen.einlesen(s, wurzel, datei, k, p, auswahl="1-2", ohne_kopf="1",
                                 ausfuehren=True)
    assert [x.ergebnis for x in liste] == ["schon da", "schon da"]
    neu = tmp_path / "2026-10-03 10-16 Geographie, zweiter Hefteintrag.pdf"
    neu.write_bytes(pdf_aus(heftseite(2).resize((560, 795))))
    _, liste = einlesen.einlesen(s, wurzel, neu, k, p)
    assert liste[0].aehnlich and liste[0].aehnlich[0].startswith("Scan vom ")


def test_einlesen_heft_und_rechte(s, klasse, tmp_path):
    k, p = klasse
    datei = tmp_path / "2026-10-03 10-16 englisch Vokabelheft.pdf"
    datei.write_bytes(pdf_aus(heftseite(1)))
    with pytest.raises(einlesen.EinleseFehler, match="kein Heft 2"):
        einlesen.einlesen(s, tmp_path / "scans", datei, k, p, heft_nr=2, ausfuehren=True)
    fremd = s.scalar(select(Klasse).where(Klasse.ordner != KLASSE))
    if fremd is not None:
        with pytest.raises(einlesen.EinleseFehler, match="weder Eltern"):
            einlesen.einlesen(s, tmp_path / "scans", datei, fremd, p, ausfuehren=True)
    with pytest.raises(einlesen.EinleseFehler, match="Fach"):
        ohne = tmp_path / "scan.pdf"
        ohne.write_bytes(datei.read_bytes())
        einlesen.einlesen(s, tmp_path / "scans", ohne, k, p)
    heft, _ = einlesen.einlesen(s, tmp_path / "scans", datei, k, p, ausfuehren=True)
    assert heft.ordnung == "seite"                      # vocabulary book


def test_befehl_zeigt_nur_an(s, klasse, tmp_path, monkeypatch, capsys):
    from heftpilot_server import cli as befehl
    monkeypatch.setattr(befehl, "sitzung", lambda: s)
    monkeypatch.setattr(s, "close", lambda: None)
    monkeypatch.setenv("HEFTPILOT_SCANS", str(tmp_path / "scans"))
    datei = tmp_path / "2026-10-03 10-16 englisch Vokabelheft.pdf"
    datei.write_bytes(pdf_aus(heftseite(1), heftseite(2)))
    cli.main(["scans", "einlesen", str(datei), "--klasse", KLASSE, "--von", MAIL,
              "--seiten", "2", "--ohne-kopf", "2", "--kopf-prozent", "11"])
    aus = capsys.readouterr().out
    assert "Seite 2 (oben 11 % abgeschnitten)" in aus
    assert "Englisch – Heft 1 (wird angelegt)" in aus
    assert "  Seite 2" in aus and "Nichts gespeichert" in aus
    assert s.scalars(select(Heft)).all() == []
