"""Scan pages, notebook spots, "same page, new photo", continue scanning and
the scan tools of the MCP service (MCP part M2b)."""
import base64
import io
import random
import re
from datetime import timedelta

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image, ImageDraw
from sqlalchemy import select

from heftpilot_server import konten, mcp_dienst, scans, seiten
from heftpilot_server.models import Heft, Heftstelle, Klasse, Original, Person, ScanSeite, UploadLink

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_mcp import dienst, person_id, rpc, verbinden  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als, archiv, hochladen  # noqa: F401


def heftseite(saat=1, zeilen=14, bis=1.0, groesse=(600, 850)) -> Image.Image:
    """A page with lines of "handwriting" (dark strokes) down to [bis] of
    its height; the rest stays empty."""
    zufall = random.Random(saat)
    bild = Image.new("RGB", groesse, "white")
    zeichnen = ImageDraw.Draw(bild)
    b, h = groesse
    for i in range(zeilen):
        y = 40 + i * (h - 80) // zeilen
        if y > h * bis:
            break
        x = 30
        while x < b - 60:
            breite = zufall.randint(15, 70)
            zeichnen.rectangle((x, y, x + breite, y + zufall.randint(8, 18)), fill="black")
            x += breite + zufall.randint(10, 25)
    return bild


def jpg(bild: Image.Image, **kw) -> bytes:
    raus = io.BytesIO()
    bild.save(raus, "JPEG", **kw)
    return raus.getvalue()


def pdf_aus(*bilder) -> bytes:
    raus = io.BytesIO()
    bilder[0].save(raus, "PDF", save_all=True, append_images=list(bilder[1:]))
    return raus.getvalue()


@pytest.fixture
def moderator(archiv, app_mit_konto, post):
    konten.moderator(app_mit_konto, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    return c


def zuordnen(c, scan_seite, **werte):
    return c.post(f"/konto/scans/seite/{scan_seite.id}/zuordnen",
                  data={"csrf": c.cookies["hp_csrf"], **werte}, follow_redirects=False)


def seiten_von(s, o):
    return s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                     .order_by(ScanSeite.nr)).all()


# ---------------------------------------------------------- fingerprints

def _seite(bild):
    h, streifen, tinte = seiten.fingerabdruck(bild)
    return ScanSeite(hash=h, streifen=streifen, tinte_unten=tinte)


def test_fingerabdruck_gleich_anders_nachtrag():
    voll = heftseite(1)
    alt = _seite(voll)
    # the same picture again (re-exported, other JPEG quality): a match
    nochmal = Image.open(io.BytesIO(jpg(voll, quality=70))).convert("RGB")
    assert seiten.vergleich(*seiten.fingerabdruck(nochmal)[:2], alt)[0]
    # … also as a photo with a dark table around the sheet
    tisch = Image.new("RGB", (760, 1010), (30, 30, 30))
    tisch.paste(voll, (80, 80))
    assert all(abs(a - b) <= 4 for a, b in zip(seiten.blatt(tisch).size, voll.size))
    assert seiten.vergleich(*seiten.fingerabdruck(tisch)[:2], alt)[0]
    # another page: no match
    assert not seiten.vergleich(*seiten.fingerabdruck(heftseite(7))[:2], alt)[0]
    # top two thirds the same, bottom third written later: an addition
    frueher = heftseite(1, bis=0.65)
    gleich, nachtrag, _ = seiten.vergleich(*seiten.fingerabdruck(voll)[:2], _seite(frueher))
    assert not gleich and nachtrag
    assert _seite(heftseite(1, bis=0.5)).tinte_unten < seiten.TINTE < alt.tinte_unten


# ---------------------------------------------------------- web pages

