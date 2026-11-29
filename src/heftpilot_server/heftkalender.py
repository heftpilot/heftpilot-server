"""The state of the notebooks of a subject, for everyone of the class
(plan-heftkalender.md, step K1, 11.11.2026): is the notebook complete, and
where is something missing?

Built from what there is today, without changing any data: the lessons of
the subject (timetable or calendar, `heftdienst.lektionen`), the reports of
the Heftcrew („fiel aus“, „nichts Neues“) and the work list of the
notebooks (`entwuerfe.im_heft`: a spot transcribed, waiting, or nothing to
transcribe).

- A notebook by date (binder): a row per week, a field per lesson –
  ✓ covered, ◐ photo there but not yet in the app, ○ missing, – cancelled or
  nothing new.
- A notebook by page (vocabulary book, workbook): the pages in order with
  the same states, the day of the last photo and the lessons since then;
  its lesson dates are not known (later steps of the plan).

No photos here: they come from the notebooks of other children.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server import entwuerfe, heftdienst, scans
from heftpilot_server.models import Dokument, Heft, Klasse, Original

# how far back without a spot (a new notebook, a class without photos yet)
WOCHEN_VORGABE = 6
# at most this many weeks on the page
WOCHEN_MAX = 26

# state of a spot in the work list → state on the page
AUS_STAND = {"erledigt": "da", "ausgelassen": "da", "freigeben": "teil",
             "abschreiben": "teil", "vergleichen": "teil"}
ZEICHEN = {"da": "✓", "teil": "◐", "fehlt": "○", "ausfall": "–", "nichts": "–",
           "anders": "·"}
TEXT = {"da": "in der App", "teil": "Foto da, wird abgeschrieben", "fehlt": "fehlt",
        "ausfall": "fiel aus", "nichts": "nichts Neues", "anders": "im anderen Heft"}


@dataclass
class Feld:
    tag: date | None              # lesson (binder) – None for a page
    zustand: str                  # da | teil | fehlt | ausfall | nichts | anders
    seite: int | None = None      # page (notebook by page)
    dokument: object = None       # the entry in the app (state da)
    seite_scan: object = None     # first photo of the spot (for moderators)
    anderes: str | None = None    # state anders: the notebook that has the lesson

    @property
    def luecke(self) -> str | None:
        """Gap before this spot suspected (K4): its evidence, or "" without one."""
        st = getattr(self.seite_scan, "heftstelle", None)
        return (st.anschluss_notiz or "") if st is not None and st.anschluss == "luecke" \
            else None

    @property
    def ca(self) -> bool:
        """The date is an estimate of the AI (K3), not written in the notebook."""
        st = getattr(self.seite_scan, "heftstelle", None)
        return st is not None and st.geschaetzt

    @property
    def zeichen(self) -> str:
        return ZEICHEN[self.zustand]

    @property
    def text(self) -> str:
        return f"im {self.anderes}" if self.anderes else TEXT[self.zustand]


@dataclass
class HeftStand:
    heft: Heft
    nach_datum: bool
    wochen: list = field(default_factory=list)     # (Woche, [Feld]) newest first
    seiten: list = field(default_factory=list)     # [Feld] by page
    zuletzt: date | None = None                    # day of the newest photo
    stunden_seitdem: int = 0                       # lessons since then (by page)
    ohne_stelle: int = 0                           # photos not placed yet
    letzte_stunde: date | None = None              # last lesson up to today (by date)
    abgedeckt_bis: date | None = None              # last lesson with a photo
    fehlt_danach: list = field(default_factory=list)   # lessons without one after it
    fehlt_frueher: int = 0                         # gaps before it

    @property
    def satz(self) -> str:
        """One line on top: how complete the notebook is."""
        from heftpilot_server.lesen import datum_de

        def stunden(n: int) -> str:
            return f"{n} Stunde{'n' if n != 1 else ''}"
        if not self.nach_datum:
            if self.zuletzt is None:
                return "Noch nichts fotografiert."
            satz = f"Zuletzt fotografiert am {datum_de(self.zuletzt)}"
            return satz + (f" – seitdem {stunden(self.stunden_seitdem)} Unterricht."
                           if self.stunden_seitdem else ".")
        if self.letzte_stunde is None:
            return "Keine Stunden im Stundenplan – bitte den Stundenplan der Klasse eintragen."
        if self.abgedeckt_bis is None:
            satz = "Noch nichts fotografiert."
        elif self.fehlt_danach:
            satz = (f"Seit {datum_de(self.fehlt_danach[0])} nichts fotografiert "
                    f"({stunden(len(self.fehlt_danach))}).")
        else:
            satz = f"Vollständig bis {datum_de(self.letzte_stunde)}."
        if self.fehlt_frueher:
            satz += f" Davor fehl{'en' if self.fehlt_frueher != 1 else 't'} " \
                    f"{stunden(self.fehlt_frueher)}."
        luecken = [f.tag for _, felder in self.wochen for f in felder
                   if f.luecke is not None and f.tag]
        if luecken:
            satz += " Lücke vermutet vor " + ", ".join(
                datum_de(t) for t in sorted(luecken)) + "."
        return satz


def _stellen(s: Session, k: Klasse, h: Heft) -> tuple[dict, int]:
    """Spot (page or date) → (state, first photo, entry); and the number of
    photos without a spot."""
    erg, ohne = {}, 0
    for a in entwuerfe.im_heft(s, k, h):
        st = a.seite.heftstelle
        if st is None:
            ohne += a.stand == "zuordnen"
            continue
        zustand = AUS_STAND.get(a.stand)
        if zustand is None:
            continue
        schluessel = st.seite if h.ordnung == "seite" else st.datum
        dok = a.abschrift if a.abschrift is not None and a.abschrift.status == "freigegeben" \
            else None
        erg[schluessel] = (zustand, a.seite, dok)
    # entries in the app without a photo (typed in, imported, the demo
    # class) cover their date or page as well
    nach_seite = h.ordnung == "seite"
    for d in s.scalars(select(Dokument).where(
            Dokument.klasse_id == k.id, Dokument.fach_id == h.fach_id,
            Dokument.status == "freigegeben")):
        if (d.heft or 1) != h.nummer:
            continue
        schluessel = d.heftseite if nach_seite else d.datum
        if schluessel is not None and schluessel not in erg:
            erg[schluessel] = ("da", None, d)
    return erg, ohne


def _lektionen(s: Session, k: Klasse, fach: str, von: date, bis: date) -> list:
    """(week, [(day, effect)]) of the lessons of [fach] from [von] to [bis],
    oldest first; effect 'ausfall' / 'nichts' / None (`heftdienst.wirkung`).
    Weeks without a lesson of the subject (holidays) are left out."""
    erg = []
    montag = von - timedelta(days=von.weekday())
    while montag <= bis:
        w = heftdienst.woche_von(montag)
        m = heftdienst.gemeldet(s, k, w)
        tage = [(t, heftdienst.wirkung(m, t, f, liste))
                for (t, f), liste in sorted(heftdienst.lektionen(s, k, w).items())
                if f == fach and von <= t <= bis]
        if tage:
            erg.append((w, tage))
        montag += timedelta(days=7)
    return erg


def _in_anderen_heften(s: Session, k: Klasse, h: Heft) -> dict[date, str]:
    """Lessons covered (photo or entry) by the other binders of the subject:
    a Mathe lesson goes into the exercise book or the school notebook, so
    in the other one it is not missing. Day → name of that notebook."""
    erg: dict[date, str] = {}
    for anderes in scans.hefte(s, k):
        if anderes.id == h.id or anderes.fach_id != h.fach_id or anderes.ordnung == "seite":
            continue
        stellen, _ = _stellen(s, k, anderes)
        for t, (zustand, _, _) in stellen.items():
            if t is not None and zustand in ("da", "teil"):
                erg.setdefault(t, anderes.name)
    return erg


def heft_stand(s: Session, k: Klasse, h: Heft, heute: date | None = None,
               wochen: int = WOCHEN_VORGABE) -> HeftStand:
    heute = heute or heftdienst.heute()
    stellen, ohne = _stellen(s, k, h)
    erg = HeftStand(h, h.ordnung != "seite", ohne_stelle=ohne)
    neuestes = s.scalar(select(func.max(Original.hochgeladen)).where(
        Original.heft_id == h.id, Original.gesperrt.is_(False)))
    if neuestes is not None:
        from heftpilot_server.zeit import ortszeit
        erg.zuletzt = ortszeit(neuestes).date()
    if not erg.nach_datum:
        for seite in sorted(stellen):
            zustand, x, dok = stellen[seite]
            erg.seiten.append(Feld(None, zustand, seite=seite, dokument=dok, seite_scan=x))
        if erg.zuletzt is not None:
            erg.stunden_seitdem = sum(
                1 for _, tage in _lektionen(s, k, h.fach_id, erg.zuletzt + timedelta(days=1),
                                            heute)
                for _, wirkung in tage if wirkung is None)
        return erg
    # by date: from the first spot (at most WOCHEN_MAX weeks) or [wochen] back
    daten = [d for d in stellen if d is not None]
    # always within WOCHEN_MAX: ?wochen= comes from the address (review 16.11.)
    frueh = heute - timedelta(weeks=min(max(wochen, 1), WOCHEN_MAX))
    von = max(min(daten), frueh) if daten else frueh
    je_woche: dict[date, tuple] = {}
    andere = _in_anderen_heften(s, k, h)
    for w, tage in _lektionen(s, k, h.fach_id, von, heute):
        felder = []
        for t, wirkung in tage:
            if t in stellen:
                zustand, x, dok = stellen[t]
                felder.append(Feld(t, zustand, dokument=dok, seite_scan=x))
            elif wirkung:
                felder.append(Feld(t, wirkung))
            elif t in andere:
                felder.append(Feld(t, "anders", anderes=andere[t]))
            else:
                felder.append(Feld(t, "fehlt"))
        je_woche[w.montag] = (w, felder)
    # a spot on a day without a lesson in the plan (changed plan, extra
    # lesson) still shows, in its week
    for t, (zustand, x, dok) in stellen.items():
        if t is None or not von <= t <= heute:
            continue
        w = heftdienst.woche_von(t)
        _, felder = je_woche.setdefault(w.montag, (w, []))
        if all(f.tag != t for f in felder):
            felder.append(Feld(t, zustand, dokument=dok, seite_scan=x))
            felder.sort(key=lambda f: f.tag)
    zeilen = [je_woche[m] for m in sorted(je_woche)]
    alle = [f for _, felder in zeilen for f in felder]
    erg.letzte_stunde = max((f.tag for f in alle), default=None)
    erg.abgedeckt_bis = max((f.tag for f in alle if f.zustand in ("da", "teil")), default=None)
    luecken = [f.tag for f in alle if f.zustand == "fehlt"]
    grenze = erg.abgedeckt_bis or date.min
    erg.fehlt_danach = [t for t in luecken if t > grenze]
    erg.fehlt_frueher = sum(t < grenze for t in luecken)
    erg.wochen = list(reversed(zeilen))
    return erg


def fenster(s: Session, k: Klasse, h: Heft, heute: date | None = None
            ) -> tuple[date | None, date]:
    """Time window of an upload into [h] today (step K2): from the day
    after the last covered lesson up to today. Covered: a binder by its
    spots with a photo or an entry (`_stellen`); a notebook by page by the
    newest photo of an earlier day (its dates are not known) – photos of
    today belong to the same batch. None at the start: nothing covered yet."""
    heute = heute or heftdienst.heute()
    if h.ordnung == "seite":
        from heftpilot_server.zeit import ortszeit
        frueher = [ortszeit(t).date() for t in s.scalars(select(Original.hochgeladen).where(
            Original.heft_id == h.id, Original.gesperrt.is_(False),
            Original.hochgeladen.is_not(None)))]
        frueher = [t for t in frueher if t < heute]
        letzte = max(frueher, default=None)
    else:
        stellen, _ = _stellen(s, k, h)
        letzte = max((t for t, (zustand, _, _) in stellen.items()
                      if t is not None and t <= heute and zustand in ("da", "teil")),
                     default=None)
    return (letzte + timedelta(days=1) if letzte else None), heute


def stunden_im_fenster(s: Session, k: Klasse, fach: str, von: date | None, bis: date
                       ) -> list[date]:
    """Lessons of [fach] in the window that took place (no „fiel aus“ or
    „nichts Neues“); without a start at most WOCHEN_VORGABE weeks back."""
    von = von or bis - timedelta(weeks=WOCHEN_VORGABE)
    return [t for _, tage in _lektionen(s, k, fach, von, bis) for t, wirkung in tage
            if wirkung is None]


def fenster_text(s: Session, k: Klasse, o: Original) -> str | None:
    """„Fotos aus den Stunden vom 27.10. bis 10.11. (5 Stunden Englisch)“ –
    for the pages to place, the scan page and the AI."""
    if o.fenster_bis is None or o.heft is None:
        return None
    fach = o.heft.fach
    if o.fenster_von is None:
        return f"Erste Fotos dieses Hefts – aus den Stunden bis {o.fenster_bis:%d.%m.}"
    tage = stunden_im_fenster(s, k, fach.id, o.fenster_von, o.fenster_bis)
    if not tage:
        return (f"Laut Stundenplan keine {fach.name}-Stunde vom {o.fenster_von:%d.%m.} bis "
                f"{o.fenster_bis:%d.%m.} – vielleicht schon abgedeckt oder eine Extrastunde")
    zahl = f"{len(tage)} Stunde{'n' if len(tage) != 1 else ''} {fach.name}"
    return f"Fotos aus den Stunden vom {tage[0]:%d.%m.} bis {tage[-1]:%d.%m.} ({zahl})"


# ------------------------------------------- a lesson / a page (13.11.2026)

@dataclass
class Stelle:
    """One notebook at one lesson (binder) or one page (notebook by page):
    what the page of the lesson shows and offers."""
    heft: Heft
    zustand: str                                   # as Feld.zustand
    stelle: object = None                          # Heftstelle or None
    fotos: list = field(default_factory=list)      # its photos (parts) in order
    dokument: object = None                        # the entry in the app
    anderes: str | None = None                     # state anders: that notebook

    @property
    def zeichen(self) -> str:
        return ZEICHEN[self.zustand]

    @property
    def text(self) -> str:
        return f"im {self.anderes}" if self.anderes else TEXT[self.zustand]


def _stelle(s: Session, k: Klasse, h: Heft, schluessel, stellen: dict) -> Stelle:
    from heftpilot_server import seiten
    st = seiten.stelle_holen(s, h, schluessel if h.ordnung == "seite" else None,
                             schluessel if h.ordnung != "seite" else None)
    zustand, _, dok = stellen.get(schluessel, ("fehlt", None, None))
    return Stelle(h, zustand, st, seiten.teile(s, st) if st else [], dok)


def tag_info(s: Session, k: Klasse, fach: str, tag: date, heute: date | None = None) -> dict:
    """Everything about [fach] on [tag]: the lesson (or its report), each
    binder of the subject, photos still without a spot whose time window
    holds the day, the lessons before and after."""
    from heftpilot_server.models import ScanSeite
    heute = heute or heftdienst.heute()
    w = heftdienst.woche_von(tag)
    liste = heftdienst.lektionen(s, k, w).get((tag, fach))
    wirkung = heftdienst.wirkung(heftdienst.gemeldet(s, k, w), tag, fach, liste) \
        if liste is not None else None
    # closed binders too: a lesson of last month may be in the full one
    hefte = [h for h in scans.hefte(s, k) if h.fach_id == fach and h.ordnung != "seite"]
    eintraege, gedeckt = [], {}
    for h in hefte:
        stellen, _ = _stellen(s, k, h)
        x = _stelle(s, k, h, tag, stellen)
        if x.zustand in ("da", "teil"):
            gedeckt[h.id] = h.name
        eintraege.append(x)
    for x in eintraege:
        if x.zustand == "fehlt":
            if wirkung:
                x.zustand = wirkung
            elif (andere := [n for i, n in gedeckt.items() if i != x.heft.id]):
                x.zustand, x.anderes = "anders", andere[0]
    # photos without a spot that can be from this day (K2 window)
    offen = [y for y in s.scalars(select(ScanSeite).join(Original).where(
        Original.heft_id.in_([h.id for h in hefte]), ScanSeite.heftstelle_id.is_(None),
        ScanSeite.ohne_abschrift.is_(None), Original.gesperrt.is_(False),
        Original.fenster_bis.is_not(None), Original.fenster_bis >= tag)
        .order_by(Original.hochgeladen, ScanSeite.nr))
        if y.original.fenster_von is None or y.original.fenster_von <= tag]
    tage = [t for _, ts in _lektionen(s, k, fach, tag - timedelta(days=70),
                                      tag + timedelta(days=70)) for t, _ in ts]
    return {"tag": tag, "stunde": liste is not None, "wirkung": wirkung,
            "hefte": eintraege, "offen": offen,
            "vorher": max((t for t in tage if t < tag), default=None),
            "nachher": min((t for t in tage if tag < t <= heute), default=None),
            "zukunft": tag > heute}


def seite_info(s: Session, k: Klasse, h: Heft, nr: int) -> dict:
    """A page of a notebook by page: its photos, entry, connection; the pages
    before and after that exist."""
    stellen, _ = _stellen(s, k, h)
    x = _stelle(s, k, h, nr, stellen)
    nummern = sorted(n for n in stellen if n is not None)
    return {"seite": nr, "eintrag": x,
            "vorher": max((n for n in nummern if n < nr), default=None),
            "nachher": min((n for n in nummern if n > nr), default=None)}


def fenster_hinweis(s: Session, k: Klasse, o: Original) -> str | None:
    """After an upload into a binder (step K4b, without comparing texts): no
    lesson took place since the last covered one – the photos are probably
    there already (from another child's notebook, or sent twice)."""
    if o.heft is None or o.heft.ordnung == "seite" or o.fenster_von is None:
        return None
    if stunden_im_fenster(s, k, o.heft.fach_id, o.fenster_von, o.fenster_bis):
        return None
    from heftpilot_server.lesen import datum_de
    return (f"{o.heft.fach.name} – {o.heft.name} ist bis "
            f"{datum_de(o.fenster_von - timedelta(days=1))} schon abgedeckt, seitdem war "
            "laut Stundenplan keine Stunde. Sind die Fotos vielleicht schon da? Dann beim "
            "Zuordnen als weiteren Stand nehmen oder löschen.")


def fach_stand(s: Session, k: Klasse, fach: str, heute: date | None = None,
               wochen: int = WOCHEN_VORGABE) -> list[HeftStand]:
    """The open notebooks of [fach] (closed ones only if there is no open
    one), binders first."""
    hefte = [h for h in scans.hefte(s, k) if h.fach_id == fach]
    offen = [h for h in hefte if not h.abgeschlossen] or hefte
    staende = [heft_stand(s, k, h, heute, wochen) for h in offen]
    return sorted(staende, key=lambda x: (not x.nach_datum, x.heft.nummer))
