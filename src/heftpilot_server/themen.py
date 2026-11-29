"""Topics of a notebook (step 3 of entwurf-themen.md): a number like a
chapter in a book (`I.5`, `1`, `2.3`) and a name; entries belong to at most
one. In the file the header says `themanummer:` and `thema:` (Format 9);
the import finds the topic by number or name in the notebook, or creates it.
"""
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server.models import Dokument, Ereignis, Heft, Klasse, Thema

ROEMISCH = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


class ThemaFehler(Exception):
    """Shown to the moderator as it is."""


def _roemisch(text: str) -> int | None:
    if not text or any(z not in ROEMISCH for z in text):
        return None
    wert = 0
    for i, z in enumerate(text):
        n = ROEMISCH[z]
        wert += -n if i + 1 < len(text) and ROEMISCH[text[i + 1]] > n else n
    return wert


def sortierung(t: Thema) -> tuple:
    """Natural order: by number part by part (1.2 before 1.10, IV before
    IX), topics without number after them (by position, then name)."""
    if not t.nummer:
        return (1, (), t.position if t.position is not None else 10 ** 6, t.name.lower())
    teile = []
    for teil in t.nummer.split("."):
        r = _roemisch(teil)
        m = re.match(r"^(\d+)(\D*)$", teil)
        teile.append((r, "") if r is not None else
                     ((int(m.group(1)), m.group(2)) if m else (10 ** 6, teil)))
    return (0, tuple(teile), t.position or 0, t.name.lower())


def anzeige(t: Thema | None) -> str:
    if t is None:
        return "ohne Thema"
    return f"{t.nummer} {t.name}" if t.nummer else t.name


def themen(s: Session, h: Heft) -> list[Thema]:
    """The topics of [h] in order: sorted by hand if someone did (positions),
    else by number."""
    liste = s.scalars(select(Thema).where(Thema.heft_id == h.id)).all()
    if any(t.position is not None for t in liste):
        return sorted(liste, key=lambda t: (t.position is None, t.position or 0, sortierung(t)))
    return sorted(liste, key=sortierung)


def neu_ordnen(s: Session, person_id: uuid.UUID, objekte: list, art: str) -> None:
    """Order by hand: [objekte] (topics of a notebook, or entries of a
    topic) get the positions 1, 2, 3 … in this order (no commit)."""
    for i, o in enumerate(objekte, 1):
        o.position = i
    if objekte:
        s.add(Ereignis(person_id=person_id, aktion=f"{art}_sortiert", objekt=art,
                       objekt_id=objekte[0].id, daten={"anzahl": len(objekte)}))


def verschoben(liste: list, obj, richtung: int) -> list:
    """[liste] with [obj] one place up (-1) or down (+1)."""
    liste = list(liste)
    i = liste.index(obj)
    j = max(0, min(len(liste) - 1, i + richtung))
    liste[i], liste[j] = liste[j], liste[i]
    return liste


def heft_von(s: Session, k: Klasse, fach_id: str, nummer: int) -> Heft | None:
    return s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach_id,
                                       Heft.nummer == nummer))


def finden_oder_anlegen(s: Session, h: Heft, nummer: str | None, name: str | None,
                        speichern: bool = True) -> Thema:
    """The topic of [h] with this number (or, without one, this name);
    created if there is none (no commit; without [speichern] not even a
    flush – the import is in the middle of an entry)."""
    nummer = (nummer or "").strip() or None
    name = " ".join((name or "").split())[:80] or None
    if nummer:
        t = s.scalar(select(Thema).where(Thema.heft_id == h.id, Thema.nummer == nummer))
    else:
        t = s.scalar(select(Thema).where(Thema.heft_id == h.id,
                                         func.lower(Thema.name) == (name or "").lower()))
    if t is None:
        t = Thema(heft=h, nummer=nummer, name=name or f"Thema {nummer}")
        s.add(t)
        if speichern:
            s.flush()
    elif name and t.name != name and nummer:
        t.name = name                       # the newest file names it
    return t


def pruefen_eingabe(nummer: str, name: str) -> tuple[str | None, str]:
    import heftpilot_format.parser as p
    nummer = (nummer or "").strip() or None
    name = " ".join((name or "").split())[:80]
    if not name:
        raise ThemaFehler("Bitte einen Namen angeben, z. B. „Römische Zahlzeichen“.")
    if nummer and not p.THEMANUMMER.match(nummer):
        raise ThemaFehler("Nummer: Ziffern bzw. römische Zahlen mit Punkten, z. B. 1, I.5, 2.3.")
    return nummer, name


def anlegen(s: Session, person_id: uuid.UUID, h: Heft, nummer: str, name: str) -> Thema:
    nummer, name = pruefen_eingabe(nummer, name)
    if nummer and s.scalar(select(Thema.id).where(Thema.heft_id == h.id,
                                                  Thema.nummer == nummer)):
        raise ThemaFehler(f"Im Heft gibt es schon ein Thema {nummer}.")
    t = Thema(heft_id=h.id, nummer=nummer, name=name)
    s.add(t)
    s.flush()
    s.add(Ereignis(person_id=person_id, aktion="thema_angelegt", objekt="thema", objekt_id=t.id,
                   daten={"nummer": nummer, "name": name}))
    return t


def aendern(s: Session, person_id: uuid.UUID, t: Thema, nummer: str, name: str) -> None:
    nummer, name = pruefen_eingabe(nummer, name)
    if nummer and s.scalar(select(Thema.id).where(Thema.heft_id == t.heft_id,
                                                  Thema.nummer == nummer, Thema.id != t.id)):
        raise ThemaFehler(f"Im Heft gibt es schon ein Thema {nummer}.")
    t.nummer, t.name = nummer, name
    s.add(Ereignis(person_id=person_id, aktion="thema_geaendert", objekt="thema", objekt_id=t.id,
                   daten={"nummer": nummer, "name": name}))


def eintraege(s: Session, t: Thema) -> list[Dokument]:
    return s.scalars(select(Dokument).where(Dokument.thema_id == t.id)).all()


def loeschen(s: Session, person_id: uuid.UUID, t: Thema) -> None:
    """Only an empty topic (no entry in it, also none taken out of the app)."""
    if eintraege(s, t):
        raise ThemaFehler(f"„{anzeige(t)}“ hat noch Einträge – erst anderen Themen zuweisen.")
    s.add(Ereignis(person_id=person_id, aktion="thema_geloescht", objekt="thema", objekt_id=t.id,
                   daten={"nummer": t.nummer, "name": t.name}))
    s.delete(t)


def zuweisen(s: Session, person_id: uuid.UUID, dokumente: list[Dokument],
             t: Thema | None) -> int:
    """Entries into topic [t] (None: without topic); no commit. The header of
    their files says so from now on (export, mirror, packages)."""
    for d in dokumente:
        d.thema = t
        s.add(Ereignis(person_id=person_id, aktion="thema_zugewiesen", objekt="dokument",
                       objekt_id=d.id, daten={"thema": anzeige(t)}))
    return len(dokumente)