def test_pdf_wird_in_seiten_zerlegt_und_geloescht(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    r = hochladen(moderator, [("hefter.pdf", pdf_aus(heftseite(1), heftseite(2)))],
                  heft="neu:geographie")
    assert "hefter.pdf: gespeichert" in r.text
    (o,) = s.scalars(select(Original)).all()
    x1, x2 = seiten_von(s, o)
    assert x2.pfad.endswith("-s2.jpg") and (archiv / x2.pfad).is_file()
    assert max(x1.breite, x1.hoehe) == seiten.SEITE_PIXEL
    r = moderator.get(f"/konto/scans/seite/{x2.id}/bild")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, no-store"
    moderator.post(f"/konto/scans/{o.id}/loeschen",
                   data={"csrf": moderator.cookies["hp_csrf"], "bestaetigt": "ja"})
    assert s.scalars(select(ScanSeite)).all() == []
    assert not (archiv / x2.pfad).exists() and not (archiv / o.pfad).exists()


def test_geklappt_und_rueckweg_nach_dem_loeschen(moderator, app_mit_konto):
    """Folded lists (23.10.2026): deleting a scan leads back to the list it came
    from, at the row next to it – klappen.js opens the area around it."""
    s = app_mit_konto
    for tag in (1, 2, 3):
        hochladen(moderator, [(f"g{tag}.jpg", jpg(heftseite(tag)))], heft="neu:geographie")
    o1, o2, o3 = s.scalars(select(Original).order_by(Original.hochgeladen)).all()
    for tag, o in enumerate((o1, o2, o3), 1):
        zuordnen(moderator, seiten_von(s, o)[0], datum=f"2026-10-0{tag}")
    h = o1.heft
    seite = moderator.get(f"/konto/scans/hefte/{h.id}").text
    # one topic only: open; the rows have anchors, the scans know the way back
    assert '<details class="bereich thema" id="thema-ohne" open>' in seite
    assert f'id="zeile-{seiten_von(s, o2)[0].id}"' in seite
    assert f'href="/konto/scans/{o2.id}?zurueck=heft"' in seite
    assert '<details class="bereich" id="themen" open>' in seite        # no topic yet
    assert "/konto/klappen.js?v=" in seite
    assert 'id="nicht-abschreiben"' not in seite
    # a page with nothing to transcribe: apart, folded, with its reason
    moderator.post(f"/konto/scans/{o1.id}/ohne-abschrift",
                   data={"csrf": moderator.cookies["hp_csrf"], "seite": "1", "grund": "uebung"})
    seite = moderator.get(f"/konto/scans/hefte/{h.id}").text
    teil = seite[seite.index('id="nicht-abschreiben"'):]
    assert f'id="zeile-{seiten_von(s, o1)[0].id}"' in teil
    assert "nicht abschreiben: Übung oder Lösungen ohne neuen Stoff" in teil
    assert '<a href="#nicht-abschreiben">1 nicht abzuschreiben</a>' in seite
    assert f'id="zeile-{seiten_von(s, o1)[0].id}"' not in seite[:seite.index('id="nicht-abschreiben"')]
    js = moderator.get("/konto/klappen.js")
    assert js.status_code == 200 and "sessionStorage" in js.text
    # a moderator deletes from the notebook: back there, at the next row
    assert 'name="zurueck" value="heft"' in moderator.get(f"/konto/scans/{o2.id}?zurueck=heft").text
    csrf = moderator.cookies["hp_csrf"]
    r = moderator.post(f"/konto/scans/{o2.id}/loeschen", follow_redirects=False,
                       data={"csrf": csrf, "bestaetigt": "ja", "zurueck": "heft"})
    assert r.status_code == 303
    assert r.headers["location"] == (f"/konto/scans/hefte/{h.id}?ok=Scan%20gel%C3%B6scht."
                                     f"#zeile-{seiten_von(s, o3)[0].id}")
    assert "Scan gelöscht." in moderator.get(r.headers["location"]).text
    # from „Fotos“: back there, folded by notebook, at the neighbouring photo
    seite = moderator.get("/konto/scans/").text
    assert f'<details class="bereich" id="fotos-{h.id}" open>' in seite and f'id="foto-{o3.id}"' in seite
    r = moderator.post(f"/konto/scans/{o3.id}/loeschen", follow_redirects=False,
                       data={"csrf": csrf, "bestaetigt": "ja", "zurueck": "fotos"})
    assert r.headers["location"].endswith(f"&ok=Scan%20gel%C3%B6scht.#foto-{o1.id}")
    # the last one (marked „nicht abschreiben“): its folded area as a whole
    r = moderator.post(f"/konto/scans/{o1.id}/loeschen", follow_redirects=False,
                       data={"csrf": csrf, "bestaetigt": "ja"})
    assert r.headers["location"].endswith("#nicht-abschreiben")


def test_in_der_app(moderator, app_mit_konto):
    """The account pages in the WebView of the app's parents' area
    (plan-eltern-webview, user agent HeftpilotApp/…): marked, downloads
    hidden with a hint where they are; in a browser everything as before."""
    browser = moderator.get("/konto/").text
    assert '<body class="in-app">' not in browser and "Meine Daten herunterladen</a>" in browser
    app = moderator.get("/konto/", headers={"User-Agent": "Mozilla/5.0 HeftpilotApp/26.11.1"}).text
    assert '<body class="in-app">' in app
    assert 'class="knopf nur-browser" href="/konto/meine-daten.zip"' in app
    assert "geht im Browser auf www.heftpilot.de" in app
    assert ".in-app .nur-browser { display: none !important; }" in app


def test_zuordnen_und_neues_foto_derselben_seite(moderator, app_mit_konto):
    s = app_mit_konto
    hochladen(moderator, [("s1.jpg", jpg(heftseite(1)))])          # Englisch, Heft 1 (nach Datum)
    (o,) = s.scalars(select(Original)).all()
    (x,) = seiten_von(s, o)
    # English: a vocabulary book, ordered by page – a date is refused
    assert o.heft.ordnung == "seite"
    r = zuordnen(moderator, x, datum="2026-10-05")
    assert r.status_code == 400 and "nach Seiten geordnet" in r.text
    assert zuordnen(moderator, x, seite="1").status_code == 303
    assert "Im Heft: <b>S. 1</b>" in moderator.get(f"/konto/scans/{o.id}").text

    # the same picture again: a hint to check – it is not placed by itself
    r = hochladen(moderator, [("nochmal.jpg", jpg(heftseite(1), quality=70))],
                  heft=str(o.heft_id))
    assert "nochmal.jpg: sieht gleich aus wie der Scan vom" in r.text
    assert "(S. 1) – bitte prüfen" in r.text
    neu = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    (y,) = seiten_von(s, neu)
    assert y.heftstelle_id is None
    # placed by its page number: the newest version of S. 1
    assert zuordnen(moderator, y, seite="1").status_code == 303
    (st,) = s.scalars(select(Heftstelle)).all()
    neuer, alt = seiten.staende(s, st)
    assert alt.id == x.id and neuer.id == y.id
    # two thirds photographed before, the full page now: an addition
    hochladen(moderator, [("frueher.jpg", jpg(heftseite(3, bis=0.65)))], heft=str(o.heft_id))
    r = hochladen(moderator, [("voll.jpg", jpg(heftseite(3)))], heft=str(o.heft_id))
    assert "voll.jpg: oben gleich, unten neu (Nachtrag?)" in r.text


def test_zuordnen_nur_moderatoren(archiv, app_mit_konto, post):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("s1.jpg", jpg(heftseite(1)))])
    (x,) = app_mit_konto.scalars(select(ScanSeite)).all()
    assert zuordnen(c, x, datum="2026-10-05").status_code == 403
    assert "zuordnen</button>" not in c.get(f"/konto/scans/{x.original_id}").text


