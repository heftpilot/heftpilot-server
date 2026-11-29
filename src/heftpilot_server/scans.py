"""Scan archive of a class (MCP part M2, entwurf-klassenverwaltung.md).

Parents of a class upload scans and photos of notebook pages; they lie on
the server under <scans>/<klasse>/<sha[:2]>/<sha>.<ext>, outside the web
folder, and are only delivered after checking the role. Moderators of the
class see all of them, whoever uploaded a scan sees their own – unless a
moderator has locked it. Never the other parents, never the app.

Before storing, images are written again without metadata (EXIF with GPS,
camera, time) and turned upright; PDFs lose their document information.
The same file twice in a class is recognised by the SHA-256 of the upload
and not stored again. Pages, notebook spots and "same page, new photo":
`seiten`.
"""
import hashlib
import io
import logging
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import lehrkraft, loeschliste, rollen, seiten
from heftpilot_server.models import (DokumentOriginal, DokumentSeite, Ereignis, Fach, Heft,
                                     Klasse,
                                     Original, Person, ScanSeite, UploadLink)

log = logging.getLogger(__name__)

# scanner apps save multi-page PDFs of 20–40 MB; nginx takes 100 MB per upload
MAX_BYTES = 50 * 1024 * 1024
MAX_PIXEL = 60_000_000          # a phone photo has 12–50 million
MAX_SEITEN = 60
# subject folders as in MITMACHEN.md; subjects of the class from the import
# come on top
# the same subjects as in the class repo (heftpilot_format.FAECHER)
FAECHER = tuple(fmt.FAECHER)
# notebooks of these subjects are vocabulary books, ordered by page
SPRACHEN = ("englisch", "franzoesisch", "latein", "spanisch", "italienisch")
ARTEN = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
         "application/pdf": "pdf"}


# confirmed with every upload (checkbox; zustimmung=ja for upload links).
# Each scan stores the version it was confirmed with (original.
# zustimmung_fassung), so a changed wording never rewrites what somebody
# agreed to: never change a text here, add a new version.
ZUSTIMMUNGEN = {
    "2026-10-11": ("Das sind Heftseiten oder Tafelbilder. Es ist kein Name, keine Note und "
                   "keine Anmerkung der Lehrkraft zu sehen, und es ist keine Seite aus einem "
                   "Schulbuch, Arbeitsheft oder einer Kopiervorlage. Die Moderatoren der "
                   "Klasse dürfen die Scans ansehen und mit ihrem KI-Programm abschreiben."),
}
ZUSTIMMUNG_FASSUNG = "2026-10-11"
ZUSTIMMUNG = ZUSTIMMUNGEN[ZUSTIMMUNG_FASSUNG]


class ScanFehler(Exception):
    """Shown to the uploader as it is."""


