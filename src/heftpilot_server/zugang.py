"""Access per class – shared by the API and the reading pages.

nginx checks the login per class and then sets X-Heftpilot-Klasse; the
service only answers for that class (or for every class when
HEFTPILOT_NGINX_KOPF is false, e.g. locally).
"""
import base64
import binascii
import re

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server.config import einstellungen
from heftpilot_server.db import sitzung_api
from heftpilot_server.models import Klasse

# nginx asks here for every request to packages, reading pages and API
# (auth_request, decided 16.10.2026) – only reachable from nginx on the Pi
router = APIRouter(prefix="/intern")
KENNUNG = re.compile(r"/(?:heftpilot/)?(?:lesen/|api/v1/klassen/)?"
                     r"((?:[a-z0-9]{2,10}-)?[0-9]{4}-[0-9]{2}-[0-9a-z]+)(?:/|$)")


def _anmeldung(kopf: str | None) -> tuple[str, str] | None:
    """(user, password) from `Authorization: Basic …`."""
    if not kopf or not kopf.lower().startswith("basic "):
        return None
    try:
        benutzer, _, geheim = base64.b64decode(kopf[6:].strip()).decode().partition(":")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return (benutzer, geheim) if benutzer and geheim else None


@router.get("/zugang")
def zugang_pruefen(request: Request, s: Session = Depends(sitzung_api)):
    """200 if the app access fits the class of the address, else 401 with
    the request to sign in (nginx passes it on to app or browser)."""
    from heftpilot_server import app_zugang
    kennung = request.headers.get("x-heftpilot-klasse")
    if not kennung:
        m = KENNUNG.match(request.headers.get("x-original-uri", ""))
        kennung = m.group(1) if m else None
    anmeldung = _anmeldung(request.headers.get("authorization"))
    if kennung and anmeldung and app_zugang.pruefen(
            s, kennung, *anmeldung, adresse=request.headers.get("x-real-ip", "")):
        return Response(status_code=200)
    return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Heftpilot"',
                                              "Cache-Control": "no-store"})


def klasse_pruefen(ordner: str, s: Session = Depends(sitzung_api),
                   x_heftpilot_klasse: str | None = Header(default=None)) -> Klasse:
    if einstellungen().nginx_kopf and x_heftpilot_klasse != ordner:
        raise HTTPException(403, "Kein Zugang zu dieser Klasse")
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None:
        raise HTTPException(404, "Klasse nicht gefunden")
    return k