def test_sammelseite_zuordnen(moderator, app_mit_konto, post):
    """All pages of a notebook still to place on one page: each with its
    page number, saved at once; empty ones stay, a wrong one keeps its value;
    parents see a note, no task and no link."""
    s = app_mit_konto
    hochladen(moderator, [(f"s{i}.jpg", jpg(heftseite(i))) for i in (1, 2, 3)])
    o = s.scalars(select(Original)).first()
    h = o.heft
    h.ordnung = "seite"
    s.commit()
    # SQLite gives back times without zone, freshly added ones still have it
    a, b, c = sorted((x for x in s.scalars(select(ScanSeite))),
                     key=lambda x: x.original.hochgeladen.replace(tzinfo=None))
    weg = f"/konto/scans/hefte/{h.id}/zuordnen"
    seite = moderator.get(weg).text
    assert seite.count('type="number" name="s_') == 3 and f"seite/{a.id}/bild" in seite
    assert f'href="{weg}"' in moderator.get(f"/konto/scans/hefte/{h.id}").text
    r = moderator.post(weg, data={"csrf": moderator.cookies["hp_csrf"], f"s_{a.id}": "4",
                                  f"s_{b.id}": "x", f"s_{c.id}": ""})
    assert r.status_code == 200 and "1 Foto(s) zugeordnet." in r.text
    assert "Seitenzahl als Zahl angeben" in r.text and 'value="x"' in r.text
    s.expire_all()
    assert s.get(ScanSeite, a.id).heftstelle.seite == 4
    assert s.get(ScanSeite, b.id).heftstelle_id is None and s.get(ScanSeite, c.id).heftstelle_id is None
    # the rest: done, back to the notebook
    r = moderator.post(weg, data={"csrf": moderator.cookies["hp_csrf"], f"s_{b.id}": "5",
                                  f"s_{c.id}": "6"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/konto/scans/hefte/{h.id}"
    # parents: a note on "Fotos", nothing to do, the page is not theirs
    hochladen(moderator, [("s7.jpg", jpg(heftseite(7)))], heft=str(h.id))
    konten.anlegen(s, ANDERE_MAIL, "Zweites Elternteil", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    r = andere.get("/konto/scans/").text
    assert "1 Foto dieses Hefts wartet noch auf die Zuordnung durch die Moderatoren" in r
    assert weg not in r and andere.get(weg).status_code == 403


def test_weiter_scannen(moderator, app_mit_konto, post):
    s = app_mit_konto
    hochladen(moderator, [("s1.jpg", jpg(heftseite(1, bis=0.5)))])
    (o,) = s.scalars(select(Original)).all()
    o.heft.ordnung = "seite"
    s.commit()
    r = moderator.get("/konto/scans/")
    assert "1 Foto noch ohne Seitenzahl – erst zuordnen" in r.text
    assert f'href="/konto/scans/hefte/{o.heft_id}/zuordnen">1 Foto zuordnen</a>' in r.text
    (x,) = seiten_von(s, o)
    zuordnen(moderator, x, seite="1")
    r = moderator.get("/konto/scans/")
    assert "weiter auf S. 1 (unten noch frei)" in r.text
    assert "they = sie" in r.text                       # last lines of vokabeln-s01
    # the whole page, not only its bottom (that was often just white paper)
    assert f'src="/konto/scans/seite/{x.id}/bild"' in r.text
    assert f'href="/konto/scans/seite/{x.id}/gross"' in r.text
    assert moderator.get(f"/konto/scans/seite/{x.id}/bild").status_code == 200
    # the full page photographed later and placed at S. 1: continue on the next page
    hochladen(moderator, [("voll.jpg", jpg(heftseite(1)))], heft=str(o.heft_id))
    voll = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    zuordnen(moderator, seiten_von(s, voll)[0], seite="1")
    assert "weiter bei S. 2" in moderator.get("/konto/scans/").text
    # a page before it: both in the strip to swipe through, the newest first
    hochladen(moderator, [("null.jpg", jpg(heftseite(2)))], heft=str(o.heft_id))
    davor = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    zuordnen(moderator, seiten_von(s, davor)[0], seite="2")
    r = moderator.get("/konto/scans/").text
    streifen = r.split('class="blaettern"')[1].split("</div>")[0]
    neu, alt = seiten_von(s, davor)[0].id, seiten_von(s, voll)[0].id
    assert streifen.index(f"seite/{neu}/bild") < streifen.index(f"seite/{alt}/bild")
    assert f"seite/{x.id}/bild" not in streifen               # an older stand of S. 1
    assert "S. 2 · zuletzt · 1/2" in streifen and "frühere Seiten" not in r   # intuitive
    # other parents see where to go on, but not the scan
    konten.anlegen(s, ANDERE_MAIL, "Zweites Elternteil", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    r = andere.get("/konto/scans/")
    assert re.search(r"weiter (auf|bei) S\. [23]", r.text) and "/bild" not in r.text
    assert 'class="blaettern"' not in r.text
    assert andere.get(f"/konto/scans/seite/{x.id}/bild").status_code == 404


def test_fotos_heftkarten_mit_hochladen(moderator, app_mit_konto, post):
    """„Fotos“ opens on „continue scanning“: a card per open notebook with an
    upload into exactly that notebook; another or a new one folded below."""
    s = app_mit_konto
    seite = moderator.get("/konto/scans/").text
    assert '<details class="bereich" id="schnell-hochladen" open>' in seite   # upload on top
    assert 'class="heft-hochladen"' not in seite
    hochladen(moderator, [("e.jpg", jpg(heftseite(1)))])                  # Englisch, Heft 1
    hochladen(moderator, [("g.jpg", jpg(heftseite(2)))], heft="neu:geographie")
    en, geo = (o.heft for o in s.scalars(select(Original).order_by(Original.hochgeladen)))
    seite = moderator.get("/konto/scans/").text
    for h in (en, geo):
        assert f'id="heft-{h.id}"' in seite
        assert f'<input type="hidden" name="heft" value="{h.id}">' in seite
        assert f'action="/konto/scans/#heft-{h.id}"' in seite
        # the big buttons are labels of the file fields (27.11.2026)
        assert f'<label class="datei-knopf" for="dateien-{h.id}">' in seite
        assert f'id="dateien-{h.id}"' in seite and f'for="dateien-{h.id}-kamera"' in seite
        assert f'href="/konto/scans/hefte/{h.id}/zuordnen"' in seite
    # the upload on top, then the cards; no block of its own below (27.11.2026)
    assert seite.index('id="schnell-hochladen"') < seite.index(f'id="heft-{en.id}"')
    assert 'id="anderes-heft"' not in seite
    assert seite.count('type="checkbox" name="zustimmung"') == 3
    # uploaded from the card of Geographie: lands there
    r = hochladen(moderator, [("g2.jpg", jpg(heftseite(3)))], heft=str(geo.id))
    assert r.status_code == 200 and "g2.jpg: gespeichert (Geographie, Heft 1)" in r.text
    neu = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    assert neu.heft_id == geo.id
    # parents upload from the cards too, but are not asked to place photos
    konten.anlegen(s, ANDERE_MAIL, "Zweites Elternteil", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    seite = andere.get("/konto/scans/").text
    assert f'<input type="hidden" name="heft" value="{en.id}">' in seite
    assert "noch auf die Zuordnung durch die Moderatoren" in seite and "/zuordnen" not in seite
    # a closed notebook: no card, no upload into it
    en.abgeschlossen = True
    s.commit()
    seite = moderator.get("/konto/scans/").text
    assert f'id="heft-{en.id}"' not in seite and f'value="{en.id}"' not in seite
    assert f'id="heft-{geo.id}"' in seite
    r = hochladen(moderator, [("e2.jpg", jpg(heftseite(4)))], heft=str(en.id))
    assert r.status_code == 400 and "Bitte ein Heft auswählen." in r.text


def test_weiter_scannen_fuehrt_zu_fotos(moderator):
    r = moderator.get(f"/konto/scans/weiter?klasse={KLASSE}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/konto/scans/?klasse={KLASSE}"
    r = moderator.get("/konto/scans/weiter", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/konto/scans/"
    assert 'id="schnell-hochladen"' in moderator.get("/konto/scans/weiter").text


# ------------------------------------------------------------ MCP tools

def test_mcp_scans_ansehen_zuordnen_heftstelle(dienst, moderator, app_mit_konto, archiv):
    s, pid = app_mit_konto, person_id(app_mit_konto)
    hochladen(moderator, [("s1.jpg", jpg(heftseite(1, groesse=(1200, 2000))))])
    (o,) = s.scalars(select(Original)).all()
    o.heft.ordnung = "seite"
    s.commit()
    (eintrag,) = mcp_dienst.scans_liste(s, pid, KLASSE, ohne_stelle=True)
    assert eintrag["seiten"] == [{"seite": 1, "im_heft": "noch nicht zugeordnet",
                                  "stand": "zuordnen"}]
    text, daten = mcp_dienst.scan_seite(s, pid, archiv, KLASSE, eintrag["scan_id"])
    assert "Seite 1 von 1" in text
    with Image.open(io.BytesIO(daten)) as b:
        assert max(b.size) == seiten.KI_PIXEL and b.format == "JPEG"
    e = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, eintrag["scan_id"], 1, heftseite=1)
    assert e["im_heft"] == "S. 1"
    assert mcp_dienst.scans_liste(s, pid, KLASSE, ohne_stelle=True) == []
    info = mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1)
    assert info["gibt_es"] and info["staende"][0]["scan_id"] == eintrag["scan_id"]
    assert info["abschrift"]["pfad"] == "englisch/vokabeln-s01.md"
    assert info["abschrift"]["letzte_zeilen"][-1] == "they = sie"
    assert not mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=2)["gibt_es"]
    # newer notebooks of the subject (a workbook by page, a notebook by date): without a
    # number S. 1 is still looked up where it was scanned (it went to the newest one)
    s.add_all([Heft(klasse_id=o.klasse_id, fach_id="englisch", nummer=2, name="Schulheft 1"),
               Heft(klasse_id=o.klasse_id, fach_id="englisch", nummer=3, name="Arbeitsheft",
                    ordnung="seite")])
    s.commit()
    info = mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1)
    assert info["heft_nr"] == 1 and info["gibt_es"] and "auch_in" not in info
    assert mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=5)["heft_nr"] == 3
    assert mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1,
                                      heft=3)["heft_nr"] == 3
    (w,) = [x for x in mcp_dienst.weiter_liste(s, pid, KLASSE) if x.get("zuletzt")]
    assert w["zuletzt"] == "S. 1" and w["letzte_zeilen"][-1] == "they = sie"
    with pytest.raises(ToolError, match="nach Seiten geordnet"):
        mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, eintrag["scan_id"], 1, datum="2026-10-05")

    # locked scans never go out
    scans.sperren(s, pid, o)
    s.commit()
    assert mcp_dienst.scans_liste(s, pid, KLASSE) == []
    with pytest.raises(ToolError):
        mcp_dienst.scan_seite(s, pid, archiv, KLASSE, eintrag["scan_id"])
    assert mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1)["staende"] == []


