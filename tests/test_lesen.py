import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from heftpilot_server import api
from heftpilot_server.db import sitzung_api
from heftpilot_server.importer import importieren
from heftpilot_server.models import Dokument, Medium

from conftest import JPG

KLASSE = "gap-2026-27-5c"
ANDERE = "gap-2026-27-5a"
KOPF = {"X-Heftpilot-Klasse": KLASSE}
BASIS = f"/lesen/{KLASSE}"

KLASSE_5A = """---
art: klasse
schuljahr: 2026/27
jahrgang: 5
klasse: 5a
schule: gap
---
"""

EINTRAG_5A = """---
fach: geographie
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5a
datum: 2026-10-01
titel: Nur für die 5a
---

# Nur für die 5a

Geheimer Text der 5a. <script>alert(1)</script>

## Karten

- F: Was zeigt das Bild der 5a?
  B: medien/fuenf-a.jpg "Quelle: selbst erstellt"
  A: Etwas.
"""


@pytest.fixture
def client(s, inhalte, monkeypatch):
    # a second class in the same repo: its data must never show up for 5c
    k = inhalte / "2026-27" / "5" / "5a"
    (k / "geographie" / "medien").mkdir(parents=True)
    (k / "klasse.md").write_text(KLASSE_5A, encoding="utf-8")
    (k / "geographie" / "2026-10-01-geheim.md").write_text(EINTRAG_5A, encoding="utf-8")
    (k / "geographie" / "medien" / "fuenf-a.jpg").write_bytes(JPG + b"5a")
    importieren(s, inhalte)
    monkeypatch.setenv("HEFTPILOT_NGINX_KOPF", "true")
    monkeypatch.setenv("HEFTPILOT_INHALTE", str(inhalte))
    api.app.dependency_overrides[sitzung_api] = lambda: s
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def _medium_id(s, schluessel: str, klasse: str) -> str:
    d = s.scalar(select(Dokument).where(Dokument.schluessel == schluessel)
                 .where(Dokument.klasse.has(ordner=klasse)))
    return str(next(km.medium.id for c in d.karten for km in c.medien
                    if km.medium.art == "bild"))


def test_ohne_nginx_kopf_kein_zugang(client):
    r = client.get(f"{BASIS}/")
    assert r.status_code == 403 and "Kein Zugang" in r.text
    assert r.headers["content-type"].startswith("text/html")
    assert client.get(f"{BASIS}/", headers={"X-Heftpilot-Klasse": ANDERE}).status_code == 403


def test_klasse_zeigt_faecher(client):
    r = client.get(f"{BASIS}/", headers=KOPF)
    assert r.status_code == 200
    assert "Klasse 5c" in r.text
    assert f'href="/heftpilot/lesen/{KLASSE}/englisch/"' in r.text
    assert f'href="/heftpilot/lesen/{KLASSE}/geographie/"' in r.text
    # no scripts, nothing from other sites
    assert "script-src" not in r.headers["content-security-policy"]
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert "<script" not in r.text


def test_ohne_schraegstrich_weiterleitung(client):
    r = client.get(BASIS, headers=KOPF, follow_redirects=False)
    assert r.status_code == 308
    assert r.headers["location"] == f"/heftpilot/lesen/{KLASSE}/"


def test_fach_listet_dokumente(client):
    r = client.get(f"{BASIS}/englisch/", headers=KOPF)
    assert r.status_code == 200
    assert "Begrüßung" in r.text and "Heft S. 1" in r.text and "22.09.2026" in r.text
    assert client.get(f"{BASIS}/mathe/", headers=KOPF).status_code == 404


