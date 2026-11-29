"""Heftdienst (Konzept-plattform 17.8, entwurf-heftdienst.md): families
photograph the notebook of a subject for one week, take free duties
themselves up to the next holidays and give them back; moderators choose the
subjects, fill gaps and reassign. Names only for moderators – a family sees
"frei", "vergeben" or its own duty.
"""
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import anmeldung as an
from heftpilot_server import anrede, ferien, rollen
from heftpilot_server.models import Dienst, Ereignis, Fach, Fachpate, Heft, Klasse, Person


class DienstFehler(Exception):
    """Shown on the page as it is."""


@dataclass(frozen=True)
class Woche:
    jahr: int
    woche: int
    montag: date

    @property
    def text(self) -> str:
        freitag = self.montag + timedelta(days=4)
        return f"KW {self.woche} · {self.montag:%d.%m.}–{freitag:%d.%m.}"


def heute() -> date:
    """Today in the server's view (replaced in the tests)."""
    return an.jetzt().date()


def woche_von(tag: date) -> Woche:
    jahr, woche, _ = tag.isocalendar()
    return Woche(jahr, woche, tag - timedelta(days=tag.weekday()))


def wochen(heute: date) -> list[Woche]:
    """This week and the following ones up to the next holidays (decision
    2); weeks without a school day are left out."""
    erste = woche_von(heute)
    ende = ferien.naechste_ferien(heute + timedelta(days=1)) or heute + timedelta(weeks=8)
    ergebnis, montag = [], erste.montag
    while montag < ende:
        if ferien.schultage(montag):
            ergebnis.append(woche_von(montag))
        montag += timedelta(weeks=1)
    return ergebnis


def ist_an(k: Klasse) -> bool:
    return bool(k.heftdienst_faecher)


def faecher(s: Session, k: Klasse) -> list[Fach]:
    """Subjects with duties, by name."""
    alle = [s.get(Fach, f) for f in k.heftdienst_faecher or []]
    return sorted((f for f in alle if f is not None), key=lambda f: f.name)


def vorschlag(s: Session, k: Klasse) -> list[str]:
    """Subjects with a notebook in Heftpilot (decision 5: preselected)."""
    return sorted(set(s.scalars(select(Heft.fach_id).where(Heft.klasse_id == k.id))))


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID | None, k: Klasse, **daten):
    s.add(Ereignis(person_id=person_id, aktion=aktion, objekt="klasse", objekt_id=k.id,
                   daten=daten or None))


def darf_dienst(s: Session, person_id: uuid.UUID, k: Klasse) -> bool:
    """Whoever photographs in the class (parents, pupils from 16, moderators)
    can be in the Heftcrew."""
    from heftpilot_server.scans import HOCHLADEN
    return rollen.hat_rolle(s, person_id, k.id, *HOCHLADEN)


def alle_faecher(s: Session) -> list[tuple[str, str]]:
    """School subjects to choose from: the known ones and those in the
    database, as (id, name) by name."""
    namen = dict(fmt.FAECHER)
    namen.update({f.id: f.name for f in s.scalars(select(Fach))})
    return sorted(namen.items(), key=lambda x: x[1])


def faecher_setzen(s: Session, von: uuid.UUID, k: Klasse, auswahl: list[str]) -> None:
    """Moderator chooses the subjects with duties (no commit); empty = off.
    A known subject without a row yet gets one."""
    if not rollen.hat_rolle(s, von, k.id, "moderator"):
        raise DienstFehler("Die Fächer wählen die Moderatoren der Klasse.")
    bekannt = dict(alle_faecher(s))
    gueltig = sorted({f for f in auswahl if f in bekannt})
    for f in gueltig:
        if s.get(Fach, f) is None:
            s.add(Fach(id=f, name=bekannt[f]))
    s.flush()
    k.heftdienst_faecher = gueltig or None
    _ereignis(s, "heftdienst_faecher", von, k, faecher=gueltig)


# ------------------------------------------- Fachpate (by subject, 17.10.)

def paten(s: Session, k: Klasse) -> dict[str, Fachpate]:
    """Subject → its Fachpate (the family for the whole school year)."""
    return {p.fach_id: p for p in s.scalars(select(Fachpate).where(Fachpate.klasse_id == k.id))}