def test_mcp_scan_ansehen_liefert_bild(dienst, app_mit_konto, archiv, post):
    browser = neuer_browser()
    _, tok = verbinden(dienst, browser, post)
    hochladen(browser, [("s1.jpg", jpg(heftseite(1)))])
    (o,) = app_mit_konto.scalars(select(Original)).all()
    r = rpc(dienst, tok["access_token"], "tools/call",
            {"name": "scan_ansehen", "arguments": {"klasse": KLASSE, "scan_id": str(o.id)}})
    assert r.status_code == 200, r.text
    inhalt = r.json()["result"]["content"]
    assert inhalt[0]["type"] == "text" and "Seite 1 von 1" in inhalt[0]["text"]
    assert inhalt[1]["type"] == "image" and inhalt[1]["mimeType"] == "image/jpeg"
    assert base64.b64decode(inhalt[1]["data"])[:3] == b"\xff\xd8\xff"


def test_seiten_nachholen(archiv, app_mit_konto, moderator):
    s = app_mit_konto
    hochladen(moderator, [("s1.jpg", jpg(heftseite(1)))])
    for x in s.scalars(select(ScanSeite)):
        s.delete(x)
    s.commit()
    assert seiten.nachholen(s, archiv) == 1
    assert len(s.scalars(select(ScanSeite)).all()) == 1
    assert seiten.nachholen(s, archiv) == 0


