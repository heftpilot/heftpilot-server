"""Members of a class and invitations (step 19a, M4a; entwurf-19a-mitglieder.md).

Moderators remove members and name further moderators; everyone can leave
a class. Whoever has no role left loses the account (nothing of the person
stays, the scans stay as content of the class, Entscheidung 9). The last
moderator of a class is protected: first name another one.

Moderators invite by mail (7 days, once); the account and the role come
into being only when the invited person accepts on the page with the
privacy notice (Einladen statt Anlegen, entwurf-klassenverwaltung.md
decision 1). Until then only the address is stored, for this purpose, and
it goes with the invitation (accepted, withdrawn or expired). The audit log
has person ids, never mail addresses.
"""
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import anrede, app_zugang, lehrkraft, loeschliste, rollen
from heftpilot_server.konten import KontoFehler, konto_entfernen, mail_normal
from heftpilot_server.models import (Benachrichtigung, Dienst, Einladung, Ereignis, Fach,
                                     Fachpate, Klasse,
                                     Klassenleitung, Lehrauftrag, Person, Rollenzuweisung,
                                     UploadLink)

GUELTIG_TAGE = 7
PRO_TAG = 60                 # invitations per moderator and day (a whole class at once)
ROLLEN = {"eltern": "Eltern", "schueler": "Schüler ab 16", "moderator": "Moderator",
          "lehrkraft": "Lehrkraft"}


class MitgliedFehler(Exception):
    """Shown to the moderator (or the invited person) as it is."""


@dataclass
class Mitglied:
    person: Person
    rollen: set[str]
    seit: datetime | None = None
    # teacher of the school year: subjects taught ('lehrkraft' in rollen),
    # class teacher ('klassenleitung' in rollen)
    faecher: set[str] = field(default_factory=set)


def _zeit_der_id(u: uuid.UUID) -> datetime | None:
    """Roles have UUIDv7 ids, which carry the time they were given."""
    if u.version != 7:
        return None
    return datetime.fromtimestamp((u.int >> 80) / 1000, timezone.utc)


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID | None, k: Klasse, **daten):
    s.add(Ereignis(person_id=person_id, aktion=aktion, objekt="klassengruppe",
                   objekt_id=k.gruppe_id, daten=daten or None))


def aufraeumen(s: Session) -> int:
    """Expired invitations go, with their address (no commit)."""
    alt = s.scalars(select(Einladung).where(Einladung.gueltig_bis < an.jetzt())).all()
    for e in alt:
        s.delete(e)
    return len(alt)


def mitglieder(s: Session, k: Klasse) -> list[Mitglied]:
    """Members of the lasting class of [k] with their roles, by name."""
    nach_person: dict = {}
    for r, p in s.execute(select(Rollenzuweisung, Person).join(
            Person, Person.id == Rollenzuweisung.person_id).where(
            Rollenzuweisung.gruppe_id == k.gruppe_id)):
        m = nach_person.setdefault(p.id, Mitglied(p, set()))
        m.rollen.add(r.rolle)
        zeit = _zeit_der_id(r.id)
        if zeit and (m.seit is None or zeit < m.seit):
            m.seit = zeit
    # teachers of this school year
    for pid, faecher, leitung in lehrkraft.lehrkraefte(s, k):
        p = s.get(Person, pid)
        m = nach_person.setdefault(pid, Mitglied(p, set()))
        m.faecher = faecher
        if faecher:
            m.rollen.add("lehrkraft")
        if leitung:
            m.rollen.add("klassenleitung")
        seit = [x for x in s.scalars(select(Lehrauftrag.seit).where(
            Lehrauftrag.person_id == pid, Lehrauftrag.klasse_id == k.id)) if x]
        if seit and m.seit is None:
            m.seit = min(seit)
    return sorted(nach_person.values(), key=lambda m: m.person.anzeigename.lower())


def ist_mitglied(s: Session, person_id: uuid.UUID, k: Klasse) -> bool:
    """A role in the class of [k] or a teacher of the school year [k]."""
    return bool(rollen.rollen(s, person_id, k.id)) or lehrkraft.ist_lehrkraft(s, person_id, k.id)


def offene(s: Session, k: Klasse) -> list[Einladung]:
    aufraeumen(s)
    return s.scalars(select(Einladung).where(Einladung.gruppe_id == k.gruppe_id)
                     .order_by(Einladung.erstellt.desc())).all()


