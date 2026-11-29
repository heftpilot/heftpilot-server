"""Export to Anki (Konzept-plattform 17.9, entwurf-heftdienst.md S2): the
approved entries of a class as an Anki package (.apkg) – one deck per
subject, a sub-deck per entry; cards front/back with pictures and sound,
vocabulary in both directions. The source of every medium stays visible on
the back (CC BY/BY-SA attribution).

Stable ids: notes get a GUID from class and card key, so importing a newer
export updates the cards instead of doubling them (Anki keeps the learning
progress).
"""
import hashlib
import html
import random
import tempfile
from pathlib import Path, PurePosixPath

import genanki
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import quellen
from heftpilot_server.config import einstellungen
from heftpilot_server.models import Dokument, Fach, Klasse, Medium

STIL = """.card { font-family: system-ui, sans-serif; font-size: 22px; text-align: center;
  color: #1d2733; background: #fbf8f2; }
img { max-width: 100%; max-height: 45vh; }
.quelle { font-size: 12px; color: #6b7280; margin-top: 12px; }
.hinweis { font-size: 16px; color: #6b7280; }
ul.auswahl { display: inline-block; text-align: left; }"""


def _id(text: str) -> int:
    """A stable id in Anki's range from a text."""
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16) | (1 << 30)


KARTE = genanki.Model(
    _id("heftpilot-karte-1"), "Heftpilot Karte",
    fields=[{"name": "Frage"}, {"name": "Antwort"}, {"name": "Quelle"}],
    templates=[{"name": "Karte", "qfmt": "{{Frage}}",
                "afmt": "{{FrontSide}}<hr id=answer>{{Antwort}}"
                        "<div class=quelle>{{Quelle}}</div>"}],
    css=STIL)

VOKABEL = genanki.Model(
    _id("heftpilot-vokabel-1"), "Heftpilot Vokabel",
    fields=[{"name": "Fremd"}, {"name": "Deutsch"}, {"name": "Hinweis"}],
    templates=[
        {"name": "Fremdsprache → Deutsch", "qfmt": "{{Fremd}}",
         "afmt": "{{FrontSide}}<hr id=answer>{{Deutsch}}"},
        {"name": "Deutsch → Fremdsprache",
         "qfmt": "{{Deutsch}}{{#Hinweis}}<div class=hinweis>({{Hinweis}})</div>{{/Hinweis}}",
         "afmt": "{{FrontSide}}<hr id=answer>{{Fremd}}"}],
    css=STIL)


def _datei(k: Klasse, d: Dokument, m: Medium) -> Path | None:
    """The file of a medium: next to the entry in the class repo (packed
    into the app) or in the static class folder (large ones)."""
    if not m.pfad_alt:
        return None
    if m.ablage == "server":
        p = Path(einstellungen().www) / k.ordner / "medien" / m.pfad_alt
    else:
        wurzel = quellen.repo_fuer(k.ordner)
        if wurzel is None:
            return None
        p = wurzel / PurePosixPath(d.git_pfad or "").parent / m.pfad_alt
    return p if p.is_file() else None


def _medien(k: Klasse, d: Dokument, karte, seite: str, dateien: dict[str, Path]
            ) -> tuple[str, list[str]]:
    """HTML of the media of one side and their sources."""
    teile, quellen_ = [], []
    for km in karte.medien:
        if km.seite != seite:
            continue
        m = km.medium
        if m.quelle:
            quellen_.append(m.quelle)
        if m.art == "youtube" and m.youtube_id:
            teile.append(f'<div><a href="https://www.youtube.com/watch?v={m.youtube_id}">'
                         "Video auf YouTube</a></div>")
            continue
        p = _datei(k, d, m)
        if p is None:
            continue
        name = f"heftpilot-{m.sha256[:16]}{p.suffix.lower()}"
        dateien[name] = p
        if m.art == "bild":
            teile.append(f'<div><img src="{name}"></div>')
        elif m.art in ("ton", "video"):
            teile.append(f"[sound:{name}]")
    return "".join(teile), quellen_


def _frage(karte) -> str:
    text = html.escape(karte.frage)
    richtig = (karte.extra or {}).get("richtig") or []
    falsch = (karte.extra or {}).get("falsch") or []
    if richtig:
        # multiple choice: the options on the front, in a fixed order per card
        optionen = list(richtig) + list(falsch)
        random.Random(karte.schluessel).shuffle(optionen)
        text += "<ul class=auswahl>" + "".join(
            f"<li>{html.escape(o)}</li>" for o in optionen) + "</ul>"
    return text


def stapel(s: Session, k: Klasse, faecher: set[str] | None = None) -> tuple[
        list[genanki.Deck], dict[str, Path]]:
    """Decks of the approved entries of [k] ([faecher]: only these)."""
    decks, dateien = [], {}
    abfrage = select(Dokument).where(Dokument.klasse_id == k.id,
                                     Dokument.status == "freigegeben")
    for d in sorted(s.scalars(abfrage), key=lambda d: (d.fach_id, str(d.datum or ""),
                                                       d.heftseite or 0, d.titel)):
        if faecher is not None and d.fach_id not in faecher:
            continue
        fach = s.get(Fach, d.fach_id)
        name = f"Heftpilot::Klasse {k.name}::{fach.name if fach else d.fach_id}::{d.titel}"
        deck = genanki.Deck(_id(f"{k.ordner}/{d.schluessel}"), name)
        for v in d.vokabeln:
            deck.add_note(genanki.Note(
                model=VOKABEL, fields=[html.escape(v.fremd), html.escape(v.deutsch),
                                       html.escape(v.hinweis or "")],
                guid=genanki.guid_for(k.ordner, d.schluessel, v.schluessel)))
        for c in d.karten:
            vorne, q1 = _medien(k, d, c, "vorne", dateien)
            hinten, q2 = _medien(k, d, c, "hinten", dateien)
            quelle = " · ".join(dict.fromkeys(q1 + q2))
            deck.add_note(genanki.Note(
                model=KARTE, fields=[_frage(c) + vorne, html.escape(c.antwort) + hinten,
                                     html.escape(f"Quelle: {quelle}" if quelle else "")],
                guid=genanki.guid_for(k.ordner, d.schluessel, c.schluessel)))
        if deck.notes:
            decks.append(deck)
    return decks, dateien


def paket(s: Session, k: Klasse, faecher: set[str] | None = None) -> bytes:
    """The .apkg file as bytes (empty decks are left out)."""
    decks, dateien = stapel(s, k, faecher)
    with tempfile.TemporaryDirectory(prefix="heftpilot-anki-") as tmp:
        medien = []
        for name, quelle in dateien.items():
            ziel = Path(tmp) / name
            ziel.write_bytes(quelle.read_bytes())
            medien.append(str(ziel))
        ausgabe = Path(tmp) / "heftpilot.apkg"
        genanki.Package(decks, media_files=medien).write_to_file(str(ausgabe))
        return ausgabe.read_bytes()