# ---------------------------------------------------------- upload links

def test_upload_link_am_handy_und_mit_curl(dienst, moderator, app_mit_konto, archiv, post):
    s, pid = app_mit_konto, person_id(app_mit_konto)
    e = mcp_dienst.upload_link_text(s, pid, KLASSE, fach="englisch")
    assert e["link"].startswith("https://www.heftpilot.de/konto/hochladen/")
    token = e["link"].rsplit("/", 1)[1]
    assert "zustimmung=ja" in e["curl"] and token in e["curl"]
    assert e["fuer"] == f"Klasse 5c ({KLASSE}), englisch"     # key of the class for the AI
    assert "+02:00" in e["gueltig_bis"] or "+01:00" in e["gueltig_bis"]   # local time
    assert not s.scalars(select(UploadLink).where(UploadLink.token_sha256 == token)).all()

    handy = neuer_browser()                                 # not signed in
    r = handy.get(f"/konto/hochladen/{token}")
    assert r.status_code == 200 and "Link von Elternteil" in r.text
    assert "für die Klasse 5c hochladen" in r.text and "Klasse 5c · GAP · Schuljahr 2026/27" in r.text
    assert "Englisch – Heft 1 (neu)" in r.text and "Geographie" not in r.text
    r = handy.post(f"/konto/hochladen/{token}", data={"heft": "neu:englisch"},
                   files=[("dateien", ("s1.jpg", jpg(heftseite(1)), "image/jpeg"))])
    assert r.status_code == 400 and "bestätigen" in r.text
    # the contribution conditions: not confirmed yet – the AI is told to let
    # the person confirm them, curl without them is refused
    assert "/konto/bedingungen" in e["bedingungen"]
    r = handy.post(f"/konto/hochladen/{token}", headers={"Accept": "application/json"},
                   data={"heft": "neu:englisch", "zustimmung": "ja"},
                   files=[("dateien", ("s1.jpg", jpg(heftseite(1)), "image/jpeg"))])
    assert r.status_code == 400 and "Beitragsbedingungen" in r.text
    assert 'name="bedingungen_mit"' in handy.get(f"/konto/hochladen/{token}").text
    r = handy.post(f"/konto/hochladen/{token}",
                   data={"heft": "neu:englisch", "zustimmung": "ja", "bedingungen": "ja"},
                   files=[("dateien", ("s1.jpg", jpg(heftseite(1)), "image/jpeg"))])
    assert r.status_code == 200 and "s1.jpg: gespeichert (Englisch, Heft 1)" in r.text
    assert "bedingungen" not in mcp_dienst.upload_link_text(s, pid, KLASSE, fach="englisch")
    (o,) = s.scalars(select(Original)).all()
    assert o.hochgeladen_von == pid and o.zustimmung is not None

    # Claude Code: curl with Accept: application/json, no cookies
    curl = neuer_browser()
    r = curl.post(f"/konto/hochladen/{token}", headers={"Accept": "application/json"},
                  data={"zustimmung": "ja"},
                  files=[("dateien", ("s2.pdf", pdf_aus(heftseite(2)), "application/pdf")),
                         ("dateien", ("s1-nochmal.jpg", jpg(heftseite(1)), "image/jpeg"))])
    assert r.status_code == 200, r.text
    neu, doppelt = r.json()["ergebnisse"]
    assert neu["neu"] and neu["seiten"] == 1 and neu["heft"] == "Englisch – Heft 1"
    assert not doppelt["neu"] and doppelt["scan_id"] == str(o.id)

    # expired or unknown: nothing
    link = s.scalar(select(UploadLink))
    link.gueltig_bis = link.erstellt - timedelta(minutes=1)
    s.commit()
    assert handy.get(f"/konto/hochladen/{token}").status_code == 404
    assert handy.get("/konto/hochladen/" + "x" * 43).status_code == 404