def einladen(s: Session, von: uuid.UUID, k: Klasse, mail: str, name: str, rolle: str,
             ab16: bool = False, faecher: list[str] | None = None,
             klassenleitung: bool = False, anrede_: str | None = None) -> tuple[Einladung, str]:
    """Invitation of [mail] to the class of [k] by moderator [von] (no
    commit). Returns it and the token for the link in the mail. An open
    invitation of the same address is replaced (new link, new 7 days).
    A teacher (rolle 'lehrkraft') comes with [faecher] and/or as class
    teacher, for the school year [k]. [anrede_] 'du' or 'sie'; None: Sie
    for teachers, du for the others (anrede.py)."""
    if not rollen.hat_rolle(s, von, k.id, "moderator"):
        raise MitgliedFehler("Einladen können nur Moderatoren der Klasse.")
    if rolle not in ROLLEN:
        raise MitgliedFehler("Rolle: Eltern, Schüler ab 16, Moderator oder Lehrkraft.")
    if anrede_ not in (None, *anrede.ANREDEN):
        raise MitgliedFehler("Anrede: du oder sie.")
    if rolle == "schueler" and not ab16:
        raise MitgliedFehler("Schüler nur ab 16 – bitte bestätigen, dass sie mindestens 16 sind.")
    faecher = sorted(set(faecher or [])) if rolle == "lehrkraft" else []
    if rolle == "lehrkraft":
        if not faecher and not klassenleitung:
            raise MitgliedFehler("Bitte die Fächer der Lehrkraft ankreuzen (oder Klassenleitung).")
        for f in faecher:
            if s.get(Fach, f) is None:
                raise MitgliedFehler(f"Fach {f} gibt es nicht.")
    try:
        m = mail_normal(mail)
    except KontoFehler as f:
        raise MitgliedFehler(str(f)) from None
    name = " ".join((name or "").split())[:80]
    if not name:
        raise MitgliedFehler("Bitte einen Namen angeben (so sehen ihn die Moderatoren).")
    p = s.scalar(select(Person).where(Person.email == m))
    if p is not None and rolle in rollen.rollen(s, p.id, k.id):
        raise MitgliedFehler(f"{m} ist schon {ROLLEN[rolle]} in dieser Klasse.")
    if p is not None and rolle == "lehrkraft" and \
            set(faecher) <= lehrkraft.lehr_faecher(s, p.id, k.id) and \
            (not klassenleitung or lehrkraft.ist_klassenleitung(s, p.id, k.id)):
        raise MitgliedFehler(f"{m} hat diese Fächer in dieser Klasse schon.")
    heute = s.scalar(select(func.count()).select_from(Ereignis).where(
        Ereignis.person_id == von, Ereignis.aktion == "eingeladen",
        Ereignis.zeit > an.jetzt() - timedelta(days=1)))
    if heute >= PRO_TAG:
        raise MitgliedFehler(f"Höchstens {PRO_TAG} Einladungen am Tag.")
    aufraeumen(s)
    e = s.scalar(select(Einladung).where(Einladung.gruppe_id == k.gruppe_id,
                                         Einladung.email == m))
    if e is None:
        e = Einladung(gruppe_id=k.gruppe_id, email=m)
        s.add(e)
    token = an.zufall()
    e.anzeigename, e.rolle, e.eingeladen_von = name, rolle, von
    e.faecher = faecher or None
    e.klassenleitung = rolle == "lehrkraft" and klassenleitung
    e.anrede = anrede_ or anrede.vorgabe(rolle)
    e.token_sha256, e.erstellt = an.streuwert(token), an.jetzt()
    e.gueltig_bis = an.jetzt() + timedelta(days=GUELTIG_TAGE)
    s.flush()
    _ereignis(s, "eingeladen", von, k, einladung=str(e.id), rolle=rolle,
              **({"faecher": faecher, "klassenleitung": e.klassenleitung}
                 if rolle == "lehrkraft" else {}))
    return e, token


