"""Pages of scans, notebook spots, "same page, new photo", "continue scanning"
(MCP part M2b, entwurf-klassenverwaltung.md, „Dubletten beim Scannen“).

Every stored scan gets one ScanSeite per page: an image is its own page, a
PDF is rendered page by page (pypdfium2) into JPEGs next to it. Each page
gets fingerprints without any AI on the server – a difference hash of the
sheet (dark border cut off) and of its top, middle and bottom third, and
how much ink the bottom fifth holds.

The hashes only catch the same picture again (a re-upload, the same scan
re-exported). Measured on real notebooks (11.10.2026): two photos of the
same handwritten page can differ more than two different vocabulary pages
on lined paper. So a match is only a hint („bitte prüfen“) and never puts a
page anywhere by itself. Where a page belongs is decided by its page number
or date, read by the moderator's AI while transcribing and set with
`zuordnen` (MCP `scan_zuordnen` or the scan page); a spot that has scans
already gets the new one as its newest version („Stand vom …“, decision 1).
The server reads no handwriting.
"""
import io
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server.models import (Dokument, DokumentSeite, Ereignis, Heft, Heftstelle,
                                     Original, ScanSeite, Vokabel)

SEITE_PIXEL = 1600        # long side of rendered PDF pages
KI_PIXEL = 1568           # long side of images handed to an AI program
GLEICH = 4                # max. differing bits (of 64): the same picture again
STREIFEN_GLEICH = 6       # … and in each third at most this many
NACHTRAG_NEU = 14         # bottom third at least this different: an addition
TINTE = 0.003             # below: bottom of the page looks empty (real pages:
                          # half empty 0.0004, written to the bottom ≥ 0.013)


class SeitenFehler(Exception):
    pass


# ----------------------------------------------------------- fingerprints

def _dhash(bild) -> str:
    from PIL import Image
    g = bild.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    px = g.tobytes()                       # mode L: one byte per pixel
    bits = 0
    for zeile in range(8):
        for spalte in range(8):
            bits = bits << 1 | (px[zeile * 9 + spalte] > px[zeile * 9 + spalte + 1])
    return f"{bits:016x}"


