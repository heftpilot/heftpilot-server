"""Occasions of moderators (entwurf-app-gliederung.md, S3): before a test
(„Schulaufgabe Englisch – 22.10.“) they put topics and entries at the top of
the app. The catalogue lists every occasion until its date; afterwards it is
gone by itself (the app hides it too, by the date of the device).
"""
import uuid
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import scans
from heftpilot_server.models import (Dokument, Ereignis, Heft, Hervorhebung, HervorhebungZiel,
                                     Klasse, Thema)

ANLASS_LAENGE = 80

# A weekly plan stays in the catalogue this many days after its end: the app
# lets it lead "Los geht's" a week longer when no newer plan runs, so what
# was not done in the week is not lost. Old apps hide it by its date.
PLAN_NACHFRIST = 7

KEIN_PLAN = ("Kein Wochenplan – „Los geht's“ in der App wählt dann selbst nach fälligen, "
             "schwierigen und neuen Karten.")


class HervorhebenFehler(Exception):
    """Shown to the moderator as it is."""


def _darf(s: Session, person_id: uuid.UUID, k: Klasse):
    if not scans.ist_moderator(s, person_id, k.id):
        raise HervorhebenFehler("Das können nur Moderatoren der Klasse.")


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID, h: Hervorhebung, **daten):
    s.add(Ereignis(person_id=person_id, aktion=aktion, objekt="hervorhebung", objekt_id=h.id,
                   daten={"anlass": h.anlass, "bis": h.bis.isoformat(), **daten}))


def eingabe(anlass: str, bis: str, heute: date | None = None) -> tuple[str, date]:
    """Checked occasion and date (today or later)."""
    anlass = " ".join((anlass or "").split())
    if not anlass:
        raise HervorhebenFehler("Bitte einen Namen angeben, z. B. „Schulaufgabe Englisch“.")
    if len(anlass) > ANLASS_LAENGE:
        raise HervorhebenFehler(f"Der Name ist zu lang (höchstens {ANLASS_LAENGE} Zeichen).")
    try:
        tag = date.fromisoformat(str(bis or ""))
    except ValueError:
        raise HervorhebenFehler("Bitte ein Datum angeben, bis wann es oben steht.") from None
    if tag < (heute or date.today()):
        raise HervorhebenFehler("Das Datum liegt in der Vergangenheit.")
    return anlass, tag


def anlegen(s: Session, person_id: uuid.UUID, k: Klasse, anlass: str, bis: str,
            heute: date | None = None, plan: bool = False) -> Hervorhebung:
    _darf(s, person_id, k)
    anlass, tag = eingabe(anlass, bis, heute)
    h = Hervorhebung(klasse_id=k.id, anlass=anlass, bis=tag, plan=plan,
                     erstellt_von=person_id)
    s.add(h)
    s.flush()
    _ereignis(s, "hervorhebung_neu", person_id, h)
    return h


def aendern(s: Session, person_id: uuid.UUID, h: Hervorhebung, anlass: str, bis: str,
            heute: date | None = None) -> None:
    _darf(s, person_id, s.get(Klasse, h.klasse_id))
    h.anlass, h.bis = eingabe(anlass, bis, heute)
    _ereignis(s, "hervorhebung_geaendert", person_id, h)


def loeschen(s: Session, person_id: uuid.UUID, h: Hervorhebung) -> None:
    _darf(s, person_id, s.get(Klasse, h.klasse_id))
    _ereignis(s, "hervorhebung_geloescht", person_id, h)
    s.delete(h)


def hinzufuegen(s: Session, person_id: uuid.UUID, h: Hervorhebung,
                themen: list[Thema] = (), dokumente: list[Dokument] = ()) -> int:
    """Topics and entries of the class of [h] (those already there are left
    out); returns how many are new."""
    k = s.get(Klasse, h.klasse_id)
    _darf(s, person_id, k)
    da = {(z.thema_id, z.dokument_id) for z in h.ziele}
    position = max((z.position for z in h.ziele), default=0)
    neu = 0
    for t in themen:
        if s.get(Heft, t.heft_id).klasse_id != k.id:
            raise HervorhebenFehler("Das Thema gehört zu einer anderen Klasse.")
        if (t.id, None) not in da:
            position += 1
            h.ziele.append(HervorhebungZiel(thema_id=t.id, position=position))
            da.add((t.id, None))
            neu += 1
    for d in dokumente:
        if d.klasse_id != k.id:
            raise HervorhebenFehler("Der Eintrag gehört zu einer anderen Klasse.")
        if (None, d.id) not in da:
            position += 1
            h.ziele.append(HervorhebungZiel(dokument_id=d.id, position=position))
            da.add((None, d.id))
            neu += 1
    if neu:
        _ereignis(s, "hervorhebung_ziele", person_id, h, neu=neu)
    return neu