def einladung_schicken(s: Session, e: Einladung, k: Klasse, von_name: str, link: str) -> bool:
    """The invitation mail with [link]; False if it did not go out."""
    from heftpilot_server import mail
    from heftpilot_server.lesen import klassenname
    t = lambda du, sie: anrede.text(e, du, sie)  # noqa: E731
    try:
        return mail.senden(
            f"Heftpilot: Einladung in die {klassenname(k)}",
            t(f"Hallo {e.anzeigename},\n\n{von_name} lädt dich",
              f"Guten Tag {e.anzeigename},\n\n{von_name} lädt Sie")
            + f" bei Heftpilot in die {klassenname(k)} ein ({ROLLEN[e.rolle]}"
            + (f": {lehrkraft.faecher_text(s, e.faecher)}" if e.faecher else "")
            + (", Klassenleitung" if e.klassenleitung else "")
            + "). Heftpilot sammelt die "
            "Hefteinträge der Klasse als Abschriften zum Nachlesen und zum Üben in der App. "
            "Es ist eine Initiative von Eltern, keine Einrichtung der Schule; was beim "
            "Beitreten gespeichert wird, steht vor dem Beitreten auf der Seite.\n\n"
            f"Zum Beitreten (gilt {GUELTIG_TAGE} Tage und nur einmal):\n{link}\n\n"
            + t("Erst wenn du dort auf „Beitreten“ tippst, entsteht dein Konto. Möchtest du "
                "nicht, ignoriere diese Mail – deine Adresse wird",
                "Erst wenn Sie dort auf „Beitreten“ tippen, entsteht Ihr Konto. Möchten Sie "
                "nicht, ignorieren Sie diese Mail einfach – Ihre Adresse wird")
            + f" nach {GUELTIG_TAGE} Tagen gelöscht.\n", e.email)
    except mail.MailFehler:
        return False


def finden(s: Session, token: str) -> Einladung | None:
    if not an.TOKEN_ZEICHEN.match(token or ""):
        return None
    e = s.scalar(select(Einladung).where(Einladung.token_sha256 == an.streuwert(token)))
    if e is None or an.utc(e.gueltig_bis) < an.jetzt():
        return None
    return e


def klasse_von(s: Session, e: Einladung) -> Klasse:
    """The newest school year of the invitation's class (for its name)."""
    return s.scalar(select(Klasse).where(Klasse.gruppe_id == e.gruppe_id)
                    .order_by(Klasse.schuljahr.desc()))


def annehmen(s: Session, e: Einladung, zusage: bool = False) -> tuple[Person, bool]:
    """Accept [e] (no commit): account if there is none, the role (a
    moderator also reads the class), invitation and address gone. [zusage]:
    confirmed on the page – parent and legal guardian, or pupil from 16 –
    kept in the log. Returns (person, newly created)."""
    k = klasse_von(s, e)
    p = s.scalar(select(Person).where(Person.email == e.email))
    neu = p is None
    if neu:
        # an existing account keeps the address its owner chose
        p = Person(email=e.email, anzeigename=e.anzeigename, anrede=e.anrede)
        s.add(p)
        s.flush()
        s.add(Benachrichtigung(person_id=p.id, neue_inhalte=True))
    if e.rolle == "lehrkraft":
        # at the school year, no role in the lasting class (entwurf-lehrkraft.md)
        for f in e.faecher or []:
            if s.get(Lehrauftrag, (p.id, k.id, f)) is None:
                s.add(Lehrauftrag(person_id=p.id, klasse_id=k.id, fach_id=f, seit=an.jetzt()))
        if e.klassenleitung and s.get(Klassenleitung, (p.id, k.id)) is None:
            s.add(Klassenleitung(person_id=p.id, klasse_id=k.id, seit=an.jetzt()))
    else:
        leser = "schueler" if e.rolle == "schueler" else "eltern"
        if not rollen.rollen(s, p.id, k.id) & {"eltern", "schueler"}:
            rollen.vergeben(s, p.id, k, leser)
        if e.rolle == "moderator":
            rollen.vergeben(s, p.id, k, "moderator")
    _ereignis(s, "einladung_angenommen", p.id, k, einladung=str(e.id), rolle=e.rolle,
              konto_neu=neu, zusage=zusage)
    s.delete(e)
    return p, neu


def zurueckziehen(s: Session, von: uuid.UUID, e: Einladung) -> None:
    k = klasse_von(s, e)
    if not rollen.hat_rolle(s, von, k.id, "moderator"):
        raise MitgliedFehler("Zurückziehen können nur Moderatoren der Klasse.")
    _ereignis(s, "einladung_zurueckgezogen", von, k, einladung=str(e.id))
    s.delete(e)


# ------------------------------------------------- removing and moderators

def _nur_moderatoren(s: Session, von: uuid.UUID, k: Klasse, was: str) -> None:
    if not rollen.hat_rolle(s, von, k.id, "moderator"):
        raise MitgliedFehler(f"{was} können nur Moderatoren der Klasse.")


