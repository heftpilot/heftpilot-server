"""Timetable calendar per class (Konzept-plattform 17.9, entwurf-heftdienst.md
S1; since entwurf-stundenplan.md S3 any calendar, not only WebUntis): a
moderator enters the iCal subscription address of the class (WebUntis
"Stundenplan abonnieren", another school system, a calendar of one's own);
the server reads it at night and when it is saved.

Kept per lesson: day, start, subject, cancelled – nothing else (no teacher,
room, class or names). Lessons of unknown subjects are left out. Any https
address on the internet is fetched – never one in the home network (checked
by name, after resolving and on every redirect), at most 2 MB in 10 s. The
address is a secret: stored in the database, never shown, not in the export.
"""
import ipaddress
import re
import socket
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import anmeldung as an
from heftpilot_server.models import Ereignis, Fach, Klasse, Stunde

ZONE = ZoneInfo("Europe/Berlin")
MAX_BYTES = 2_000_000
ZEITRAUM = (timedelta(days=-14), timedelta(days=56))      # read: 2 weeks back, 8 ahead
AUSFALL = re.compile(r"\b(entfällt|entfaellt|fällt aus|faellt aus|ausfall|cancelled)\b",
                     re.IGNORECASE)


class WebuntisFehler(Exception):
    """Shown on the page as it is."""


def adresse_pruefen(url: str) -> str:
    """Any https address of a calendar (WebUntis, another school system, a
    calendar of one's own); webcal:// counts as https. Hosts in the home
    network are refused here by name or address and again, after resolving
    the name, before every request (`_oeffentlich`)."""
    url = (url or "").strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    teile = urlparse(url)
    host = (teile.hostname or "").lower()
    if teile.scheme != "https" or not host:
        raise WebuntisFehler("Bitte die Adresse eines Kalender-Abos eintragen (https://… "
                             "oder webcal://…).")
    try:
        lokal = not ipaddress.ip_address(host).is_global
    except ValueError:
        lokal = host == "localhost" or host.endswith((".local", ".lan", ".fritz.box",
                                                      ".localhost", ".internal"))
    if lokal:
        raise WebuntisFehler("Diese Adresse liegt nicht im Internet – bitte die Adresse des "
                             "Kalender-Abos eintragen.")
    return url


def _oeffentlich(host: str) -> None:
    """Every address the name resolves to must be on the internet (no
    request from the server into the home network, SSRF)."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        raise WebuntisFehler(f"Den Server {host} gibt es nicht.") from None
    if not infos or any(not ipaddress.ip_address(i[4][0]).is_global for i in infos):
        raise WebuntisFehler("Diese Adresse liegt nicht im Internet.")


class _Weiterleitung(urllib.request.HTTPRedirectHandler):
    """A redirect is checked like the address itself."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        neu = adresse_pruefen(newurl)
        _oeffentlich(urlparse(neu).hostname or "")
        return super().redirect_request(req, fp, code, msg, headers, neu)


def _zeilen(text: str) -> list[str]:
    """iCal lines with folded continuations joined."""
    erg: list[str] = []
    for z in text.splitlines():
        if z[:1] in (" ", "\t") and erg:
            erg[-1] += z[1:]
        else:
            erg.append(z)
    return erg


def _zeit(wert: str, parameter: str) -> datetime | None:
    """DTSTART value → local time (UTC 'Z', TZID or floating)."""
    m = re.match(r"^(\d{8})(?:T(\d{6}))?(Z?)$", wert.strip())
    if not m:
        return None
    t = datetime.strptime(m.group(1) + (m.group(2) or "000000"), "%Y%m%d%H%M%S")
    if m.group(3):
        return t.replace(tzinfo=timezone.utc).astimezone(ZONE)
    tzid = re.search(r"TZID=([^;:]+)", parameter)
    try:
        zone = ZoneInfo(tzid.group(1)) if tzid else ZONE
    except Exception:
        zone = ZONE
    return t.replace(tzinfo=zone).astimezone(ZONE)


def ereignisse(text: str) -> list[dict]:
    """VEVENTs of an iCal text: start (local), summary, cancelled."""
    erg, aktuell = [], None
    for z in _zeilen(text):
        if z == "BEGIN:VEVENT":
            aktuell = {"start": None, "titel": "", "entfaellt": False}
        elif z == "END:VEVENT" and aktuell is not None:
            if aktuell["start"] is not None:
                erg.append(aktuell)
            aktuell = None
        elif aktuell is not None and ":" in z:
            name, _, wert = z.partition(":")
            schluessel, _, parameter = name.partition(";")
            if schluessel == "DTSTART":
                aktuell["start"] = _zeit(wert, parameter)
            elif schluessel == "SUMMARY":
                aktuell["titel"] = wert.replace("\\,", ",").strip()
                # calendars without STATUS say it in the title
                if AUSFALL.search(aktuell["titel"]):
                    aktuell["entfaellt"] = True
            elif schluessel == "STATUS" and wert.strip().upper() == "CANCELLED":
                aktuell["entfaellt"] = True
    return erg


def _fach(s: Session, titel: str) -> str | None:
    """Subject of a summary: the whole text, else its first word ('M 5c' →
    'M'), matched like a timetable cell."""
    from heftpilot_server.heftdienst import _fach_zu
    return _fach_zu(s, titel) or _fach_zu(s, titel.split(" ")[0] if titel else "")


