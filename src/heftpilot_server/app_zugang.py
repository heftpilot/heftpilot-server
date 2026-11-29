"""App access per family (step 19a, M4b; entwurf-19a-mitglieder.md).

Every member gives the app access for a class on the overview (/konto/) itself
(Entscheidung 2), one per device (entwurf-app-verbinden.md, 17.10.2026): the
app scans a QR code with a one-time code and gets its own access back
(`code_erzeugen`, `verbinden`), or the family creates it by hand. A user
name – suggested from a word and a number
(`falke-37`), changeable, no names please (Entscheidung 3) – and a password
in blocks of four without characters that are easy to mix up
(`kmt4-r9qe-x2vh`). The password is shown once and stored only as Argon2
hash. Generating anew makes the old one invalid (lost phone).

The database is the only place: nginx asks the server for every request to
packages, reading pages and API (`auth_request` → `pruefen`, decided
16.10.2026) and keeps a valid answer 5 minutes. Accesses without a person
(`neu_von_hand`) are only for special cases such as the open demo access;
the shared class accesses of before went with M4c (18.10.2026).
"""
import hashlib
import logging
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import lehrkraft, loeschliste, rollen
from heftpilot_server.models import AppZugang, Ereignis, Klasse, Klassengruppe, Verbindungscode

log = logging.getLogger(__name__)

BENUTZER = re.compile(r"^[a-z0-9][a-z0-9-]{1,22}[a-z0-9]$")
# without i, l, o, 0, 1
ZEICHEN = "abcdefghjkmnpqrstuvwxyz23456789"
WOERTER = ("adler", "biber", "dachs", "delfin", "elch", "eule", "falke", "fuchs", "gecko",
           "hase", "igel", "kauz", "koala", "kranich", "lama", "luchs", "marder", "meise",
           "otter", "panda", "pinguin", "rabe", "reh", "robbe", "specht", "storch", "tiger",
           "wal", "wiesel", "zebra")

# Argon2id with the OWASP minimum (19 MiB, 2 passes): the Pi has 2 GB, nginx
# keeps valid answers 5 minutes, so a check is rare
HASHER = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)


class ZugangFehler(Exception):
    """Shown to the person as it is."""


# ------------------------------------------------------------ passwords

def passwort() -> str:
    return "-".join("".join(secrets.choice(ZEICHEN) for _ in range(4)) for _ in range(3))


def hash_von(geheim: str) -> str:
    return HASHER.hash(geheim)


def stimmt(geheim: str, gespeichert: str) -> bool:
    """Does [geheim] fit the stored Argon2 hash? (The SHA-512 and Apache MD5
    hashes of the old password files went with M4c, 18.10.2026.)"""
    try:
        return HASHER.verify(gespeichert, geheim)
    except (VerificationError, InvalidHashError):
        return False


# --------------------------------------------------------------- access

def zugaenge(s: Session, person_id: uuid.UUID, k: Klasse) -> list[AppZugang]:
    """The devices of [person_id] in the class of [k], oldest first."""
    return list(s.scalars(select(AppZugang).where(
        AppZugang.person_id == person_id, AppZugang.gruppe_id == k.gruppe_id)
        .order_by(AppZugang.erstellt, AppZugang.benutzer)))


def _eigener(s: Session, person_id: uuid.UUID, k: Klasse, zugang_id) -> AppZugang:
    try:
        z = s.get(AppZugang, uuid.UUID(str(zugang_id)))
    except ValueError:
        z = None
    if z is None or z.person_id != person_id or z.gruppe_id != k.gruppe_id:
        raise ZugangFehler("Dieses Gerät gibt es nicht (mehr).")
    return z


def _frei(s: Session, gruppe_id: uuid.UUID, benutzer: str,
          zugang_id: uuid.UUID | None = None) -> bool:
    """No other access in the class has [benutzer] (also none by hand)."""
    da = s.scalar(select(AppZugang).where(AppZugang.gruppe_id == gruppe_id,
                                          AppZugang.benutzer == benutzer))
    return da is None or (zugang_id is not None and da.id == zugang_id)


def vorschlag(s: Session, k: Klasse) -> str:
    while True:
        name = f"{secrets.choice(WOERTER)}-{secrets.randbelow(90) + 10}"
        if _frei(s, k.gruppe_id, name):
            return name


def _benutzer(s: Session, gruppe_id: uuid.UUID, benutzer: str,
              zugang_id: uuid.UUID | None = None) -> str:
    benutzer = (benutzer or "").strip().lower()
    if not BENUTZER.match(benutzer) or "--" in benutzer:
        raise ZugangFehler("Benutzer: 3 bis 24 Zeichen, nur Kleinbuchstaben, Ziffern und "
                           "Bindestrich (nicht am Anfang oder Ende).")
    if not _frei(s, gruppe_id, benutzer, zugang_id):
        raise ZugangFehler(f"Den Benutzer „{benutzer}“ gibt es in der Klasse schon – bitte "
                           "einen anderen wählen.")
    return benutzer


