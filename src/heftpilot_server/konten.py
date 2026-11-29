"""Parent accounts, managed by the operator (plan step 18).

No self-registration: the operator creates accounts on the command line, so
no stranger's address gets in before the data protection gate (step 11).
Adults only – no addresses or data of children. Deleting an account removes
the person with roles, links, sessions and settings; the audit log keeps
only "account deleted" with the id, never an address.
"""
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from heftpilot_server.models import (LESER, Anmeldelink, Ausfall, Benachrichtigung, BrowserSitzung,
                                     Dienst, Dokument, Fachpate, DokumentVersion, Einladung, Entwurf, Ereignis,
                                     Heft, Klasse, Klassenleitung, Lehrauftrag, Medium,
                                     OAuthCode, OAuthToken,
                                     Original, Person, Pruefzugang, Rollenzuweisung, ScanSeite,
                                     UploadLink,
                                     Verbindung)
from heftpilot_server.zeit import zeit_text
from heftpilot_server import app_zugang, loeschliste
from heftpilot_server import rollen as rollen_

MAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class KontoFehler(Exception):
    pass


def mail_normal(mail: str) -> str:
    m = mail.strip().lower()
    if not MAIL.match(m):
        raise KontoFehler(f"keine gültige Mailadresse: {mail}")
    return m


def _klasse(s: Session, ordner: str) -> Klasse:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None:
        raise KontoFehler(f"Klasse {ordner} nicht in der Datenbank")
    return k


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID | None, daten: dict | None = None):
    s.add(Ereignis(aktion=aktion, objekt="person", objekt_id=person_id, daten=daten))


ROLLENNAMEN = {"eltern": "Eltern", "schueler": "Schüler ab 16", "moderator": "Moderator"}


def anlegen(s: Session, mail: str, name: str, klasse: str,
            rolle: str = "eltern") -> tuple[Person, bool]:
    """Parent (or pupil from 16, rolle='schueler') with access to [klasse].
    An existing account gets the class added. Returns (person, newly
    created). The caller confirms the age for 'schueler' – nothing about it
    is stored but the role."""
    if rolle not in LESER:
        raise KontoFehler(f"Rolle {rolle} geht hier nicht (nur {', '.join(LESER)})")
    m = mail_normal(mail)
    if not name.strip():
        raise KontoFehler("Name fehlt")
    k = _klasse(s, klasse)
    p = s.scalar(select(Person).where(Person.email == m))
    neu = p is None
    if neu:
        p = Person(email=m, anzeigename=name.strip())
        s.add(p)
        s.flush()
        s.add(Benachrichtigung(person_id=p.id, neue_inhalte=True))
        _ereignis(s, "konto_angelegt", p.id)
    hat = s.scalar(select(Rollenzuweisung).where(
        Rollenzuweisung.person_id == p.id, Rollenzuweisung.rolle.in_(LESER),
        Rollenzuweisung.gruppe_id == k.gruppe_id))
    if hat is not None and hat.rolle != rolle:
        raise KontoFehler(f"{m} ist in {k.ordner} schon als "
                          f"{ROLLENNAMEN[hat.rolle]} eingetragen")
    if hat is None:
        s.add(Rollenzuweisung(person_id=p.id, rolle=rolle, gruppe_id=k.gruppe_id))
        _ereignis(s, "klasse_zugeordnet", p.id, {"klasse": k.ordner, "rolle": rolle})
    s.commit()
    return p, neu


@dataclass
class Eintrag:
    name: str
    mail: str
    klassen: list[str]
    zuletzt_angemeldet: str
    sitzungen: int
    neue_inhalte: bool


def liste(s: Session) -> list[Eintrag]:
    ergebnis = []
    for p in s.scalars(select(Person).where(Person.email.is_not(None)).order_by(Person.email)):
        klassen = [f"{o} ({ROLLENNAMEN[r]})" for o, r in s.execute(
            select(Klasse.ordner, Rollenzuweisung.rolle).join(
                Rollenzuweisung, Rollenzuweisung.gruppe_id == Klasse.gruppe_id).where(
                Rollenzuweisung.person_id == p.id,
                Rollenzuweisung.rolle.in_((*LESER, "moderator")))
            .order_by(Klasse.ordner, Rollenzuweisung.rolle))]
        klassen += [f"{o} (Lehrkraft {f})" for o, f in s.execute(
            select(Klasse.ordner, Lehrauftrag.fach_id).join(
                Lehrauftrag, Lehrauftrag.klasse_id == Klasse.id).where(
                Lehrauftrag.person_id == p.id).order_by(Klasse.ordner, Lehrauftrag.fach_id))]
        klassen += [f"{o} (Klassenleitung)" for o in s.scalars(
            select(Klasse.ordner).join(Klassenleitung, Klassenleitung.klasse_id == Klasse.id)
            .where(Klassenleitung.person_id == p.id))]
        n = s.scalar(select(func.count()).select_from(BrowserSitzung)
                     .where(BrowserSitzung.person_id == p.id))
        b = s.get(Benachrichtigung, p.id)
        ergebnis.append(Eintrag(
            p.anzeigename, p.email, list(klassen),
            zeit_text(p.zuletzt_angemeldet, leer="nie"),
            n, bool(b and b.neue_inhalte)))
    return ergebnis