def ziel_entfernen(s: Session, person_id: uuid.UUID, h: Hervorhebung, ziel_id: uuid.UUID):
    _darf(s, person_id, s.get(Klasse, h.klasse_id))
    for z in list(h.ziele):
        if z.id == ziel_id:
            h.ziele.remove(z)
            _ereignis(s, "hervorhebung_ziel_weg", person_id, h)
            return
    raise HervorhebenFehler("Das gehört nicht (mehr) zu diesem Wochenplan oder Test.")


def ziel_verschieben(s: Session, person_id: uuid.UUID, h: Hervorhebung, ziel_id: uuid.UUID,
                     richtung: int) -> None:
    """One place up (-1) or down (+1) in the order of [h] – a weekly plan is
    gone through in this order (23.11.2026). The positions are renumbered
    1, 2, 3 … so gaps from removed targets go away too."""
    _darf(s, person_id, s.get(Klasse, h.klasse_id))
    ziele = sorted(h.ziele, key=lambda z: z.position)
    i = next((n for n, z in enumerate(ziele) if z.id == ziel_id), None)
    if i is None:
        raise HervorhebenFehler("Das gehört nicht (mehr) zu diesem Wochenplan oder Test.")
    j = i + (1 if richtung > 0 else -1)
    if 0 <= j < len(ziele):
        ziele[i], ziele[j] = ziele[j], ziele[i]
        _ereignis(s, "hervorhebung_reihenfolge", person_id, h)
    for n, z in enumerate(ziele, 1):
        z.position = n
    h.ziele[:] = ziele          # the page shows the list without loading it again


def alle(s: Session, k: Klasse) -> list[Hervorhebung]:
    """All occasions of [k], the next first, then the past ones."""
    liste = s.scalars(select(Hervorhebung).where(Hervorhebung.klasse_id == k.id)).all()
    heute = date.today()
    laufend = sorted((h for h in liste if h.bis >= heute), key=lambda h: (h.bis, h.anlass))
    vorbei = sorted((h for h in liste if h.bis < heute), key=lambda h: h.bis, reverse=True)
    return laufend + vorbei


def plan_laeuft(s: Session, k: Klasse, heute: date | None = None) -> bool:
    """Whether a weekly plan of [k] runs today (not only in its days of grace)."""
    heute = heute or date.today()
    return s.scalar(select(Hervorhebung.id).where(
        Hervorhebung.klasse_id == k.id, Hervorhebung.plan.is_(True),
        Hervorhebung.bis >= heute).limit(1)) is not None


def stunden_je_fach(s: Session, k: Klasse) -> dict[str, int]:
    """Lessons per week by subject from the timetable (a cell with several
    groups counts each of them); the app weighs the subjects of a plan by it."""
    from heftpilot_server import heftdienst
    erg: dict[str, int] = {}
    for tage in heftdienst.raster(s, k).values():
        for liste in tage.values():
            for fach, _text in liste:
                if fach:
                    erg[fach] = erg.get(fach, 0) + 1
    return erg