def _holen(url: str) -> str:
    url = adresse_pruefen(url)
    _oeffentlich(urlparse(url).hostname or "")
    anfrage = urllib.request.Request(url, headers={"User-Agent": "Heftpilot"})
    oeffner = urllib.request.build_opener(_Weiterleitung)
    with oeffner.open(anfrage, timeout=10) as antwort:              # checked above
        daten = antwort.read(MAX_BYTES + 1)
    if len(daten) > MAX_BYTES:
        raise WebuntisFehler("Der Stundenplan ist zu groß.")
    return daten.decode("utf-8", "replace")


def uebernehmen(s: Session, k: Klasse, text: str, heute: date) -> int:
    """Replace the lessons of [k] in the reading window by those in [text]
    (no commit). Returns how many were kept."""
    von, bis = heute + ZEITRAUM[0], heute + ZEITRAUM[1]
    for st in s.scalars(select(Stunde).where(Stunde.klasse_id == k.id, Stunde.tag >= von,
                                             Stunde.tag <= bis)):
        s.delete(st)
    s.flush()
    n = 0
    gesehen = set()
    for e in ereignisse(text):
        tag = e["start"].date()
        if not von <= tag <= bis:
            continue
        fach = _fach(s, e["titel"])
        if fach is None:
            continue
        if s.get(Fach, fach) is None:                 # a known subject without a row yet
            s.add(Fach(id=fach, name=fmt.fachname(fach)))
            s.flush()
        schluessel = (tag, e["start"].strftime("%H:%M"), fach)
        if schluessel in gesehen:
            continue
        gesehen.add(schluessel)
        s.add(Stunde(klasse_id=k.id, tag=tag, beginn=schluessel[1], fach_id=fach,
                     entfaellt=e["entfaellt"]))
        n += 1
    return n


def lesen(s: Session, k: Klasse, heute: date | None = None, holen=None) -> int:
    """Read the subscription of [k] (commits); errors are kept for the page
    and raised."""
    if not k.webuntis_ical:
        return 0
    heute = heute or an.jetzt().date()
    holen = holen or _holen
    try:
        text = holen(adresse_pruefen(k.webuntis_ical))
        if "BEGIN:VCALENDAR" not in text:
            raise WebuntisFehler("Unter der Adresse liegt kein Kalender (iCal).")
        n = uebernehmen(s, k, text, heute)
    except Exception as f:                  # network, parsing – shown to the moderator
        s.rollback()
        k.webuntis_fehler = str(f)[:300] if isinstance(f, WebuntisFehler) else \
            f"Lesen fehlgeschlagen ({type(f).__name__})."
        s.commit()
        raise WebuntisFehler(k.webuntis_fehler) from None
    k.webuntis_stand, k.webuntis_fehler = an.jetzt(), None
    s.commit()
    return n


def setzen(s: Session, von, k: Klasse, url: str | None) -> None:
    """Moderator or class teacher enters or removes the address (no commit);
    removing deletes the lessons read."""
    from heftpilot_server.heftdienst import darf_stundenplan
    if not darf_stundenplan(s, von, k):
        raise WebuntisFehler("Das Kalender-Abo tragen Moderatoren und die Klassenleitung ein.")
    if url:
        k.webuntis_ical = adresse_pruefen(url)
    else:
        k.webuntis_ical, k.webuntis_stand, k.webuntis_fehler = None, None, None
        for st in s.scalars(select(Stunde).where(Stunde.klasse_id == k.id)):
            s.delete(st)
    s.add(Ereignis(person_id=von, aktion="webuntis_gesetzt" if url else "webuntis_entfernt",
                   objekt="klasse", objekt_id=k.id))


def stunden_der_woche(s: Session, k: Klasse, montag: date,
                      einzeln: bool = False) -> list[tuple[date, str]] | None:
    """(day, subject) of the lessons that take place in the week from
    [montag] – None if the calendar has nothing for that week (then the
    timetable of the class applies). [einzeln]: one per lesson (a double
    lesson twice), else one per subject and day."""
    rows = s.scalars(select(Stunde).where(Stunde.klasse_id == k.id, Stunde.tag >= montag,
                                          Stunde.tag < montag + timedelta(days=7))).all()
    if not rows:
        return None
    liste = [(st.tag, st.fach_id) for st in rows if not st.entfaellt]
    return sorted(liste) if einzeln else sorted(set(liste))


def entfallen(s: Session, k: Klasse, von: date, bis: date) -> list[Stunde]:
    """Cancelled lessons from the calendar between [von] and [bis] (both
    included), by day and start."""
    return list(s.scalars(select(Stunde).where(
        Stunde.klasse_id == k.id, Stunde.entfaellt.is_(True), Stunde.tag >= von,
        Stunde.tag <= bis).order_by(Stunde.tag, Stunde.beginn)))


def alle_lesen(s: Session) -> list[str]:
    """Night run: every class with an address; returns lines for the log."""
    zeilen = []
    for k in s.scalars(select(Klasse).where(Klasse.webuntis_ical.is_not(None))).all():
        try:
            zeilen.append(f"{k.ordner}: {lesen(s, k)} Stunden")
        except WebuntisFehler as f:
            zeilen.append(f"{k.ordner}: Fehler – {f}")
    return zeilen
