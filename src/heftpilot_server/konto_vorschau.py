"""Preview in the web app (vorschau.py, plan-web-vorschau): the interface
the app knows below /konto/vorschau/{e|d}/<id>/ and the Flutter web build
below /konto/app-vorschau/ – for moderators and teachers, with the sign-in
of the browser (same address: no CORS, no access data in the app)."""
import mimetypes
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import entwuerfe, vorschau
from heftpilot_server.config import einstellungen
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _seite, _zur, person_voll
from heftpilot_server.lesen import KOPFZEILEN, vorlagen
from heftpilot_server.models import Dokument, Entwurf, Klasse

router = APIRouter()

# the web app: own scripts and WebAssembly (CanvasKit, SQLite), workers,
# media from here, YouTube only from youtube-nocookie – nothing from a CDN
APP_CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; "
           "worker-src 'self' blob:; img-src 'self' data: blob:; media-src 'self' blob:; "
           "font-src 'self' data:; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
           "frame-src https://www.youtube-nocookie.com; base-uri 'self'; "
           # embedded in the draft and reading pages (own address only)
           "form-action 'none'; frame-ancestors 'self'")


def mit_rahmen(kopf: dict) -> dict:
    """Headers of a page that embeds the web app (draft page, reading page):
    frames from the own address, our own script for „Maximieren“."""
    csp = kopf["Content-Security-Policy"]
    if "frame-src " in csp:
        csp = csp.replace("frame-src ", "frame-src 'self' ", 1)
    else:
        csp += "; frame-src 'self'"
    if "script-src " not in csp:
        csp += "; script-src 'self'"
    return {**kopf, "Content-Security-Policy": csp}


VORSCHAU_JS = """// „Maximieren“ of the embedded app (vorlagen/_app_vorschau.html): the
// checkbox makes the frame cover the window (CSS, works everywhere, also on
// the iPhone); where the browser can, the frame goes full screen as well.
// Esc or „Verkleinern“ goes back.
(function () {
  var schalter = document.getElementById('app-gross');
  var rahmen = document.getElementById('app-rahmen');
  var bereich = document.getElementById('app-vorschau');
  if (!schalter || !rahmen) return;
  // „In der App ansehen“ on top: open the folded preview and go there
  function oeffnen() { if (bereich) { bereich.open = true; bereich.scrollIntoView(); } }
  document.querySelectorAll('a[href="#app-vorschau"]').forEach(function (a) {
    a.addEventListener('click', function (e) { e.preventDefault(); oeffnen(); });
  });
  if (location.hash === '#app-vorschau') oeffnen();
  function vollbild() { return document.fullscreenElement || document.webkitFullscreenElement; }
  function zurueck() {
    if (document.exitFullscreen && document.fullscreenElement) {
      document.exitFullscreen().catch(function () {});
    } else if (document.webkitExitFullscreen && document.webkitFullscreenElement) {
      document.webkitExitFullscreen();
    }
  }
  schalter.addEventListener('change', function () {
    if (!schalter.checked) { zurueck(); return; }
    if (vollbild()) return;
    if (rahmen.requestFullscreen) {
      rahmen.requestFullscreen().catch(function () {});
    } else if (rahmen.webkitRequestFullscreen) {
      rahmen.webkitRequestFullscreen();
    }
  });
  function verlassen() { if (!vollbild() && schalter.checked) schalter.checked = false; }
  document.addEventListener('fullscreenchange', verlassen);
  document.addEventListener('webkitfullscreenchange', verlassen);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && schalter.checked) { schalter.checked = false; zurueck(); }
  });
})();
"""
VORSCHAU_JS_VERSION = __import__("hashlib").sha256(VORSCHAU_JS.encode()).hexdigest()[:8]
# in the address of the script in the templates, so a changed one loads at once
vorlagen.env.globals["vorschau_js_version"] = VORSCHAU_JS_VERSION