def _art(daten: bytes) -> str:
    """Type from the first bytes, not from the name or the browser."""
    if daten[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if daten[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if daten[:4] == b"RIFF" and daten[8:12] == b"WEBP":
        return "image/webp"
    if daten[:5] == b"%PDF-":
        return "application/pdf"
    if daten[4:8] == b"ftyp" and daten[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
        raise ScanFehler("HEIC-Fotos gehen hier nicht – bitte als JPG oder PDF hochladen "
                         "(iPhone: Einstellungen → Kamera → Formate → „Maximale "
                         "Kompatibilität“, oder mit einer Scan-App als PDF).")
    raise ScanFehler("nur JPG, PNG, WebP oder PDF")


def _bild_ohne_metadaten(daten: bytes, mime: str) -> bytes:
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXEL
    try:
        with Image.open(io.BytesIO(daten)) as bild:
            bild.load()
            bild = ImageOps.exif_transpose(bild)
            raus = io.BytesIO()
            if mime == "image/jpeg":
                if bild.mode not in ("RGB", "L"):
                    bild = bild.convert("RGB")
                bild.save(raus, "JPEG", quality=90, optimize=True)
            elif mime == "image/png":
                bild.save(raus, "PNG", optimize=True)
            else:
                bild.save(raus, "WEBP", quality=90)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ScanFehler("Bild zu groß (zu viele Pixel)") from None
    except (OSError, ValueError, SyntaxError):
        raise ScanFehler("Bild lässt sich nicht lesen") from None
    return raus.getvalue()


def _pdf_ohne_metadaten(daten: bytes) -> tuple[bytes, int]:
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PdfReadError
    try:
        pdf = PdfReader(io.BytesIO(daten))
        if pdf.is_encrypted:
            raise ScanFehler("PDF ist verschlüsselt – bitte ohne Passwort speichern")
        anzahl = len(pdf.pages)
        if not 1 <= anzahl <= MAX_SEITEN:
            raise ScanFehler(f"PDF mit 1 bis {MAX_SEITEN} Seiten")
        neu = PdfWriter()
        for seite in pdf.pages:          # pages only: no document info, no XMP
            neu.add_page(seite)
        raus = io.BytesIO()
        neu.write(raus)
    except (PdfReadError, ValueError, KeyError, TypeError):
        raise ScanFehler("PDF lässt sich nicht lesen") from None
    return raus.getvalue(), anzahl


def bereinigen(daten: bytes) -> tuple[bytes, str, int]:
    """(file without metadata, MIME type, pages)."""
    if not daten:
        raise ScanFehler("Datei ist leer")
    if len(daten) > MAX_BYTES:
        raise ScanFehler(f"höchstens {MAX_BYTES // (1024 * 1024)} MB je Datei – bitte in der "
                         "Scanner-App kleiner speichern (geringere Qualität) oder in "
                         "mehrere Dateien teilen")
    mime = _art(daten)
    if mime == "application/pdf":
        sauber, anzahl = _pdf_ohne_metadaten(daten)
        return sauber, mime, anzahl
    return _bild_ohne_metadaten(daten, mime), mime, 1


# ------------------------------------------------------------------ roles

def ist_moderator(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID) -> bool:
    return rollen.hat_rolle(s, person_id, klasse_id, "moderator")


# who photographs notebook pages: parents, pupils from 16 (their own
# notebook; they confirm the contribution conditions themselves, Art. 8
# DSGVO – decided 18.10.2026) and moderators; teachers too, in their
# subjects (decided 21.10.2026, `hochlade_faecher`) – the Heftcrew stays
# with these roles
HOCHLADEN = ("eltern", "schueler", "moderator")


def hochlade_faecher(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID) -> set[str] | None:
    """Subjects [person_id] may upload into: None for all (parents, pupils
    from 16, moderators, the class teacher), else those she teaches (empty:
    none)."""
    if rollen.hat_rolle(s, person_id, klasse_id, *HOCHLADEN) or \
            lehrkraft.ist_klassenleitung(s, person_id, klasse_id):
        return None
    return lehrkraft.lehr_faecher(s, person_id, klasse_id)


def darf_hochladen(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID,
                   fach: str | None = None) -> bool:
    """Into the class at all, or with [fach] into that subject."""
    erlaubt = hochlade_faecher(s, person_id, klasse_id)
    return erlaubt is None or (fach in erlaubt if fach else bool(erlaubt))


def ist_demo(k: Klasse) -> bool:
    """The demo class (school code demo): for trying out, not for real
    notebook pages."""
    return bool(k.schule and k.schule.kuerzel == "demo")


def klassen(s: Session, person_id: uuid.UUID) -> list[Klasse]:
    """Classes whose scan page this person may open – real classes first,
    the demo class last (one e-mail address can be in several classes);
    teachers in theirs."""
    alle = {k.id: k for k in rollen.klassen(s, person_id, *HOCHLADEN)}
    alle.update({k.id: k for k in lehrkraft.klassen(s, person_id)})
    return sorted(alle.values(), key=lambda k: (ist_demo(k), k.ordner))


def zuletzt_hochgeladen(s: Session, person_id: uuid.UUID) -> tuple[uuid.UUID, datetime] | None:
    """Class this person last uploaded a scan to (not the demo class), with
    the time of that upload."""
    for kid, zeit in s.execute(select(Original.klasse_id, Original.hochgeladen)
                               .where(Original.hochgeladen_von == person_id)
                               .order_by(Original.hochgeladen.desc()).limit(20)):
        k = s.get(Klasse, kid)
        if k is not None and not ist_demo(k):
            return kid, zeit
    return None


def zuletzt_genutzte_klasse(s: Session, person_id: uuid.UUID) -> uuid.UUID | None:
    """Class this person last uploaded a scan to (not the demo class)."""
    treffer = zuletzt_hochgeladen(s, person_id)
    return treffer[0] if treffer else None


def fach_des_scans(o: Original) -> str | None:
    return o.heft.fach_id if o.heft is not None else o.fach_id


def fuer_lehrkraft_sichtbar(s: Session, person_id: uuid.UUID, o: Original) -> bool:
    """The teacher of the scan's subject – only to compare with the
    transcription, unless the uploader switched it off (entwurf-lehrkraft.md)."""
    return (o.fuer_lehrkraft and not o.gesperrt and o.klasse_id is not None
            and fach_des_scans(o) in lehrkraft.lehr_faecher(s, person_id, o.klasse_id))


def sichtbar(s: Session, person_id: uuid.UUID, o: Original) -> bool:
    if o.ablage != "server" or o.klasse_id is None or o.datei_geloescht is not None:
        return False
    if ist_moderator(s, person_id, o.klasse_id):
        return True
    if o.hochgeladen_von == person_id and not o.gesperrt:
        return True
    return fuer_lehrkraft_sichtbar(s, person_id, o)


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID, o: Original, **daten):
    s.add(Ereignis(person_id=person_id, aktion=aktion, objekt="original", objekt_id=o.id,
                   daten=daten or None))


# ---------------------------------------------------------------- notebooks

def faecher(s: Session, k: Klasse) -> list[Fach]:
    """Subjects to choose from: the usual ones and those already in the DB."""
    for f in FAECHER:
        if s.get(Fach, f) is None:
            s.add(Fach(id=f, name=fmt.fachname(f)))
    s.flush()
    return s.scalars(select(Fach).order_by(Fach.name)).all()


def hefte(s: Session, k: Klasse, offen: bool = False) -> list[Heft]:
    abfrage = select(Heft).where(Heft.klasse_id == k.id)
    if offen:
        abfrage = abfrage.where(Heft.abgeschlossen.is_(False))
    return s.scalars(abfrage.order_by(Heft.fach_id, Heft.nummer)).all()


def heft_anlegen(s: Session, person_id: uuid.UUID | None, k: Klasse, fach_id: str,
                 name: str = "", ordnung: str | None = None) -> Heft:
    """Next notebook of [fach_id] in the class (no commit). Without an
    order: languages by page (vocabulary book), everything else by date."""
    if s.get(Fach, fach_id) is None:
        if fach_id not in FAECHER:
            raise ScanFehler("unbekanntes Fach")
        s.add(Fach(id=fach_id, name=fmt.fachname(fach_id)))
    ordnung = ordnung or ("seite" if fach_id in SPRACHEN else "datum")
    if ordnung not in ("seite", "datum"):
        raise ScanFehler("Ordnung nach Seite oder Datum")
    nummer = (s.scalar(select(func.max(Heft.nummer)).where(
        Heft.klasse_id == k.id, Heft.fach_id == fach_id)) or 0) + 1
    name = " ".join(name.split())[:60] or f"Heft {nummer}"
    h = Heft(klasse_id=k.id, fach_id=fach_id, nummer=nummer, name=name, ordnung=ordnung,
             angelegt_von=person_id)
    s.add(h)
    s.flush()
    s.add(Ereignis(person_id=person_id, aktion="heft_angelegt", objekt="heft", objekt_id=h.id,
                   daten={"klasse": k.ordner, "fach": fach_id, "nummer": nummer}))
    return h


def ordnung_aendern(s: Session, person_id: uuid.UUID, h: Heft, ordnung: str,
                    zuruecksetzen: bool = False) -> None:
    """Order of a notebook (no commit). Page numbers and dates do not
    convert into each other: with pages already placed only with
    [zuruecksetzen] – the spots go and the pages are placed anew (the
    transcriptions stay)."""
    if ordnung not in ("seite", "datum"):
        raise ScanFehler("Ordnung nach Seite oder Datum")
    from heftpilot_server.models import Heftstelle
    stellen = s.scalars(select(Heftstelle).where(Heftstelle.heft_id == h.id)).all()
    if stellen and not zuruecksetzen:
        raise ScanFehler(f"{h.name}: Seiten sind schon zugeordnet – zum Umstellen bestätigen, "
                         "dass die Zuordnungen wegfallen.")
    for st in stellen:
        for x in s.scalars(select(ScanSeite).where(ScanSeite.heftstelle_id == st.id)):
            x.heftstelle, x.teil = None, 1
        s.delete(st)
    h.ordnung = ordnung
    s.add(Ereignis(person_id=person_id, aktion="heft_ordnung", objekt="heft", objekt_id=h.id,
                   daten={"ordnung": ordnung}))


def heft_umbenennen(s: Session, person_id: uuid.UUID, h: Heft, name: str) -> None:
    """New name of a notebook, e.g. „Vokabelheft“ or „Schulheft“ instead of
    „Heft 1“ (moderators; no commit)."""
    if not ist_moderator(s, person_id, h.klasse_id):
        raise ScanFehler("Hefte umbenennen können nur Moderatoren der Klasse.")
    name = " ".join((name or "").split())[:60]
    if not name:
        raise ScanFehler("Bitte einen Namen angeben, z. B. „Vokabelheft“.")
    if s.scalar(select(Heft.id).where(Heft.klasse_id == h.klasse_id, Heft.fach_id == h.fach_id,
                                      Heft.id != h.id, func.lower(Heft.name) == name.lower())):
        raise ScanFehler(f"{h.fach.name} hat schon ein Heft „{name}“.")
    alt, h.name = h.name, name
    s.add(Ereignis(person_id=person_id, aktion="heft_umbenannt", objekt="heft", objekt_id=h.id,
                   daten={"vorher": alt, "name": name}))


def heft_loeschen(s: Session, person_id: uuid.UUID, h: Heft) -> None:
    """Delete an empty notebook (created by mistake; moderators, no
    commit). One with scans is not deleted – first move or delete them."""
    if not ist_moderator(s, person_id, h.klasse_id):
        raise ScanFehler("Hefte löschen können nur Moderatoren der Klasse.")
    from heftpilot_server.models import Heftstelle
    if s.scalar(select(Original.id).where(Original.heft_id == h.id).limit(1)):
        raise ScanFehler(f"{h.fach.name} – {h.name} hat noch Scans – erst verschieben oder "
                         "löschen.")
    for st in s.scalars(select(Heftstelle).where(Heftstelle.heft_id == h.id)):
        s.delete(st)
    s.add(Ereignis(person_id=person_id, aktion="heft_geloescht", objekt="heft", objekt_id=h.id,
                   daten={"fach": h.fach_id, "name": h.name}))
    s.delete(h)


def heft_uebersicht(s: Session, person_id: uuid.UUID, k: Klasse) -> list[dict]:
    """Per subject its notebooks with what this person sees of them:
    scans and pages (moderators all, others their own), the last spot."""
    from heftpilot_server.models import Heftstelle
    moderator = ist_moderator(s, person_id, k.id)
    alle = hefte(s, k)
    scans_ = liste(s, person_id, k)
    faecher_: dict = {}
    for h in alle:
        eigene = [o for o in scans_ if o.heft_id == h.id]
        ordnung = Heftstelle.seite.desc() if h.ordnung == "seite" else Heftstelle.datum.desc()
        letzte = s.scalar(select(Heftstelle).where(Heftstelle.heft_id == h.id)
                          .order_by(ordnung.nulls_last()).limit(1)) if moderator else None
        faecher_.setdefault(h.fach_id, {"fach": h.fach, "hefte": []})["hefte"].append({
            "heft": h, "scans": len(eigene), "seiten": sum(o.seiten or 1 for o in eigene),
            "letzte": letzte, "leer": not s.scalar(select(Original.id).where(
                Original.heft_id == h.id).limit(1))})
    return sorted(faecher_.values(), key=lambda f: f["fach"].name)


def heft_wechseln(s: Session, person_id: uuid.UUID, o: Original, h: Heft) -> list:
    """Move a scan into another notebook of its class (uploaded into the
    wrong one; moderators, no commit). Its pages lose their spot – page
    numbers and dates of one notebook mean nothing in another. Returns the
    transcriptions of its old spots (their header needs adjusting)."""
    if not ist_moderator(s, person_id, o.klasse_id):
        raise ScanFehler("Scans verschieben können nur Moderatoren der Klasse.")
    if h.klasse_id != o.klasse_id:
        raise ScanFehler("Das Heft gehört zu einer anderen Klasse.")
    if h.id == o.heft_id:
        return []
    liste = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)).all()
    betroffen = seiten.abschriften_der_seiten(s, liste)
    for x in liste:
        x.heftstelle, x.teil = None, 1
    vorher = o.heft_id
    o.heft_id, o.fach_id, o.heft_unklar = h.id, h.fach_id, False
    s.flush()
    # its time window belongs to the notebook: anew for [h], as on the day of
    # the upload (review 16.11.: it kept the one of the first notebook)
    if o.hochgeladen is not None:
        from heftpilot_server import heftkalender
        from heftpilot_server.zeit import ortszeit
        k = s.get(Klasse, o.klasse_id)
        o.fenster_von, o.fenster_bis = heftkalender.fenster(
            s, k, h, heute=ortszeit(o.hochgeladen).date())
        s.flush()                                  # before the refresh below
    s.refresh(o)
    seiten.leere_stellen_loeschen(s, vorher)
    _ereignis(s, "scan_verschoben", person_id, o, vorher=str(vorher) if vorher else None,
              heft=str(h.id))
    # the entries follow (all their photos moved) – the others are named
    gefolgt = seiten.mitziehen(s, person_id, liste)
    return [d for d in betroffen if d.id not in gefolgt]