def test_was_war_wann_zum_nachtragen(client, s):
    """Missed school (11.11.2026): everything of a time span – entries by the
    day of the lesson, vocabulary pages by the day they came – and a quiet
    view to copy it into the notebook; never another class's."""
    from datetime import date
    from heftpilot_server import lesen
    assert "/zeitraum" in client.get(f"{BASIS}/", headers=KOPF).text
    r = client.get(f"{BASIS}/zeitraum?von=2026-10-02&bis=2026-10-02", headers=KOPF)
    assert r.status_code == 200 and "Freitag, 02.10.2026" in r.text
    assert "Geographie: Luftbilder" in r.text and "im Unterricht" in r.text
    assert "Nur für die 5a" not in r.text and "Begrüßung" not in r.text
    assert "form-action 'self'" in r.headers["content-security-policy"]
    # a vocabulary page counts on the day it came (here: imported today)
    heute = lesen._heute().isoformat()
    r = client.get(f"{BASIS}/zeitraum?von={heute}&bis={heute}", headers=KOPF)
    # with the name of its notebook (here no notebook row: the subject)
    assert "Englisch: Begrüßung" in r.text and "Englisch · S. 1 · neu" in r.text
    # from here a fixed October, whatever day the test runs (at most 42 days
    # are shown at once): the vocabulary page came on 05.10.
    from datetime import datetime, timezone
    from heftpilot_server.models import DokumentVersion
    for v in s.scalars(select(DokumentVersion)):
        v.geaendert_am = datetime(2026, 10, 5, 10, tzinfo=timezone.utc)
    s.commit()
    heute = "2026-10-31"
    # to copy: the text and the table, no cards
    r = client.get(f"{BASIS}/zeitraum?von=2026-10-01&bis={heute}&abschreiben=1",
                   headers=KOPF)
    assert r.status_code == 200 and "Text des Hefteintrags." in r.text
    assert re.search(r"<td>Welcome</td><td>Willkommen</td>", r.text)
    assert "<h2>Karten</h2>" not in r.text and "Nur für die 5a" not in r.text
    # notebook by notebook (one heading each), not day by day
    assert r.text.index("<h2>Englisch</h2>") < r.text.index("<h2>Geographie</h2>")
    assert "Freitag, 02.10.2026" in r.text
    # the same as a PDF to save or print (a download: not shown in the app)
    assert "zeitraum.pdf?von=2026-10-01" in r.text and "nur-browser" in r.text
    r = client.get(f"{BASIS}/zeitraum.pdf?von=2026-10-01&bis={heute}", headers=KOPF)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF") and len(r.content) > 2000
    assert f'filename="heftpilot-5c-2026-10-01-bis-{heute}.pdf"' in \
        r.headers["content-disposition"]
    from pypdf import PdfReader
    import io
    text = "".join(seite.extract_text() for seite in PdfReader(io.BytesIO(r.content)).pages)
    assert "Text des Hefteintrags." in text and "Welcome" in text and "Willkommen" in text
    assert "Nur für die 5a" not in text
    # this week by default, at most a year, wrong dates explained
    r = client.get(f"{BASIS}/zeitraum", headers=KOPF)
    montag = lesen._heute() - lesen.timedelta(days=lesen._heute().weekday())
    assert f'value="{montag.isoformat()}"' in r.text
    r = client.get(f"{BASIS}/zeitraum?von=2026-01-01&bis=2027-12-31", headers=KOPF)
    assert "Höchstens 365 Tage" in r.text
    # per subject (15.11.2026): ticks for the subjects of the span; the choice
    # goes along to „Zum Abschreiben“ and the PDF
    r = client.get(f"{BASIS}/zeitraum?von=2026-10-01&bis={heute}", headers=KOPF)
    assert 'name="fach" value="englisch"' in r.text and 'name="fach" value="geographie"' in r.text
    r = client.get(f"{BASIS}/zeitraum?von=2026-10-01&bis={heute}&fach=geographie", headers=KOPF)
    assert "Geographie: Luftbilder" in r.text and "Englisch: Begrüßung" not in r.text
    assert "abschreiben=1&amp;fach=geographie" in r.text and "&amp;fach=geographie\">Als PDF" in r.text
    r = client.get(f"{BASIS}/zeitraum.pdf?von=2026-10-01&bis={heute}&fach=geographie",
                   headers=KOPF)
    assert "-geographie-2026-10-01" in r.headers["content-disposition"]
    text = "".join(seite.extract_text() for seite in PdfReader(io.BytesIO(r.content)).pages)
    assert "Welcome" not in text
    assert client.get(f"{BASIS}/zeitraum?von=gestern", headers=KOPF).status_code == 400
    assert [x[0] for x in lesen.zeitraeume(date(2026, 11, 11))] == [
        "heute", "gestern", "diese Woche", "letzte Woche"]
    assert lesen.zeitraeume(date(2026, 11, 11))[3][1:] == (date(2026, 11, 2),
                                                          date(2026, 11, 8))