def pate_uebernehmen(s: Session, person_id: uuid.UUID, k: Klasse, fach: str,
                     fuer: uuid.UUID | None = None) -> Fachpate:
    """[person_id] takes [fach] for the school year (no commit) – or a
    moderator gives it to [fuer] or reassigns it."""
    if fach not in (k.heftdienst_faecher or []):
        raise DienstFehler("Dieses Fach fotografiert die Heftcrew der Klasse nicht.")
    ziel = fuer or person_id
    moderator = rollen.hat_rolle(s, person_id, k.id, "moderator")
    if ziel != person_id and not moderator:
        raise DienstFehler("Andere eintragen können nur Moderatoren.")
    if not darf_dienst(s, ziel, k):
        raise DienstFehler("In der Heftcrew sind die Familien der Klasse.")
    p = s.get(Fachpate, (k.id, fach))
    if p is not None and p.person_id != ziel and not moderator:
        raise DienstFehler("Dieses Fach hat schon eine andere Familie.")
    if p is None:
        p = Fachpate(klasse_id=k.id, fach_id=fach)
        s.add(p)
    p.person_id, p.eingetragen_von, p.seit = ziel, person_id, an.jetzt()
    _ereignis(s, "heftdienst_fach_uebernommen", person_id, k, fach=fach)
    return p


def pate_abgeben(s: Session, person_id: uuid.UUID, k: Klasse, fach: str) -> None:
    """The family gives the subject back, or a moderator takes it away (no
    commit); single weeks it covered stay."""
    p = s.get(Fachpate, (k.id, fach))
    if p is None:
        return
    if p.person_id != person_id and not rollen.hat_rolle(s, person_id, k.id, "moderator"):
        raise DienstFehler("Abgeben kann die Familie des Fachs oder ein Moderator.")
    _ereignis(s, "heftdienst_fach_abgegeben", person_id, k, fach=fach)
    s.delete(p)


@dataclass
class Zelle:
    """Who photographs [fach] in a week: [person] (None = free), whether as
    Fachpate, the week row if there is one."""
    person: uuid.UUID | None
    pate: bool
    dienst: Dienst | None


def plan(s: Session, k: Klasse, liste: list[Woche]) -> dict[tuple[str, int, int], Zelle]:
    """Who has which subject in the weeks [liste], by (subject, year, week):
    a week row first, else the Fachpate, else free."""
    paten_ = paten(s, k)
    zeilen = {(d.fach_id, d.jahr, d.woche): d
              for d in s.scalars(select(Dienst).where(Dienst.klasse_id == k.id))}
    erg = {}
    for w in liste:
        for f in k.heftdienst_faecher or []:
            d = zeilen.get((f, w.jahr, w.woche))
            if d is not None:
                erg[(f, w.jahr, w.woche)] = Zelle(d.person_id, False, d)
            elif f in paten_:
                erg[(f, w.jahr, w.woche)] = Zelle(paten_[f].person_id, True, None)
            else:
                erg[(f, w.jahr, w.woche)] = Zelle(None, False, None)
    return erg


def zustaendig(s: Session, k: Klasse, fach: str, w: Woche) -> uuid.UUID | None:
    """Who photographs [fach] in week [w]; None for a subject the Heftcrew
    does not take."""
    zelle = plan(s, k, [w]).get((fach, w.jahr, w.woche))
    return zelle.person if zelle else None


def _pruefen(s: Session, k: Klasse, fach: str, w: Woche, heute: date) -> None:
    if fach not in (k.heftdienst_faecher or []):
        raise DienstFehler("Dieses Fach fotografiert die Heftcrew der Klasse nicht.")
    if w not in wochen(heute):
        raise DienstFehler("Eintragen geht nur für diese Woche und die Wochen bis zu den "
                           "nächsten Ferien.")


def _zeile(s: Session, k: Klasse, fach: str, w: Woche) -> Dienst | None:
    return s.scalar(select(Dienst).where(Dienst.klasse_id == k.id, Dienst.fach_id == fach,
                                         Dienst.jahr == w.jahr, Dienst.woche == w.woche))