def heft_bestaetigen(s: Session, person_id: uuid.UUID, o: Original) -> None:
    """A moderator confirms the notebook of a scan uploaded as „Heft weiß ich
    nicht“ (no commit); moving it (`heft_wechseln`) confirms as well."""
    if not ist_moderator(s, person_id, o.klasse_id):
        raise ScanFehler("Das Heft bestätigen können nur Moderatoren der Klasse.")
    if o.heft_unklar:
        o.heft_unklar = False
        _ereignis(s, "scan_heft_bestaetigt", person_id, o, heft=str(o.heft_id))


def heft_unklar(wert: str) -> bool:
    """The form chose „<Fach> – Heft weiß ich nicht“."""
    return wert.startswith("unklar:")


def heft_auswahl(offen: list[Heft], ohne_heft: list[Fach], mit_heften: bool = True
                 ) -> list[tuple[str, list[tuple[str, str]]]]:
    """Choices of the notebook field, by subject (alphabetical): its open
    notebooks, then „Heft weiß ich nicht“ if it has more than one; a subject
    without one offers its first. Without [mit_heften] (the scans page,
    where every open notebook has a card of its own) only the last two.
    [(Fach, [(value, label)])]."""
    gruppen: dict[str, tuple[str, list]] = {}
    zahl: dict[str, int] = {}
    for h in offen:
        zahl[h.fach_id] = zahl.get(h.fach_id, 0) + 1
        liste = gruppen.setdefault(h.fach_id, (h.fach.name, []))[1]
        if mit_heften:
            liste.append((str(h.id), h.name))
    for fach_id, (_, liste) in gruppen.items():
        if zahl[fach_id] > 1:
            liste.append((f"unklar:{fach_id}", "Heft weiß ich nicht"))
    for f in ohne_heft:
        gruppen.setdefault(f.id, (f.name, [(f"neu:{f.id}", "Heft 1 (neu)")]))
    return sorted((g for g in gruppen.values() if g[1]), key=lambda g: g[0])


