"""Scan archive (MCP part M2a): upload, metadata, duplicates, who sees what."""
import io
import re

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select

from heftpilot_server import konten, scans
from heftpilot_server.models import Ereignis, Heft, Original

from test_konto import KLASSE, MAIL, app_mit_konto, link_holen, neuer_browser, post  # noqa: F401

ANDERE_MAIL = "zweites-elternteil@example.org"


def foto(breite=40, hoehe=20, gps=True, farbe=(200, 30, 30)) -> bytes:
    """JPEG as from a phone: EXIF with orientation 6 (turned) and GPS."""
    bild = Image.new("RGB", (breite, hoehe), farbe)
    exif = Image.Exif()
    exif[0x0112] = 6                                       # Orientation: turn 90°
    exif[0x010F] = "Testkamera"                            # Make
    if gps:
        exif[0x8825] = {1: "N", 2: (48.0, 8.0, 0.0), 3: "E", 4: (11.0, 34.0, 0.0)}
    raus = io.BytesIO()
    bild.save(raus, "JPEG", exif=exif)
    return raus.getvalue()


def pdf(seiten=2, autor="Max Mustermann") -> bytes:
    w = PdfWriter()
    for _ in range(seiten):
        w.add_blank_page(width=200, height=300)
    w.add_metadata({"/Author": autor, "/Title": "Scan vom Handy"})
    raus = io.BytesIO()
    w.write(raus)
    return raus.getvalue()


@pytest.fixture
def archiv(app_mit_konto, monkeypatch, tmp_path):
    wurzel = tmp_path / "scans"
    monkeypatch.setenv("HEFTPILOT_SCANS", str(wurzel))
    return wurzel


def anmelden_als(c, post, adresse):
    token = link_holen(c, post, adresse)
    c.get(f"/konto/link/{token}")
    r = c.post("/konto/link", data={"token": token, "csrf": c.cookies["hp_csrf"]},
               follow_redirects=False)
    assert r.status_code == 303


def hochladen(c, dateien, heft="neu:englisch", zustimmung=True, klasse=KLASSE):
    c.get("/konto/scans/")
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": klasse, "heft": heft}
    if zustimmung:
        daten["zustimmung"] = "ja"
        daten["bedingungen"] = "ja"         # contribution conditions, before the first upload
    return c.post("/konto/scans/", data=daten,
                  files=[("dateien", (name, inhalt, "application/octet-stream"))
                         for name, inhalt in dateien])


def scan_ids(s):
    return [o.id for o in s.scalars(select(Original).order_by(Original.hochgeladen))]


# ------------------------------------------------------------ clean files

def test_foto_ohne_exif_und_aufrecht():
    sauber, mime, seiten = scans.bereinigen(foto())
    assert mime == "image/jpeg" and seiten == 1
    with Image.open(io.BytesIO(sauber)) as b:
        assert b.size == (20, 40)                          # turned as the camera meant
        assert not b.getexif()                             # no GPS, no camera
    assert b"Testkamera" not in sauber


def test_pdf_ohne_dokumentinfo():
    sauber, mime, seiten = scans.bereinigen(pdf(3))
    assert mime == "application/pdf" and seiten == 3
    info = PdfReader(io.BytesIO(sauber)).metadata or {}
    assert "/Author" not in info and b"Mustermann" not in sauber


@pytest.mark.parametrize("daten, meldung", [
    (b"", "leer"),
    (b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40, "HEIC"),
    (b"MZ\x90\x00 keine Bilddatei", "nur JPG"),
    (b"\xff\xd8\xff kaputt", "nicht lesen"),
    (b"%PDF-1.4 kaputt", "nicht lesen"),
])
def test_abgelehnte_dateien(daten, meldung):
    with pytest.raises(scans.ScanFehler, match=meldung):
        scans.bereinigen(daten)


def test_zu_gross(monkeypatch):
    monkeypatch.setattr(scans, "MAX_BYTES", 100)
    with pytest.raises(scans.ScanFehler, match="höchstens"):
        scans.bereinigen(foto())