def fuer_katalog(s: Session, k: Klasse, heute: date | None = None) -> list[dict]:
    """The occasions still running, for katalog.json: topics as `t-<id>`,
    entries as their key (`dokument` of the cards), only entries in the app."""
    heute = heute or date.today()
    ergebnis = []
    gewichte = stunden_je_fach(s, k)
    for h in sorted(s.scalars(select(Hervorhebung).where(
            Hervorhebung.klasse_id == k.id,
            Hervorhebung.bis >= heute - timedelta(days=PLAN_NACHFRIST))).all(),
            key=lambda h: (h.bis, h.anlass)):
        if h.bis < heute and not h.plan:
            continue
        themen = [f"t-{z.thema_id}" for z in h.ziele if z.thema_id]
        dokumente = [z.dokument.schluessel for z in h.ziele
                     if z.dokument is not None and z.dokument.status == "freigegeben"]
        if themen or dokumente:
            # a weekly plan has an id with "p-": the app goes through its
            # topics, then its entries, in the order given
            ergebnis.append({"id": f"{'p' if h.plan else 'h'}-{h.id}", "anlass": h.anlass,
                             "bis": h.bis.isoformat(), "themen": themen,
                             "dokumente": dokumente,
                             # lessons per week by subject (old apps ignore it)
                             **({"gewichte": gewichte} if h.plan and gewichte else {})})
    return ergebnis


def gruppen(liste: list[Hervorhebung], heute: date | None = None) -> tuple[list, list]:
    """Running ones, and the past ones grouped by the week of their end
    (newest week first): [("Woche 47 (17.–23.11.2026)", [..]), ...]."""
    heute = heute or date.today()
    laufend = [h for h in liste if h.bis >= heute]
    woechen: dict[tuple[int, int], list[Hervorhebung]] = {}
    for h in sorted((h for h in liste if h.bis < heute), key=lambda h: h.bis, reverse=True):
        j, w, _ = h.bis.isocalendar()
        woechen.setdefault((j, w), []).append(h)
    ergebnis = []
    for (j, w), hs in woechen.items():
        montag = date.fromisocalendar(j, w, 1)
        sonntag = montag + timedelta(days=6)
        ergebnis.append((f"Woche {w} ({montag:%d.%m.}–{sonntag:%d.%m.%Y})", hs))
    return laufend, ergebnis


# ------------------------------------------------ planning (23.11.2026)
# The page „Wochenplan“: when an entry is in the notebook, whether it was in
# a weekly plan already, a time line of the coming weeks and a proposal for a
# week. Only what the server knows – the learning progress stays on the phone.

TAGE = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
WOCHEN = 8              # weeks on the time line
VORSCHLAG_ANZAHL = 12   # entries in a proposed weekly plan
NEU_TAGE = 14           # „new from the lessons“: notebook date this many days back
WIEDERHOLEN_TAGE = 21   # repeat what was last in a plan at least this long ago


def plan_hinweise(h: Hervorhebung, heute: date | None = None) -> list[str]:
    """Warnings for a weekly plan whose end date is likely a slip: the app
    counts what was practised by the week of `bis` (Monday to Sunday), so a
    plan until a Monday reaches into a new week by one day (23.11.2026). A
    plan over several weeks is fine – it runs from its creation to `bis`."""
    if not h.plan or h.bis.weekday() != 0:
        return []
    return [f"„{h.anlass}“ endet an einem Montag ({h.bis:%d.%m.}) – er reicht damit einen Tag "
            f"in die neue Woche. Gemeint ist meist der Freitag davor "
            f"({h.bis - timedelta(days=3):%d.%m.})."]


def montag(tag: date) -> date:
    return tag - timedelta(days=tag.weekday())


def _foto_tage(s: Session, ids: list) -> dict:
    """Per entry: the day its first photo came (for pages without a date)
    and whether its date was estimated by the AI („ca.“)."""
    from heftpilot_server.models import DokumentSeite, Heftstelle, Original, ScanSeite
    erg: dict = {}
    if not ids:
        return erg
    for did, hoch, herkunft in s.execute(
            select(DokumentSeite.dokument_id, Original.hochgeladen, Heftstelle.datum_herkunft)
            .join(ScanSeite, ScanSeite.id == DokumentSeite.scan_seite_id)
            .join(Original, Original.id == ScanSeite.original_id)
            .outerjoin(Heftstelle, Heftstelle.id == ScanSeite.heftstelle_id)
            .where(DokumentSeite.dokument_id.in_(ids))):
        tag, geschaetzt = erg.get(did, (None, False))
        if hoch is not None:
            tag = min(tag, hoch.date()) if tag else hoch.date()
        erg[did] = (tag, geschaetzt or herkunft == "geschaetzt")
    return erg