def heft_waehlen(s: Session, person_id: uuid.UUID, k: Klasse, wert: str) -> Heft:
    """From the form field: id of an open notebook of the class,
    'neu:<fach>' for the first notebook of a subject that has none, or
    'unklar:<fach>' („Heft weiß ich nicht“: its first open notebook – the
    caller marks the scan `heft_unklar`)."""
    if wert.startswith(("neu:", "unklar:")):
        fach_id = wert.split(":", 1)[1]
        if not darf_hochladen(s, person_id, k.id, fach_id):
            raise ScanFehler("In dieses Fach können nur seine Lehrkräfte, die Eltern und die "
                             "Moderatoren hochladen.")
        vorhanden = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach_id,
                                                Heft.abgeschlossen.is_(False))
                             .order_by(Heft.nummer))
        return vorhanden or heft_anlegen(s, person_id, k, fach_id)
    try:
        h = s.get(Heft, uuid.UUID(wert))
    except ValueError:
        h = None
    if h is None or h.klasse_id != k.id or h.abgeschlossen:
        raise ScanFehler("Bitte ein Heft auswählen.")
    if not darf_hochladen(s, person_id, k.id, h.fach_id):
        raise ScanFehler("In dieses Fach können nur seine Lehrkräfte, die Eltern und die "
                         "Moderatoren hochladen.")
    return h