def test_pdf_ohne_bilder_und_robust():
    """A picture in the text (a sketch next to the entry) is left out of the
    PDF instead of breaking it (500 on the server, 11.11.2026)."""
    from datetime import date
    from types import SimpleNamespace as N
    from heftpilot_server import abschrift_pdf
    from heftpilot_server.lesen import markdown_html
    d = N(fach=N(name="Geographie"), titel="Gradnetz", heft=1, heftseite=None,
          datum=date(2026, 10, 8), vokabeln=[])
    text = markdown_html("Das **Gradnetz**:\n\n![Skizze](gradnetz.png)\n\n- Breitenkreise\n"
                         "- Längenkreise")
    daten = abschrift_pdf.pdf("5x", date(2026, 10, 8), date(2026, 10, 8),
                              {"Geographie – Heft 1": [(date(2026, 10, 8), "im Unterricht", d,
                                                        text, False)]})
    assert daten.startswith(b"%PDF")


def test_vokabelseite(client):
    r = client.get(f"{BASIS}/englisch/vokabeln-s01", headers=KOPF)
    assert r.status_code == 200
    assert re.search(r"<td>Welcome</td>\s*<td>Willkommen</td>", r.text)
    assert "mehrere Personen" in r.text and "<th>Hinweis</th>" in r.text
    # the Markdown table is not shown twice
    assert "|---|" not in r.text


def test_uebungsblatt_pdf(client, s):
    """15.11.2026: an entry as a worksheet on paper – numbered tasks, the
    video as a clickable link, the solutions on the last page; a vocabulary
    page with the German column empty."""
    import io
    from pypdf import PdfReader
    seite = client.get(f"{BASIS}/geographie/2026-10-02-luftbilder", headers=KOPF).text
    assert "2026-10-02-luftbilder/uebungsblatt.pdf" in seite and "Übungsblatt (PDF)" in seite
    r = client.get(f"{BASIS}/geographie/2026-10-02-luftbilder/uebungsblatt.pdf", headers=KOPF)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert 'filename="uebungsblatt-geographie-2026-10-02-luftbilder.pdf"' in \
        r.headers["content-disposition"]
    pdf = PdfReader(io.BytesIO(r.content))
    erste, letzte = pdf.pages[0].extract_text(), pdf.pages[-1].extract_text()
    assert "1. Was zeigt ein Luftbild?" in erste and "Einen Blick von oben" not in erste
    assert "Lösungen" in letzte and "Einen Blick von oben auf die Erde." in letzte
    links = [a.get_object()["/A"]["/URI"] for p in pdf.pages for a in p.get("/Annots") or []]
    assert "https://www.youtube.com/watch?v=V5k3aKdhpYk" in links
    r = client.get(f"{BASIS}/englisch/vokabeln-s01/uebungsblatt.pdf", headers=KOPF)
    pdf = PdfReader(io.BytesIO(r.content))
    assert "Welcome" in pdf.pages[0].extract_text()
    assert "Willkommen" not in pdf.pages[0].extract_text()
    assert "Willkommen" in pdf.pages[-1].extract_text()
    assert client.get(f"{BASIS}/geographie/gibt-es-nicht/uebungsblatt.pdf",
                      headers=KOPF).status_code == 404


