"""„Bitte fotografieren“ (plan-heftkalender.md, step K6): a family that
missed a lesson asks for its notebook pages. The Heftcrew of that week (or
the moderators, if nobody has the subject) gets one mail per lesson; once an
entry of that lesson is approved, everyone who asked gets a mail with the
link to copy it.

The requests are events (no table of their own): `bitte_fotografieren`
per family, `bitte_gemeldet` once per lesson when the mail went out,
`bitte_erfuellt` per family when the answer went out. Names stay with the
moderators – the Heftcrew only reads „eine Familie der Klasse“.
"""
import logging
import uuid
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anrede, heftdienst, rollen
from heftpilot_server.models import Dokument, Ereignis, Fach, Klasse, Person

log = logging.getLogger(__name__)

# how far back a lesson can be asked for
TAGE_ZURUECK = 42
# requests of one family per day (more is a mistake or abuse: each new
# lesson sends mails, review 16.11.2026)
JE_TAG = 10


class BitteFehler(Exception):
    """Shown on the page as it is."""


def _ereignisse(s: Session, k: Klasse, aktion: str) -> list[Ereignis]:
    return s.scalars(select(Ereignis).where(Ereignis.objekt == "klasse",
                                            Ereignis.objekt_id == k.id,
                                            Ereignis.aktion == aktion)).all()


def _schluessel(e: Ereignis) -> tuple[str, str]:
    return (e.daten or {}).get("fach", ""), (e.daten or {}).get("tag", "")


def angefragt(s: Session, k: Klasse, fach: str) -> set[date]:
    """Lessons of [fach] asked for and not yet answered."""
    erfuellt = {(_schluessel(e), e.person_id) for e in _ereignisse(s, k, "bitte_erfuellt")}
    return {date.fromisoformat(t) for e in _ereignisse(s, k, "bitte_fotografieren")
            for f, t in [_schluessel(e)] if f == fach and ((f, t), e.person_id) not in erfuellt}


def anfragbar(s: Session, k: Klasse, fach: str, tag: date, heute: date | None = None) -> bool:
    """Can [fach] on [tag] be asked for: within the last weeks, and the class
    had the lesson (timetable), not reported as cancelled or „nichts Neues“."""
    heute = heute or heftdienst.heute()
    if not heute - timedelta(days=TAGE_ZURUECK) <= tag <= heute:
        return False
    w = heftdienst.woche_von(tag)
    liste = heftdienst.lektionen(s, k, w).get((tag, fach))
    if liste is None:
        return False
    return heftdienst.wirkung(heftdienst.gemeldet(s, k, w), tag, fach, liste) is None


def _empfaenger(s: Session, k: Klasse, fach: str, tag: date) -> list[Person]:
    """The Heftcrew of the subject in the week of the lesson – also in the
    week after (the photos come later); without one, the moderators."""
    for w in (heftdienst.woche_von(tag), heftdienst.woche_von(tag + timedelta(days=7))):
        pid = heftdienst.zustaendig(s, k, fach, w) if fach in (k.heftdienst_faecher or []) \
            else None
        if pid is not None and (p := s.get(Person, pid)) is not None:
            return [p]
    return rollen.personen(s, k, "moderator")


def _senden(betreff: str, text: str, an: str) -> bool:
    from heftpilot_server import mail
    try:
        return mail.senden(betreff, text, an)
    except mail.MailFehler:
        log.warning("Mail „%s“ an %s nicht gesendet", betreff, an)
        return False


