"""The app's web view signs in with the app access (27.11.2026, decided with
Michael): the parents' area of the app opens the account pages without asking
for the mail address.

- Only from the app: the user agent says `HeftpilotApp/` and the request has
  `Authorization: Basic <app access>` (the app sends it only to its own host,
  only for a real class, never for the demo). A browser never signs in so – a
  link from elsewhere cannot use credentials a browser keeps for /lesen.
- The person behind the access is signed in. Parents fully (reading,
  uploading); someone with moderator or teacher functions at the level
  'eltern' until the device was confirmed once with the code from a mail
  (/konto/bestaetigen) – the access may sit on a child's phone.
- The session lasts one day from the sign-in; the app signs in again when
  opened. No mail „neue Anmeldung“ for it (it would come every day).
- Anything wrong (no app, no or wrong access, access without a person): the
  normal sign-in page, no Basic Auth dialog in the web view.
"""
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import app_zugang
from heftpilot_server.db import sitzung_api
from heftpilot_server.lesen import in_app, oeffentlicher_pfad
from heftpilot_server.models import AppZugang, BrowserSitzung, Person, Rollenzuweisung
from heftpilot_server.zugang import _anmeldung

router = APIRouter(prefix="/konto")

APP_SITZUNG = timedelta(days=1)


def braucht_bestaetigung(s: Session, p: Person) -> bool:
    """Moderator, teacher or admin anywhere: functions that need a confirmed device."""
    return s.scalar(select(Rollenzuweisung.id).where(
        Rollenzuweisung.person_id == p.id,
        Rollenzuweisung.rolle.in_(("moderator", "lehrkraft", "schul_admin",
                                   "instanz_admin"))).limit(1)) is not None


WEITER = re.compile(r"^[a-z0-9][a-z0-9/_-]{0,80}$")

# pages a mail may open in the app (28.11.2026): only these, nothing else is
# turned into a link – no other address, no other page
OEFFNEN = re.compile(r"entwuerfe/(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?")


@router.get("/app-oeffnen")
def app_oeffnen(request: Request, weiter: str = ""):
    """The link in a mail (mail programs block heftpilot://): a small page
    without sign-in with a big „In der App öffnen“ (heftpilot://konto?weiter=…)
    and „Im Browser öffnen“. In the app's web view itself: straight to the page."""
    from urllib.parse import quote

    from heftpilot_server.konto import _seite, _zur
    if not OEFFNEN.fullmatch(weiter):
        return _zur(request, "")
    if in_app(request):
        return _zur(request, weiter)
    return _seite(request, "konto_app_oeffnen.html", titel="In der App öffnen",
                  app_link=f"heftpilot://konto?weiter={quote(weiter, safe='')}",
                  browser_link=f"{oeffentlicher_pfad(request)}/konto/{weiter}")


@router.get("/app-anmelden")
def app_anmelden(request: Request, klasse: str = "", weiter: str = "",
                 s: Session = Depends(sitzung_api)):
    """GET from the app's web view with its access: a session, then the
    overview – or [weiter], a page below /konto (e.g. entwuerfe/<id>: back
    from trying out a draft, 27.11.2026)."""
    ziel = weiter if WEITER.match(weiter) and ".." not in weiter and "//" not in weiter else ""
    from heftpilot_server.konto import _zur
    if not in_app(request):
        return _zur(request, "anmelden")
    anmeldung = _anmeldung(request.headers.get("authorization"))
    if not klasse or anmeldung is None or not app_zugang.pruefen(
            s, klasse, *anmeldung, adresse=request.headers.get("x-real-ip", "")):
        return _zur(request, "anmelden")
    g = app_zugang.gruppe_von(s, klasse)
    z = s.scalar(select(AppZugang).where(AppZugang.gruppe_id == g.id,
                                         AppZugang.benutzer == anmeldung[0]))
    p = s.get(Person, z.person_id) if z is not None and z.person_id else None
    if p is None:                                    # the open demo access, by hand
        return _zur(request, "anmelden")
    stufe = "eltern" if braucht_bestaetigung(s, p) and z.bestaetigt is None else "voll"
    token = an.sitzung_starten(s, p.id, an.browser_kurz(request.headers.get("user-agent")),
                               stufe)
    s.flush()
    sitz = s.scalar(select(BrowserSitzung).where(
        BrowserSitzung.token_sha256 == an.streuwert(token)))
    sitz.app_zugang_id = z.id
    sitz.gueltig_bis = an.jetzt() + APP_SITZUNG
    s.commit()
    antwort = _zur(request, ziel)
    an.cookie_setzen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG, token,
                     int(APP_SITZUNG.total_seconds()))
    return antwort