def eintragen(s: Session, person_id: uuid.UUID, k: Klasse, fach: str, w: Woche,
              tag: date | None = None, fuer: uuid.UUID | None = None) -> Dienst:
    """[person_id] takes the free week (no commit) – or a moderator gives it
    to [fuer] (decision 1: moderators fill gaps). A week of a subject with a
    Fachpate is free only if the Fachpate gave it back."""
    _pruefen(s, k, fach, w, tag or heute())
    ziel = fuer or person_id
    moderator = rollen.hat_rolle(s, person_id, k.id, "moderator")
    if ziel != person_id and not moderator:
        raise DienstFehler("Andere eintragen können nur Moderatoren.")
    if not darf_dienst(s, ziel, k):
        raise DienstFehler("In der Heftcrew sind die Familien der Klasse.")
    jetzt_ = zustaendig(s, k, fach, w)
    if jetzt_ == ziel:
        return _zeile(s, k, fach, w) or Dienst(klasse_id=k.id, fach_id=fach, jahr=w.jahr,
                                                woche=w.woche, person_id=ziel)
    if jetzt_ is not None and not moderator:
        raise DienstFehler("Diesen Dienst hat schon eine andere Familie.")
    d = _zeile(s, k, fach, w)
    if d is None:
        d = Dienst(klasse_id=k.id, fach_id=fach, jahr=w.jahr, woche=w.woche)
        s.add(d)
    d.person_id, d.eingetragen_von, d.eingetragen = ziel, person_id, an.jetzt()
    _ereignis(s, "heftdienst_eingetragen", person_id, k, fach=fach, jahr=w.jahr, woche=w.woche)
    return d


def woche_freigeben(s: Session, person_id: uuid.UUID, k: Klasse, fach: str, w: Woche) -> None:
    """Give one week back (decision 4) – whoever has it or a moderator (no
    commit). With a Fachpate the week stays free (a row without a person);
    without one the row goes."""
    wer = zustaendig(s, k, fach, w)
    if wer is None:
        return
    if wer != person_id and not rollen.hat_rolle(s, person_id, k.id, "moderator"):
        raise DienstFehler("Freigeben kann die eingetragene Familie oder ein Moderator.")
    d = _zeile(s, k, fach, w)
    if fach in paten(s, k):
        if d is None:
            d = Dienst(klasse_id=k.id, fach_id=fach, jahr=w.jahr, woche=w.woche)
            s.add(d)
        d.person_id, d.eingetragen_von, d.eingetragen = None, person_id, an.jetzt()
    elif d is not None:
        s.delete(d)
    _ereignis(s, "heftdienst_freigegeben", person_id, k, fach=fach, jahr=w.jahr, woche=w.woche)


def meine(s: Session, person_id: uuid.UUID, k: Klasse, w: Woche) -> list[Fach]:
    """Subjects [person_id] has in week [w] (Fachpate or single week)."""
    return [s.get(Fach, f) for (f, _, _), z in sorted(plan(s, k, [w]).items())
            if z.person == person_id]


# --------------------------------------------------------- gaps (H2)

TAGE = ("Mo", "Di", "Mi", "Do", "Fr")


# usual short and long names in timetables (WebUntis, school plans) for known
# subjects
KUERZEL = {"mathematik": "mathe", "erdkunde": "geographie", "nt": "natur-und-technik",
           "m": "mathe", "ma": "mathe", "d": "deutsch", "de": "deutsch", "e": "englisch",
           "en": "englisch", "geo": "geographie", "ek": "geographie", "b": "biologie",
           "bio": "biologie", "mu": "musik", "ku": "kunst", "nut": "natur-und-technik",
           "hsu": "heimat-und-sachunterricht", "su": "sachunterricht"}


def _fach_zu(s: Session, zelle: str) -> str | None:
    """Subject of a timetable cell ('Englisch', 'englisch', 'Geo', 'M')."""
    zelle = " ".join((zelle or "").split()).lower()
    if not zelle:
        return None
    alle = alle_faecher(s)
    if zelle in KUERZEL and KUERZEL[zelle] in dict(alle):
        return KUERZEL[zelle]
    for fid, name in alle:
        if zelle in (fid.lower(), name.lower()):
            return fid
    if len(zelle) >= 3:
        for fid, name in alle:
            if name.lower().startswith(zelle):
                return fid
    return None


def aehnliche(s: Session, text: str, n: int = 3) -> list[str]:
    """Subject names close to [text] (typo, unknown short name)."""
    import difflib
    namen = dict(alle_faecher(s))
    woerter = {name.lower(): name for name in namen.values()}
    woerter.update({k: namen[f] for k, f in KUERZEL.items() if f in namen})
    erg: list[str] = []
    for w in difflib.get_close_matches(text.lower(), list(woerter), n=n * 2, cutoff=0.6):
        if woerter[w] not in erg:
            erg.append(woerter[w])
    return erg[:n]


TEXT_MAX = 40                                 # a part without a subject, e.g. "Lernzeit"