def anfragen(s: Session, person_id: uuid.UUID, k: Klasse, fach: str, tag: date,
             heute: date | None = None) -> bool:
    """[person_id] asks for the pages of [fach] of [tag] (no commit). True if
    the mail to the Heftcrew went out now; False if it had been asked
    already (the family still gets the answer)."""
    from heftpilot_server.config import einstellungen
    from heftpilot_server.lesen import datum_de
    heute = heute or heftdienst.heute()
    if not rollen.hat_rolle(s, person_id, k.id, "eltern", "moderator", "schueler"):
        raise BitteFehler("Anfragen können die Familien der Klasse.")
    fach_ = s.get(Fach, fach)
    if fach_ is None:
        raise BitteFehler("Dieses Fach gibt es hier nicht.")
    if not heute - timedelta(days=TAGE_ZURUECK) <= tag <= heute:
        raise BitteFehler(f"Anfragen geht für Stunden der letzten {TAGE_ZURUECK // 7} Wochen.")
    if not anfragbar(s, k, fach, tag, heute):
        raise BitteFehler(f"Am {tag:%d.%m.} hatte die Klasse laut Stundenplan kein "
                          f"{fach_.name}, oder die Stunde ist als ausgefallen gemeldet.")
    from heftpilot_server.zeit import ortszeit
    heute_schon = sum(1 for e in _ereignisse(s, k, "bitte_fotografieren")
                      if e.person_id == person_id and e.zeit is not None
                      and ortszeit(e.zeit).date() == heute)
    if heute_schon >= JE_TAG:
        raise BitteFehler(f"Heute schon {JE_TAG} Anfragen – bitte morgen weiter.")
    daten = {"fach": fach, "tag": tag.isoformat()}
    schon = [e for e in _ereignisse(s, k, "bitte_fotografieren") if _schluessel(e) ==
             (fach, daten["tag"])]
    if not any(e.person_id == person_id for e in schon):
        s.add(Ereignis(person_id=person_id, aktion="bitte_fotografieren", objekt="klasse",
                       objekt_id=k.id, daten=daten))
    if any(_schluessel(e) == (fach, daten["tag"]) for e in _ereignisse(s, k, "bitte_gemeldet")):
        return False
    basis = einstellungen().basis_url.rstrip("/")
    hochladen = f"{basis}/konto/scans/?klasse={k.ordner}"
    gesendet = False
    for p in _empfaenger(s, k, fach, tag):
        if not p.email:
            continue
        t = lambda du, sie, p=p: anrede.text(p, du, sie)  # noqa: E731
        gesendet |= _senden(f"Heftpilot: Bitte {fach_.name} vom {datum_de(tag)} fotografieren",
                t(f"Hallo {p.anzeigename},", f"Guten Tag {p.anzeigename},")
                + f"\n\neine Familie der Klasse {k.name} hat gefehlt und bittet um die "
                f"Heftseiten von {fach_.name} aus der Stunde am {datum_de(tag)}. "
                + t("Magst du", "Mögen Sie") + " sie fotografieren und hochladen?\n"
                f"{hochladen}\n\nIst in der Stunde nichts ins Heft gekommen, "
                + t("kannst du", "können Sie") + " das bei der Heftcrew vermerken:\n"
                f"{basis}/konto/heftdienst/?klasse={k.ordner}\n", p.email)
    if not gesendet:          # no mail went out: the next request tries again
        return False
    s.add(Ereignis(person_id=person_id, aktion="bitte_gemeldet", objekt="klasse",
                   objekt_id=k.id, daten=daten))
    return True


def nach_freigabe(s: Session, k: Klasse, d: Dokument) -> int:
    """An entry of an asked-for lesson is in the app: a mail with the link to
    copy it to everyone who asked (no commit). Returns how many."""
    from heftpilot_server.config import einstellungen
    from heftpilot_server.lesen import datum_de
    if d.datum is None:
        return 0
    daten = {"fach": d.fach_id, "tag": d.datum.isoformat()}
    erledigt = {e.person_id for e in _ereignisse(s, k, "bitte_erfuellt")
                if _schluessel(e) == (daten["fach"], daten["tag"])}
    wer = {e.person_id for e in _ereignisse(s, k, "bitte_fotografieren")
           if _schluessel(e) == (daten["fach"], daten["tag"])} - erledigt
    basis = einstellungen().basis_url.rstrip("/")
    link = (f"{basis}/konto/lesen/{k.ordner}/zeitraum?von={daten['tag']}&bis={daten['tag']}"
            f"&abschreiben=1&fach={d.fach_id}")
    n = 0
    for pid in wer:
        p = s.get(Person, pid)
        if p is None:
            continue
        # done only when the mail went out (else the next approval tries again)
        if p.email and not _senden(
                f"Heftpilot: {d.fach.name} vom {datum_de(d.datum)} ist da",
                anrede.text(p, f"Hallo {p.anzeigename},", f"Guten Tag {p.anzeigename},")
                + f"\n\ndie Heftseiten von {d.fach.name} aus der Stunde am "
                f"{datum_de(d.datum)} sind abgeschrieben ({d.titel}). Zum Abschreiben "
                f"ins Heft, auch als PDF:\n{link}\n", p.email):
            continue
        s.add(Ereignis(person_id=pid, aktion="bitte_erfuellt", objekt="klasse",
                       objekt_id=k.id, daten=daten))
        n += 1
    return n