def test_uebungsblatt_aufgabe_und_loesung():
    """Tasks to work out oneself: „(Ergänzung)“ left out, a bigger squared
    field for written sums; solutions with large numbers spaced."""
    from types import SimpleNamespace
    from heftpilot_server import uebungsblatt
    k = SimpleNamespace(frage="Runde 74 951 auf Tausender. (Ergänzung)", antwort="75000",
                        extra={"falsch": ["74000"]}, medien=[])
    assert uebungsblatt.frage(k) == "Runde 74 951 auf Tausender."
    assert uebungsblatt.loesung(k) == "75 000"
    assert uebungsblatt.aufgabe(k) == ("kariert", 6 * uebungsblatt.KAESTCHEN, "rechne")
    k.frage = "Rechne schriftlich: 7 248 : 6 (Ergänzung)"
    assert uebungsblatt.feld_hoehe(k) == 8 * uebungsblatt.KAESTCHEN
    # 25.11.2026: a task in words with a number as result – answer sentence;
    # everything else in sentences on lines, nothing to tick
    k.frage, k.antwort, k.extra = ("Wie weit sind 3 cm auf einer Karte mit dem Maßstab "
                                   "1 : 50 000 in Wirklichkeit?", "1,5 km", {})
    assert uebungsblatt.aufgabe(k)[2] == "rechne, dann Antwortsatz"
    k.frage, k.antwort = "In welcher Himmelsrichtung steht der Turm?", "Im [Westen]"
    assert uebungsblatt.aufgabe(k) == ("linien", 2 * uebungsblatt.ZEILE, "in einem Satz")
    k.frage, k.antwort = "Wie viele Nullen hat eine Billion?", "12"
    assert uebungsblatt.aufgabe(k)[0] == "linien"          # no number in the question
    k.extra = {"richtig": ["Mund", "Magen"], "falsch": ["Lunge"]}
    assert uebungsblatt.loesung(k) == "Mund, Magen"
    # only whole numbers get spaces – never decimals or leading zeros (review 16.11.)
    lesbar = uebungsblatt._lesbar
    assert lesbar("1000000 cm") == "1 000 000 cm" and lesbar("65008") == "65 008"
    assert lesbar("0,000045 kg") == "0,000045 kg" and lesbar("PLZ 01234") == "PLZ 01234"
    assert lesbar("12345,5") == "12345,5" and lesbar("3,14159") == "3,14159"


def test_hefteintrag_mit_karten_medien_und_arbeitsblatt(client, s):
    r = client.get(f"{BASIS}/geographie/2026-10-02-luftbilder", headers=KOPF)
    assert r.status_code == 200
    t = r.text
    assert "<p>Text des Hefteintrags.</p>" in t
    assert "Was zeigt ein Luftbild?" in t and "Einen Blick von oben auf die Erde." in t
    assert "Quelle: Wikimedia Commons, CC0" in t
    assert "https://www.youtube.com/watch?v=V5k3aKdhpYk" in t
    assert "<iframe" not in t                      # YouTube only as a link
    bild = _medium_id(s, "geographie/2026-10-02-luftbilder", KLASSE)
    assert f'src="/heftpilot/lesen/{KLASSE}/datei/{bild}"' in t
    assert "Luftbilder" in t and "Arbeitsblätter" in t
    # the sections for cards and worksheets are not printed as raw Markdown
    assert "F: Was zeigt" not in t and "server:geo" not in t


def test_datei_aus_dem_paket(client, s):
    bild = _medium_id(s, "geographie/2026-10-02-luftbilder", KLASSE)
    r = client.get(f"{BASIS}/datei/{bild}", headers=KOPF)
    assert r.status_code == 200 and r.content == JPG
    assert r.headers["content-type"] == "image/jpeg"


def test_ton_mit_audio_mp4_auch_ohne_mime_types(client, s, inhalte, monkeypatch):
    # the slim image does not know .m4a; an iPhone plays a sound only as audio/mp4
    monkeypatch.setattr("mimetypes.guess_type", lambda *a, **k: (None, None))
    monkeypatch.setattr("starlette.responses.guess_type", lambda *a, **k: (None, None))
    k = inhalte / "2026-27" / "5" / "5c" / "geographie"
    (k / "medien" / "merksatz.m4a").write_bytes(b"\0\0\0\x1cftypM4A ")
    d = k / "2026-10-02-luftbilder.md"
    d.write_text(d.read_text(encoding="utf-8").replace(
        "  A: Schräg.", '  T: medien/merksatz.m4a "Quelle: selbst"\n  A: Schräg.'),
        encoding="utf-8")
    importieren(s, inhalte)
    ton = s.scalar(select(Medium).where(Medium.art == "ton"))
    assert ton.mime == "audio/mp4"
    ton.mime = None                                  # a row from before the table
    s.commit()
    r = client.get(f"{BASIS}/datei/{ton.id}", headers=KOPF)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mp4"