def plan_wochen(s: Session, k: Klasse) -> dict:
    """Per entry: the Mondays of the weeks in which a weekly plan had it,
    directly or through its topic (newest first)."""
    wochen: dict = {}
    for h in s.scalars(select(Hervorhebung).where(Hervorhebung.klasse_id == k.id,
                                                  Hervorhebung.plan.is_(True))):
        w = montag(h.bis)
        themen = [z.thema_id for z in h.ziele if z.thema_id]
        ids = {z.dokument_id for z in h.ziele if z.dokument_id}
        if themen:
            ids |= set(s.scalars(select(Dokument.id).where(Dokument.thema_id.in_(themen))))
        for i in ids:
            wochen.setdefault(i, set()).add(w)
    return {i: sorted(ws, reverse=True) for i, ws in wochen.items()}


def _kw(tag: date) -> int:
    return tag.isocalendar()[1]


def eintraege_info(s: Session, k: Klasse, heute: date | None = None) -> list[dict]:
    """Approved entries of [k] with when they are in the notebook and whether
    a weekly plan had them, newest first per subject."""
    heute = heute or date.today()
    docs = s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.status == "freigegeben")).all()
    fotos = _foto_tage(s, [d.id for d in docs])
    dran = plan_wochen(s, k)
    erg = []
    for d in docs:
        foto, geschaetzt = fotos.get(d.id, (None, False))
        seite = f"S. {d.heftseite} · " if d.heftseite else ""
        if d.datum:
            wann = f"{seite}{'ca. ' if geschaetzt else ''}{TAGE[d.datum.weekday()]} " \
                   f"{d.datum:%d.%m.}"
        elif foto:
            wann = f"{seite}Foto vom {foto:%d.%m.}"
        else:
            wann = f"{seite}ohne Datum"
        wochen = dran.get(d.id, [])
        if not wochen:
            dran_text = "noch nie dran"
        else:
            vorbei = [w for w in wochen if w < montag(heute)]
            dran_text = ("diese Woche dran" if wochen[0] >= montag(heute) else
                         f"zuletzt KW {_kw(wochen[0])}")
            if len(wochen) > 1:
                dran_text += f", {len(wochen)}× dran"
            elif vorbei and wochen[0] >= montag(heute):
                dran_text += f", davor KW {_kw(vorbei[0])}"
        erg.append({"dokument": d, "wann": wann, "sortdatum": d.datum or foto,
                    "dran": wochen, "dran_text": dran_text})
    erg.sort(key=lambda e: (e["dokument"].fach.name, -(e["sortdatum"] or date.min).toordinal(),
                            e["dokument"].titel))
    return erg


def _ziel_dokumente(s: Session, h: Hervorhebung) -> list[Dokument]:
    """Entries of [h], those of its topics included, in its order."""
    erg = []
    for z in h.ziele:
        if z.dokument is not None:
            erg.append(z.dokument)
        elif z.thema_id:
            erg += s.scalars(select(Dokument).where(Dokument.thema_id == z.thema_id)
                             .order_by(Dokument.datum, Dokument.heftseite)).all()
    return [d for d in erg if d.status == "freigegeben"]