def teile(s: Session, zelle: str) -> list[tuple[str | None, str]]:
    """Parts of a timetable cell, groups split by "/" ('Englisch',
    'K/Ev/Eth'): (subject id, its name) or (None, the text) for a lesson
    without notebook contents (Sport, Lernzeit) – shown, never a gap."""
    namen = dict(alle_faecher(s))
    erg: list[tuple[str | None, str]] = []
    for t in (zelle or "").replace("|", " ").split("/"):
        t = " ".join(t.split())[:TEXT_MAX].strip()
        fach = _fach_zu(s, t) if t else None
        teil = (fach, namen[fach]) if fach else (None, t)
        if t and teil not in erg:
            erg.append(teil)
    return erg


def zelle_text(liste: list[tuple[str | None, str]]) -> str:
    return " / ".join(t for _, t in liste)


def stunden(s: Session, k: Klasse) -> dict[int, set[str]]:
    """Weekday (0 = Monday) → subjects in the timetable of `klasse.md`."""
    erg: dict[int, set[str]] = {}
    for zeile in k.stundenplan or []:
        for i, tag in enumerate(TAGE):
            for fach, _ in teile(s, str(zeile.get(tag, ""))):
                if fach:
                    erg.setdefault(i, set()).add(fach)
    return erg


@dataclass(frozen=True)
class Luecke:
    fach: str
    tag: date


def lektionen(s: Session, k: Klasse, w: Woche) -> dict[tuple[date, str], list[int | None]]:
    """(day, subject) → its lessons that day in week [w]: from the calendar
    if it has the week (cancelled lessons left out; None per lesson, it has
    no numbers), else the lesson numbers from the timetable of the class on
    the school days (None for a row without number)."""
    from heftpilot_server import webuntis
    erg: dict[tuple[date, str], list[int | None]] = {}
    aus_kalender = webuntis.stunden_der_woche(s, k, w.montag, einzeln=True)
    if aus_kalender is not None:
        for t, f in aus_kalender:
            if not ferien.schulfrei(t):
                erg.setdefault((t, f), []).append(None)
        return erg
    nummern: dict[int, dict[str, list[int | None]]] = {}
    for nr, tage in sorted(raster(s, k).items()):
        for wd, liste in tage.items():
            for f, _ in liste:
                if f:
                    nummern.setdefault(wd, {}).setdefault(f, []).append(nr)
    for wd, faecher_ in stunden(s, k).items():        # rows without a number
        for f in faecher_:
            nummern.setdefault(wd, {}).setdefault(f, [None])
    for t in ferien.schultage(w.montag):
        for f, liste in sorted(nummern.get(t.weekday(), {}).items()):
            erg[(t, f)] = liste
    return erg


def wirkung(meldungen_: list, tag: date, fach: str, liste: list[int | None]) -> str | None:
    """'ausfall' or 'nichts' if lesson(s) [liste] of [fach] on [tag] leave
    nothing to photograph after the reports, else None. A report with a
    lesson counts once every lesson of the subject that day is reported
    (without numbers – calendar – by count)."""
    if any(m.tag == tag and m.fach_id is None and m.art == "ausfall" for m in meldungen_):
        return "ausfall"
    eigene = [m for m in meldungen_ if m.tag == tag and m.fach_id == fach
              and m.art in ("ausfall", "nichts")]
    ganz = [m.art for m in eigene if m.stunde is None]
    if ganz:
        return ganz[0]
    je_stunde = {m.stunde: m.art for m in eigene}
    if not je_stunde or not liste:
        return None
    if all(n is not None for n in liste):
        arten = [je_stunde.get(n) for n in liste]
        if None in arten:
            return None
    elif len(je_stunde) >= len(liste):
        arten = list(je_stunde.values())
    else:
        return None
    return "ausfall" if "ausfall" in arten else "nichts"


def vertretung(meldungen_: list, tag: date, fach: str) -> bool:
    return any(m.tag == tag and m.fach_id == fach and m.art == "vertretung" for m in meldungen_)


def stunden_der_woche(s: Session, k: Klasse, w: Woche,
                      mit_ausfall: bool = False) -> list[tuple[date, str]]:
    """(day, subject) of the lessons in week [w] (`lektionen`). Reported
    cancellations are left out (`wirkung`), unless [mit_ausfall] (the page
    shows them)."""
    alle = lektionen(s, k, w)
    if mit_ausfall:
        return sorted(alle)
    m = gemeldet(s, k, w)
    return sorted(x for x, liste in alle.items() if wirkung(m, *x, liste) is None)