def zuletzt_genutztes_heft(s: Session, person_id: uuid.UUID, k: Klasse) -> uuid.UUID | None:
    return s.scalar(select(Original.heft_id).where(
        Original.klasse_id == k.id, Original.hochgeladen_von == person_id,
        Original.heft_id.is_not(None)).order_by(Original.hochgeladen.desc()).limit(1))


# -------------------------------------------------------------------- store

def neutraler_name(heft: Heft, mime: str, zeit: datetime) -> str:
    """Name a scan is stored and shown under: subject and local time of the
    upload, e.g. „Mathe 13.10.2026 10.41.pdf“. The name of the uploaded file
    is not kept – on a phone it often holds the child's name."""
    from heftpilot_server.zeit import zeit_text
    return f"{heft.fach.name} {zeit_text(zeit, '%d.%m.%Y %H.%M')}.{ARTEN[mime]}"


def _dateiname(name: str | None) -> str | None:
    if not name:
        return None
    name = re.sub(r"[\x00-\x1f/\\]", "", name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    return name.strip()[:120] or None


def _schreiben(ziel: Path, daten: bytes):
    try:
        ziel.parent.mkdir(parents=True, exist_ok=True)
        if ziel.exists():
            return
        tmp = ziel.with_name(f".{ziel.name}.{uuid.uuid4().hex}")
        tmp.write_bytes(daten)
        os.replace(tmp, ziel)
    except OSError:
        # e.g. the folder was created by Docker as root: the operator sees
        # the cause in the log, the parent a message instead of an error 500
        log.exception("Scan-Ablage nicht beschreibbar: %s", ziel.parent)
        raise ScanFehler("Die Ablage auf dem Server ist nicht beschreibbar – bitte dem "
                         "Betreiber melden.") from None


@dataclass
class Ergebnis:
    original: Original
    neu: bool
    # pages that look like an older scan of the same notebook
    treffer: list = field(default_factory=list)


def speichern(s: Session, wurzel: Path, person: Person, k: Klasse, heft: Heft,
              daten: bytes, dateiname: str | None = None, unklar: bool = False) -> Ergebnis:
    """Store one upload in the archive of [k] (commit by the caller). The
    caller has the confirmation; without it nothing comes here. Uploads
    from the browser pass no [dateiname] and get a neutral one
    (`neutraler_name`); only the operator's import names its files itself.
    [unklar]: uploaded as „Heft weiß ich nicht“."""
    from heftpilot_server import heftkalender
    if not darf_hochladen(s, person.id, k.id, heft.fach_id):
        raise ScanFehler("Scans hochladen können Eltern, Moderatoren und die Lehrkräfte "
                         "des Fachs.")
    roh = hashlib.sha256(daten).hexdigest()
    da = s.scalar(select(Original).where(Original.klasse_id == k.id,
                                         Original.sha256_upload == roh))
    if da is not None:
        return Ergebnis(da, False)
    sauber, mime, anzahl = bereinigen(daten)
    sha = hashlib.sha256(sauber).hexdigest()
    jetzt = datetime.now(timezone.utc)
    pfad = f"{k.ordner}/{sha[:2]}/{sha}.{ARTEN[mime]}"
    # before the new scan is in: the window ends at the last covered lesson
    von, bis = heftkalender.fenster(s, k, heft)
    _schreiben(wurzel / pfad, sauber)
    o = Original(klasse_id=k.id, sha256=sha, sha256_upload=roh, ablage="server", pfad=pfad,
                 dateiname=_dateiname(dateiname) or neutraler_name(heft, mime, jetzt),
                 fach_id=heft.fach_id, heft_id=heft.id, fenster_von=von, fenster_bis=bis,
                 heft_unklar=unklar,
                 mime=mime, groesse=len(sauber), seiten=anzahl, hochgeladen_von=person.id,
                 hochgeladen=jetzt, zustimmung=jetzt, zustimmung_fassung=ZUSTIMMUNG_FASSUNG)
    s.add(o)
    s.flush()
    try:
        neu = seiten.anlegen(s, wurzel, o, sauber)
    except OSError:
        log.exception("Seiten des Scans nicht angelegt: %s", pfad)
        raise ScanFehler("Die Ablage auf dem Server ist nicht beschreibbar – bitte dem "
                         "Betreiber melden.") from None
    treffer = seiten.aehnliche(s, neu, heft.id)
    _ereignis(s, "scan_hochgeladen", person.id, o, klasse=k.ordner, fach=heft.fach_id)
    return Ergebnis(o, True, treffer)


def datei(wurzel: Path, o: Original) -> Path:
    p = (wurzel / o.pfad).resolve()
    if not p.is_relative_to(wurzel.resolve()):
        raise ScanFehler("Datei nicht gefunden")
    return p


def liste(s: Session, person_id: uuid.UUID, k: Klasse, heft_id: uuid.UUID | None = None
          ) -> list[Original]:
    """Scans of the class this person may see, newest first: moderators
    all, others their own, a teacher also those of her subjects."""
    abfrage = select(Original).where(Original.klasse_id == k.id, Original.ablage == "server",
                                     Original.datei_geloescht.is_(None))
    if heft_id:
        abfrage = abfrage.where(Original.heft_id == heft_id)
    abfrage = abfrage.order_by(Original.hochgeladen.desc())
    if ist_moderator(s, person_id, k.id):
        return s.scalars(abfrage).all()
    if lehrkraft.lehr_faecher(s, person_id, k.id):
        return [o for o in s.scalars(abfrage.where(Original.gesperrt.is_(False)))
                if o.hochgeladen_von == person_id or fuer_lehrkraft_sichtbar(s, person_id, o)]
    return s.scalars(abfrage.where(Original.hochgeladen_von == person_id,
                                   Original.gesperrt.is_(False))).all()


def sperren(s: Session, person_id: uuid.UUID, o: Original, ja: bool = True):
    if not ist_moderator(s, person_id, o.klasse_id):
        raise ScanFehler("Sperren können nur Moderatoren der Klasse.")
    o.gesperrt, o.gesperrt_von = ja, (person_id if ja else None)
    _ereignis(s, "scan_gesperrt" if ja else "scan_entsperrt", person_id, o)


def loeschen(s: Session, wurzel: Path, person_id: uuid.UUID, o: Original):
    """Whoever uploaded it (unless locked) or a moderator; removes the file
    as well (commit by the caller)."""
    if not (ist_moderator(s, person_id, o.klasse_id)
            or (o.hochgeladen_von == person_id and not o.gesperrt)):
        raise ScanFehler("Löschen können wer hochgeladen hat und Moderatoren der Klasse.")
    _ereignis(s, "scan_geloescht", person_id, o)
    loeschliste.merken(s, "original", o.id)
    original_weg(s, wurzel, o)


def original_weg(s: Session, wurzel: Path, o: Original) -> None:
    """The scan with its pages and file (no check, no commit) – also when a
    backup is played back (loeschliste.anwenden)."""
    for v in s.scalars(select(DokumentOriginal).where(DokumentOriginal.original_id == o.id)):
        s.delete(v)
    p = datei(wurzel, o)
    seiten.loeschen(s, wurzel, o)
    heft_id = o.heft_id
    s.delete(o)
    s.flush()
    seiten.leere_stellen_loeschen(s, heft_id)
    andere = s.scalar(select(Original.id).where(Original.pfad == o.pfad))
    if andere is None:
        p.unlink(missing_ok=True)


def _darf_seiten(s: Session, person_id: uuid.UUID, o: Original) -> None:
    if not (ist_moderator(s, person_id, o.klasse_id)
            or (o.hochgeladen_von == person_id and not o.gesperrt)):
        raise ScanFehler("Seiten löschen können wer hochgeladen hat und Moderatoren der Klasse.")


def _pdf_mit(wurzel: Path, o: Original, nrs: list[int]) -> bytes:
    """The stored PDF of [o] with only the pages [nrs] (1 = first), in order."""
    from pypdf import PdfReader, PdfWriter
    pdf = PdfReader(datei(wurzel, o))
    neu = PdfWriter()
    for nr in nrs:
        neu.add_page(pdf.pages[nr - 1])
    raus = io.BytesIO()
    neu.write(raus)
    return raus.getvalue()


def _ausschneiden(s: Session, wurzel: Path, o: Original, weg: set[int]) -> None:
    """Cut the pages [weg] out of the PDF of [o]: a new stored file without
    them, their page images and the old file gone, the rest moves up (no
    commit)."""
    liste = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                      .order_by(ScanSeite.nr)).all()
    bleiben = [x for x in liste if x.nr not in weg]
    daten = _pdf_mit(wurzel, o, [x.nr for x in bleiben])
    sha = hashlib.sha256(daten).hexdigest()
    k = s.get(Klasse, o.klasse_id)
    pfad = f"{k.ordner}/{sha[:2]}/{sha}.pdf"
    _schreiben(wurzel / pfad, daten)
    alt_datei = datei(wurzel, o)
    for x in liste:
        if x.nr in weg:
            if x.pfad != o.pfad:
                (wurzel / x.pfad).unlink(missing_ok=True)
            for z in s.scalars(select(DokumentSeite).where(DokumentSeite.scan_seite_id == x.id)):
                s.delete(z)                      # the entry stays, only the link goes
            s.delete(x)
    s.flush()
    for neu_nr, x in enumerate(bleiben, 1):     # ascending: no clash of (original, nr)
        if x.nr != neu_nr:
            x.nr = neu_nr
            s.flush()
    vorher = o.pfad
    o.pfad, o.sha256, o.groesse, o.seiten = pfad, sha, len(daten), len(bleiben)
    s.flush()
    if s.scalar(select(Original.id).where(Original.pfad == vorher)) is None:
        alt_datei.unlink(missing_ok=True)


