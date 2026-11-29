"""Read existing scans into the scan archive (MCP part M2c,
entwurf-klassenverwaltung.md, „Vorhandene Scans“).

The operator reads scans the family already has (e.g. from the NAS) once,
read-only: `heftpilot scans einlesen <datei> --klasse … --von …`. Only
notebook pages belong in the archive – no worksheets from publishers, no
tests, no pages with marks – so pages are chosen explicitly (`--seiten`),
and the header of a page with a name field can be cut off (`--ohne-kopf`).
Every chosen page becomes its own scan (JPEG), named neutrally – file names
from the NAS often carry the child's name and are not kept. Without
`--ausfuehren` nothing is stored: the command shows what it would do.
"""
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import scans, seiten
from heftpilot_server.models import Heft, Klasse, Original, Person, ScanSeite
from heftpilot_server.zeit import zeit_text

# "2026-10-03 10-16 englisch Vokabelheft …" (naming rule of the scans)
NAME = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2})-(\d{2})\s+([A-Za-zÄÖÜäöüß-]+)")
PIXEL = 2000              # long side of a page read from a PDF
KOPF_ANTEIL = 0.08        # share of the height cut off with --ohne-kopf
ZEITZONE = ZoneInfo("Europe/Berlin")


class EinleseFehler(Exception):
    pass


def aus_dateiname(name: str) -> tuple[datetime | None, str | None]:
    """(time of the scan, subject) from 'JJJJ-MM-TT HH-MM <fach> …'."""
    m = NAME.match(name)
    if not m:
        return None, None
    zeit = datetime.strptime(f"{m[1]} {m[2]}:{m[3]}", "%Y-%m-%d %H:%M").replace(tzinfo=ZEITZONE)
    fach = m[4].lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return zeit, fach


def seiten_waehlen(text: str | None, anzahl: int) -> list[int]:
    """'1-2,4' -> [1, 2, 4]; without a choice all pages."""
    if not text:
        return list(range(1, anzahl + 1))
    gewaehlt = []
    for teil in text.split(","):
        von, _, bis = teil.strip().partition("-")
        try:
            a, b = int(von), int(bis or von)
        except ValueError:
            raise EinleseFehler(f"Seiten wie 1-2,4, nicht „{text}“") from None
        if not 1 <= a <= b <= anzahl:
            raise EinleseFehler(f"Seiten 1 bis {anzahl}, nicht „{teil.strip()}“")
        gewaehlt += [n for n in range(a, b + 1) if n not in gewaehlt]
    return gewaehlt


def _bilder(daten: bytes, nummern: list[int]):
    """(page number, PIL image) of the chosen pages of a PDF or an image."""
    from PIL import Image, ImageOps
    if daten[:5] == b"%PDF-":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(daten)
        try:
            for nr in nummern:
                seite = pdf[nr - 1]
                b, h = seite.get_size()
                yield nr, seite.render(scale=PIXEL / max(b, h, 1)).to_pil().convert("RGB")
        finally:
            pdf.close()
    else:
        with Image.open(io.BytesIO(daten)) as bild:
            yield 1, ImageOps.exif_transpose(bild).convert("RGB")


@dataclass
class Seite:
    nr: int
    jpeg: bytes
    kopf_weg: bool
    aehnlich: list[str] = field(default_factory=list)   # "Scan vom … (S. 5)"
    ergebnis: str = ""