def test_verschluesseltes_pdf():
    w = PdfWriter()
    w.add_blank_page(width=100, height=100)
    w.encrypt("geheim")
    raus = io.BytesIO()
    w.write(raus)
    with pytest.raises(scans.ScanFehler, match="verschlüsselt"):
        scans.bereinigen(raus.getvalue())


# ------------------------------------------------------------- web pages

def test_hochladen_ansehen_und_doppelt(archiv, app_mit_konto, post):
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert "<b>Scannen</b>" in c.get("/konto/").text
    r = c.get("/konto/scans/")
    assert r.status_code == 200 and "Englisch – Heft 1 (neu)" in r.text
    # „Foto aufnehmen“ opens the camera, „auswählen“ the files (S1, 26.11.2026)
    assert 'capture="environment"' in r.text and "Foto aufnehmen" in r.text
    assert "foto-auswahl" not in r.text and "fotos-waehlen" in r.text
    r = hochladen(c, [("seite1.jpg", foto()), ("hefter.pdf", pdf())])
    assert r.status_code == 200
    # one message for the upload; each photo links to its page, where it can
    # be deleted at once (27.11.2026)
    assert "2 Fotos gespeichert (Englisch, Heft 1)" in r.text
    assert r.text.count('class="kasten meldung ok"') == 1
    links = re.findall(r'<a href="(/konto/scans/[0-9a-f-]{36})">(?:seite1\.jpg|hefter\.pdf): '
                       r'ansehen oder löschen</a>', r.text)
    assert len(links) == 2
    seite = c.get(links[0]).text
    haupt = seite[seite.index("<main>"):]
    assert haupt.index("Foto löschen") < haupt.index("<img")    # above the photo
    (h,) = s.scalars(select(Heft)).all()
    assert (h.fach_id, h.nummer, h.name) == ("englisch", 1, "Heft 1")
    # the card's upload jumps back to the card – not in the app's web view,
    # where the confirmation on top would be out of sight
    assert f'action="/konto/scans/#heft-{h.id}"' in c.get("/konto/scans/").text
    app = c.get("/konto/scans/", headers={"user-agent": "HeftpilotApp/26.11.4"}).text
    assert f'action="/konto/scans/#heft-{h.id}"' not in app and "heft-hochladen" in app
    jpg, p = s.scalars(select(Original).order_by(Original.mime.desc())).all()
    assert jpg.mime == "image/jpeg" and p.seiten == 2 and jpg.zustimmung is not None
    assert jpg.zustimmung_fassung == scans.ZUSTIMMUNG_FASSUNG
    assert scans.ZUSTIMMUNGEN[jpg.zustimmung_fassung].startswith("Das sind Heftseiten")
    assert (archiv / jpg.pfad).is_file() and jpg.pfad.startswith(f"{KLASSE}/{jpg.sha256[:2]}/")
    assert jpg.sha256 != jpg.sha256_upload                  # stored without EXIF

    # the same file again: recognised, not stored a second time
    r = hochladen(c, [("nochmal.jpg", foto())], heft=str(h.id))
    assert "nochmal.jpg: schon da, hochgeladen am" in r.text
    assert len(scan_ids(s)) == 2

    r = c.get(f"/konto/scans/{jpg.id}")
    assert r.status_code == 200 and "/konto/scans/seite/" in r.text
    r = c.get(f"/konto/scans/{jpg.id}/datei")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, no-store"
    assert b"Testkamera" not in r.content
    seite = c.get(f"/konto/scans/{p.id}").text
    assert "Original-PDF" in seite and "Seite 2" in seite
    assert {e.aktion for e in s.scalars(select(Ereignis))} >= {"scan_hochgeladen",
                                                               "heft_angelegt"}