# ------------------------------------- timetable and cancellations (S1, S2)

STUNDEN = 10                                  # rows of the timetable grid
STD = "Std."


def darf_stundenplan(s: Session, person_id: uuid.UUID, k: Klasse) -> bool:
    """Moderators and the class teacher keep the timetable (and calendar)."""
    from heftpilot_server import lehrkraft
    return rollen.hat_rolle(s, person_id, k.id, "moderator") or \
        lehrkraft.ist_klassenleitung(s, person_id, k.id)


def raster(s: Session, k: Klasse) -> dict[int, dict[int, list[tuple[str | None, str]]]]:
    """Lesson number → weekday (0 = Monday) → parts of the cell (`teile`),
    from the timetable; empty cells left out."""
    erg: dict[int, dict[int, list[tuple[str | None, str]]]] = {}
    for zeile in k.stundenplan or []:
        nr = next((zeile[x] for x in zeile if x.lower().startswith("std")), None)
        try:
            nr = int(str(nr).strip().rstrip("."))
        except (TypeError, ValueError):
            continue
        for i, tag in enumerate(TAGE):
            liste = teile(s, str(zeile.get(tag, "")))
            if liste:
                erg.setdefault(nr, {})[i] = liste
    return erg


def _tabelle(kopf: list[str], zeilen: list[dict]) -> str:
    return ("| " + " | ".join(kopf) + " |\n|" + "---|" * len(kopf) + "\n" +
            "".join("| " + " | ".join(z.get(x, "") for x in kopf) + " |\n" for z in zeilen))


def _rumpf_mit_plan(rumpf: str | None, k: Klasse, tabelle: str) -> str:
    """klasse.md text with its timetable table replaced (or added)."""
    zeilen = (rumpf or f"# Klasse {k.name}\n").splitlines(keepends=True)
    anfang = next((i for i, z in enumerate(zeilen) if z.lstrip().startswith("|")
                   and "| Mo" in z.replace("|Mo", "| Mo")), None)
    if anfang is None:
        text = "".join(zeilen).rstrip("\n")
        return f"{text}\n\n## Stundenplan\n\n{tabelle}" if tabelle else text + "\n"
    ende = anfang
    while ende < len(zeilen) and zeilen[ende].lstrip().startswith("|"):
        ende += 1
    return "".join(zeilen[:anfang]) + tabelle + "".join(zeilen[ende:])


def stundenplan_pruefen(s: Session, von: uuid.UUID, k: Klasse) -> None:
    """May [von] change the timetable of [k] here? DienstFehler if not."""
    if not darf_stundenplan(s, von, k):
        raise DienstFehler("Den Stundenplan pflegen Moderatoren und die Klassenleitung.")
    if k.quelle != "db":
        raise DienstFehler("Der Stundenplan dieser Klasse steht in der klasse.md im Klassen-"
                           "Repo – dort ändern.")


def stundenplan_setzen(s: Session, von: uuid.UUID, k: Klasse,
                       zellen: dict[tuple[int, int], str]) -> list[str]:
    """Timetable from the grid (lesson, weekday) → cell text: subjects by
    name, short name or id, groups split by "/" (no commit); other columns
    of a lesson (e.g. its time) stay. A db class also gets the table in its
    klasse.md text (export, mirror). Returns the parts that are no subject
    (kept as text, without notebook contents) – the page shows them, a typo
    would otherwise go unnoticed."""
    stundenplan_pruefen(s, von, k)
    ohne_fach: list[str] = []
    texte = {}
    for nr_tag, roh in zellen.items():
        liste = teile(s, roh)
        if liste:
            texte[nr_tag] = zelle_text(liste)
            ohne_fach += [t for f, t in liste if f is None and t not in ohne_fach]
    alt = {}
    for zeile in k.stundenplan or []:
        nr = next((str(zeile[x]).strip().rstrip(".") for x in zeile
                   if x.lower().startswith("std")), None)
        alt[nr] = zeile
    extra = [x for z in (k.stundenplan or []) for x in z
             if not x.lower().startswith("std") and x not in TAGE]
    extra = list(dict.fromkeys(extra))            # e.g. "Zeit", in their order
    letzte = max((nr for nr, _ in texte), default=0)
    zeilen = []
    for nr in range(1, letzte + 1):
        vorher = alt.get(str(nr), {})
        zeile = {STD: str(nr), **{x: str(vorher.get(x, "")) for x in extra}}
        for i, tag in enumerate(TAGE):
            zeile[tag] = texte.get((nr, i), "")
        zeilen.append(zeile)
    kopf = [STD, *extra, *TAGE]
    k.stundenplan = zeilen or None
    k.rumpf_markdown = _rumpf_mit_plan(k.rumpf_markdown, k, _tabelle(kopf, zeilen)
                                       if zeilen else "")
    _ereignis(s, "stundenplan_geaendert", von, k, stunden=len(texte))
    return ohne_fach