def test_upload_link_nur_moderatoren_und_begrenzt(archiv, app_mit_konto, monkeypatch):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    with pytest.raises(scans.ScanFehler, match="nur Moderatoren"):
        scans.link_erzeugen(s, pid, k)
    konten.moderator(s, MAIL, KLASSE)
    monkeypatch.setattr(scans, "LINKS_PRO_STUNDE", 2)
    scans.link_erzeugen(s, pid, k)
    token, _ = scans.link_erzeugen(s, pid, k)
    s.commit()
    with pytest.raises(scans.ScanFehler, match="Höchstens 2"):
        scans.link_erzeugen(s, pid, k)
    # no longer a moderator or parent of the class: the link stops working
    assert scans.link_finden(s, token) is not None
    konten.loeschen(s, MAIL)
    assert scans.link_finden(s, token) is None and s.scalars(select(UploadLink)).all() == []


def test_kein_scan_im_archiv_wird_gemeldet(dienst, moderator, app_mit_konto, inhalte):
    """Transcribed from a photo in the chat: pruefen and heftstelle say that
    the scan is missing and point to upload_link."""
    s, pid = app_mit_konto, person_id(app_mit_konto)
    text = (inhalte / "2026-27/5/5c/englisch/vokabeln-s01.md").read_text(encoding="utf-8")
    hochladen(moderator, [("s1.jpg", jpg(heftseite(1)))])        # Englisch, Heft 1
    (o,) = s.scalars(select(Original)).all()
    o.heft.ordnung = "seite"
    s.commit()
    e = mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "englisch/vokabeln-s01.md", text)
    assert e["scans_im_archiv"] == [] and any("upload_link" in h for h in e["hinweise"])
    assert "upload_link" in mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch",
                                                       heftseite=1)["hinweis"]
    (x,) = s.scalars(select(ScanSeite)).all()
    seiten.zuordnen(s, pid, x, 1)
    s.commit()
    e = mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "englisch/vokabeln-s01.md", text)
    assert e["scans_im_archiv"] == [str(o.id)]
    assert not any("upload_link" in h for h in e["hinweise"])
    assert "hinweis" not in mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1)