def _pdf_seiten_pruefen(s: Session, o: Original, nrs: set[int]) -> None:
    anzahl = s.scalar(select(func.count()).select_from(ScanSeite).where(
        ScanSeite.original_id == o.id))
    if o.mime != "application/pdf" or anzahl < 2:
        raise ScanFehler("Nur aus PDFs mit mehreren Seiten – sonst den ganzen Scan löschen "
                         "bzw. verschieben.")
    if not nrs or not nrs <= set(range(1, anzahl + 1)):
        raise ScanFehler("Bitte Seiten des Scans auswählen.")
    if len(nrs) == anzahl:
        raise ScanFehler("Das sind alle Seiten – dafür den ganzen Scan löschen bzw. "
                         "verschieben.")


def seiten_loeschen(s: Session, wurzel: Path, person_id: uuid.UUID, o: Original,
                    nrs: set[int]) -> None:
    """Several pages of a PDF at once, as `seite_loeschen`."""
    _darf_seiten(s, person_id, o)
    _pdf_seiten_pruefen(s, o, nrs)
    _ausschneiden(s, wurzel, o, nrs)
    seiten.leere_stellen_loeschen(s, o.heft_id)
    _ereignis(s, "scan_seite_geloescht", person_id, o, seiten=sorted(nrs))