@router.get("/konto/vorschau.js")
def vorschau_js():
    return Response(VORSCHAU_JS, media_type="text/javascript", headers={
        "Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})
DATEN_KOPF = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
              "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow"}


def _person(request: Request, s: Session):
    if an.angemeldet(request, s) is None:
        raise HTTPException(401, "Bitte bei Heftpilot anmelden.")
    return person_voll(request, s)[0]


def _uuid(text: str):
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


def _vorschau(request: Request, s: Session, art: str, xid: str) -> tuple[vorschau.Vorschau, Klasse]:
    """The preview of a draft (e) or an entry (d) – only for whoever may
    see it in the account (moderators of the class, teacher of the subject)."""
    p = _person(request, s)
    i = _uuid(xid)
    e = einstellungen()
    try:
        if art == "e":
            x = s.get(Entwurf, i) if i else None
            if x is None or not entwuerfe.darf_bearbeiten(s, p.id, x.klasse_id, x.pfad):
                raise HTTPException(404, "Diesen Entwurf gibt es nicht (oder nicht für dieses "
                                         "Konto).")
            return vorschau.fuer_entwurf(s, x, e.inhalte), s.get(Klasse, x.klasse_id)
        if art == "d":
            x = s.get(Dokument, i) if i else None
            if x is None or x.status != "freigegeben" or not entwuerfe.darf_bearbeiten(
                    s, p.id, x.klasse_id, f"{x.schluessel}.md"):
                raise HTTPException(404, "Diesen Eintrag gibt es nicht (oder nicht für dieses "
                                         "Konto).")
            return vorschau.fuer_dokument(s, x, e.inhalte), s.get(Klasse, x.klasse_id)
    except vorschau.VorschauFehler as f:
        raise HTTPException(409, {"text": str(f), "fehler": f.fehler}) from None
    raise HTTPException(404, "Diese Vorschau gibt es nicht.")


def _bereich(request: Request, daten: bytes, mime: str) -> Response:
    """Bytes with Range support (Safari plays sound and video only so)."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").strip())
    groesse = len(daten)
    if not m or (not m.group(1) and not m.group(2)):
        return Response(daten, media_type=mime,
                        headers={**DATEN_KOPF, "Accept-Ranges": "bytes"})
    if m.group(1):
        anfang = int(m.group(1))
        ende = min(int(m.group(2)), groesse - 1) if m.group(2) else groesse - 1
    else:
        anfang, ende = max(0, groesse - int(m.group(2))), groesse - 1
    if anfang >= groesse or anfang > ende:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{groesse}"})
    return Response(daten[anfang:ende + 1], status_code=206, media_type=mime,
                    headers={**DATEN_KOPF, "Accept-Ranges": "bytes",
                             "Content-Range": f"bytes {anfang}-{ende}/{groesse}"})


def _mime(name: str) -> str:
    from heftpilot_server.importer import mime_typ
    return mime_typ(name) or mimetypes.guess_type(name)[0] or "application/octet-stream"


@router.get("/konto/vorschau/{art}/{xid}/katalog.json")
def katalog(request: Request, art: str, xid: str, s: Session = Depends(sitzung_api)):
    v, _ = _vorschau(request, s, art, xid)
    # charset said: without it Safari and Dart's http read UTF-8 as Latin-1
    return JSONResponse({**vorschau.katalog(v), "vorschau": {"eintrag": v.eintrag}},
                        headers=DATEN_KOPF, media_type="application/json; charset=utf-8")


@router.get("/konto/vorschau/{art}/{xid}/pakete/{datei}")
def paket(request: Request, art: str, xid: str, datei: str, s: Session = Depends(sitzung_api)):
    v, _ = _vorschau(request, s, art, xid)
    if datei != f"{v.fach}.zip" or not v.paket().is_file():
        raise HTTPException(404, "Dieses Paket gibt es in der Vorschau nicht.")
    return FileResponse(v.paket(), media_type="application/zip", headers=DATEN_KOPF)


@router.get("/konto/vorschau/{art}/{xid}/datei/{pfad:path}")
def datei(request: Request, art: str, xid: str, pfad: str, s: Session = Depends(sitzung_api)):
    """A file of the package ZIP (pictures, sounds, small videos) by its path
    there – the web app reads media from here instead of from the device."""
    v, _ = _vorschau(request, s, art, xid)
    daten = vorschau.datei_aus_paket(v, pfad)
    if daten is None:
        raise HTTPException(404, "Diese Datei gibt es im Paket nicht.")
    return _bereich(request, daten, _mime(pfad))


@router.get("/konto/vorschau/{art}/{xid}/medien/{pfad:path}")
def server_medium(request: Request, art: str, xid: str, pfad: str,
                  s: Session = Depends(sitzung_api)):
    """A large video (server:), <year>/<subject>/<name>."""
    v, k = _vorschau(request, s, art, xid)
    lokal = vorschau.server_datei(s, k, pfad, einstellungen().www)
    if lokal is None or f"/{v.fach}/" not in f"/{pfad}":
        raise HTTPException(404, "Dieses Video gibt es nicht.")
    return FileResponse(lokal, media_type=_mime(lokal.name), headers=DATEN_KOPF)


# ------------------------------------------------------------- web app

def app_ordner() -> Path:
    e = einstellungen()
    return Path(e.app_web) if e.app_web else Path(e.www) / "app-web"


@router.get("/konto/app-vorschau/")
@router.get("/konto/app-vorschau/{pfad:path}")
def app_web(request: Request, pfad: str = "", s: Session = Depends(sitzung_api)):
    """The Flutter web build, only signed in (moderators and teachers – the
    preview addresses check the rights)."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    wurzel = app_ordner().resolve()
    ziel = (wurzel / (pfad or "index.html")).resolve()
    if not wurzel.is_dir() or not (wurzel / "index.html").is_file():
        return _seite(request, "konto_app_vorschau_fehlt.html", 503, angemeldet_als=p.anzeigename)
    if not ziel.is_relative_to(wurzel) or not ziel.is_file():
        raise HTTPException(404, "Diese Datei gibt es in der Web-App nicht.")
    kopf = {**KOPFZEILEN, "Content-Security-Policy": APP_CSP, "Referrer-Policy": "same-origin"}
    # index.html and the bootstrap always fresh; the large files (main.dart.js,
    # CanvasKit, fonts) stay in the browser but are checked on each use (ETag,
    # 304 without the file): Flutter keeps their names, so a new build would
    # otherwise meet old parts for a while
    frisch = ziel.name in ("index.html", "flutter_bootstrap.js", "version.json",
                           "flutter_service_worker.js")
    kopf["Cache-Control"] = "no-store" if frisch else "private, no-cache"
    antwort = FileResponse(ziel, media_type=_mime(ziel.name), headers=kopf,
                           stat_result=ziel.stat())
    # the check of the browser: unchanged → 304 without the file (Starlette
    # sends the ETag, but does not answer If-None-Match itself)
    etag = antwort.headers.get("etag")
    if etag and not frisch and etag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers={"ETag": etag,
                                                  "Cache-Control": kopf["Cache-Control"]})
    return antwort