def _geraet(s: Session, person_id: uuid.UUID, gruppe_id: uuid.UUID, name: str | None) -> str:
    """The name the family gave, else the first free „Handy N“."""
    name = " ".join((name or "").split())[:40]
    if name:
        return name
    da = set(s.scalars(select(AppZugang.geraet).where(AppZugang.person_id == person_id,
                                                      AppZugang.gruppe_id == gruppe_id)))
    n = 1
    while f"Handy {n}" in da:
        n += 1
    return f"Handy {n}"


def _mitglied(s: Session, person_id: uuid.UUID, k: Klasse) -> None:
    if not rollen.rollen(s, person_id, k.id) and not lehrkraft.ist_lehrkraft(s, person_id, k.id):
        raise ZugangFehler("Einen App-Zugang gibt es nur für Mitglieder der Klasse.")


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID | None, gruppe_id: uuid.UUID,
              **daten):
    s.add(Ereignis(person_id=person_id, aktion=aktion, objekt="klassengruppe",
                   objekt_id=gruppe_id, daten=daten or None))


def erzeugen(s: Session, person_id: uuid.UUID, k: Klasse, benutzer: str | None = None,
             geraet: str | None = None, zugang_id=None) -> tuple[AppZugang, str]:
    """A new device of [person_id] in the class of [k] with [benutzer] (none:
    a suggestion) – or, with [zugang_id], a new password for that device (no
    commit). Returns it and the password in plain text, to show once."""
    _mitglied(s, person_id, k)
    if zugang_id:
        z = _eigener(s, person_id, k, zugang_id)
    else:
        name = (_benutzer(s, k.gruppe_id, benutzer) if (benutzer or "").strip()
                else vorschlag(s, k))
        z = AppZugang(person_id=person_id, gruppe_id=k.gruppe_id, benutzer=name,
                      geraet=_geraet(s, person_id, k.gruppe_id, geraet))
        s.add(z)
    geheim = passwort()
    z.passwort_hash, z.erstellt = hash_von(geheim), datetime.now(timezone.utc)
    s.flush()
    _ereignis(s, "app_passwort", person_id, k.gruppe_id, geraet=z.geraet)
    return z, geheim


def umbenennen(s: Session, person_id: uuid.UUID, k: Klasse, benutzer: str,
               zugang_id) -> AppZugang:
    z = _eigener(s, person_id, k, zugang_id)
    z.benutzer = _benutzer(s, k.gruppe_id, benutzer, z.id)
    _ereignis(s, "app_benutzer", person_id, k.gruppe_id)
    return z


def abmelden(s: Session, person_id: uuid.UUID, k: Klasse, zugang_id) -> str:
    """One device goes (lost phone, no commit); returns its name."""
    z = _eigener(s, person_id, k, zugang_id)
    name = z.geraet or z.benutzer
    loeschliste.merken(s, "app_zugang", z.id)
    s.delete(z)
    _ereignis(s, "app_abgemeldet", person_id, k.gruppe_id, geraet=name)
    return name


# ------------------------------------------------- connect by QR code

VERBINDEN_MINUTEN = 10