def meldungen(s: Session, k: Klasse, von: date, bis: date) -> list:
    """Reported changes of [k] from [von] to [bis] (both included), by day,
    lesson, subject."""
    from heftpilot_server.models import Ausfall
    return list(s.scalars(select(Ausfall).where(
        Ausfall.klasse_id == k.id, Ausfall.tag >= von, Ausfall.tag <= bis).order_by(
        Ausfall.tag, Ausfall.stunde.is_(None).desc(), Ausfall.stunde, Ausfall.fach_id)))


def gemeldet(s: Session, k: Klasse, w: Woche) -> list:
    """Reported changes of week [w]."""
    return meldungen(s, k, w.montag, w.montag + timedelta(days=6))


def darf_ausfall(s: Session, person_id: uuid.UUID, k: Klasse, tag: date,
                 fach: str | None) -> bool:
    """Whoever has the duty for the subject that week, and moderators; the
    whole day only moderators."""
    if rollen.hat_rolle(s, person_id, k.id, "moderator"):
        return True
    return fach is not None and zustaendig(s, k, fach, woche_von(tag)) == person_id


ARTEN = ("ausfall", "nichts", "vertretung")


def ausfall_setzen(s: Session, person_id: uuid.UUID, k: Klasse, tag: date,
                   fach: str | None, art: str | None = "ausfall",
                   stunde: int | None = None) -> None:
    """Report a lesson (or with [fach] None the whole day) as cancelled
    (art 'ausfall'), without anything new ('nichts') or with a substitute
    ('vertretung'), or take it back with art None (no commit). [stunde]:
    only that lesson, else all lessons of the subject that day. Overwrites
    the report of the same day, subject and lesson."""
    from heftpilot_server.models import Ausfall
    if art not in (*ARTEN, None) or (fach is None and art in ("nichts", "vertretung")) or \
            (fach is None and stunde is not None):
        raise DienstFehler("Unbekannte Meldung.")
    if stunde is not None and not 1 <= stunde <= STUNDEN:
        raise DienstFehler(f"Stunde 1–{STUNDEN}.")
    if not darf_ausfall(s, person_id, k, tag, fach):
        raise DienstFehler("Melden kann, wer das Fach in der Woche fotografiert, und die "
                           "Moderatoren; einen ganzen Tag nur die Moderatoren.")
    if art in ("ausfall", "vertretung") and tag > heute() + timedelta(days=14):
        raise DienstFehler("Änderungen höchstens zwei Wochen im Voraus.")
    if art == "nichts" and tag > heute():
        raise DienstFehler("„Nichts Neues“ erst am Tag der Stunde.")
    da = s.scalar(select(Ausfall).where(
        Ausfall.klasse_id == k.id, Ausfall.tag == tag,
        Ausfall.fach_id.is_(None) if fach is None else Ausfall.fach_id == fach,
        Ausfall.stunde.is_(None) if stunde is None else Ausfall.stunde == stunde))
    if art and da is None:
        s.add(Ausfall(klasse_id=k.id, tag=tag, fach_id=fach, stunde=stunde, art=art,
                      gemeldet_von=person_id, gemeldet=an.jetzt()))
    elif art and da is not None:
        da.art, da.gemeldet_von, da.gemeldet = art, person_id, an.jetzt()
    elif da is not None:
        s.delete(da)
    s.flush()
    _ereignis(s, f"stunde_{art}" if art else "stunde_zurueck", person_id, k,
              tag=tag.isoformat(), fach=fach, **({"stunde": stunde} if stunde else {}))


