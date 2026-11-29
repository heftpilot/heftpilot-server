"""Sign-in for parents: magic link, browser binding, sessions (plan step 18).

- A link is valid 15 minutes and once. In the browser that asked for it
  (cookie `hp_bindung`) it signs in fully; the mail also has a 6-digit code
  for that browser (at most 5 tries) – for a link requested on one device
  and read on another. Opened in another browser, after a question, it
  signs in at the level 'eltern' (read, settings): a forwarded mail is no
  account takeover (review no. 28); moderator functions want a
  confirmation by a new mail first (entwurf-elternkonten.md, decision 3).
  It signs in only after a button press – mail programs open links to scan
  them, a link that signs in on GET would be used up by then.
- A session is a cookie `hp_sitzung`, 30 days, extended when used.
- Tokens are stored as SHA-256 only; a database dump holds no valid link
  or session.
- At most 3 links per address and hour; unknown addresses get the same
  answer as known ones (no hint which addresses exist).
"""
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server.config import einstellungen
from heftpilot_server.konten import KontoFehler, mail_normal
from heftpilot_server.models import Anmeldelink, BrowserSitzung, Person, Pruefzugang

LINK_MINUTEN = 15
SITZUNG_TAGE = 30
LINKS_PRO_STUNDE = 3
CODE_VERSUCHE = 5
COOKIE_SITZUNG = "hp_sitzung"
COOKIE_BINDUNG = "hp_bindung"
COOKIE_CSRF = "hp_csrf"
TOKEN_ZEICHEN = re.compile(r"^[A-Za-z0-9_-]{20,100}$")


def jetzt() -> datetime:
    return datetime.now(timezone.utc)


def utc(t: datetime) -> datetime:
    """SQLite returns naive datetimes; PostgreSQL aware ones."""
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def zufall() -> str:
    return secrets.token_urlsafe(32)


