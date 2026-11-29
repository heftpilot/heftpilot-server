"""Review access for the app stores (plan-eltern-webview S2, 26.11.2026).

Apple and Google review the parent area of the app (the account pages in a
web view) and cannot receive the sign-in mail. For them: one account with
user name and password, decided with Michael:

- off by default: only with HEFTPILOT_PRUEFZUGANG=true in .env; off, the
  sign-in page is 404 and an existing review account is signed out
- a person without mail, roles only in the demo class (parent and
  moderator, so the reviewer sees upload, transcription and approval); any
  role elsewhere and the account cannot sign in at all
- limited in time (30 days by default), password made by the server, only
  its Argon2 hash stored; 10 wrong tries lock it for 15 minutes
- no inviting, no AI connections, no app accesses, no timetable or WebUntis
  (`GESPERRT`); deleting the account works for real (Apple 5.1.1(v)) – a
  second reviewer gets a new one with `pruefkonto neu`
"""
import secrets
from datetime import datetime, timedelta, timezone

from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server.app_zugang import HASHER
from heftpilot_server.config import einstellungen
from heftpilot_server.models import (Ereignis, Klasse, Person, Pruefzugang, Rollenzuweisung,
                                     Schule)

BENUTZER = "app-review"
TAGE = 30
FEHLVERSUCHE = 10
SPERRE_MINUTEN = 15
# without i, l, o, 0, 1 – the reviewer types it from the review notes
ZEICHEN = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# areas below /konto a review account never reaches (any method)
GESPERRT = ("/mitglieder", "/austreten", "/einladung", "/mcp", "/verbinden", "/app",
            "/webuntis", "/stundenplan")
# a hash to check against when the user name is unknown: the same time either way
_LEER = HASHER.hash(secrets.token_urlsafe(16))


class PruefFehler(Exception):
    """Shown on the command line as it is."""


def jetzt() -> datetime:
    return datetime.now(timezone.utc)


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def demo_klasse(s: Session) -> Klasse:
    """The demo class (school code demo), the newest school year."""
    k = s.scalar(select(Klasse).join(Schule, Klasse.schule_id == Schule.id)
                 .where(Schule.kuerzel == "demo").order_by(Klasse.ordner.desc()).limit(1))
    if k is None:
        raise PruefFehler("keine Demo-Klasse in der Datenbank")
    return k


def passwort() -> str:
    return "".join(secrets.choice(ZEICHEN) for _ in range(16))


def neu(s: Session, tage: int = TAGE, benutzer: str = BENUTZER) -> tuple[str, str, datetime]:
    """A new review account (an old one of the same name goes first).
    Returns (user name, password, valid until) – the password only now."""
    from heftpilot_server import konten
    k = demo_klasse(s)
    alt = s.scalar(select(Pruefzugang).where(Pruefzugang.benutzer == benutzer))
    if alt is not None:
        konten.konto_entfernen(s, s.get(Person, alt.person_id))
        s.flush()
    p = Person(anzeigename="App Review", email=None, anrede="sie")
    s.add(p)
    s.flush()
    for rolle in ("eltern", "moderator"):
        s.add(Rollenzuweisung(person_id=p.id, rolle=rolle, gruppe_id=k.gruppe_id))
    wort = passwort()
    bis = jetzt() + timedelta(days=tage)
    s.add(Pruefzugang(person_id=p.id, benutzer=benutzer, passwort_hash=HASHER.hash(wort),
                      gueltig_bis=bis))
    s.add(Ereignis(aktion="pruefzugang_angelegt", objekt="person", objekt_id=p.id,
                   daten={"klasse": k.ordner, "tage": tage}))
    s.commit()
    return benutzer, wort, bis


def entfernen(s: Session) -> int:
    """Delete every review account with its sessions; the number removed."""
    from heftpilot_server import konten
    alle = s.scalars(select(Pruefzugang)).all()
    for z in alle:
        konten.konto_entfernen(s, s.get(Person, z.person_id))
    s.commit()
    return len(alle)


def liste(s: Session) -> list[dict]:
    return [{"benutzer": z.benutzer, "gueltig_bis": _utc(z.gueltig_bis),
             "zuletzt": s.get(Person, z.person_id).zuletzt_angemeldet,
             "gesperrt": bool(z.gesperrt_bis and _utc(z.gesperrt_bis) > jetzt())}
            for z in s.scalars(select(Pruefzugang).order_by(Pruefzugang.benutzer))]


def erlaubt(s: Session, z: Pruefzugang) -> bool:
    """Switched on, not expired, and roles only as parent/moderator of the demo class."""
    if not einstellungen().pruefzugang or _utc(z.gueltig_bis) < jetzt():
        return False
    try:
        gruppe = demo_klasse(s).gruppe_id
    except PruefFehler:
        return False
    rollen = s.scalars(select(Rollenzuweisung).where(
        Rollenzuweisung.person_id == z.person_id)).all()
    return all(r.gruppe_id == gruppe and r.rolle in ("eltern", "moderator") for r in rollen)


def anmelden(s: Session, benutzer: str, wort: str) -> Person | None:
    """The person if user name and password fit and the access is allowed;
    otherwise None (always the same answer)."""
    if not einstellungen().pruefzugang:
        return None
    z = s.scalar(select(Pruefzugang).where(Pruefzugang.benutzer == benutzer.strip().lower()))
    if z is None:
        try:
            HASHER.verify(_LEER, wort)
        except (VerificationError, InvalidHashError):
            pass
        return None
    if z.gesperrt_bis is not None and _utc(z.gesperrt_bis) > jetzt():
        return None
    try:
        HASHER.verify(z.passwort_hash, wort)
    except (VerificationError, InvalidHashError):
        z.fehlversuche += 1
        if z.fehlversuche >= FEHLVERSUCHE:
            z.gesperrt_bis = jetzt() + timedelta(minutes=SPERRE_MINUTEN)
            z.fehlversuche = 0
        s.commit()
        return None
    z.fehlversuche, z.gesperrt_bis = 0, None
    s.commit()
    return s.get(Person, z.person_id) if erlaubt(s, z) else None


def pfad_gesperrt(pfad: str) -> bool:
    """[pfad] lies in an area a review account never reaches."""
    _, _, rest = pfad.partition("/konto")
    return any(rest == g or rest.startswith(g + "/") for g in GESPERRT)