def _letzter_moderator(s: Session, person_id: uuid.UUID, k: Klasse) -> bool:
    return (rollen.hat_rolle(s, person_id, k.id, "moderator")
            and rollen.anzahl(s, k, "moderator") <= 1)


def rollen_nehmen(s: Session, p: Person, k: Klasse) -> bool:
    """All roles of [p] in the class of [k] go, with its app access and
    upload links there;
    without any role left the account goes too. True if it went. Also when
    a backup is played back (loeschliste.anwenden)."""
    loeschliste.merken(s, "mitglied", p.id, gruppe=k.gruppe_id)
    for r in s.scalars(select(Rollenzuweisung).where(
            Rollenzuweisung.person_id == p.id, Rollenzuweisung.gruppe_id == k.gruppe_id)):
        s.delete(r)
    app_zugang.entfernen(s, p.id, k.gruppe_id)
    jahre = select(Klasse.id).where(Klasse.gruppe_id == k.gruppe_id)
    s.execute(UploadLink.__table__.delete().where(UploadLink.person_id == p.id,
                                                  UploadLink.klasse_id.in_(jahre)))
    # as teacher: subjects and class teacher in all years of the class
    s.execute(Lehrauftrag.__table__.delete().where(Lehrauftrag.person_id == p.id,
                                                   Lehrauftrag.klasse_id.in_(jahre)))
    s.execute(Klassenleitung.__table__.delete().where(Klassenleitung.person_id == p.id,
                                                      Klassenleitung.klasse_id.in_(jahre)))
    # Heftdienst: the family's duties are free again
    s.execute(Dienst.__table__.delete().where(Dienst.person_id == p.id,
                                              Dienst.klasse_id.in_(jahre)))
    s.execute(Fachpate.__table__.delete().where(Fachpate.person_id == p.id,
                                                Fachpate.klasse_id.in_(jahre)))
    s.flush()
    for tabelle in (Rollenzuweisung, Lehrauftrag, Klassenleitung):
        if s.scalar(select(func.count()).select_from(tabelle).where(
                tabelle.person_id == p.id)):
            return False
    konto_entfernen(s, p)
    return True


def entfernen(s: Session, von: uuid.UUID, k: Klasse, person_id: uuid.UUID) -> bool:
    """Moderator [von] removes [person_id] from the class of [k] (no
    commit). True if the account went with it."""
    _nur_moderatoren(s, von, k, "Entfernen")
    if person_id == von:
        raise MitgliedFehler(anrede.text(
            s.get(Person, von),
            "Dich selbst nimmst du unter „Mein Konto“ (unten auf der Übersicht) heraus",
            "Sich selbst nehmen Sie unter „Mein Konto“ (unten auf der Übersicht) heraus")
            + " („Klasse verlassen“).")
    p = s.get(Person, person_id)
    if p is None or not ist_mitglied(s, person_id, k):
        raise MitgliedFehler("Diese Person ist nicht mehr Mitglied der Klasse.")
    if _letzter_moderator(s, person_id, k):
        raise MitgliedFehler("Der letzte Moderator bleibt – erst einen anderen ernennen.")
    _ereignis(s, "mitglied_entfernt", von, k, person=str(person_id))
    return rollen_nehmen(s, p, k)


def moderator_setzen(s: Session, von: uuid.UUID, k: Klasse, person_id: uuid.UUID,
                     ja: bool) -> None:
    """Moderator [von] names [person_id] moderator (ja) or takes the role
    back (no commit). Only for members who read the class."""
    _nur_moderatoren(s, von, k, "Moderatoren ernennen")
    vorhanden = rollen.rollen(s, person_id, k.id)
    if not vorhanden & {"eltern", "schueler"}:
        raise MitgliedFehler("Moderator werden kann nur, wer Mitglied der Klasse ist.")
    if ja and "moderator" not in vorhanden:
        rollen.vergeben(s, person_id, k, "moderator")
        _ereignis(s, "moderator_ernannt", von, k, person=str(person_id))
    elif not ja and "moderator" in vorhanden:
        if _letzter_moderator(s, person_id, k):
            raise MitgliedFehler("Der letzte Moderator bleibt – erst einen anderen ernennen.")
        s.delete(rollen.zuweisung(s, person_id, k, "moderator"))
        _ereignis(s, "moderator_entzogen", von, k, person=str(person_id))