def wochenstunden(s: Session, k: Klasse, w: Woche, ich: uuid.UUID) -> list[dict]:
    """Lessons of the subjects with duties in week [w] for the page: day,
    subject, cancelled, missing photo (up to today), may report."""
    mit_dienst = set(k.heftdienst_faecher or [])
    m = gemeldet(s, k, w)
    fehlt = set(luecken(s, k, w))
    erg = []
    for (tag, fach), liste in sorted(lektionen(s, k, w).items()):
        if fach not in mit_dienst:
            continue
        ganz = any(x.tag == tag and x.fach_id is None and x.art == "ausfall" for x in m)
        art = wirkung(m, tag, fach, liste)
        # reports for single lessons (from the AI, a screenshot) – the page
        # takes back only what it set itself (the whole subject that day)
        einzeln = [x.stunde for x in m if x.tag == tag and x.fach_id == fach and x.stunde
                   and x.art in ("ausfall", "nichts")]
        erg.append({"tag": tag, "fach": fach, "art": art, "ganzer_tag": ganz,
                    "fehlt": art is None and Luecke(fach, tag) in fehlt,
                    "vertretung": vertretung(m, tag, fach),
                    "einzeln": sorted(einzeln) if art is None else [],
                    "selbst": any(x.tag == tag and x.fach_id == fach and x.stunde is None
                                  and x.art in ("ausfall", "nichts") for x in m),
                    "spaeter": tag > heute(), "darf": darf_ausfall(s, ich, k, tag, fach)})
    return erg


def luecken(s: Session, k: Klasse, w: Woche, bis: date | None = None) -> list[Luecke]:
    """Lessons of the subjects with duties in week [w] up to [bis] (default
    today) without a photo: a notebook by date needs a spot of that day or an
    upload from that day on; a notebook by page (vocabulary) counts as
    covered with any upload of the subject in that week."""
    from heftpilot_server.models import Heftstelle, Original
    bis = bis or heute()
    mit_dienst = set(k.heftdienst_faecher or [])
    erg = []
    for tag, fach in stunden_der_woche(s, k, w):
        if tag > bis or fach not in mit_dienst or Luecke(fach, tag) in erg:
            continue
        hefte = s.scalars(select(Heft).where(Heft.klasse_id == k.id,
                                             Heft.fach_id == fach)).all()
        ids = [h.id for h in hefte]
        nach_seite = bool(hefte) and all(h.ordnung == "seite" for h in hefte)
        ab = w.montag if nach_seite else tag
        hochgeladen = [o.hochgeladen for o in s.scalars(select(Original).where(
            Original.klasse_id == k.id, Original.heft_id.in_(ids),
            Original.gesperrt.is_(False))) if o.hochgeladen]
        gedeckt = any(an.utc(t).date() >= ab for t in hochgeladen)
        if not gedeckt and not nach_seite:
            gedeckt = s.scalar(select(Heftstelle.id).where(
                Heftstelle.heft_id.in_(ids), Heftstelle.datum == tag).limit(1)) is not None
        if not gedeckt:
            erg.append(Luecke(fach, tag))
    return erg


# --------------------------------------------------------- reminders (H3)

@dataclass
class Erinnerungen:
    familien: int = 0
    moderatoren: int = 0
    fehler: int = 0


def _schon_erinnert(s: Session, pid: uuid.UUID, k: Klasse, tag: date, art: str) -> bool:
    for e in s.scalars(select(Ereignis).where(Ereignis.person_id == pid,
                                              Ereignis.aktion == "heftdienst_erinnert",
                                              Ereignis.objekt_id == k.id)):
        if (e.daten or {}).get("tag") == tag.isoformat() and (e.daten or {}).get("art") == art:
            return True
    return False


def _senden(s: Session, p: Person, k: Klasse, tag: date, art: str, betreff: str, text: str,
            bilanz: Erinnerungen, moderator: bool = False) -> None:
    from heftpilot_server import mail
    if _schon_erinnert(s, p.id, k, tag, art):          # a second run the same day
        return
    try:
        mail.senden(betreff, text, p.email)
    except mail.MailFehler:
        bilanz.fehler += 1
        return
    _ereignis(s, "heftdienst_erinnert", p.id, k, tag=tag.isoformat(), art=art)
    if moderator:
        bilanz.moderatoren += 1
    else:
        bilanz.familien += 1


def _will(s: Session, p: Person) -> bool:
    from heftpilot_server.models import Benachrichtigung
    b = s.get(Benachrichtigung, p.id)
    return bool(p.email) and (b is None or b.heftdienst)