def loeschen(s: Session, mail: str) -> uuid.UUID:
    """Delete the account behind [mail] with everything attached."""
    m = mail_normal(mail)
    p = s.scalar(select(Person).where(Person.email == m))
    if p is None:
        raise KontoFehler(f"kein Konto mit {m}")
    pid = konto_entfernen(s, p)
    s.commit()
    return pid


# authorship that stays with the class content, without the person
_NUR_VERWEIS = ((Dokument, "erstellt_von"), (Dokument, "geprueft_von"),
                (DokumentVersion, "geaendert_von"), (Medium, "erstellt_von"),
                (Original, "sichtbar_fuer"), (Original, "hochgeladen_von"),
                (Original, "gesperrt_von"), (ScanSeite, "zugeordnet_von"),
                (Entwurf, "erstellt_von"), (Entwurf, "entschieden_von"),
                (Heft, "angelegt_von"), (Einladung, "eingeladen_von"),
                (Dienst, "eingetragen_von"), (Fachpate, "eingetragen_von"),
                (Ausfall, "gemeldet_von"))


def konto_entfernen(s: Session, p: Person) -> uuid.UUID:
    """Delete [p] with roles, links, sessions and settings (no commit).
    Scans, drafts and entries stay as content of the class, without the
    reference to the person (Entscheidung 9, entwurf-klassenverwaltung.md)."""
    pid = p.id
    # explicit as well (SQLite in the tests does not cascade on its own)
    for v in s.scalars(select(Verbindung).where(Verbindung.person_id == pid)):
        verbindung_trennen(s, v)
    s.execute(UploadLink.__table__.delete().where(UploadLink.person_id == pid))
    app_zugang.entfernen(s, pid)
    for tabelle in (Rollenzuweisung, BrowserSitzung, Anmeldelink, Benachrichtigung,
                    Lehrauftrag, Klassenleitung, Dienst, Fachpate, Pruefzugang):
        for zeile in s.scalars(select(tabelle).where(tabelle.person_id == pid)):
            s.delete(zeile)
    for tabelle, spalte in _NUR_VERWEIS:
        s.execute(update(tabelle).where(getattr(tabelle, spalte) == pid)
                  .values({spalte: None}))
    protokoll_ohne_person(s, pid)
    s.delete(p)
    loeschliste.merken(s, "person", pid)
    # without the id: after the deletion nothing in the log points to the person
    _ereignis(s, "konto_geloescht", None)
    return pid


def protokoll_ohne_person(s: Session, pid: uuid.UUID) -> None:
    """The change log keeps what happened, not who (Datenschutz-Paket,
    Löschkonzept): the id of a deleted person goes from every entry – as actor,
    as object and in the data (moderator named, member removed)."""
    s.execute(update(Ereignis).where(Ereignis.person_id == pid).values(person_id=None))
    s.execute(update(Ereignis).where(Ereignis.objekt == "person", Ereignis.objekt_id == pid)
              .values(objekt_id=None))
    for e in s.scalars(select(Ereignis).where(Ereignis.daten.is_not(None))):
        if isinstance(e.daten, dict) and e.daten.get("person") == str(pid):
            e.daten = {**e.daten, "person": None}


# ------------------------------------------------------------- moderators

def moderierte_klassen(s: Session, person_id: uuid.UUID) -> list[Klasse]:
    return rollen_.klassen(s, person_id, "moderator")


def moderator(s: Session, mail: str, klasse: str, ja: bool = True) -> Person:
    """Make [mail] moderator of [klasse] (ja) or take the role away. Only
    for someone who already reads the class (parent or pupil from 16); for
    now the operator decides, later moderators name each other
    (entwurf-klassenverwaltung.md)."""
    m = mail_normal(mail)
    p = s.scalar(select(Person).where(Person.email == m))
    if p is None:
        raise KontoFehler(f"kein Konto mit {m}")
    k = _klasse(s, klasse)
    rollen = {r.rolle: r for r in s.scalars(select(Rollenzuweisung).where(
        Rollenzuweisung.person_id == p.id, Rollenzuweisung.gruppe_id == k.gruppe_id))}
    if ja and not rollen.keys() & set(LESER):
        raise KontoFehler(f"{m} liest {k.ordner} noch nicht – erst „eltern anlegen“")
    if ja and "moderator" not in rollen:
        s.add(Rollenzuweisung(person_id=p.id, rolle="moderator", gruppe_id=k.gruppe_id))
        _ereignis(s, "moderator_ernannt", p.id, {"klasse": k.ordner})
    elif not ja and "moderator" in rollen:
        s.delete(rollen["moderator"])
        _ereignis(s, "moderator_entzogen", p.id, {"klasse": k.ordner})
    s.commit()
    return p


def verbindung_trennen(s: Session, v: Verbindung):
    """Remove an MCP connection with its codes and tokens (no commit)."""
    for tabelle in (OAuthCode, OAuthToken):
        for zeile in s.scalars(select(tabelle).where(tabelle.verbindung_id == v.id)):
            s.delete(zeile)
    s.delete(v)
