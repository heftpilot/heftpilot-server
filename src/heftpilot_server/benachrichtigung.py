"""Mail "neue Inhalte" after an import (plan step 18, part 3) or approvals.

Approvals in the browser do not mail at once: they wait `mail_warten`
seconds (table `mail_ausstehend`), so a moderator approving several drafts
in a row sends one mail; a restart in between does not lose it (the server
looks for due mails when it starts).

To everyone who reads a class (parents, pupils from 16) and has the setting
on (account page, "Mails zu neuen Inhalten"). One mail per person and
class: new and changed entries by subject, each with a link to the reading
pages for signed-in users, and where to switch the mails off. Removed
entries are not listed. Links from HEFTPILOT_BASIS_URL (no page request
here to take the host from).
"""
import logging
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import lehrkraft, mail
from heftpilot_server.config import einstellungen
from heftpilot_server.importer import Ergebnis
from heftpilot_server.models import (LESER, Benachrichtigung, Dokument, Fach, Klasse,
                                     MailAusstehend, Person, Rollenzuweisung)

log = logging.getLogger(__name__)


@dataclass
class Bilanz:
    gesendet: int = 0
    fehler: int = 0


def empfaenger(s: Session, k: Klasse) -> list[Person]:
    return [p for p, _ in empfaenger_mit_faechern(s, k)]


def empfaenger_mit_faechern(s: Session, k: Klasse) -> list[tuple[Person, set[str] | None]]:
    """Who gets the mail and for which subjects (None = all): families of
    the class, teachers of the school year for their subjects, the class
    teacher for all (entwurf-lehrkraft.md)."""
    leser = s.scalars(
        select(Person).join(Rollenzuweisung, Rollenzuweisung.person_id == Person.id)
        .join(Benachrichtigung, Benachrichtigung.person_id == Person.id)
        .where(Rollenzuweisung.gruppe_id == k.gruppe_id, Rollenzuweisung.rolle.in_(LESER),
               Benachrichtigung.neue_inhalte.is_(True), Person.email.is_not(None))
        .order_by(Person.email)).unique().all()
    ergebnis: list[tuple[Person, set[str] | None]] = [(p, None) for p in leser]
    schon = {p.id for p in leser}
    for pid, faecher, leitung in lehrkraft.lehrkraefte(s, k):
        p = s.get(Person, pid)
        b = s.get(Benachrichtigung, pid)
        if pid in schon or p is None or not p.email or not (b and b.neue_inhalte):
            continue
        ergebnis.append((p, None if leitung else faecher))
    return ergebnis


def text(s: Session, k: Klasse, aenderungen: list[tuple[str, str]], name: str,
         faecher: set[str] | None = None, sie: bool = False) -> str | None:
    """The mail; [faecher]: only these subjects (a teacher) – None if
    nothing is left for her. [sie]: addressed with Sie (anrede.py)."""
    basis = einstellungen().basis_url.rstrip("/")
    nach_fach: dict[str, list[str]] = defaultdict(list)
    for schluessel, wie in aenderungen:
        d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.schluessel == schluessel))
        if d is None or d.status != "freigegeben" or (faecher is not None
                                                      and d.fach_id not in faecher):
            continue
        marke = "neu" if wie == "neu" else "geändert"
        nach_fach[d.fach_id].append(
            f"  - {d.titel} ({marke})\n    {basis}/konto/lesen/{k.ordner}/{d.schluessel}")
    if not nach_fach:
        return None
    zeilen = [f"Guten Tag {name}," if sie else f"Hallo {name},", "",
              f"in Heftpilot gibt es Neues für die Klasse {k.name}:", ""]
    for fach in sorted(nach_fach):
        f = s.get(Fach, fach)
        zeilen += [f"{f.name if f else fach}:", *nach_fach[fach], ""]
    zeilen += ["Die Links öffnen die Leseseite; angemeldet "
               + ("sind Sie" if sie else "bist du") + " nach einem",
               "Anmelde-Link per Mail. Diese Mails abschalten:",
               f"{basis}/konto/", ""]
    return "\n".join(zeilen)