def erinnern(s: Session, tag: date | None = None) -> Erinnerungen:
    """Monday: each family its duties of the week, moderators the free
    duties of this and next week (only if there are any); Thursday: a family
    only if a lesson of its subject has no photo yet (decisions 17.8, 6).
    Other days nothing. Commits; a second run the same day sends nothing."""
    from heftpilot_server.config import einstellungen
    tag = tag or heute()
    bilanz = Erinnerungen()
    if tag.weekday() not in (0, 3) or not ferien.schultage(tag - timedelta(days=tag.weekday())):
        return bilanz
    basis = einstellungen().basis_url.rstrip("/")
    w = woche_von(tag)
    for k in s.scalars(select(Klasse)).all():
        if not ist_an(k):
            continue
        hochladen = f"{basis}/konto/scans/?klasse={k.ordner}"
        seite = f"{basis}/konto/heftdienst/?klasse={k.ordner}"
        je_person: dict[uuid.UUID, list[str]] = {}
        for (fach, _, _), z in plan(s, k, [w]).items():
            if z.person is not None:
                je_person.setdefault(z.person, []).append(fach)
        luecken_ = {x.fach for x in luecken(s, k, w, tag)} if tag.weekday() == 3 else set()
        m = gemeldet(s, k, w) if luecken_ else []
        mit_vertretung = {x.fach_id for x in m if x.art == "vertretung"} & luecken_
        for pid, liste in je_person.items():
            p = s.get(Person, pid)
            if p is None or not _will(s, p):
                continue
            namen = [s.get(Fach, f).name for f in sorted(liste)]
            t = lambda du, sie, p=p: anrede.text(p, du, sie)  # noqa: E731
            hallo = t(f"Hallo {p.anzeigename},", f"Guten Tag {p.anzeigename},")
            if tag.weekday() == 0:
                _senden(s, p, k, tag, "montag",
                        f"Heftpilot: Heftcrew – {', '.join(namen)} diese Woche",
                        f"{hallo}\n\nschön, dass " + t("du", "Sie") + " in der Heftcrew der "
                        f"Klasse {k.name} dabei " + t("bist", "sind") + f"! Diese Woche "
                        f"({w.text}) " + t("fotografierst du", "fotografieren Sie") + " die "
                        f"neuen Heftseiten für {', '.join(namen)}:\n{hochladen}\n\nKlappt es "
                        "diese Woche nicht, " + t("gib", "geben Sie") + " sie einfach ab – "
                        f"jemand anderes springt ein:\n{seite}\n", bilanz)
            else:
                offen = [s.get(Fach, f).name for f in sorted(set(liste) & luecken_)]
                vertreten = [s.get(Fach, f).name for f in sorted(set(liste) & mit_vertretung)]
                hinweis = (f"\nBei {', '.join(vertreten)} war diese Woche eine Vertretung – "
                           "gab es nichts Neues im Heft, " + t("kannst du", "können Sie")
                           + f" das hier vermerken:\n{seite}\n" if vertreten else "")
                if offen:
                    _senden(s, p, k, tag, "donnerstag",
                            f"Heftpilot: Heftcrew – {', '.join(offen)} fehlt noch",
                            f"{hallo}\n\nzu {', '.join(offen)} ist diese Woche in "
                            f"der Klasse {k.name} noch kein Foto da. "
                            + t("Magst du", "Mögen Sie") + " die Heftseiten "
                            f"hochladen?\n{hochladen}\n{hinweis}", bilanz)
        if tag.weekday() == 0:
            naechste = [x for x in wochen(tag)[:2]]
            besetzt = plan(s, k, naechste)
            frei = [(x, f) for x in naechste for f in faecher(s, k)
                    if besetzt[(f.id, x.jahr, x.woche)].person is None]
            if frei:
                zeilen = "\n".join(f"  - {x.text}: {f.name}" for x, f in frei)
                for p in rollen.personen(s, k, "moderator"):
                    if _will(s, p):
                        _senden(s, p, k, tag, "moderator",
                                f"Heftpilot: Heftcrew – noch frei in Klasse {k.name}",
                                anrede.text(p, f"Hallo {p.anzeigename},",
                                            f"Guten Tag {p.anzeigename},")
                                + "\n\nin der Heftcrew der Klasse "
                                f"{k.name} ist noch frei:\n{zeilen}\n\nEintragen:\n{seite}\n",
                                bilanz, moderator=True)
        s.commit()
    return bilanz


def familien(s: Session, k: Klasse) -> list[Person]:
    """Who can be in the Heftcrew, by name (for moderators assigning them)."""
    from heftpilot_server.scans import HOCHLADEN
    return sorted(rollen.personen(s, k, *HOCHLADEN),
                  key=lambda p: p.anzeigename.lower())