def test_server_medium_leitet_auf_den_klassenordner(client, s):
    blatt = s.scalar(select(Medium).where(Medium.ablage == "server"))
    r = client.get(f"{BASIS}/datei/{blatt.id}", headers=KOPF, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == f"/heftpilot/{KLASSE}/medien/5/geographie/blatt.pdf"


def test_keine_daten_anderer_klassen(client, s):
    # page of the 5a under the address of the 5c
    assert client.get(f"{BASIS}/geographie/2026-10-01-geheim", headers=KOPF).status_code == 404
    r = client.get(f"{BASIS}/geographie/", headers=KOPF)
    assert "Nur für die 5a" not in r.text
    # a file of the 5a with the login of the 5c
    fremd = _medium_id(s, "geographie/2026-10-01-geheim", ANDERE)
    assert client.get(f"{BASIS}/datei/{fremd}", headers=KOPF).status_code == 404
    assert client.get(f"/lesen/{ANDERE}/datei/{fremd}", headers=KOPF).status_code == 403
    # with its own login the 5a sees it
    kopf_5a = {"X-Heftpilot-Klasse": ANDERE}
    assert client.get(f"/lesen/{ANDERE}/datei/{fremd}", headers=kopf_5a).status_code == 200


def test_kein_html_aus_dem_markdown(client):
    r = client.get(f"/lesen/{ANDERE}/geographie/2026-10-01-geheim",
                   headers={"X-Heftpilot-Klasse": ANDERE})
    assert r.status_code == 200
    assert "<script>" not in r.text and "&lt;script&gt;" in r.text


def test_unbekannte_datei_und_seite(client):
    assert client.get(f"{BASIS}/datei/kein-uuid", headers=KOPF).status_code == 404
    assert client.get(f"{BASIS}/datei/00000000-0000-7000-8000-000000000000",
                      headers=KOPF).status_code == 404
    r = client.get(f"{BASIS}/geographie/gibt-es-nicht", headers=KOPF)
    assert r.status_code == 404 and "Nicht gefunden" in r.text


def test_api_fehler_bleiben_json(client):
    r = client.get(f"/v1/klassen/{KLASSE}")
    assert r.status_code == 403 and r.json()["detail"] == "Kein Zugang zu dieser Klasse"


# own domain (www.heftpilot.de): nginx sends the public path per host
EIGENE_DOMAIN = {**KOPF, "X-Heftpilot-Pfad": "/"}


def test_eigene_domain_links_ohne_praefix(client, s):
    r = client.get(f"{BASIS}/", headers=EIGENE_DOMAIN)
    assert f'href="/lesen/{KLASSE}/englisch/"' in r.text
    assert "/heftpilot/" not in r.text
    r = client.get(BASIS, headers=EIGENE_DOMAIN, follow_redirects=False)
    assert r.headers["location"] == f"/lesen/{KLASSE}/"
    blatt = s.scalar(select(Medium).where(Medium.ablage == "server"))
    r = client.get(f"{BASIS}/datei/{blatt.id}", headers=EIGENE_DOMAIN, follow_redirects=False)
    assert r.headers["location"] == f"/{KLASSE}/medien/5/geographie/blatt.pdf"


def test_ungueltiger_pfad_kopf_wird_ignoriert(client):
    for wert in ("//boese.example", "/x\\y", "https://boese.example", "/a b"):
        r = client.get(f"{BASIS}/", headers={**KOPF, "X-Heftpilot-Pfad": wert})
        assert f'href="/heftpilot/lesen/{KLASSE}/englisch/"' in r.text, wert


def test_quelltext_link_im_fuss_wenn_gesetzt(client, monkeypatch):
    # AGPL § 13: whoever runs a changed server offers its source to the users
    assert "Quelltext</a>" not in client.get(f"{BASIS}/", headers=KOPF).text
    monkeypatch.setenv("HEFTPILOT_QUELLTEXT_URL", "https://example.org/heftpilot-server")
    seite = client.get(f"{BASIS}/", headers=KOPF).text
    assert 'href="https://example.org/heftpilot-server"' in seite and "(AGPL-3.0)" in seite