def abstand(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def blatt(bild):
    """The sheet without the dark background around it (photos of a page
    on a table; scans are cropped already and stay as they are)."""
    from PIL import ImageFilter
    klein = bild.convert("L")
    klein.thumbnail((400, 400))
    maske = klein.filter(ImageFilter.MedianFilter(5)).point(lambda p: 255 if p > 110 else 0)
    box = maske.getbbox()
    if not box:
        return bild
    f = bild.size[0] / klein.size[0]
    b, h = bild.size
    x0, y0, x1, y1 = (int(round(v * f)) for v in box)
    return bild.crop((max(x0, 0), max(y0, 0), min(x1, b), min(y1, h)))


def fingerabdruck(bild) -> tuple[str, list[str], float]:
    """(hash, [top, middle, bottom], ink in the bottom fifth) of the sheet."""
    from PIL import ImageOps
    bild = blatt(bild)
    b, h = bild.size
    streifen = [_dhash(bild.crop((0, h * i // 3, b, h * (i + 1) // 3))) for i in range(3)]
    # bottom fifth without a thin margin (edges, shadows, punch holes count
    # as ink otherwise); only really dark pixels – ruled lines are light
    unten = bild.crop((b * 3 // 100, h * 4 // 5, b * 97 // 100, h * 97 // 100)).convert("L")
    unten = ImageOps.autocontrast(unten, cutoff=1)
    unten.thumbnail((400, 400))
    px = unten.tobytes()
    tinte = sum(1 for p in px if p < 64) / max(len(px), 1)
    return _dhash(bild), streifen, round(tinte, 5)


# ------------------------------------------------------------------ pages

def _pdf_seiten(daten: bytes):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(daten)
    try:
        for i in range(len(pdf)):
            seite = pdf[i]
            b, h = seite.get_size()
            bild = seite.render(scale=SEITE_PIXEL / max(b, h, 1)).to_pil().convert("RGB")
            yield i + 1, bild
            seite.close()
    finally:
        pdf.close()


def anlegen(s: Session, wurzel: Path, o: Original, daten: bytes) -> list[ScanSeite]:
    """Pages of a freshly stored scan [o] with the stored bytes [daten]
    (no commit). PDF pages are written as JPEG next to the scan."""
    from PIL import Image
    seiten = []
    if o.mime == "application/pdf":
        for nr, bild in _pdf_seiten(daten):
            pfad = o.pfad.rsplit(".", 1)[0] + f"-s{nr}.jpg"
            raus = io.BytesIO()
            bild.save(raus, "JPEG", quality=85, optimize=True)
            ziel = wurzel / pfad
            ziel.parent.mkdir(parents=True, exist_ok=True)
            if not ziel.exists():
                ziel.write_bytes(raus.getvalue())
            seiten.append(_seite(o, nr, pfad, bild))
    else:
        with Image.open(io.BytesIO(daten)) as bild:
            bild.load()
            seiten.append(_seite(o, 1, o.pfad, bild.convert("RGB")))
    for x in seiten:
        s.add(x)
    s.flush()
    return seiten


def _seite(o: Original, nr: int, pfad: str, bild) -> ScanSeite:
    h, streifen, tinte = fingerabdruck(bild)
    return ScanSeite(original_id=o.id, nr=nr, pfad=pfad, breite=bild.size[0],
                     hoehe=bild.size[1], hash=h, streifen=streifen, tinte_unten=tinte)


def nachholen(s: Session, wurzel: Path, neu: bool = False) -> int:
    """Pages for scans stored before M2b (CLI `heftpilot scans seiten`);
    with [neu] also the fingerprints of all pages again (after a change of
    how they are computed)."""
    from PIL import Image
    ohne = s.scalars(select(Original).where(
        Original.ablage == "server",
        ~select(ScanSeite.id).where(ScanSeite.original_id == Original.id).exists())).all()
    for o in ohne:
        anlegen(s, wurzel, o, (wurzel / o.pfad).read_bytes())
    zahl = len(ohne)
    if neu:
        for x in s.scalars(select(ScanSeite)):
            with Image.open(wurzel / x.pfad) as bild:
                x.hash, x.streifen, x.tinte_unten = fingerabdruck(bild.convert("RGB"))
            zahl += 1
    s.commit()
    return zahl


GROSS_PIXEL = 3000                      # enough to read a pencil note when zoomed


def bild_gross(wurzel: Path, seite: ScanSeite) -> bytes:
    """JPEG of a page in (nearly) full size, to zoom on a phone; long side
    at most GROSS_PIXEL, no metadata (re-encoded)."""
    from PIL import Image
    with Image.open(wurzel / seite.pfad) as bild:
        bild = bild.convert("RGB")
        bild.thumbnail((GROSS_PIXEL, GROSS_PIXEL))
        raus = io.BytesIO()
        bild.save(raus, "JPEG", quality=88)
    return raus.getvalue()


def bild_fuer_ki(wurzel: Path, seite: ScanSeite) -> bytes:
    """JPEG of a page, long side at most KI_PIXEL (what vision models use)."""
    from PIL import Image
    with Image.open(wurzel / seite.pfad) as bild:
        bild = bild.convert("RGB")
        bild.thumbnail((KI_PIXEL, KI_PIXEL))
        raus = io.BytesIO()
        bild.save(raus, "JPEG", quality=85)
    return raus.getvalue()


# ------------------------------------------------------- same page again

@dataclass
class Treffer:
    seite: ScanSeite          # the new page
    alt: ScanSeite            # the page it looks like
    nachtrag: bool            # top equal, bottom different


def vergleich(h: str, streifen: list[str], alt: ScanSeite) -> tuple[bool, bool, int]:
    """(same picture, addition, distance) of a page against an older one."""
    d = abstand(h, alt.hash)
    teile = [abstand(a, b) for a, b in zip(streifen, alt.streifen)]
    gleich = d <= GLEICH and max(teile) <= STREIFEN_GLEICH
    nachtrag = (not gleich and teile[0] <= GLEICH and teile[1] <= STREIFEN_GLEICH
                and teile[2] >= NACHTRAG_NEU)
    return gleich, nachtrag, d


def aehnliche(s: Session, neu: list[ScanSeite], heft_id: uuid.UUID) -> list[Treffer]:
    """For each new page the most similar older page in the same notebook –
    only a hint, see the module docstring."""
    alte = s.execute(select(ScanSeite, Original).join(Original)
                     .where(Original.heft_id == heft_id,
                            Original.id.not_in({x.original_id for x in neu}))).all()
    treffer = []
    for x in neu:
        beste = None
        for alt, _ in alte:
            gleich, nachtrag, d = vergleich(x.hash, x.streifen, alt)
            if (gleich or nachtrag) and (beste is None or d < beste[0]):
                beste = (d, alt, nachtrag)
        if beste:
            treffer.append(Treffer(x, beste[1], beste[2]))
    return treffer


# ------------------------------------------------------------ spots

def stelle_text(st: Heftstelle | None) -> str:
    if st is None:
        return "noch nicht zugeordnet"
    if st.seite is not None:
        return f"S. {st.seite}"
    return ("ca. " if st.geschaetzt else "") + st.datum.strftime("%d.%m.%Y")


# origin of the date of a spot (K3): the strongest one stays – an estimate
# never replaces a date read on the page or set by a moderator
HERKUNFT_RANG = {"geschaetzt": 0, "heft": 1, "bestaetigt": 2}


# does a spot follow on from the one before it (K4)
ANSCHLUSS = {"schliesst_an": "schließt an", "luecke": "Lücke davor vermutet",
             "unklar": "Anschluss unklar"}


def anschluss_setzen(s: Session, person_id: uuid.UUID, st: Heftstelle, wert: str | None,
                     notiz: str | None = None) -> None:
    """Result of the connection check of a spot (moderators or their AI; no
    commit); None clears it."""
    from heftpilot_server.scans import ist_moderator
    if not ist_moderator(s, person_id, st.heft.klasse_id):
        raise SeitenFehler("Den Anschluss setzen können nur Moderatoren der Klasse.")
    if wert is not None and wert not in ANSCHLUSS:
        raise SeitenFehler("Anschluss: " + ", ".join(ANSCHLUSS))
    st.anschluss = wert
    st.anschluss_notiz = (notiz or "").strip()[:500] or None if wert else None
    s.add(Ereignis(person_id=person_id, aktion="anschluss_gesetzt", objekt="heftstelle",
                   objekt_id=st.id, daten={"anschluss": wert}))


def datum_bestaetigen(s: Session, person_id: uuid.UUID, st: Heftstelle) -> None:
    """A moderator confirms an estimated date with one tap (no commit)."""
    from heftpilot_server.scans import ist_moderator
    if not ist_moderator(s, person_id, st.heft.klasse_id):
        raise SeitenFehler("Das Datum bestätigen können nur Moderatoren der Klasse.")
    if st.datum is not None and st.datum_herkunft != "bestaetigt":
        st.datum_herkunft = "bestaetigt"
        s.add(Ereignis(person_id=person_id, aktion="datum_bestaetigt", objekt="heftstelle",
                       objekt_id=st.id, daten={"datum": st.datum.isoformat()}))


def herkunft_setzen(s: Session, st: Heftstelle, herkunft: str) -> None:
    """After placing a photo at [st]: a spot without other photos takes
    [herkunft]; one from before without origin counts as confirmed."""
    if st.datum is None:
        return
    if herkunft not in HERKUNFT_RANG:
        raise SeitenFehler("Herkunft des Datums: heft, bestaetigt oder geschaetzt")
    fotos = s.scalar(select(func.count()).select_from(ScanSeite)
                     .where(ScanSeite.heftstelle_id == st.id))
    alt = st.datum_herkunft or ("bestaetigt" if fotos > 1 else None)
    if alt is None or HERKUNFT_RANG[herkunft] >= HERKUNFT_RANG[alt]:
        st.datum_herkunft = herkunft


def stelle_holen(s: Session, heft: Heft, seite: int | None = None,
                 datum: date | None = None, anlegen_: bool = False) -> Heftstelle | None:
    if heft.ordnung == "seite":
        if seite is None or seite < 1 or seite > 999:
            raise SeitenFehler(f"{heft.name} ist nach Seiten geordnet – Seitenzahl angeben")
        bedingung, werte = Heftstelle.seite == seite, {"seite": seite}
    else:
        if datum is None:
            raise SeitenFehler(f"{heft.name} ist nach Datum geordnet – Datum angeben")
        bedingung, werte = Heftstelle.datum == datum, {"datum": datum}
    st = s.scalar(select(Heftstelle).where(Heftstelle.heft_id == heft.id, bedingung))
    if st is None and anlegen_:
        st = Heftstelle(heft_id=heft.id, **werte)
        s.add(st)
        s.flush()
    return st


MAX_TEIL = 20


def _teil_auto(s: Session, seite: ScanSeite, st: Heftstelle, heft: Heft) -> int:
    """Part of [seite] at [st] when nobody chose one: alone → 1; looks like
    a page already there (photo taken again, addition at the bottom) → its
    part; else in a binder the next part (the entry goes on), in a
    vocabulary book the part of the newest (same page number = same page)."""
    andere = [x for x in staende(s, st, mit_gesperrten=True) if x.id != seite.id]
    if not andere:
        return 1
    for alt in andere:
        gleich, nachtrag, _ = vergleich(seite.hash, seite.streifen, alt)
        if gleich or nachtrag:
            return alt.teil
    if heft.ordnung == "datum":
        return max(x.teil for x in andere) + 1
    return andere[0].teil


def _einreihen(s: Session, st: Heftstelle, seite: ScanSeite, teil: int,
               stand: bool = False) -> None:
    """[seite] becomes part [teil] of [st]: the parts from there on move
    back one (no photo disappears behind another) – unless [stand]: then it
    is the same page photographed again and replaces part [teil] as its
    newest stand. Afterwards the parts are numbered 1, 2, 3 … again."""
    andere = [x for x in staende(s, st, mit_gesperrten=True) if x.id != seite.id]
    if not stand and any(x.teil == teil for x in andere):
        for x in andere:
            if x.teil >= teil:
                x.teil += 1
    seite.teil = teil
    nummern = sorted({x.teil for x in andere} | {teil})
    neu = {alt: i for i, alt in enumerate(nummern, 1)}
    for x in andere + [seite]:
        x.teil = neu[x.teil]
    reihenfolge_an_eintraege(s, andere + [seite])


def zuordnen(s: Session, person_id: uuid.UUID, seite: ScanSeite, nummer: int | None = None,
             datum: date | None = None, teil: int | None = None,
             stand: bool = False, herkunft: str = "bestaetigt") -> Heftstelle:
    """Put a scan page at a spot of its notebook (moderators; no commit).
    [teil]: its place among several photos of the spot (1, 2 …; the others
    move back), with [stand] the same page photographed again; without, the
    server suggests one (`_teil_auto`). [herkunft]: of the date (K3) – in
    the browser a moderator sets it (bestaetigt), the AI says heft or
    geschaetzt."""
    o = s.get(Original, seite.original_id)
    if o.heft_id is None:
        raise SeitenFehler("Der Scan gehört zu keinem Heft")
    heft = s.get(Heft, o.heft_id)
    st = stelle_holen(s, heft, nummer, datum, anlegen_=True)
    if teil is not None and not 1 <= teil <= MAX_TEIL:
        raise SeitenFehler(f"Teil 1 bis {MAX_TEIL}")
    if teil is None and seite.heftstelle_id == st.id:
        teil, stand = seite.teil, True           # same spot again: part stays
    if teil is None:
        teil, stand = _teil_auto(s, seite, st, heft), True   # suggestion: no moving
    seite.heftstelle, seite.zugeordnet_von = st, person_id
    _einreihen(s, st, seite, teil, stand)
    s.flush()
    herkunft_setzen(s, st, herkunft)
    # placing it confirms the notebook of a scan uploaded as „Heft weiß ich
    # nicht“ (in the browser; MCP asks for heft_nr before, review 16.11.)
    if o.heft_unklar:
        o.heft_unklar = False
        s.add(Ereignis(person_id=person_id, aktion="scan_heft_bestaetigt", objekt="original",
                       objekt_id=o.id, daten={"heft": str(o.heft_id)}))
    mitziehen(s, person_id, [seite])
    s.add(Ereignis(person_id=person_id, aktion="scan_zugeordnet", objekt="original",
                   objekt_id=o.id, daten={"seite": seite.nr, "stelle": stelle_text(st),
                                          "teil": seite.teil}))
    return st


def zuordnen_alle(s: Session, person_id: uuid.UUID, liste: list[ScanSeite],
                  nummer: int | None = None, datum: date | None = None,
                  ein_eintrag: bool = False) -> Heftstelle:
    """Several pages of one scan at once (no commit): in a notebook by date
    one entry over all of them – parts in their order, after the parts the
    spot already has; by page number consecutive pages from [nummer], or
    with [ein_eintrag] one entry over all of them at page [nummer] (parts).
    Returns the (first) spot."""
    if not liste:
        raise SeitenFehler("Bitte Seiten auswählen")
    o = s.get(Original, liste[0].original_id)
    if o.heft_id is None:
        raise SeitenFehler("Der Scan gehört zu keinem Heft")
    heft = s.get(Heft, o.heft_id)
    if heft.ordnung == "seite":
        if nummer is None:
            raise SeitenFehler(f"{heft.name} ist nach Seiten geordnet – Seitenzahl angeben")
        if ein_eintrag:
            st = stelle_holen(s, heft, nummer, None, anlegen_=True)
            ids = {x.id for x in liste}
            start = max((x.teil for x in staende(s, st, mit_gesperrten=True)
                         if x.id not in ids), default=0)
            for i, x in enumerate(liste, 1):
                zuordnen(s, person_id, x, nummer, None, start + i)
            return st
        erste = None
        for i, x in enumerate(liste):
            st = zuordnen(s, person_id, x, nummer + i, None, 1)
            erste = erste or st
        return erste
    st = stelle_holen(s, heft, None, datum, anlegen_=True)
    ids = {x.id for x in liste}
    schon = [x.teil for x in staende(s, st, mit_gesperrten=True) if x.id not in ids]
    start = max(schon, default=0)
    for i, x in enumerate(liste, 1):
        zuordnen(s, person_id, x, None, datum, start + i)
    return st


# why a page needs no transcription
OHNE_ABSCHRIFT = {
    "kein_lernstoff": "kein Lernstoff (Stundenablauf, Hausaufgaben)",
    "abgeschrieben": "steht schon in einem anderen Eintrag",
    "uebung": "Übung oder Lösungen ohne neuen Stoff",
}


def ohne_abschrift_setzen(s: Session, person_id: uuid.UUID, liste: list[ScanSeite],
                          grund: str | None) -> None:
    """Mark pages as nothing to transcribe ([grund] one of OHNE_ABSCHRIFT),
    or take the mark back (None); moderators, no commit."""
    if grund is not None and grund not in OHNE_ABSCHRIFT:
        raise SeitenFehler("Bitte einen Grund wählen")
    if not liste:
        raise SeitenFehler("Bitte Seiten auswählen")
    for x in liste:
        x.ohne_abschrift = grund
        s.add(Ereignis(person_id=person_id, aktion="seite_ohne_abschrift", objekt="original",
                       objekt_id=x.original_id, daten={"seite": x.nr, "grund": grund}))


def zusammenfassen(s: Session, person_id: uuid.UUID, liste: list[ScanSeite]
                   ) -> tuple[Heftstelle, list[Dokument]]:
    """Pages that belong to one entry, in the given order, become the parts
    of the spot of the first one (no commit) – also pages of different scans
    and pages that had a spot of their own (e.g. S. 1–3 of a workbook)."""
    if len(liste) < 2:
        raise SeitenFehler("Bitte mindestens zwei Seiten markieren")
    erste = liste[0]
    if erste.heftstelle is None:
        raise SeitenFehler("Die erste markierte Seite braucht eine Stelle im Heft – erst "
                           "zuordnen (Seitenzahl bzw. Datum)")
    heft_ids = {s.get(Original, x.original_id).heft_id for x in liste}
    if len(heft_ids) > 1:
        raise SeitenFehler("Die Seiten gehören zu verschiedenen Heften")
    st = erste.heftstelle
    betroffen = [d for d in abschriften_der_seiten(
        s, [x for x in liste if x.heftstelle is not None and x.heftstelle.id != st.id])]
    ids = {x.id for x in liste}
    start = max((x.teil for x in staende(s, st, mit_gesperrten=True) if x.id not in ids),
                default=0)
    for i, x in enumerate(liste, 1):
        alt = x.heftstelle
        x.heftstelle, x.teil, x.zugeordnet_von = st, start + i, person_id
        s.add(Ereignis(person_id=person_id, aktion="scan_zugeordnet", objekt="original",
                       objekt_id=x.original_id,
                       daten={"seite": x.nr, "stelle": stelle_text(st), "teil": x.teil,
                              "vorher": stelle_text(alt) if alt else None}))
    s.flush()
    # spots that are empty now go (no photo left)
    for alt in {x for x in s.scalars(select(Heftstelle).where(
            Heftstelle.heft_id == st.heft_id))}:
        if alt.id != st.id and not s.scalar(select(ScanSeite.id).where(
                ScanSeite.heftstelle_id == alt.id).limit(1)):
            s.delete(alt)
    gefolgt = mitziehen(s, person_id, liste)
    reihenfolge_an_eintraege(s, liste)
    return st, [d for d in betroffen if d.id not in gefolgt]


def abschriften_der_seiten(s: Session, liste: list[ScanSeite]) -> list[Dokument]:
    """The transcriptions of the spots of these pages (before they move:
    afterwards the entries need their header adjusted)."""
    gefunden: dict = {}
    for x in liste:
        if x.heftstelle is not None:
            d = abschrift(s, x.heftstelle.heft, x.heftstelle)
            if d is not None:
                gefunden[d.id] = d
    return list(gefunden.values())


def leere_stellen_loeschen(s: Session, heft_id: uuid.UUID | None) -> None:
    """Spots of a notebook without any photo left go (no commit) – else the
    notebook shows „zuletzt S. 12“ for a page that is no longer there."""
    if heft_id is None:
        return
    s.flush()
    for st in s.scalars(select(Heftstelle).where(Heftstelle.heft_id == heft_id)):
        if not s.scalar(select(ScanSeite.id).where(ScanSeite.heftstelle_id == st.id).limit(1)):
            s.delete(st)


def teil_setzen(s: Session, person_id: uuid.UUID, seite: ScanSeite, teil: int,
                stand: bool = False) -> None:
    """Change the part of a placed page (no commit); the others move."""
    if seite.heftstelle_id is None:
        raise SeitenFehler("Die Seite ist noch keiner Stelle im Heft zugeordnet")
    if not 1 <= teil <= MAX_TEIL:
        raise SeitenFehler(f"Teil 1 bis {MAX_TEIL}")
    _einreihen(s, seite.heftstelle, seite, teil, stand)
    s.add(Ereignis(person_id=person_id, aktion="scan_teil", objekt="original",
                   objekt_id=seite.original_id, daten={"seite": seite.nr, "teil": teil}))


def teile(s: Session, st: Heftstelle, mit_gesperrten: bool = False) -> list[ScanSeite]:
    """The current photos of a spot in their order: per part the newest
    stand."""
    neueste: dict[int, ScanSeite] = {}
    for x in staende(s, st, mit_gesperrten):     # newest first
        neueste.setdefault(x.teil, x)
    return [neueste[n] for n in sorted(neueste)]


def stelle_teil_text(x: ScanSeite) -> str:
    """Spot of a page, with its part when it is not the first."""
    text = stelle_text(x.heftstelle)
    return f"{text}, Teil {x.teil}" if x.heftstelle and x.teil > 1 else text


def staende(s: Session, st: Heftstelle, mit_gesperrten: bool = False) -> list[ScanSeite]:
    """Scan pages of a spot, newest first."""
    abfrage = (select(ScanSeite).join(Original).where(ScanSeite.heftstelle_id == st.id)
               .order_by(Original.hochgeladen.desc(), ScanSeite.nr))
    if not mit_gesperrten:
        abfrage = abfrage.where(Original.gesperrt.is_(False))
    return s.scalars(abfrage).all()


def verbundene(s: Session, liste: list[ScanSeite], nur_in_app: bool = True) -> list[Dokument]:
    """Entries linked with these pages (DokumentSeite), approved ones only
    unless [nur_in_app] is False."""
    if not liste:
        return []
    abfrage = (select(Dokument).join(DokumentSeite, DokumentSeite.dokument_id == Dokument.id)
               .where(DokumentSeite.scan_seite_id.in_([x.id for x in liste])).distinct())
    if nur_in_app:
        abfrage = abfrage.where(Dokument.status == "freigegeben")
    return s.scalars(abfrage.order_by(Dokument.schluessel)).all()


def verbinden(s: Session, d: Dokument, liste: list[ScanSeite]) -> int:
    """Link [d] with the pages [liste], after the pages it already has (no
    commit). Returns how many are new."""
    da = {z.scan_seite_id: z for z in s.scalars(select(DokumentSeite).where(
        DokumentSeite.dokument_id == d.id))}
    pos = max((z.position for z in da.values()), default=0)
    neu = 0
    for x in liste:
        if x.id not in da:
            pos += 1
            s.add(DokumentSeite(dokument_id=d.id, scan_seite_id=x.id, position=pos))
            da[x.id] = None
            neu += 1
    return neu


def seiten_des_eintrags(s: Session, d: Dokument) -> list[ScanSeite]:
    """The photos of an entry in their order."""
    return s.scalars(select(ScanSeite).join(
        DokumentSeite, DokumentSeite.scan_seite_id == ScanSeite.id).where(
        DokumentSeite.dokument_id == d.id).order_by(DokumentSeite.position)).all()


def passende_seiten(s: Session, d: Dokument, originale: list[Original]) -> list[ScanSeite]:
    """Pages of [originale] that belong to entry [d]: those at its place in
    the notebook (page number or date, same notebook number); none there →
    the pages without a spot; a single photo → that one."""
    passend, ohne = [], []
    for o in originale:
        liste = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                          .order_by(ScanSeite.nr)).all()
        for x in liste:
            st = x.heftstelle
            if st is None:
                ohne.append(x)
            elif st.heft.nummer == (d.heft or 1) and (
                    (st.seite is not None and st.seite == d.heftseite)
                    or (st.datum is not None and st.datum == d.datum)):
                passend.append(x)
        if len(liste) == 1 and liste[0] not in passend and liste[0] not in ohne:
            # one photo of its own: it belongs to the entry even at another spot
            passend.append(liste[0])
    if passend:
        return sorted(passend, key=lambda x: (x.teil, x.nr))
    if ohne:
        return ohne
    # no spot fits (e.g. dated entries in a notebook by page): the draft named
    # these scans – their photos with learning content
    alle = [x for o in originale for x in s.scalars(
        select(ScanSeite).where(ScanSeite.original_id == o.id).order_by(ScanSeite.nr))]
    return [x for x in alle if not x.ohne_abschrift] or alle


def abschrift(s: Session, heft: Heft, st: Heftstelle) -> Dokument | None:
    """Transcription of a spot: the entry linked with its photos, else (for
    entries from before the links) the vocabulary page with this page
    number in the same notebook (`heft:`), or the entry of this date."""
    fotos = s.scalars(select(ScanSeite).where(ScanSeite.heftstelle_id == st.id)).all()
    verbunden = verbundene(s, fotos)
    if verbunden:
        # a photo may belong to several entries: the one at this place first
        def passt(d: Dokument) -> bool:
            return (d.heft or 1) == heft.nummer and (
                (st.seite is not None and d.heftseite == st.seite)
                or (st.datum is not None and d.datum == st.datum))
        return sorted(verbunden, key=lambda d: (not passt(d), d.schluessel))[0]
    abfrage = select(Dokument).where(Dokument.klasse_id == heft.klasse_id,
                                     Dokument.fach_id == heft.fach_id)
    abfrage = abfrage.where(Dokument.status == "freigegeben")    # not one taken out
    if st.seite is not None:
        abfrage = abfrage.where(Dokument.heftseite == st.seite, Dokument.heft == heft.nummer)
    else:
        # several notebooks by date in one subject (Schulheft, Hefter): the
        # number counts as well
        abfrage = abfrage.where(Dokument.datum == st.datum, Dokument.art != "vokabeln",
                                Dokument.heft == heft.nummer)
    return s.scalars(abfrage.order_by(Dokument.schluessel)).first()


def letzte_zeilen(s: Session, d: Dokument, n: int = 3) -> list[str]:
    if d.art == "vokabeln":
        woerter = s.scalars(select(Vokabel).where(Vokabel.dokument_id == d.id)
                            .order_by(Vokabel.pos.desc()).limit(n)).all()
        return [f"{v.fremd} = {v.deutsch}" for v in reversed(woerter)]
    text = d.rumpf_markdown.split("\n## Karten", 1)[0].split("\n## Arbeitsblätter", 1)[0]
    zeilen = [z.strip() for z in text.splitlines() if z.strip() and not z.startswith("#")]
    return zeilen[-n:]


# ------------------------------------------------------ continue scanning

@dataclass
class Weiter:
    heft: Heft
    stelle: Heftstelle | None = None
    seite: ScanSeite | None = None      # newest scan of the last part of the last spot
    unten_leer: bool = False
    vorschlag: str = ""
    zeilen: list[str] = field(default_factory=list)
    abschrift: Dokument | None = None
    ohne_stelle: int = 0                # pages of this notebook not placed yet
    # the pages before it, newest first (the strip to swipe through, ends
    # with [seite]): current photos of the last VERLAUF spots
    verlauf: list[ScanSeite] = field(default_factory=list)


VERLAUF = 8                             # spots in the strip on "continue scanning"


def weiter_scannen(s: Session, hefte: list[Heft]) -> list[Weiter]:
    """Per open notebook: the last spot with its newest scan, whether its
    bottom is still empty, where to continue, the last lines of its
    transcription (decision 2), and the photos of the spots before it."""
    ergebnis = []
    for h in hefte:
        w = Weiter(h)
        w.ohne_stelle = len(s.scalars(select(ScanSeite.id).join(Original).where(
            Original.heft_id == h.id, ScanSeite.heftstelle_id.is_(None),
            Original.gesperrt.is_(False))).all())
        ordnung = Heftstelle.seite.desc() if h.ordnung == "seite" else Heftstelle.datum.desc()
        stellen = 0
        for st in s.scalars(select(Heftstelle).where(Heftstelle.heft_id == h.id)
                            .order_by(ordnung.nulls_last())):
            aktuell = teile(s, st)
            if not aktuell:
                continue
            if w.stelle is None:
                w.stelle, w.seite = st, aktuell[-1]
            w.verlauf.extend(reversed(aktuell))          # last part first
            stellen += 1
            if stellen >= VERLAUF:
                break
        if w.stelle is None:
            w.vorschlag = ("von vorn: erste Seite scannen" if not w.ohne_stelle else
                           f"{w.ohne_stelle} Seite(n) noch ohne Seitenzahl/Datum – erst zuordnen")
        else:
            w.unten_leer = w.seite.tinte_unten < TINTE
            if h.ordnung == "seite":
                w.vorschlag = (f"weiter auf S. {w.stelle.seite} (unten noch frei)"
                               if w.unten_leer else f"weiter bei S. {w.stelle.seite + 1}")
            else:
                w.vorschlag = (f"Eintrag vom {stelle_text(w.stelle)} geht unten weiter"
                               if w.unten_leer else
                               f"nächster Eintrag nach dem {stelle_text(w.stelle)}")
            w.abschrift = abschrift(s, h, w.stelle)
            if w.abschrift:
                w.zeilen = letzte_zeilen(s, w.abschrift)
        ergebnis.append(w)
    return ergebnis


def loeschen(s: Session, wurzel: Path, o: Original) -> None:
    """Pages of a scan that is deleted; rendered PDF pages go with it. The
    entries stay, only their link to these photos goes."""
    for x in s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)):
        for z in s.scalars(select(DokumentSeite).where(DokumentSeite.scan_seite_id == x.id)):
            s.delete(z)
        if x.pfad != o.pfad:
            (wurzel / x.pfad).unlink(missing_ok=True)
        s.delete(x)
    s.flush()


def fotos_ordnen(s: Session, d: Dokument, liste: list[ScanSeite]) -> None:
    """The photos of [d] in this order (no commit) – and, if they lie at one
    spot of the notebook, their parts there in the same order."""
    links = {z.scan_seite_id: z for z in s.scalars(select(DokumentSeite).where(
        DokumentSeite.dokument_id == d.id))}
    for i, x in enumerate(liste, 1):
        if x.id in links:
            links[x.id].position = i
    stellen = {x.heftstelle_id for x in liste}
    if len(stellen) == 1 and None not in stellen:
        # the parts follow: stands of the same part keep their part together
        alte = [x.teil for x in liste]
        neu = {alt: i for i, alt in enumerate(dict.fromkeys(alte), 1)}
        st = liste[0].heftstelle
        for x in staende(s, st, mit_gesperrten=True):
            if x.teil in neu:
                x.teil = neu[x.teil]


def reihenfolge_an_eintraege(s: Session, liste: list[ScanSeite]) -> None:
    """After the parts of a spot changed: the entries linked with these
    photos order them by part (no commit)."""
    s.flush()
    for d in verbundene(s, liste, nur_in_app=False):
        fotos = seiten_des_eintrags(s, d)
        geordnet = sorted(fotos, key=lambda x: (x.heftstelle_id is None, x.teil, x.nr))
        if geordnet != fotos:
            links = {z.scan_seite_id: z for z in s.scalars(select(DokumentSeite).where(
                DokumentSeite.dokument_id == d.id))}
            for i, x in enumerate(geordnet, 1):
                links[x.id].position = i


def foto_loesen(s: Session, d: Dokument, x: ScanSeite) -> bool:
    """[x] no longer belongs to [d] (linked by mistake); no commit."""
    z = s.get(DokumentSeite, (d.id, x.id))
    if z is None:
        return False
    s.delete(z)
    return True


# --------------------------------------------- entries follow their photos

def _ort(fotos: list[ScanSeite]):
    """(notebook, spot or None) if all photos lie in one notebook (and at one
    spot), else None."""
    hefte = {x.original.heft_id for x in fotos}
    if not fotos or len(hefte) != 1 or None in hefte:
        return None
    stellen = {x.heftstelle_id for x in fotos}
    st = fotos[0].heftstelle if len(stellen) == 1 and None not in stellen else None
    return fotos[0].original.heft, st


def mitziehen(s: Session, person_id: uuid.UUID | None, liste: list[ScanSeite]) -> set:
    """After photos moved (other spot, other notebook): their entries follow
    – if all photos of an entry lie in one notebook (and at one spot), the
    entry takes its notebook, page or date; with another notebook its topic
    goes. Open drafts of these scans get the same header. Returns the ids of
    the entries that followed (the others the page names). No commit."""
    from heftpilot_server.models import Entwurf
    s.flush()
    gefolgt = set()
    for d in verbundene(s, liste, nur_in_app=False):
        ort = _ort(seiten_des_eintrags(s, d))
        if ort is None:
            continue
        h, st = ort
        if h.fach_id != d.fach_id:
            continue
        gefolgt.add(d.id)
        vorher = (d.heft, d.heftseite, d.datum)
        if (d.heft or 1) != h.nummer:
            d.heft, d.thema, d.position = h.nummer, None, None
        if st is not None and st.seite is not None:
            d.heftseite = st.seite
        elif st is not None and st.datum is not None:
            d.datum = st.datum
        if (d.heft, d.heftseite, d.datum) != vorher:
            s.add(Ereignis(person_id=person_id, aktion="eintrag_folgt_fotos", objekt="dokument",
                           objekt_id=d.id, daten={"heft": d.heft, "heftseite": d.heftseite,
                                                  "datum": d.datum.isoformat() if d.datum
                                                  else None}))
    # open drafts of these scans: the same header
    originale = {str(x.original_id) for x in liste}
    for e in s.scalars(select(Entwurf).where(Entwurf.status == "offen")):
        if not originale & set(e.scans or []):
            continue
        fotos = [x for oid in e.scans or [] for x in s.scalars(
            select(ScanSeite).where(ScanSeite.original_id == uuid.UUID(oid)))
            if not x.ohne_abschrift]
        ort = _ort(fotos)
        if ort is None:
            continue
        h, st = ort
        e.markdown = kopf_setzen(e.markdown, h.nummer,
                                 st.seite if st is not None else None,
                                 st.datum if st is not None else None)
    return gefolgt


def kopf_setzen(markdown: str, heft: int, seite: int | None, datum) -> str:
    """[markdown] with notebook, page and date in its header (only what is
    given; a draft that follows its photos)."""
    import heftpilot_format as fmt
    kopf, rumpf = fmt.kopf_lesen(markdown)
    if not kopf:
        return markdown
    if heft > 1:
        kopf["heft"] = str(heft)
    else:
        kopf.pop("heft", None)
    if seite is not None:
        kopf["heftseite"] = str(seite)
    if datum is not None:
        kopf["datum"] = datum.isoformat()
    return fmt.datei_schreiben(kopf, rumpf)