def leserolle_setzen(s: Session, von: uuid.UUID, k: Klasse, person_id: uuid.UUID,
                     rolle: str, ab16: bool = False) -> None:
    """Parent ↔ pupil from 16 (no commit); a moderator role stays. A pupil
    only with the confirmation that they are at least 16."""
    _nur_moderatoren(s, von, k, "Rollen ändern")
    if rolle not in ("eltern", "schueler"):
        raise MitgliedFehler("Rolle: Eltern oder Schüler ab 16.")
    if rolle == "schueler" and not ab16:
        raise MitgliedFehler("Schüler nur ab 16 – bitte bestätigen, dass sie mindestens 16 sind.")
    vorhanden = rollen.rollen(s, person_id, k.id) & {"eltern", "schueler"}
    if not vorhanden:
        raise MitgliedFehler("Die Rolle ändern geht nur bei Mitgliedern der Klasse.")
    if rolle in vorhanden:
        return
    for alt in vorhanden:
        s.delete(rollen.zuweisung(s, person_id, k, alt))
    s.flush()
    rollen.vergeben(s, person_id, k, rolle)
    _ereignis(s, "rolle_geaendert", von, k, person=str(person_id), rolle=rolle)


def anrede_setzen(s: Session, von: uuid.UUID, k: Klasse, person_id: uuid.UUID,
                  wert: str) -> None:
    """du or Sie for a member of the class (no commit); a moderator sets it,
    the person can change it again under „Mein Konto“."""
    _nur_moderatoren(s, von, k, "die Anrede ändern")
    if wert not in anrede.ANREDEN:
        raise MitgliedFehler("Anrede: du oder sie.")
    if not ist_mitglied(s, person_id, k):
        raise MitgliedFehler("Die Anrede ändern geht nur bei Mitgliedern der Klasse.")
    s.get(Person, person_id).anrede = wert
    _ereignis(s, "anrede_geaendert", von, k, person=str(person_id), anrede=wert)


def lehrauftrag_setzen(s: Session, von: uuid.UUID, k: Klasse, person_id: uuid.UUID,
                       faecher: list[str], klassenleitung: bool) -> bool:
    """Subjects and class teacher of a teacher in school year [k] as given
    (no commit). Nothing left: the teacher leaves the class (and the account
    goes if it has no other class) – returns True then."""
    _nur_moderatoren(s, von, k, "Lehrkräfte bearbeiten")
    if not lehrkraft.ist_lehrkraft(s, person_id, k.id):
        raise MitgliedFehler("Das ist keine Lehrkraft dieser Klasse.")
    neu = set(faecher)
    for f in neu:
        if s.get(Fach, f) is None:
            raise MitgliedFehler(f"Fach {f} gibt es nicht.")
    p = s.get(Person, person_id)
    if not neu and not klassenleitung:
        return rollen_nehmen(s, p, k)
    for a in s.scalars(select(Lehrauftrag).where(Lehrauftrag.person_id == person_id,
                                                 Lehrauftrag.klasse_id == k.id)):
        if a.fach_id not in neu:
            s.delete(a)
    for f in neu - lehrkraft.lehr_faecher(s, person_id, k.id):
        s.add(Lehrauftrag(person_id=person_id, klasse_id=k.id, fach_id=f, seit=an.jetzt()))
    leitung = s.get(Klassenleitung, (person_id, k.id))
    if klassenleitung and leitung is None:
        s.add(Klassenleitung(person_id=person_id, klasse_id=k.id, seit=an.jetzt()))
    elif not klassenleitung and leitung is not None:
        s.delete(leitung)
    _ereignis(s, "lehrauftrag_geaendert", von, k, person=str(person_id),
              faecher=sorted(neu), klassenleitung=klassenleitung)
    return False


def austreten(s: Session, p: Person, k: Klasse) -> bool:
    """[p] leaves the class of [k] (no commit). True if the account went
    with it (no other class)."""
    if not ist_mitglied(s, p.id, k):
        raise MitgliedFehler(anrede.text(p, "Du bist nicht Mitglied dieser Klasse.",
                                         "Sie sind nicht Mitglied dieser Klasse."))
    if _letzter_moderator(s, p.id, k):
        raise MitgliedFehler(anrede.text(
            p, "Du bist der letzte Moderator der Klasse – ernenne erst unter „Mitglieder“ einen "
               "anderen, dann kannst du austreten.",
            "Sie sind der letzte Moderator der Klasse – ernennen Sie erst unter „Mitglieder“ "
            "einen anderen, dann können Sie austreten."))
    _ereignis(s, "ausgetreten", p.id, k)
    return rollen_nehmen(s, p, k)