def vorschlag(s: Session, k: Klasse, woche: date, info: list[dict] | None = None,
              anzahl: int = VORSCHLAG_ANZAHL) -> list[tuple[Dokument, str]]:
    """A weekly plan for the week of [woche] (its Monday): first what a test
    in the next two weeks asks for, then what is new from the lessons and
    was never in a plan, then what to repeat (longest ago first) – the
    subjects weighted by their lessons per week. Each with its reason."""
    woche = montag(woche)
    info = info if info is not None else eintraege_info(s, k, woche)
    stunden = stunden_je_fach(s, k)
    gewaehlt: list[tuple[Dokument, str]] = []
    drin: set = set()

    def nehmen(d, grund):
        if d.id not in drin and len(gewaehlt) < anzahl:
            gewaehlt.append((d, grund))
            drin.add(d.id)

    # 1. tests and occasions ending in this or the next week
    for h in sorted(s.scalars(select(Hervorhebung).where(
            Hervorhebung.klasse_id == k.id, Hervorhebung.plan.is_(False),
            Hervorhebung.bis >= woche, Hervorhebung.bis < woche + timedelta(days=14))).all(),
            key=lambda h: h.bis):
        for d in _ziel_dokumente(s, h):
            nehmen(d, f"für {h.anlass} ({TAGE[h.bis.weekday()]} {h.bis:%d.%m.})")
    # 2. and 3.: candidates per subject in their order
    kandidaten: dict[str, list[tuple[Dokument, str]]] = {}
    neu_ab = woche - timedelta(days=NEU_TAGE)
    for e in info:
        d = e["dokument"]
        if d.id in drin or (stunden and not stunden.get(d.fach_id)):
            continue
        frueher = [w for w in e["dran"] if w < woche]
        if any(w >= woche for w in e["dran"]):
            continue                                   # already planned for that week
        if not frueher and e["sortdatum"] and e["sortdatum"] >= neu_ab:
            rang, grund = (0, -e["sortdatum"].toordinal()), "neu, noch nie dran"
        elif not frueher:
            rang, grund = (1, (e["sortdatum"] or date.min).toordinal()), "noch nie dran"
        elif frueher[0] <= woche - timedelta(days=WIEDERHOLEN_TAGE):
            rang, grund = ((2, frueher[0].toordinal()),
                           f"wiederholen, zuletzt KW {_kw(frueher[0])}")
        else:
            continue                                   # in a plan only recently
        kandidaten.setdefault(d.fach_id, []).append((rang, d, grund))
    for liste in kandidaten.values():
        liste.sort(key=lambda x: x[0])
    # the rest by the lessons per week: more lessons, more entries
    rest = anzahl - len(gewaehlt)
    faecher = sorted(kandidaten, key=lambda f: -stunden.get(f, 1))
    summe = sum(stunden.get(f, 1) for f in faecher) or 1
    for f in faecher:
        anteil = max(1, round(rest * stunden.get(f, 1) / summe))
        for _, d, grund in kandidaten[f][:anteil]:
            nehmen(d, grund)
    for f in faecher:                                  # fill up, best first
        for _, d, grund in kandidaten[f]:
            nehmen(d, grund)
    return gewaehlt


def zeitleiste(s: Session, k: Klasse, heute: date | None = None, versatz: int = 0,
               wochen: int = WOCHEN) -> list[dict]:
    """The weeks from this one ([versatz] blocks of [wochen] later or
    earlier): per week the weekly plans running in it (from the week they
    were made to the week of their end – a plan may cover several weeks) and
    the occasions ending in it."""
    heute = heute or date.today()
    start = montag(heute) + timedelta(weeks=versatz * wochen)
    alle_h = s.scalars(select(Hervorhebung).where(
        Hervorhebung.klasse_id == k.id, Hervorhebung.bis >= start)).all()

    def beginn(h):
        return montag(h.erstellt.date()) if h.erstellt else montag(h.bis)

    erg = []
    for i in range(wochen):
        mo = start + timedelta(weeks=i)
        plaene = sorted((h for h in alle_h if h.plan
                         and min(beginn(h), montag(h.bis)) <= mo <= montag(h.bis)),
                        key=lambda h: h.bis)
        termine = sorted((h for h in alle_h if not h.plan
                          and mo <= h.bis < mo + timedelta(days=7)), key=lambda h: h.bis)
        erg.append({"montag": mo, "freitag": mo + timedelta(days=4), "kw": _kw(mo),
                    "jetzt": mo == montag(heute), "vorbei": mo < montag(heute),
                    "plaene": plaene, "termine": termine,
                    # a plan that goes on after this week: its end
                    "weiter": plaene[0].bis if plaene and montag(plaene[0].bis) > mo else None,
                    "leer": [h for h in termine if not h.ziele]})
    return erg


def kopieren(s: Session, person_id: uuid.UUID, h: Hervorhebung, bis: str,
             heute: date | None = None, anlass: str | None = None) -> Hervorhebung:
    """A new occasion or plan with the same targets in the same order
    ([anlass]: a new name, e.g. „Wochenplan KW 49“)."""
    k = s.get(Klasse, h.klasse_id)
    neu = anlegen(s, person_id, k, anlass or h.anlass, bis, heute, plan=h.plan)
    for i, z in enumerate(h.ziele, 1):
        neu.ziele.append(HervorhebungZiel(thema_id=z.thema_id, dokument_id=z.dokument_id,
                                          position=i))
    _ereignis(s, "hervorhebung_kopiert", person_id, neu, von=str(h.id))
    return neu
