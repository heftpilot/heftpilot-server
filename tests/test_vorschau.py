"""Preview in the web app (vorschau.py, konto_vorschau.py, plan-web-vorschau
22.10.2026): the interface the app knows below /konto/vorschau/, with the
draft in place, only with the sign-in; the web build below
/konto/app-vorschau/ with its own CSP; installing it."""
import io
import json
import zipfile

from sqlalchemy import select

from heftpilot_server import entwuerfe, konten, vorschau
from heftpilot_server.models import Dokument

from conftest import EINTRAG_MD
from test_entwuerfe import k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als

PFAD = "geographie/2026-10-02-luftbilder.md"


def _entwurf(s, k, inhalte, text=None):
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, PFAD,
                               text or EINTRAG_MD.replace("Einen Blick von oben auf die Erde.",
                                                          "Neue Antwort aus dem Entwurf."))
    s.commit()
    return e


def test_vorschau_eines_entwurfs(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    e = _entwurf(s, k, inhalte)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    basis = f"/konto/vorschau/e/{e.id}/"
    r = c.get(basis + "katalog.json")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    katalog = r.json()
    assert [p["id"] for p in katalog["pakete"]] == ["geographie"]
    assert katalog["vorschau"] == {"eintrag": "geographie/2026-10-02-luftbilder"}
    p = katalog["pakete"][0]
    z = c.get(basis + p["datei"])
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    import hashlib
    assert hashlib.sha256(z.content).hexdigest() == p["sha256"]
    with zipfile.ZipFile(io.BytesIO(z.content)) as paket:
        texte = "".join(paket.read(n).decode() for n in paket.namelist() if n.endswith(".json"))
        bilder = [n for n in paket.namelist() if n.startswith("medien/")]
    assert "Neue Antwort aus dem Entwurf." in texte               # the draft, not the entry
    assert "Einen Blick von oben auf die Erde." not in texte
    assert bilder == ["medien/geographie/bild.jpg"]
    # media from the package, with Range (Safari)
    b = c.get(basis + "datei/medien/geographie/bild.jpg")
    assert b.status_code == 200 and b.headers["content-type"] == "image/jpeg"
    teil = c.get(basis + "datei/medien/geographie/bild.jpg", headers={"Range": "bytes=0-9"})
    assert teil.status_code == 206 and len(teil.content) == 10
    assert teil.headers["content-range"].startswith("bytes 0-9/")
    assert c.get(basis + "datei/../geheim").status_code == 404
    # the second call comes from the cache (same draft state)
    assert c.get(basis + "katalog.json").json() == katalog


def test_rechte_und_fehler(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    e = _entwurf(s, k, inhalte)
    basis = f"/konto/vorschau/e/{e.id}/"
    # not signed in: 401 as JSON (the web app shows it)
    r = neuer_browser().get(basis + "katalog.json")
    assert r.status_code == 401 and "anmelden" in r.json()["text"]
    # a parent of the class: not found
    konten.anlegen(s, ANDERE_MAIL, "Eltern", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    assert andere.get(basis + "katalog.json").status_code == 404
    assert andere.get("/konto/vorschau/e/kaputt/katalog.json").status_code == 404
    # a draft whose text has errors meanwhile: 409 with what the check says
    e.markdown = e.markdown.replace("titel: Luftbilder\n", "")
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(basis + "katalog.json")
    assert r.status_code == 409 and r.json()["fehler"]


def test_vorschau_eines_eintrags_und_knoepfe(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    d = s.scalar(select(Dokument).where(Dokument.schluessel == PFAD[:-3]))
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(f"/konto/vorschau/d/{d.id}/katalog.json")
    assert r.status_code == 200 and r.json()["vorschau"]["eintrag"] == PFAD[:-3]
    # reading page of the entry and page of a draft: the app embedded (folded
    # until opened), „Maximieren“, „In neuem Tab“; frames from the own address
    for weg, art, xid in ((f"/konto/lesen/{KLASSE}/{PFAD[:-3]}", "d", d.id),
                          (None, "e", None)):
        if weg is None:
            e = _entwurf(s, k, inhalte)
            weg, xid = f"/konto/entwuerfe/{e.id}", e.id
        r = c.get(weg)
        seite, csp = r.text, r.headers["content-security-policy"]
        assert '<a href="#app-vorschau"' in seite and ">In der App ansehen</a>" in seite
        # folded: the app loads only when opened
        assert '<details class="bereich app-vorschau" id="app-vorschau">' in seite
        assert (f'<iframe src="/konto/app-vorschau/?basis=/konto/vorschau/{art}/{xid}/'
                f'&amp;eintrag=geographie/2026-10-02-luftbilder" loading="lazy"') in seite
        assert 'allow="fullscreen; autoplay; encrypted-media; picture-in-picture" ' \
               'allowfullscreen' in seite
        assert ">Maximieren</label>" in seite and ">In neuem Tab</a>" in seite
        assert "frame-src 'self'" in csp and "script-src 'self'" in csp
        assert "/konto/vorschau.js?v=" in seite
        # in the app's own web view nothing leads to the preview (27.11.2026)
        in_app = c.get(weg, headers={"user-agent": "Mozilla/5.0 HeftpilotApp/26.11.4"}).text
        assert "app-vorschau" not in in_app and "In der App ansehen" not in in_app
    js = c.get("/konto/vorschau.js")
    assert js.status_code == 200 and "requestFullscreen" in js.text
    # a parent (no moderator) sees no embedded app on the reading page
    konten.anlegen(s, ANDERE_MAIL, "Eltern", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    assert "app-vorschau" not in andere.get(f"/konto/lesen/{KLASSE}/{PFAD[:-3]}").text


def _build(tmp_path, oben="web/"):
    datei = tmp_path / "app-web.zip"
    with zipfile.ZipFile(datei, "w") as z:
        z.writestr(oben + "index.html", "<!doctype html><title>Heftpilot</title>")
        z.writestr(oben + "flutter_bootstrap.js", "// start")
        z.writestr(oben + "main.dart.js", "// app")
        z.writestr(oben + "version.json", json.dumps({"version": "26.10.32",
                                                      "build_number": "1"}))
        z.writestr(oben + "assets/fonts/Andika.ttf", b"\0")
    return datei


def test_web_app_einspielen_und_ausliefern(app_mit_konto, post, tmp_path, monkeypatch):
    c = neuer_browser()
    # not signed in: to the sign-in
    r = c.get("/konto/app-vorschau/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/konto/anmelden")
    anmelden_als(c, post, MAIL)
    ziel = tmp_path / "app-web"
    monkeypatch.setenv("HEFTPILOT_APP_WEB", str(ziel))
    r = c.get("/konto/app-vorschau/")
    assert r.status_code == 503 and "noch nicht eingerichtet" in r.text
    zeilen = vorschau.app_einspielen(_build(tmp_path), ziel)
    assert "5 Dateien" in zeilen[0] and "Version 26.10.32+1" in zeilen[1]
    r = c.get("/konto/app-vorschau/?basis=/konto/vorschau/e/x/&eintrag=a")
    assert r.status_code == 200 and "Heftpilot" in r.text
    assert "'wasm-unsafe-eval'" in r.headers["content-security-policy"]
    # may be embedded, but only by our own pages
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert "x-frame-options" not in r.headers
    assert "frame-src https://www.youtube-nocookie.com" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    # large files stay in the browser, checked on each use: 304 without the file
    js = c.get("/konto/app-vorschau/main.dart.js")
    assert js.status_code == 200 and js.headers["cache-control"] == "private, no-cache"
    nochmal = c.get("/konto/app-vorschau/main.dart.js",
                    headers={"If-None-Match": js.headers["etag"]})
    assert nochmal.status_code == 304 and not nochmal.content
    assert c.get("/konto/app-vorschau/assets/fonts/Andika.ttf").status_code == 200
    assert c.get("/konto/app-vorschau/../../etc/passwd").status_code == 404
    # a second build: the first stays once to go back
    zeilen = vorschau.app_einspielen(_build(tmp_path, oben=""), ziel)
    assert (tmp_path / "app-web.alt" / "index.html").exists() and "Vorheriger Stand" in zeilen[-1]
    # not a Flutter build: refused, nothing changed
    falsch = tmp_path / "falsch.zip"
    with zipfile.ZipFile(falsch, "w") as z:
        z.writestr("index.html", "x")
    import pytest
    with pytest.raises(vorschau.VorschauFehler, match="kein Flutter-Web-Build"):
        vorschau.app_einspielen(falsch, ziel)
    assert (ziel / "main.dart.js").exists()