def streuwert(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


# --------------------------------------------------------------- cookies

def cookie_pfad(pfad: str) -> str:
    """The cookies only go to the account pages: <pfad>/konto."""
    return f"{pfad}/konto"


def cookie_setzen(antwort: Response, pfad: str, name: str, wert: str, sekunden: int):
    antwort.set_cookie(name, wert, max_age=sekunden, path=cookie_pfad(pfad),
                       secure=True, httponly=True, samesite="lax")


def cookie_loeschen(antwort: Response, pfad: str, name: str):
    antwort.delete_cookie(name, path=cookie_pfad(pfad), secure=True, httponly=True,
                          samesite="lax")


def csrf_ok(request: Request, formular: dict) -> bool:
    """Double submit: the form carries the value of the CSRF cookie."""
    cookie, feld = request.cookies.get(COOKIE_CSRF, ""), formular.get("csrf", "")
    return bool(cookie) and secrets.compare_digest(cookie, feld)


# ----------------------------------------------------------------- links

def _code_streuwert(link_id, code: str) -> str:
    return streuwert(f"{link_id}:{code}")


def link_anfordern(s: Session, mail: str, bindung: str) -> tuple[Person, str, str] | None:
    """New link and code for [mail] bound to the browser cookie [bindung];
    None if the address is unknown, invalid or asked too often (the caller
    answers the same in every case). Returns (person, link token, code)."""
    try:
        m = mail_normal(mail)
    except KontoFehler:
        return None
    p = s.scalar(select(Person).where(Person.email == m))
    if p is None:
        return None
    seit = jetzt() - timedelta(hours=1)
    zuletzt = s.scalar(select(func.count()).select_from(Anmeldelink).where(
        Anmeldelink.person_id == p.id, Anmeldelink.erstellt >= seit))
    if zuletzt >= LINKS_PRO_STUNDE:
        return None
    token = zufall()
    code = f"{secrets.randbelow(1_000_000):06d}"
    link = Anmeldelink(person_id=p.id, token_sha256=streuwert(token),
                       bindung_sha256=streuwert(bindung), erstellt=jetzt(),
                       gueltig_bis=jetzt() + timedelta(minutes=LINK_MINUTEN))
    s.add(link)
    s.flush()
    link.code_sha256 = _code_streuwert(link.id, code)
    s.commit()
    return p, token, code


def code_pruefen(s: Session, bindung: str | None, code: str) -> Anmeldelink | None:
    """The newest usable link of this browser if [code] belongs to it; a
    wrong code counts as a try, after 5 the link is used up."""
    if not bindung:
        return None
    link = s.scalar(select(Anmeldelink).where(
        Anmeldelink.bindung_sha256 == streuwert(bindung), Anmeldelink.benutzt_am.is_(None),
        Anmeldelink.gueltig_bis > jetzt()).order_by(Anmeldelink.erstellt.desc()).limit(1))
    if link is None or link.code_sha256 is None:
        return None
    if utc(link.gueltig_bis) < jetzt():
        return None
    code = "".join(c for c in code if c.isdigit())
    if len(code) == 6 and secrets.compare_digest(link.code_sha256,
                                                 _code_streuwert(link.id, code)):
        return link
    link.code_versuche += 1
    if link.code_versuche >= CODE_VERSUCHE:
        link.benutzt_am = jetzt()
    s.commit()
    return None


def link_finden(s: Session, token: str) -> Anmeldelink | None:
    """The link if it is usable (exists, unused, not expired)."""
    if not TOKEN_ZEICHEN.match(token or ""):
        return None
    link = s.scalar(select(Anmeldelink).where(Anmeldelink.token_sha256 == streuwert(token)))
    if link is None or link.benutzt_am is not None or utc(link.gueltig_bis) < jetzt():
        return None
    return link


def gleicher_browser(link: Anmeldelink, bindung: str | None) -> bool:
    return bool(bindung) and secrets.compare_digest(link.bindung_sha256, streuwert(bindung))


def sitzung_starten(s: Session, person_id, browser: str | None, stufe: str = "voll") -> str:
    """A new browser session (no commit); returns its token for the cookie."""
    token = zufall()
    s.add(BrowserSitzung(person_id=person_id, token_sha256=streuwert(token),
                         browser=browser, erstellt=jetzt(), zuletzt_genutzt=jetzt(),
                         gueltig_bis=jetzt() + timedelta(days=SITZUNG_TAGE), stufe=stufe))
    s.get(Person, person_id).zuletzt_angemeldet = jetzt()
    return token


def link_einloesen(s: Session, link: Anmeldelink, browser: str | None,
                   stufe: str = "voll") -> str:
    """Use the link up and start a session; returns the session token."""
    link.benutzt_am = jetzt()
    token = sitzung_starten(s, link.person_id, browser, stufe)
    s.commit()
    return token


# -------------------------------------------------------------- sessions

def angemeldet(request: Request, s: Session) -> tuple[Person, BrowserSitzung] | None:
    token = request.cookies.get(COOKIE_SITZUNG, "")
    if not TOKEN_ZEICHEN.match(token):
        return None
    sitz = s.scalar(select(BrowserSitzung).where(
        BrowserSitzung.token_sha256 == streuwert(token)))
    if sitz is None or utc(sitz.gueltig_bis) < jetzt():
        return None
    if utc(sitz.zuletzt_genutzt) < jetzt() - timedelta(hours=1):   # not on every request
        sitz.zuletzt_genutzt = jetzt()
        # signed in by the app with its access: never longer than a day from
        # the sign-in – the app signs in again when opened (27.11.2026)
        if sitz.app_zugang_id is None:
            sitz.gueltig_bis = jetzt() + timedelta(days=SITZUNG_TAGE)
        s.commit()
    p = s.get(Person, sitz.person_id)
    # the review account of the app stores (pruefzugang.py): only while
    # switched on and valid, only in the demo class, never in some areas
    pruef = s.get(Pruefzugang, p.id)
    if pruef is not None:
        from heftpilot_server import pruefzugang
        if not pruefzugang.erlaubt(s, pruef):
            return None
        if pruefzugang.pfad_gesperrt(request.url.path):
            raise HTTPException(403, "Im Prüfzugang nicht möglich.")
    # for the page: the navigation between the areas of a class (navigation.py)
    request.state.heftpilot = (s, p)
    return p, sitz


def browser_kurz(user_agent: str | None) -> str:
    """'Firefox, Android' – enough to recognise a session, nothing more."""
    ua = user_agent or ""
    name = next((n for k, n in (("Edg/", "Edge"), ("Firefox/", "Firefox"),
                                ("Chrome/", "Chrome"), ("Safari/", "Safari"))
                 if k in ua), "Browser")
    system = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"),
                                  ("iPad", "iPad"), ("Windows", "Windows"),
                                  ("Mac OS X", "Mac"), ("Linux", "Linux")) if k in ua), "")
    return f"{name}, {system}" if system else name


def adresse(request: Request, pfad: str) -> str:
    """https://<host><pfad> for links in mails – host only from the allowed
    list (a forged Host header must not put a foreign address in a mail)."""
    erlaubt = [h.strip() for h in einstellungen().hosts.split(",") if h.strip()]
    host = request.url.hostname if request.url.hostname in erlaubt else erlaubt[0]
    return f"https://{host}{pfad}"