def vorbereiten(s: Session, datei: Path, heft: Heft | None, auswahl: str | None,
                ohne_kopf: str | None, kopf_anteil: float = KOPF_ANTEIL) -> list[Seite]:
    """The chosen pages as JPEG (header cut where asked), with the scans of
    the notebook they look like."""
    from PIL import Image
    daten = datei.read_bytes()
    if daten[:5] == b"%PDF-":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(daten)
        anzahl = len(pdf)
        pdf.close()
    else:
        anzahl = 1
    nummern = seiten_waehlen(auswahl, anzahl)
    kopf = set(seiten_waehlen(ohne_kopf, anzahl)) if ohne_kopf else set()
    alte = []
    if heft is not None:
        alte = s.execute(select(ScanSeite, Original).join(Original)
                         .where(Original.heft_id == heft.id)).all()
    ergebnis = []
    for nr, bild in _bilder(daten, nummern):
        if nr in kopf:
            b, h = bild.size
            bild = bild.crop((0, int(h * kopf_anteil), b, h))
        raus = io.BytesIO()
        bild.save(raus, "JPEG", quality=90, optimize=True)
        x = Seite(nr, raus.getvalue(), nr in kopf)
        h_, streifen, _ = seiten.fingerabdruck(Image.open(io.BytesIO(x.jpeg)).convert("RGB"))
        for alt, o in alte:
            if seiten.vergleich(h_, streifen, alt)[0]:
                am = zeit_text(o.hochgeladen, "%d.%m.%Y", "?")
                x.aehnlich.append(f"Scan vom {am} ({seiten.stelle_text(alt.heftstelle)})")
        ergebnis.append(x)
    return ergebnis


def einlesen(s: Session, wurzel: Path, datei: Path, k: Klasse, person: Person,
             fach: str | None = None, heft_nr: int | None = None, auswahl: str | None = None,
             ohne_kopf: str | None = None, ausfuehren: bool = False,
             vorschau: Path | None = None,
             kopf_anteil: float = KOPF_ANTEIL) -> tuple[Heft | None, list[Seite]]:
    """Read the chosen pages of [datei] into the archive of [k] as scans of
    [person] (commit when [ausfuehren]). Without [ausfuehren] only shows
    what would happen (and writes the pages to [vorschau] if given)."""
    zeit, fach_aus_name = aus_dateiname(datei.name)
    fach = fach or fach_aus_name
    if not fach:
        raise EinleseFehler("Fach nicht im Dateinamen – mit --fach angeben")
    if not scans.darf_hochladen(s, person.id, k.id):
        raise EinleseFehler(f"{person.email} ist in {k.ordner} weder Eltern noch Moderator")
    heft = None
    if heft_nr is not None:
        heft = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach,
                                           Heft.nummer == heft_nr))
        if heft is None:
            raise EinleseFehler(f"{fach} hat kein Heft {heft_nr} – im Browser anlegen")
    else:
        heft = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach,
                                           Heft.abgeschlossen.is_(False))
                        .order_by(Heft.nummer))
    if not 0 < kopf_anteil <= 0.3:
        raise EinleseFehler("Kopf: 1 bis 30 Prozent der Höhe")
    liste = vorbereiten(s, datei, heft, auswahl, ohne_kopf, kopf_anteil)
    if vorschau is not None:
        vorschau.mkdir(parents=True, exist_ok=True)
        for x in liste:
            (vorschau / f"{datei.stem[:10]}-{fach}-s{x.nr}.jpg").write_bytes(x.jpeg)
    if not ausfuehren:
        return heft, liste
    if heft is None:
        try:
            heft = scans.heft_waehlen(s, person.id, k, f"neu:{fach}")
        except scans.ScanFehler as e:
            raise EinleseFehler(str(e)) from None
    datum = zeit.strftime("%Y-%m-%d") if zeit else "ohne Datum"
    for x in liste:
        try:
            e = scans.speichern(s, wurzel, person, k, heft, x.jpeg,
                                f"eingelesen {datum} {fach}, Seite {x.nr}.jpg")
        except scans.ScanFehler as fehler:
            x.ergebnis = f"Fehler: {fehler}"
            continue
        if e.neu:
            e.original.aufgenommen = zeit
            x.ergebnis = "eingelesen" + "".join(
                f"; sieht aus wie Scan vom "
                f"{s.get(Original, t.alt.original_id).hochgeladen:%d.%m.%Y}"
                f"{' (Nachtrag?)' if t.nachtrag else ''}" for t in e.treffer)
        else:
            x.ergebnis = "schon da"
    s.commit()
    return heft, liste
