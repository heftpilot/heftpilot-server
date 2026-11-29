"""App access per device on the overview (/konto/) (step 19a, M4b; rules in
`app_zugang`): connect a phone by QR code (entwurf-app-verbinden.md), or
create an access by hand (user name, a new password shown once); sign off a
single device.

The QR code holds only the address /konto/verbinden/<code>: a camera app
opens a page saying where to scan it, the Heftpilot app takes the code and
trades it once with POST /konto/verbinden for its own access."""
import logging
from datetime import timezone

import segno
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from markupsafe import Markup
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import anrede, app_zugang, lehrkraft, rollen
from heftpilot_server.config import einstellungen as konfiguration
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _gepruefter, _person, _seite, _zur
from heftpilot_server.models import Klasse, Person

router = APIRouter(prefix="/konto/app")
verbinden_router = APIRouter(prefix="/konto/verbinden")


def _an() -> None:
    if not konfiguration().app_zugang:
        raise HTTPException(404, "App-Zugänge je Familie gibt es auf diesem Server nicht.")


def _klasse(s: Session, p: Person, ordner: str) -> Klasse:
    _an()
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None or not (rollen.rollen(s, p.id, k.id) or lehrkraft.ist_lehrkraft(s, p.id, k.id)):
        raise HTTPException(404, anrede.text(p, "In dieser Klasse bist du nicht.",
                                             "In dieser Klasse sind Sie nicht."))
    return k


def _basis() -> str:
    return konfiguration().basis_url.rstrip("/")


def _adresse(k: Klasse) -> str:
    return f"{_basis()}/{k.gruppe.kennung}/"


def _seite_app(request: Request, s: Session, p: Person, k: Klasse, meldungen=None,
               status: int = 200, passwort: str | None = None, neu=None, qr=None):
    return _seite(request, "konto_app.html", status, klasse=k,
                  geraete=app_zugang.zugaenge(s, p.id, k), passwort=passwort, neu=neu,
                  qr=qr, adresse=_adresse(k), meldungen=meldungen or [],
                  vorschlag=app_zugang.vorschlag(s, k), angemeldet_als=p.anzeigename)


def _fehler(request, s, p, k, f: app_zugang.ZugangFehler):
    s.rollback()
    return _seite_app(request, s, p, k, [("fehler", str(f))], 400)


@router.get("/")
def seite(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    if not klasse:
        return _zur(request, "")
    p, _ = _person(request, s)
    return _seite_app(request, s, p, _klasse(s, p, klasse))


@router.post("/qr")
async def qr(request: Request, s: Session = Depends(sitzung_api)):
    """A QR code for one phone, valid 10 minutes, once."""
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    k = _klasse(s, p, str(formular.get("klasse", "")))
    try:
        code, v = app_zugang.code_erzeugen(s, p.id, k, str(formular.get("geraet", "")))
    except app_zugang.ZugangFehler as f:
        return _fehler(request, s, p, k, f)
    s.commit()
    adresse = f"{_basis()}/konto/verbinden/{code}"
    bild = segno.make(adresse, error="m").svg_inline(scale=6, border=4, dark="#000",
                                                           light="#fff", title="QR-Code")
    return _seite_app(request, s, p, k, qr={
        "bild": Markup(bild), "geraet": v.geraet,
        "bis": v.gueltig_bis.replace(tzinfo=v.gueltig_bis.tzinfo or timezone.utc),
        # same phone: opens the app in its connect step (own scheme)
        "app": f"heftpilot://verbinden?server={_basis()}&code={code}"})


@router.post("/erzeugen")
async def erzeugen(request: Request, s: Session = Depends(sitzung_api)):
    """By hand: a new device (benutzer, geraet) or a new password (zugang)."""
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    k = _klasse(s, p, str(formular.get("klasse", "")))
    try:
        z, geheim = app_zugang.erzeugen(s, p.id, k, str(formular.get("benutzer", "")),
                                        str(formular.get("geraet", "")),
                                        formular.get("zugang") or None)
    except app_zugang.ZugangFehler as f:
        return _fehler(request, s, p, k, f)
    s.commit()
    return _seite_app(request, s, p, k, passwort=geheim, neu=z)


@router.post("/benutzer")
async def benutzer(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    k = _klasse(s, p, str(formular.get("klasse", "")))
    try:
        z = app_zugang.umbenennen(s, p.id, k, str(formular.get("benutzer", "")),
                                  formular.get("zugang"))
    except app_zugang.ZugangFehler as f:
        return _fehler(request, s, p, k, f)
    s.commit()
    return _seite_app(request, s, p, k, [("ok", f"Der Benutzer heißt jetzt „{z.benutzer}“ – "
                                                "bitte auch in der App ändern.")])


@router.post("/abmelden")
async def abmelden(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    k = _klasse(s, p, str(formular.get("klasse", "")))
    if formular.get("bestaetigt") != "ja":            # 27.11.2026: only with the tick
        return _seite_app(request, s, p, k, [("hinweis", "Zum Abmelden bitte das Häkchen "
                                                          "setzen.")], 400)
    try:
        name = app_zugang.abmelden(s, p.id, k, formular.get("zugang"))
    except app_zugang.ZugangFehler as f:
        return _fehler(request, s, p, k, f)
    s.commit()
    return _seite_app(request, s, p, k, [("ok", f"„{name}“ ist abgemeldet – das Gerät bekommt "
                                                "in spätestens 5 Minuten keine neuen Inhalte "
                                                "mehr.")])


# ------------------------------------------------ the app trades its code

@verbinden_router.get("/{code}")
def hinweis(request: Request, code: str):
    """What a normal camera app opens: where to scan (the code stays valid)."""
    _an()
    return _seite(request, "konto_hinweis.html", titel="In der Heftpilot-App scannen",
                  meldung="Diesen QR-Code bitte in der Heftpilot-App scannen: Einstellungen → "
                          "Eltern-Bereich → Mit QR-Code verbinden. Er gilt 10 Minuten und nur "
                          "einmal.")


@verbinden_router.post("")
def verbinden(daten: dict = Body(...), s: Session = Depends(sitzung_api)):
    """The app: {"code": …} → its own access to the class (JSON)."""
    _an()
    code = daten.get("code") if isinstance(daten, dict) else None
    # the app shows „fehler“ as it is: for parents, with the next step (27.11.2026)
    if not isinstance(code, str) or not 10 <= len(code) <= 64:
        return JSONResponse({"fehler": "Dieser Code passt nicht. Bitte im Konto unter „App "
                                       "verbinden“ einen neuen erzeugen und noch einmal "
                                       "verbinden."}, status_code=400)
    try:
        z, geheim, k = app_zugang.verbinden(s, code)
    except app_zugang.ZugangFehler as f:
        return JSONResponse({"fehler": str(f)}, status_code=410)
    except Exception:
        logging.getLogger(__name__).exception("Verbinden fehlgeschlagen")
        text = ("Der Server hatte gerade ein Problem. Bitte in ein paar Minuten noch einmal "
                "verbinden – der Code gilt 10 Minuten, sonst im Konto einen neuen erzeugen.")
        return JSONResponse({"fehler": text, "text": text}, status_code=500,
                            headers={"Cache-Control": "no-store"})
    return JSONResponse({"server": _adresse(k), "klasse": k.name, "benutzer": z.benutzer,
                         "passwort": geheim, "geraet": z.geraet},
                        headers={"Cache-Control": "no-store"})