def test_ohne_zustimmung_oder_datei_nichts(archiv, app_mit_konto, post):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = hochladen(c, [("seite.jpg", foto())], zustimmung=False)
    assert r.status_code == 400 and "bestätigen" in r.text
    r = hochladen(c, [("kaputt.jpg", b"\xff\xd8\xff kaputt")])
    assert r.status_code == 400 and "kaputt.jpg: Bild lässt sich nicht lesen" in r.text
    assert scan_ids(app_mit_konto) == []
    assert not archiv.exists() or not any(archiv.rglob("*.jpg"))


def test_formular_ohne_csrf(archiv, app_mit_konto, post):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.post("/konto/scans/", data={"klasse": KLASSE, "heft": "neu:englisch",
                                      "zustimmung": "ja"},
               files=[("dateien", ("a.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 403
    assert scan_ids(app_mit_konto) == []


def test_ohne_anmeldung_kein_scan(archiv, app_mit_konto, post):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("seite.jpg", foto())])
    (sid,) = scan_ids(app_mit_konto)
    fremd = neuer_browser()
    assert fremd.get("/konto/scans/", follow_redirects=False).status_code == 303
    assert fremd.get(f"/konto/scans/{sid}/datei").status_code == 401


def test_wer_sieht_was(archiv, app_mit_konto, post):
    """Uploader: own scans; other parents: nothing; moderators: all, can lock
    and delete; a locked scan is gone for the uploader."""
    s = app_mit_konto
    konten.anlegen(s, ANDERE_MAIL, "Zweites Elternteil", KLASSE)
    eltern = neuer_browser()
    anmelden_als(eltern, post, MAIL)
    hochladen(eltern, [("seite.jpg", foto())])
    (sid,) = scan_ids(s)

    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    assert "seite.jpg" not in andere.get("/konto/scans/").text
    assert andere.get(f"/konto/scans/{sid}").status_code == 404
    assert andere.get(f"/konto/scans/{sid}/datei").status_code == 404

    konten.moderator(s, ANDERE_MAIL, KLASSE)
    seite = andere.get("/konto/scans/").text
    assert "Fotos der Klasse" in seite and "von Elternteil" in seite
    assert andere.get(f"/konto/scans/{sid}/datei").status_code == 200
    r = andere.post(f"/konto/scans/{sid}/sperren",
                    data={"csrf": andere.cookies["hp_csrf"], "gesperrt": "ja"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert eltern.get(f"/konto/scans/{sid}").status_code == 404
    assert "seite.jpg" not in eltern.get("/konto/scans/").text
    assert "Gesperrt" in andere.get(f"/konto/scans/{sid}").text

    o = s.get(Original, sid)
    pfad = archiv / o.pfad
    r = andere.post(f"/konto/scans/{sid}/loeschen",
                    data={"csrf": andere.cookies["hp_csrf"], "bestaetigt": "ja"})
    assert r.status_code == 200 and "Scan gelöscht." in r.text
    assert scan_ids(s) == [] and not pfad.exists()


def test_eigenen_scan_loeschen_nur_mit_haken(archiv, app_mit_konto, post):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("seite.jpg", foto())])
    (sid,) = scan_ids(app_mit_konto)
    r = c.post(f"/konto/scans/{sid}/loeschen", data={"csrf": c.cookies["hp_csrf"]},
               follow_redirects=False)
    assert r.status_code == 303 and scan_ids(app_mit_konto) == [sid]
    r = c.post(f"/konto/scans/{sid}/sperren",
               data={"csrf": c.cookies["hp_csrf"], "gesperrt": "ja"})
    assert r.status_code == 403                               # only moderators lock
    c.post(f"/konto/scans/{sid}/loeschen", data={"csrf": c.cookies["hp_csrf"],
                                                 "bestaetigt": "ja"})
    assert scan_ids(app_mit_konto) == []


def test_schueler_und_fremde_klasse(archiv, app_mit_konto, post):
    s = app_mit_konto
    konten.anlegen(s, "schueler@example.org", "Schüler", KLASSE, rolle="schueler")
    c = neuer_browser()
    anmelden_als(c, post, "schueler@example.org")
    # pupils from 16 photograph their own notebook too (18.10.2026)
    assert "<b>Scannen</b>" in c.get("/konto/").text
    assert c.get("/konto/scans/").status_code == 200
    assert hochladen(c, [("seite.jpg", foto())]).status_code in (200, 303)
    assert len(scan_ids(s)) == 1
    eltern = neuer_browser()
    anmelden_als(eltern, post, MAIL)
    r = hochladen(eltern, [("seite.jpg", foto())], klasse="gap-2026-27-5a")
    assert r.status_code == 403 and len(scan_ids(s)) == 1


def test_hefte_verwalten(archiv, app_mit_konto, post):
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("s1.jpg", foto())])
    daten = {"klasse": KLASSE, "fach": "englisch", "name": "Vokabelheft 2", "ordnung": "seite"}
    r = c.post("/konto/scans/hefte", data={**daten, "csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 403                              # parents: no
    konten.moderator(s, MAIL, KLASSE)
    r = c.post("/konto/scans/hefte", data={**daten, "csrf": c.cookies["hp_csrf"]})
    assert "Englisch, Vokabelheft 2: angelegt" in r.text
    h1, h2 = s.scalars(select(Heft).order_by(Heft.nummer)).all()
    assert (h2.nummer, h2.ordnung) == (2, "seite")
    r = c.post("/konto/scans/hefte", data={"klasse": KLASSE, "aktion": "abschliessen",
                                           "heft": str(h1.id), "csrf": c.cookies["hp_csrf"]})
    assert "Englisch, Heft 1: abgeschlossen" in r.text
    # closed notebooks take no more uploads and leave the choice
    r = hochladen(c, [("s2.jpg", foto(farbe=(0, 0, 200)))], heft=str(h1.id))
    assert r.status_code == 400 and "Bitte ein Heft auswählen." in r.text
    seite = c.get("/konto/scans/").text
    assert not re.search(rf'<option value="{h1.id}"', seite) and f'id="heft-{h1.id}"' not in seite
    # an open notebook has its card with its own upload, not a choice below –
    # only the upload on top lists every open notebook (27.11.2026)
    hochladen(c, [("s3.jpg", foto(farbe=(0, 200, 0)))], heft=str(h2.id))
    seite = c.get("/konto/scans/").text
    unten = seite.split('id="schnell-hochladen"')[1].split("</details>", 1)[1]
    assert f'id="heft-{h2.id}"' in seite and f'<option value="{h2.id}"' not in unten
    assert re.search(rf'<option value="{h2.id}" data-ordnung="\w+" selected>', seite)  # last used


def test_konto_geloescht_scan_bleibt(archiv, app_mit_konto, post):
    """Decision 9: scans are class content and stay when a family leaves."""
    s = app_mit_konto
    konten.anlegen(s, ANDERE_MAIL, "Moderator", KLASSE)
    konten.moderator(s, ANDERE_MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("seite.jpg", foto())])
    konten.loeschen(s, MAIL)
    (o,) = s.scalars(select(Original)).all()
    s.refresh(o)
    assert o.hochgeladen_von is None
    m = neuer_browser()
    anmelden_als(m, post, ANDERE_MAIL)
    assert "von gelöschtes Konto" in m.get("/konto/scans/").text


def test_ablage_nicht_beschreibbar(archiv, app_mit_konto, post):
    """Folder created by Docker as root: a message, no error 500."""
    archiv.mkdir()
    archiv.chmod(0o500)
    try:
        c = neuer_browser()
        anmelden_als(c, post, MAIL)
        r = hochladen(c, [("seite.jpg", foto())])
    finally:
        archiv.chmod(0o700)
    assert r.status_code == 400 and "nicht beschreibbar" in r.text
    assert scan_ids(app_mit_konto) == []


def test_mehrere_klassen_demo_nie_zuerst(app_mit_konto, post, archiv):
    # one e-mail address in two classes: without a choice the real class,
    # never the demo class (demo-… comes before gap-… in the alphabet)
    from heftpilot_server.models import Klasse, Schule
    s = app_mit_konto
    demo = Klasse(schuljahr="2026/27", jahrgang=5, name="5x", ordner="demo-2026-27-5x",
                  schule=Schule(kuerzel="demo"))
    s.add(demo)
    s.commit()
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, MAIL, "Elternteil", "demo-2026-27-5x")
    konten.moderator(s, MAIL, "demo-2026-27-5x")
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get("/konto/scans/").text
    assert "Scannen – Klasse 5c" in seite and "Heftseite hochladen" in seite
    assert "Klasse 5c · GAP · Schuljahr 2026/27" in seite
    assert "Demo-Klasse 5x · Demo-Schule zum Ausprobieren · Schuljahr 2026/27</a>" in seite
    assert "Das ist die Demo-Klasse" not in seite
    konto = c.get("/konto/").text
    assert konto.count('<details class="klasse" open>') == 1
    assert konto.index('<details class="klasse" open>') < konto.index("Demo-Klasse 5x")
    # with the name of the school (heftpilot schule gap --name …)
    from heftpilot_server.models import Schule
    s.scalar(select(Schule).where(Schule.kuerzel == "gap")).name = "Städtische Testschule"
    s.commit()
    assert "Klasse 5c · Städtische Testschule (GAP) · Schuljahr 2026/27" in \
        c.get("/konto/scans/").text