def test_heft_ordnung_und_auswahl(moderator, app_mit_konto):
    s = app_mit_konto
    seite = moderator.get("/konto/scans/").text
    assert '<option value="" selected disabled>– bitte wählen –</option>' in seite
    hochladen(moderator, [("g.jpg", jpg(heftseite(1)))], heft="neu:geographie")
    (o,) = s.scalars(select(Original)).all()
    assert o.heft.ordnung == "datum"                         # binder: by date
    daten = {"klasse": KLASSE, "aktion": "ordnung", "heft": str(o.heft_id),
             "csrf": moderator.cookies["hp_csrf"]}
    r = moderator.post("/konto/scans/hefte", data={**daten, "ordnung": "seite"})
    assert "Geographie, Heft 1: jetzt nach Seite" in r.text
    (x,) = seiten_von(s, o)
    zuordnen(moderator, x, seite="3")
    r = moderator.post("/konto/scans/hefte", data={**daten, "ordnung": "datum"})
    assert "Seiten sind schon zugeordnet" in r.text and o.heft.ordnung == "seite"
    assert "Zuordnungen fallen weg." in r.text
    # confirmed: the order changes, the spots go
    r = moderator.post("/konto/scans/hefte", data={**daten, "ordnung": "datum",
                                                   "zuruecksetzen": "ja"})
    assert "jetzt nach Datum" in r.text
    s.refresh(x)
    assert o.heft.ordnung == "datum" and x.heftstelle_id is None
    # the upload on top offers the open notebooks and subjects without one
    seite = moderator.get("/konto/scans/").text.split('id="schnell-hochladen"')[1]
    seite = seite.split("</details>", 1)[0]
    assert f'value="{o.heft_id}"' in seite and 'value="neu:mathe"' in seite