def _sha(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def code_erzeugen(s: Session, person_id: uuid.UUID, k: Klasse, geraet: str | None = None
                  ) -> tuple[str, Verbindungscode]:
    """A one-time code for the QR code (no commit); valid 10 minutes, only
    its hash is stored. A code shown before and not used yet goes."""
    _mitglied(s, person_id, k)
    for alt in s.scalars(select(Verbindungscode).where(
            Verbindungscode.person_id == person_id, Verbindungscode.klasse_id == k.id,
            Verbindungscode.benutzt_am.is_(None))):
        s.delete(alt)
    code = secrets.token_urlsafe(16)            # 128 bit
    name = " ".join((geraet or "").split())[:40] or None
    v = Verbindungscode(person_id=person_id, klasse_id=k.id, code_sha256=_sha(code),
                        geraet=name, gueltig_bis=datetime.now(timezone.utc)
                        + timedelta(minutes=VERBINDEN_MINUTEN))
    s.add(v)
    s.flush()
    return code, v


def verbinden(s: Session, code: str) -> tuple[AppZugang, str, Klasse]:
    """Trades [code] for a new device access (commits): the access, its
    password in plain text and the class. Every code counts only once."""
    v = s.scalar(select(Verbindungscode).where(
        Verbindungscode.code_sha256 == _sha((code or "").strip())))
    if v is None or v.benutzt_am is not None or \
            _utc(v.gueltig_bis) <= datetime.now(timezone.utc):
        # shown by the app as it is (27.11.2026): for parents, with the next step
        raise ZugangFehler("Der Code ist abgelaufen oder schon benutzt. Bitte im Konto unter "
                           "„App verbinden“ einen neuen erzeugen – er gilt 10 Minuten.")
    v.benutzt_am = datetime.now(timezone.utc)
    k = s.get(Klasse, v.klasse_id)
    try:
        z, geheim = erzeugen(s, v.person_id, k, geraet=v.geraet)
    except ZugangFehler:
        s.commit()                              # the code is used anyway
        raise
    _ereignis(s, "app_verbunden", v.person_id, k.gruppe_id, geraet=z.geraet)
    s.commit()
    return z, geheim, k


def entfernen(s: Session, person_id: uuid.UUID, gruppe_id: uuid.UUID | None = None) -> None:
    """Accesses of [person_id] go (in one class or all), no commit."""
    abfrage = select(AppZugang).where(AppZugang.person_id == person_id)
    if gruppe_id is not None:
        abfrage = abfrage.where(AppZugang.gruppe_id == gruppe_id)
    for z in s.scalars(abfrage):
        s.delete(z)


# ------------------------------------------------ old accesses by hand

def neu_von_hand(s: Session, kennung: str, benutzer: str, bezeichnung: str,
                 gueltig_bis: datetime | None = None) -> str:
    """An access without a person (e.g. the open demo access of the demo
    class), with a new password – returned in plain text, once; an access
    of the same name by hand gets a new password (no commit)."""
    g = gruppe_von(s, kennung)
    if g is None:
        raise ZugangFehler(f"Klasse {kennung} gibt es nicht.")
    z = s.scalar(select(AppZugang).where(AppZugang.gruppe_id == g.id,
                                         AppZugang.benutzer == benutzer))
    if z is not None and z.person_id is not None:
        raise ZugangFehler(f"Den Benutzer {benutzer} hat schon eine Familie.")
    if z is None:
        z = AppZugang(gruppe_id=g.id, benutzer=_benutzer(s, g.id, benutzer, None))
        s.add(z)
    geheim = passwort()
    z.passwort_hash, z.erstellt = hash_von(geheim), datetime.now(timezone.utc)
    z.bezeichnung, z.gueltig_bis = bezeichnung, gueltig_bis
    _ereignis(s, "app_zugang_von_hand", None, g.id, benutzer=benutzer)
    return geheim


# --------------------------------------------------------- checking

def gruppe_von(s: Session, kennung: str) -> Klassengruppe | None:
    """The lasting class of a folder in the address (its kennung, or the
    folder of one of its school years)."""
    g = s.scalar(select(Klassengruppe).where(Klassengruppe.kennung == kennung))
    if g is None:
        k = s.scalar(select(Klasse).where(Klasse.ordner == kennung))
        g = k.gruppe if k is not None else None
    return g


# failed attempts per address: from 10 within 10 minutes no more checking
# (no password guessing; nginx passes the address of the caller)
SPERRE_VERSUCHE, SPERRE_SEKUNDEN = 10, 600
_fehlversuche: dict[str, list[float]] = {}
_sperre = threading.Lock()


def _gesperrt(adresse: str, jetzt: float) -> bool:
    with _sperre:
        liste = [t for t in _fehlversuche.get(adresse, []) if jetzt - t < SPERRE_SEKUNDEN]
        _fehlversuche[adresse] = liste
        return len(liste) >= SPERRE_VERSUCHE


def _fehlversuch(adresse: str, jetzt: float) -> None:
    with _sperre:
        _fehlversuche.setdefault(adresse, []).append(jetzt)


def pruefen(s: Session, kennung: str, benutzer: str, geheim: str, adresse: str = "",
            jetzt: float | None = None) -> bool:
    """Is [benutzer]/[geheim] a valid access of the class [kennung]? An old
    hash is replaced by Argon2 when it fits (commits then)."""
    jetzt = time.time() if jetzt is None else jetzt
    if adresse and _gesperrt(adresse, jetzt):
        return False
    g = gruppe_von(s, kennung)
    z = s.scalar(select(AppZugang).where(AppZugang.gruppe_id == g.id,
                                         AppZugang.benutzer == benutzer)) if g else None
    gilt = (z is not None and stimmt(geheim, z.passwort_hash)
            and (z.gueltig_bis is None or _utc(z.gueltig_bis) > datetime.now(timezone.utc)))
    if not gilt:
        if adresse:
            _fehlversuch(adresse, jetzt)
        return False
    aendern = False
    if HASHER.check_needs_rehash(z.passwort_hash):      # stronger parameters since
        z.passwort_hash = hash_von(geheim)
        aendern = True
    heute = datetime.now(timezone.utc).date()
    if z.zuletzt_genutzt != heute:              # only the day, once a day
        z.zuletzt_genutzt = heute
        aendern = True
    if aendern:
        s.commit()
    return True


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