def test_uebersicht_oeffnet_zuletzt_geoeffnete_klasse(app_mit_konto, post, archiv):
    # the overview opens the class whose pages this browser opened last
    # (cookie); without one a class with something to do, else the first real
    from heftpilot_server.models import Klasse, Schule
    s = app_mit_konto
    demo = Klasse(schuljahr="2026/27", jahrgang=5, name="5x", ordner="demo-2026-27-5x",
                  schule=Schule(kuerzel="demo"))
    s.add(demo)
    s.commit()
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, MAIL, "Elternteil", "demo-2026-27-5x")
    konten.moderator(s, MAIL, "demo-2026-27-5x")
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert hochladen(c, [("seite.jpg", foto())]).status_code == 200   # scan in 5c

    def offen():
        konto = c.get("/konto/").text
        assert konto.count('<details class="klasse" open>') == 1
        return konto[konto.index('<details class="klasse" open>'):].split("</summary>")[0]

    assert "5c" in offen() and "Demo" not in offen()
    # a page of the demo class opened: the demo class is open next time …
    assert c.get("/konto/scans/?klasse=demo-2026-27-5x").status_code == 200
    assert "Demo" in offen()
    # … until a page of the 5c is opened again
    assert c.get(f"/konto/heftdienst/?klasse={KLASSE}").status_code == 200
    assert "5c" in offen() and "Demo" not in offen()
    assert c.get("/konto/lesen/demo-2026-27-5x/").status_code == 200
    assert "Demo" in offen()
    # web page of the school: once, below the class cards (not inside the grid)
    s.scalar(select(Schule).where(Schule.kuerzel == "gap")).webseite = "https://schule.example"
    s.commit()
    konto = c.get("/konto/").text
    assert konto.count('href="https://schule.example"') == 1
    assert konto.index("Webseite der Schule:") > konto.index("</ul>")
    seite = c.get("/konto/scans/?klasse=demo-2026-27-5x").text
    assert "Das ist die Demo-Klasse" in seite and 'value="demo-2026-27-5x"' in seite


def test_hochgeladener_dateiname_wird_nicht_gespeichert(app_mit_konto, post, archiv):
    # a phone names the file after the child: only subject and time are kept
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = hochladen(c, [("2026-10-13 07-11 Max Mathematik.jpg", foto())], heft="neu:mathe")
    assert "gespeichert" in r.text
    o = s.scalars(select(Original)).one()
    assert "Max" not in o.dateiname
    assert re.fullmatch(r"Mathe \d\d\.\d\d\.\d{4} \d\d\.\d\d\.jpg", o.dateiname)