def seite_loeschen(s: Session, wurzel: Path, person_id: uuid.UUID, o: Original, nr: int):
    """Remove one page of a PDF – e.g. a page of the textbook that may not
    go to other families (copyright). The page is cut out of the stored
    PDF as well, so nothing of it stays on the server; the pages after it
    move up (commit by the caller). Who may: as for deleting the scan."""
    _darf_seiten(s, person_id, o)
    _pdf_seiten_pruefen(s, o, {nr})
    _ausschneiden(s, wurzel, o, {nr})
    _ereignis(s, "scan_seite_geloescht", person_id, o, seite=nr)


def seiten_verschieben(s: Session, wurzel: Path, person_id: uuid.UUID, o: Original,
                       nrs: set[int], h: Heft) -> tuple[Original, list]:
    """Some pages of a PDF belong into another notebook (e.g. worksheets
    in the scan of the exercise book): they become a scan of their own in
    [h] – same uploader, upload time and confirmation – and are cut out of
    [o]. Moderators; no commit. Returns the new scan and the transcriptions
    of the moved pages' old spots (their header needs adjusting)."""
    if not ist_moderator(s, person_id, o.klasse_id):
        raise ScanFehler("Seiten verschieben können nur Moderatoren der Klasse.")
    if h.klasse_id != o.klasse_id:
        raise ScanFehler("Das Heft gehört zu einer anderen Klasse.")
    _pdf_seiten_pruefen(s, o, nrs)
    weg = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id,
                                            ScanSeite.nr.in_(nrs))).all()
    betroffen = seiten.abschriften_der_seiten(s, weg)
    daten = _pdf_mit(wurzel, o, sorted(nrs))
    sha = hashlib.sha256(daten).hexdigest()
    k = s.get(Klasse, o.klasse_id)
    pfad = f"{k.ordner}/{sha[:2]}/{sha}.pdf"
    _schreiben(wurzel / pfad, daten)
    am = o.hochgeladen or datetime.now(timezone.utc)
    neu = Original(klasse_id=k.id, sha256=sha, ablage="server", pfad=pfad,
                   dateiname=neutraler_name(h, o.mime, am),
                   fach_id=h.fach_id, heft_id=h.id, mime=o.mime, groesse=len(daten),
                   seiten=len(nrs), hochgeladen_von=o.hochgeladen_von, hochgeladen=o.hochgeladen,
                   zustimmung=o.zustimmung, zustimmung_fassung=o.zustimmung_fassung,
                   gesperrt=o.gesperrt, gesperrt_von=o.gesperrt_von)
    if h.fach_id == o.fach_id:              # the same lessons, another notebook
        neu.fenster_von, neu.fenster_bis = o.fenster_von, o.fenster_bis
    s.add(neu)
    s.flush()
    neue_seiten = seiten.anlegen(s, wurzel, neu, daten)
    # the links of the moved pages go to their new copies (entries keep their photos)
    for alt_x, neu_x in zip(sorted(weg, key=lambda y: y.nr), neue_seiten):
        for d in seiten.verbundene(s, [alt_x], nur_in_app=False):
            seiten.verbinden(s, d, [neu_x])
    _ausschneiden(s, wurzel, o, nrs)
    seiten.leere_stellen_loeschen(s, o.heft_id)
    _ereignis(s, "scan_geteilt", person_id, o, seiten=sorted(nrs), neu=str(neu.id),
              heft=str(h.id))
    gefolgt = seiten.mitziehen(s, person_id, neue_seiten)
    return neu, [d for d in betroffen if d.id not in gefolgt]