def vormerken(s: Session, k: Klasse, aenderungen: list[tuple[str, str]]) -> None:
    """An approval: the change waits for the mail (no commit). Several
    approvals of a class within `mail_warten` seconds make one mail."""
    jetzt = datetime.now(timezone.utc)
    for schluessel, wie in aenderungen:
        s.add(MailAusstehend(klasse_id=k.id, schluessel=schluessel, wie=wie, erstellt=jetzt))


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)      # SQLite without zone


def faellige_senden(s: Session, warten: int | None = None,
                    jetzt: datetime | None = None) -> Bilanz:
    """Send the mails of every class whose last approval is [warten]
    seconds ago (commits; never raises). A document approved twice is listed
    once – „neu“ if it was new."""
    warten = einstellungen().mail_warten if warten is None else warten
    jetzt = jetzt or datetime.now(timezone.utc)
    bilanz = Bilanz()
    zeilen = s.scalars(select(MailAusstehend).order_by(MailAusstehend.id)).all()
    je_klasse: dict = defaultdict(list)
    for z in zeilen:
        je_klasse[z.klasse_id].append(z)
    for klasse_id, liste in je_klasse.items():
        if max(_utc(z.erstellt) for z in liste) > jetzt - timedelta(seconds=warten):
            continue                      # still approving: a later run sends it
        k = s.get(Klasse, klasse_id)
        aenderungen: dict[str, str] = {}
        for z in liste:
            aenderungen[z.schluessel] = "neu" if "neu" in (aenderungen.get(z.schluessel),
                                                            z.wie) else z.wie
            s.delete(z)
        s.commit()                        # taken: a second run does not send it again
        b = benachrichtigen(s, Ergebnis(aenderungen=[(k.ordner, sch, wie)
                                                     for sch, wie in aenderungen.items()]))
        bilanz.gesendet += b.gesendet
        bilanz.fehler += b.fehler
    return bilanz


_sperre = threading.Lock()


def _ausfuehren():
    from heftpilot_server import db
    with _sperre:
        s = None
        try:
            s = db.sitzung()
            b = faellige_senden(s)
            if b.gesendet or b.fehler:
                log.info("Mail „neue Inhalte“: %s gesendet, %s fehlgeschlagen",
                         b.gesendet, b.fehler)
        except Exception:                 # a thread: never let it die silently
            log.exception("Mail „neue Inhalte“ nicht gesendet")
        finally:
            if s is not None:
                s.close()


def spaeter_senden(sekunden: float | None = None) -> None:
    """Look for due mails in [sekunden] (default: `mail_warten` + 2) – after
    every approval and when the server starts (approvals before a restart)."""
    warten = einstellungen().mail_warten + 2 if sekunden is None else sekunden
    t = threading.Timer(warten, _ausfuehren)
    t.daemon = True
    t.start()


def benachrichtigen(s: Session, erg: Ergebnis) -> Bilanz:
    """Send the mails for the changes of an import; never raises."""
    bilanz = Bilanz()
    je_klasse: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ordner, schluessel, wie in erg.aenderungen:
        je_klasse[ordner].append((schluessel, wie))
    for ordner, aenderungen in sorted(je_klasse.items()):
        k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
        if k is None:
            continue
        for p, faecher in empfaenger_mit_faechern(s, k):
            inhalt = text(s, k, aenderungen, p.anzeigename, faecher, p.anrede == "sie")
            if inhalt is None:
                continue
            try:
                if mail.senden(f"Heftpilot: Neues in Klasse {k.name}", inhalt, p.email):
                    bilanz.gesendet += 1
            except mail.MailFehler:
                bilanz.fehler += 1
    return bilanz