def test_mcp_zuordnen_meldet_fruehere_staende(dienst, moderator, app_mit_konto):
    s, pid = app_mit_konto, person_id(app_mit_konto)
    hochladen(moderator, [("a.jpg", jpg(heftseite(1)))])
    hochladen(moderator, [("b.jpg", jpg(heftseite(2)))], heft=str(s.scalar(select(Original.heft_id))))
    a, b = s.scalars(select(Original).order_by(Original.hochgeladen)).all()
    e = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(a.id), 1, heftseite=4)
    assert "hinweis" not in e
    e = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(b.id), 1, heftseite=4)
    assert e["hinweis"].startswith("S. 4 hat schon 1 Scan(s), zuletzt vom ")


def _hochladen_mit(c, dateien, heft, **mehr):
    c.get("/konto/scans/")
    return c.post("/konto/scans/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                         "heft": heft, "zustimmung": "ja",
                                         "bedingungen": "ja", **mehr},
                  files=[("dateien", (n, d, "application/octet-stream")) for n, d in dateien])


def test_seitenzahl_beim_hochladen_stand_und_schritte(moderator, app_mit_konto, post):
    """27.11.2026: the page number given when uploading – a moderator's single
    photo is assigned at once, a parent's is a suggestion; each photo shows how
    far it is; the way into the app on top of the pages."""
    s = app_mit_konto
    hochladen(moderator, [("v1.jpg", jpg(heftseite(1)))])                # Englisch, Heft 1
    h = s.scalar(select(Heft))
    h.ordnung = "seite"
    s.commit()
    seite = moderator.get("/konto/scans/").text
    assert 'name="seite_vorschlag"' in seite and 'aria-current="step">1 Foto' in seite
    assert "hochgeladen – wird zugeordnet" in seite                      # v1, no page yet
    r = _hochladen_mit(moderator, [("v5.jpg", jpg(heftseite(5)))], str(h.id),
                       seite_vorschlag="5")
    assert "Gleich zugeordnet: S. 5." in r.text
    o = s.scalars(select(Original).order_by(Original.hochgeladen.desc())).first()
    x = s.scalar(select(ScanSeite).where(ScanSeite.original_id == o.id))
    assert o.seite_vorschlag == 5 and x.heftstelle.seite == 5
    assert "zugeordnet – wird abgeschrieben" in moderator.get("/konto/scans/").text
    # a parent: only a suggestion, already filled in when assigning
    konten.anlegen(s, ANDERE_MAIL, "Eltern", KLASSE)
    eltern = neuer_browser()
    anmelden_als(eltern, post, ANDERE_MAIL)
    r = _hochladen_mit(eltern, [("v7.jpg", jpg(heftseite(7)))], str(h.id), seite_vorschlag="7")
    assert "Gleich zugeordnet" not in r.text and "Als Nächstes" in r.text
    o = s.scalars(select(Original).order_by(Original.hochgeladen.desc())).first()
    x = s.scalar(select(ScanSeite).where(ScanSeite.original_id == o.id))
    assert o.seite_vorschlag == 7 and x.heftstelle is None
    zu = moderator.get(f"/konto/scans/hefte/{h.id}/zuordnen").text
    assert f'name="s_{x.id}"' in zu and 'value="7"' in zu and 'aria-current="step">2 Zuordnen' in zu
    # out of range or no number: nothing
    r = _hochladen_mit(eltern, [("v8.jpg", jpg(heftseite(8)))], str(h.id), seite_vorschlag="0")
    assert s.scalars(select(Original).order_by(Original.hochgeladen.desc())).first() \
        .seite_vorschlag is None