# ------------------------------------------------------------ upload links

LINK_MINUTEN = 30
LINKS_PRO_STUNDE = 10


def link_erzeugen(s: Session, person_id: uuid.UUID, k: Klasse, heft: Heft | None = None,
                  fach_id: str | None = None) -> tuple[str, datetime]:
    """Upload link for moderators of [k] (no commit). Returns (token,
    valid until); only the SHA-256 of the token is stored."""
    from datetime import timedelta
    from heftpilot_server.anmeldung import streuwert, zufall
    if not ist_moderator(s, person_id, k.id):
        raise ScanFehler("Upload-Links können nur Moderatoren der Klasse erzeugen.")
    jetzt = datetime.now(timezone.utc)
    letzte = s.scalar(select(func.count()).select_from(UploadLink).where(
        UploadLink.person_id == person_id, UploadLink.erstellt > jetzt - timedelta(hours=1)))
    if letzte >= LINKS_PRO_STUNDE:
        raise ScanFehler(f"Höchstens {LINKS_PRO_STUNDE} Upload-Links je Stunde.")
    # expired links of everybody go
    s.execute(UploadLink.__table__.delete().where(UploadLink.gueltig_bis < jetzt
                                                  - timedelta(days=1)))
    token = zufall()
    bis = jetzt + timedelta(minutes=LINK_MINUTEN)
    s.add(UploadLink(token_sha256=streuwert(token), person_id=person_id, klasse_id=k.id,
                     heft_id=heft.id if heft else None, fach_id=fach_id, erstellt=jetzt,
                     gueltig_bis=bis))
    s.add(Ereignis(person_id=person_id, aktion="upload_link", objekt="klasse", objekt_id=k.id))
    return token, bis


def link_finden(s: Session, token: str) -> UploadLink | None:
    from heftpilot_server.anmeldung import TOKEN_ZEICHEN, streuwert, utc
    if not TOKEN_ZEICHEN.match(token or ""):
        return None
    link = s.get(UploadLink, streuwert(token))
    if link is None or utc(link.gueltig_bis) < datetime.now(timezone.utc):
        return None
    if not darf_hochladen(s, link.person_id, link.klasse_id):
        return None
    return link


def name_von(s: Session, person_id: uuid.UUID | None) -> str:
    if person_id is None:
        return "gelöschtes Konto"
    p = s.get(Person, person_id)
    return p.anzeigename if p else "gelöschtes Konto"



# ------------------------------------------------- entries into another notebook

def eintraege_in_heft(s: Session, wurzel: Path, person_id: uuid.UUID, dokumente: list,
                      h: Heft) -> int:
    """Entries (with their photos) into notebook [h] of the same subject
    (moderators, no commit): a scan whose pages all belong to these entries
    changes its notebook, single pages of a PDF are cut out into a scan of
    their own there; the links stay. The entries leave their topic; their
    photos are placed anew in [h]."""
    if not ist_moderator(s, person_id, h.klasse_id):
        raise ScanFehler("Einträge verschieben können nur Moderatoren der Klasse.")
    if any(d.fach_id != h.fach_id for d in dokumente):
        raise ScanFehler(f"{h.name} ist ein Heft in {h.fach.name} – nur Einträge dieses Fachs.")
    fotos = {x.id: (d, x) for d in dokumente for x in seiten.seiten_des_eintrags(s, d)}
    originale: dict = {}
    for d, x in fotos.values():
        originale.setdefault(x.original_id, []).append((d, x))
    for oid, paare in originale.items():
        o = s.get(Original, oid)
        if o.heft_id == h.id:
            continue
        alle = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                         .order_by(ScanSeite.nr)).all()
        mit = {x.nr for _, x in paare}
        if mit >= {x.nr for x in alle}:
            heft_wechseln(s, person_id, o, h)
            continue
        # some pages of a PDF: a scan of their own, linked again in order
        nach_nr = {x.nr: d for d, x in paare}
        neu, _ = seiten_verschieben(s, wurzel, person_id, o, mit, h)
        neue_seiten = s.scalars(select(ScanSeite).where(ScanSeite.original_id == neu.id)
                                .order_by(ScanSeite.nr)).all()
        for nr, x in zip(sorted(mit), neue_seiten):
            seiten.verbinden(s, nach_nr[nr], [x])
    for d in dokumente:
        d.heft, d.thema, d.position = h.nummer, None, None
        s.add(Ereignis(person_id=person_id, aktion="eintrag_verschoben", objekt="dokument",
                       objekt_id=d.id, daten={"heft": h.nummer}))
    return len(dokumente)
