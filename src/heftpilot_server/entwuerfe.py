"""Drafts and their approval (MCP part M3a, entwurf-klassenverwaltung.md,
„Klasse ohne Repo“).

A moderator's AI saves a transcription as a draft (MCP `entwurf_speichern`);
it must pass the format check. It is approved in the browser: with one
moderator by that moderator, with several normally by another one (four
eyes) – the author may still approve their own draft if they confirm that
it goes without a second check; that is recorded and shown. Where the
approval goes depends on the class:

- quelle 'db': into the database, the same way the import writes a file
  (new version, words and cards keep their keys, audit log);
- quelle 'git': the approved file is downloaded and committed to the class
  repo as before (the next import brings it in).

Checks always run on the whole class folder – the repo of a git class, an
export of the database for a db class – so checks across files (a word on
another page, worksheet rights from klasse.md) see the same as `bauen.py`.
"""
import re
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import export, lehrkraft, loeschliste, quellen, rollen, scans, seiten
from heftpilot_server.importer import Import
from heftpilot_server.models import (Dokument, DokumentSeite, DokumentVersion, Entwurf,
                                     Ereignis, Heft, Heftstelle, Klasse, Original, ScanSeite)
from heftpilot_server.pakete import klassen_pfad

PFAD_IN_KLASSE = r"^[a-z0-9-]+/[a-z0-9-]+\.md$"


class EntwurfFehler(Exception):
    """Shown to the moderator (or the AI) as it is."""


def _jetzt() -> datetime:
    return datetime.now(timezone.utc)


def pfad_pruefen(pfad: str) -> str:
    import re
    if not re.match(PFAD_IN_KLASSE, pfad or ""):
        raise EntwurfFehler("pfad wie „geographie/2026-10-09-thema.md“ oder "
                            "„englisch/vokabeln-s05.md“ (Fachordner/Datei, klein, mit Bindestrich)")
    return pfad


@contextmanager
def klassenordner(s: Session, k: Klasse, inhalte: Path):
    """A temporary copy of the class: (root, folder of the class below it).
    git: the class folder from its repo (with the server media next to it);
    db: the documents of the database written as files."""
    rel = Path(klassen_pfad(k))
    with tempfile.TemporaryDirectory(prefix="heftpilot-klasse-") as tmp:
        root = Path(tmp)
        if k.quelle == "db":
            for pfad, text in export.dateien(s, k).items():
                datei = root / pfad
                datei.parent.mkdir(parents=True, exist_ok=True)
                datei.write_text(text, encoding="utf-8")
            (root / rel).mkdir(parents=True, exist_ok=True)
            # pictures and sounds of cards: the database knows only their
            # path – while the class repo is still on the server (a class
            # moved from git to db), its media folders come along
            repo = quellen.repo_fuer(k.ordner, inhalte) if inhalte else None
            if repo is not None and (repo / rel).is_dir():
                for medien in (repo / rel).glob("*/medien"):
                    shutil.copytree(medien, root / rel / medien.relative_to(repo / rel),
                                    dirs_exist_ok=True)
            if not (root / rel / "klasse.md").exists():
                (root / rel / "klasse.md").write_text(
                    fmt.datei_schreiben(export.klasse_kopf(k), f"# Klasse {k.name}\n"),
                    encoding="utf-8")
        else:
            repo = quellen.repo_fuer(k.ordner, inhalte)
            if repo is None:
                raise EntwurfFehler(f"Klassen-Repo für {k.ordner} liegt nicht auf dem Server")
            if not (repo / rel / "klasse.md").exists():
                raise EntwurfFehler(f"{rel.as_posix()}/klasse.md fehlt im Klassen-Repo")
            shutil.copytree(repo / rel, root / rel)
            if (repo / "server-medien").is_dir():
                (root / "server-medien").symlink_to((repo / "server-medien").resolve())
        # the media store of the class (medien.py): where the format looks
        from heftpilot_server import medien
        medien.einbringen(s, k, root, rel)
        yield root, rel


def pruefen(s: Session, k: Klasse, inhalte: Path, pfad: str, markdown: str) -> dict:
    """Check [markdown] as <class folder>/<pfad> against heftpilot_format,
    as written (cards without id: and duplicate questions are reported);
    `text_mit_ids` has the ids bauen.py --ids would add. Saves nothing."""
    pfad_pruefen(pfad)
    from heftpilot_server import medien
    angeglichen = medien.angleichen(s, k, markdown)
    with klassenordner(s, k, inhalte) as (root, rel):
        ziel = root / rel / pfad
        neu = not ziel.exists()
        ziel.parent.mkdir(parents=True, exist_ok=True)
        text = angeglichen if angeglichen.endswith("\n") else angeglichen + "\n"
        ziel.write_text(text, encoding="utf-8")
        mit_ids, ids = fmt.ids_ergaenzen(text)
        b = fmt.Bericht(root)
        eintraege = fmt.repo_lesen(root, b)
        name = f"{rel.as_posix()}/{pfad}"
        e = next((e for e in eintraege if e["datei"] == ziel), None)
    meldungen = [m.replace("„python tools/bauen.py --ids“ ergänzt sie",
                           "text_mit_ids enthält sie")
                 for m in b.fehler + b.warnungen if f" {name}:" in m]
    fehler = [m for m in meldungen if m.startswith("FEHLER")]
    hinweise = [m for m in meldungen if m not in fehler]
    # a medium without its file yet: say so instead of the format's „Datei
    # fehlt“ – being converted: saving goes, approving waits (freigeben);
    # failed: an error
    from heftpilot_server import medien, videos
    ohne = medien.ohne_datei(s, k, text)
    if ohne:
        fehler = [m for m in fehler if not ("Datei fehlt" in m and any(n in m for n in ohne))]
        for m in ohne.values():
            if " wird gerade umgewandelt" in m:
                hinweise.append(m.replace("FEHLER ", "HINWEIS ", 1))
            else:
                fehler.append(m)
    ergebnis = {"ok": not fehler, "datei": name, "neu": neu,
                "fehler": fehler, "hinweise": hinweise}
    # explanation videos: channels and list of the class, what YouTube says
    ergebnis["hinweise"] += videos.hinweise(s, k, text) + medien.hinweise(s, k, text)
    if angeglichen != markdown:
        ergebnis["hinweise"].append(
            "HINWEIS Ein Video liegt nach dem Umwandeln anders als in der Zeile (über 5 MB auf "
            "dem Server, sonst im Paket) – die Zeile wird beim Speichern angepasst "
            "(medien/ bzw. server:).")
        ergebnis["text_angeglichen"] = angeglichen
    if e:
        ergebnis["vokabeln"] = len(e.get("woerter", []))
        ergebnis["karten"] = len(e.get("karten", []))
        ergebnis["arbeitsblaetter"] = len(e.get("arbeitsblaetter", []))
        ergebnis["kopf"] = e["kopf"]
    if ids:
        ergebnis["text_mit_ids"] = mit_ids
    return ergebnis


# ------------------------------------------------------------------ roles

def moderatoren(s: Session, k: Klasse) -> int:
    return rollen.anzahl(s, k, "moderator")


def fach_von(pfad: str) -> str:
    """'englisch/vokabeln-s01.md' -> 'englisch'."""
    return pfad.split("/", 1)[0]


def darf_bearbeiten(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID, pfad: str) -> bool:
    """Moderators of the class, teachers for the subject of [pfad]."""
    return lehrkraft.darf_fach(s, person_id, klasse_id, fach_von(pfad))


def eigenes_material(s: Session, person_id: uuid.UUID, e: Entwurf) -> bool:
    """[e] is written by the teacher of its subject who approves it: in the
    app at once, without second check and without scan (entwurf-lehrkraft.md)."""
    return person_id in autoren(e) and \
        fach_von(e.pfad) in lehrkraft.lehr_faecher(s, person_id, e.klasse_id)


def darf_freigeben(s: Session, person_id: uuid.UUID, e: Entwurf) -> str | None:
    """None if [person_id] may approve [e], otherwise why not."""
    if not darf_bearbeiten(s, person_id, e.klasse_id, e.pfad):
        return "Freigeben können nur Moderatoren der Klasse und die Lehrkraft des Fachs."
    return None


def autoren(e: Entwurf) -> list[uuid.UUID]:
    """Who wrote [e]: the author and whoever took it over in the browser."""
    ids = [e.erstellt_von] if e.erstellt_von else []
    for x in e.mitautoren or []:
        if uuid.UUID(x) not in ids:
            ids.append(uuid.UUID(x))
    return ids


def ohne_zweite_pruefung(s: Session, person_id: uuid.UUID, e: Entwurf) -> bool:
    """Would approving [e] by [person_id] skip the four eyes? (one of its
    authors, and the class has other moderators) – not for a teacher's own
    material in her subject."""
    if eigenes_material(s, person_id, e):
        return False
    return person_id in autoren(e) and moderatoren(s, s.get(Klasse, e.klasse_id)) > 1


def _ereignis(s: Session, aktion: str, person_id: uuid.UUID | None, e: Entwurf, **daten):
    s.add(Ereignis(person_id=person_id, aktion=aktion, objekt="entwurf", objekt_id=e.id,
                   daten={"pfad": e.pfad, **daten}))


# ------------------------------------------------------------------- save

def dokument_zu(s: Session, k: Klasse, pfad: str) -> Dokument | None:
    return s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                           Dokument.schluessel == pfad.removesuffix(".md")))


def gueltiger_scan(s: Session, k: Klasse, sid) -> Original | None:
    """The scan [sid] if it still is in the archive of [k] and not locked."""
    try:
        o = s.get(Original, uuid.UUID(str(sid)))
    except ValueError:
        return None
    if o is None or o.klasse_id != k.id or o.ablage != "server" or o.gesperrt:
        return None
    return o


def heft_im_kopf(markdown: str, h: Heft) -> str:
    """[markdown] with `heft:` of notebook [h] in the header (left out for
    notebook 1, as everywhere)."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    if not kopf:
        return markdown
    if int(kopf.get("heft") or 1) == h.nummer:
        return markdown
    if h.nummer > 1:
        kopf["heft"] = str(h.nummer)
    else:
        kopf.pop("heft", None)
    return fmt.datei_schreiben(kopf, rumpf)


def speichern(s: Session, person_id: uuid.UUID, k: Klasse, inhalte: Path, pfad: str,
              markdown: str, scan_ids: list[str] | None = None,
              weiter: Entwurf | None = None) -> tuple[Entwurf, dict]:
    """Save a checked draft (no commit). An open draft of the same person
    for the same file is replaced, not duplicated. [weiter]: the open draft
    edited in the browser – it is saved into that one (also with a new file
    name); someone else's draft is taken over, both are its authors."""
    if not darf_bearbeiten(s, person_id, k.id, pfad):
        raise EntwurfFehler("Entwürfe speichern können nur Moderatoren der Klasse und die "
                            "Lehrkraft des Fachs.")
    from heftpilot_server import medien
    markdown = medien.angleichen(s, k, markdown)     # medien/ or server: as stored
    pruefung = pruefen(s, k, inhalte, pfad, markdown)
    if not pruefung["ok"]:
        raise EntwurfFehler("Der Text hat noch Fehler – erst mit `pruefen` beheben:\n"
                            + "\n".join(pruefung["fehler"]))
    verknuepft, entfernt, hefte = [], 0, set()
    for sid in scan_ids or []:
        o = gueltiger_scan(s, k, sid)
        if o is None:
            entfernt += 1          # deleted or locked meanwhile: saved without it
            continue
        verknuepft.append(str(o.id))
        hefte.add(o.heft_id)
    hinweise = list(pruefung["hinweise"])
    if entfernt:
        hinweise.append(f"{entfernt} Scan(s) sind gelöscht oder gesperrt – ohne sie "
                        "gespeichert.")
    # the notebook in the header follows the scans (`heft:` was often left at 1)
    if len(hefte) == 1 and None not in hefte:
        h = s.get(Heft, next(iter(hefte)))
        neu = heft_im_kopf(markdown, h)
        if neu != markdown:
            markdown = neu
            hinweise.append(f"Heft im Kopf auf {h.nummer} gesetzt ({h.fach.name} – {h.name}), "
                            "passend zu den Scans.")
            pruefung = pruefen(s, k, inhalte, pfad, markdown)
            if not pruefung["ok"]:
                raise EntwurfFehler("Der Text hat noch Fehler – erst mit `pruefen` beheben:\n"
                                    + "\n".join(pruefung["fehler"]))
    d = dokument_zu(s, k, pfad)
    text = markdown if markdown.endswith("\n") else markdown + "\n"
    if d is None:
        # a new entry: every card gets its `id:` now (27.11.2026) – a card changed
        # later (karte_aendern) keeps its key and its learning progress. Not for
        # an existing entry: there a card without id is known by its question,
        # and an id would reset what the children practised.
        text, ergaenzt = fmt.ids_ergaenzen(text)
        if ergaenzt:
            hinweise.append(f"{ergaenzt} Karte(n) ohne id: haben eine bekommen.")
    if (weiter is not None and weiter.klasse_id == k.id and weiter.status == "offen"
            and weiter.geloescht is None):
        e = weiter
    else:
        e = s.scalar(select(Entwurf).where(Entwurf.klasse_id == k.id, Entwurf.pfad == pfad,
                                           Entwurf.status == "offen",
                                           Entwurf.geloescht.is_(None),
                                           Entwurf.erstellt_von == person_id))
    andere = [x for x in s.scalars(select(Entwurf).where(
        Entwurf.klasse_id == k.id, Entwurf.pfad == pfad, Entwurf.status == "offen",
        Entwurf.geloescht.is_(None))) if x is not e]
    if andere:
        hinweise.append("Zu dieser Datei gibt es noch einen offenen Entwurf (Liste der "
                        "Entwürfe) – einen davon verwerfen oder löschen.")
    jetzt = _jetzt()
    if e is None:
        e = Entwurf(klasse_id=k.id, pfad=pfad, erstellt_von=person_id, erstellt=jetzt,
                    status="offen")
        s.add(e)
    elif person_id not in autoren(e):
        e.mitautoren = list(e.mitautoren or []) + [str(person_id)]
        _ereignis(s, "entwurf_uebernommen", person_id, e)
    e.pfad, e.markdown, e.geaendert = pfad, text, jetzt
    e.basis_version = d.version if d else None
    e.scans = verknuepft or None
    e.hinweise = hinweise or None
    s.flush()
    _ereignis(s, "entwurf_gespeichert", person_id, e, neu=d is None)
    # the other moderators get a mail – after the commit, once per session
    if not event.contains(s, "after_commit", _freigabe_melden):
        event.listen(s, "after_commit", _freigabe_melden, once=True)
    return e, pruefung


def _freigabe_melden(_s) -> None:
    from heftpilot_server import freigabe_mail
    freigabe_mail.spaeter_senden()


# ---------------------------------------------------------------- decide

def freigeben(s: Session, person_id: uuid.UUID, e: Entwurf, inhalte: Path,
              selbst_bestaetigt: bool = False, ohne_scan_bestaetigt: bool = False) -> str:
    """Approve [e] (commit by the caller). db class: written into the
    database; git class: only marked – the file is downloaded and committed.
    The author of a class with other moderators confirms
    [selbst_bestaetigt] that it goes without a second check; a draft
    without a scan needs [ohne_scan_bestaetigt] (both are recorded).
    Returns what happened, for the page."""
    if e.status != "offen":
        raise EntwurfFehler("Dieser Entwurf ist schon entschieden.")
    if e.geloescht is not None:
        raise EntwurfFehler("Dieser Entwurf liegt im Papierkorb – erst wiederherstellen.")
    grund = darf_freigeben(s, person_id, e)
    if grund:
        raise EntwurfFehler(grund)
    selbst = ohne_zweite_pruefung(s, person_id, e)
    if selbst and not selbst_bestaetigt:
        raise EntwurfFehler("Eigener Entwurf: Normalerweise gibt ein anderer Moderator frei. "
                            "Ohne zweite Prüfung nur mit Bestätigung (wird vermerkt).")
    k_ = s.get(Klasse, e.klasse_id)
    ohne_scan = not any(gueltiger_scan(s, k_, sid) for sid in e.scans or [])
    if ohne_scan and not ohne_scan_bestaetigt and not eigenes_material(s, person_id, e):
        raise EntwurfFehler("Zu diesem Entwurf liegt kein Scan vor. Bitte das Foto der "
                            "Heftseite hier hochladen – oder „ohne Scan freigeben“ "
                            "bestätigen (wird vermerkt).")
    k = s.get(Klasse, e.klasse_id)
    # a video converted after the draft was saved: medien/ or server: as stored
    from heftpilot_server import medien
    e.markdown = medien.angleichen(s, k, e.markdown)
    ohne = medien.ohne_datei(s, k, e.markdown)
    if ohne:
        raise EntwurfFehler("Noch nicht freigeben:\n" + "\n".join(
            m.removeprefix("FEHLER ") for m in ohne.values()))
    d = dokument_zu(s, k, e.pfad)
    if (d.version if d else None) != e.basis_version:
        raise EntwurfFehler("Der Eintrag wurde inzwischen geändert – Entwurf neu prüfen "
                            "und speichern.")
    if k.quelle == "db":
        with klassenordner(s, k, inhalte) as (root, rel):
            ziel = root / rel / e.pfad
            ziel.parent.mkdir(parents=True, exist_ok=True)
            ziel.write_text(e.markdown, encoding="utf-8")
            b = fmt.Bericht(root)
            eintraege = fmt.repo_lesen(root, b)
            name = f"{rel.as_posix()}/{e.pfad}"
            fehler = [m for m in b.fehler if f" {name}:" in m]
            if fehler:
                raise EntwurfFehler("Der Entwurf passt nicht mehr zur Klasse:\n"
                                    + "\n".join(fehler))
            eintrag = next(x for x in eintraege if x["datei"] == ziel)
            Import(s, root, quelle="db", person_id=person_id).dokument(eintrag, k)
        ergebnis = "in die Datenbank übernommen"
    else:
        ergebnis = "freigegeben – jetzt die Datei ins Klassen-Repo übernehmen"
    e.status, e.entschieden_von, e.entschieden = "freigegeben", person_id, _jetzt()
    e.ohne_zweite_pruefung, e.ohne_scan = selbst, ohne_scan
    # the photos of the draft now belong to the entry (fixed link, step 2)
    d = dokument_zu(s, k, e.pfad)
    if d is not None:
        # who wrote it and who checked it (the Markdown cannot say);
        # the teacher's own material is marked as such (herkunft lehrkraft)
        d.geprueft_von, d.geprueft_am = person_id, _jetzt()
        d.erstellt_von = d.erstellt_von or next(iter(autoren(e)), None)
        if d.herkunft == "abschrift" and eigenes_material(s, person_id, e):
            d.herkunft = "lehrkraft"
        originale = [o for o in (gueltiger_scan(s, k, sid) for sid in e.scans or []) if o]
        seiten.verbinden(s, d, seiten.passende_seiten(s, d, originale))
    # its videos into the list of the class: the approval is their check
    from heftpilot_server import medien, videos
    videos.aus_freigabe(s, k, e.markdown, person_id)
    medien.aus_freigabe(s, k, e.markdown, person_id)
    if d is not None:
        # who asked for this lesson („Bitte fotografieren“) gets the link
        from heftpilot_server import bitte
        bitte.nach_freigabe(s, k, d)
    _ereignis(s, "entwurf_freigegeben", person_id, e, quelle=k.quelle,
              ohne_zweite_pruefung=selbst, ohne_scan=ohne_scan)
    return ergebnis


# ------------------------------------------------------- scans of a draft

def stelle(e: Entwurf) -> tuple[str | None, int, int | None, date | None]:
    """(subject, notebook, page, date) of the transcription, from its header."""
    kopf, _ = fmt.kopf_lesen(e.markdown)
    kopf = kopf or {}
    fach = kopf.get("fach") or e.pfad.split("/", 1)[0]
    try:
        seite = int(kopf["heftseite"]) if kopf.get("heftseite") else None
        datum = None if seite else (date.fromisoformat(str(kopf["datum"]))
                                    if kopf.get("datum") else None)
    except ValueError:
        seite = datum = None
    return fach, fmt.heft_nr(kopf), seite, datum


def heft_fuer(s: Session, person_id: uuid.UUID, k: Klasse, e: Entwurf) -> Heft:
    """The notebook a photo for [e] belongs to (created if the class has
    none for the subject yet)."""
    fach, nummer, _, _ = stelle(e)
    h = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach,
                                    Heft.nummer == nummer))
    if h is None:
        try:
            h = scans.heft_anlegen(s, person_id, k, fach)
        except scans.ScanFehler as f:
            raise EntwurfFehler(str(f)) from None
    return h


def scan_anhaengen(s: Session, person_id: uuid.UUID, e: Entwurf, o: Original) -> str | None:
    """Link scan [o] (just uploaded on the draft page) to [e] (no commit).
    A scan with one page that has no spot yet is put at the spot of the
    transcription; returns that spot as text."""
    if o.klasse_id != e.klasse_id:
        raise EntwurfFehler("Der Scan gehört zu einer anderen Klasse.")
    ids = list(e.scans or [])
    if str(o.id) not in ids:
        e.scans = ids + [str(o.id)]
        _ereignis(s, "entwurf_scan", person_id, e, scan=str(o.id),
                  nach_freigabe=e.status != "offen")
    _, _, seite, datum = stelle(e)
    blaetter = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)).all()
    if len(blaetter) == 1 and blaetter[0].heftstelle_id is None and (seite or datum):
        return seiten.stelle_text(seiten.zuordnen(s, person_id, blaetter[0], seite, datum))
    return None


def verwerfen(s: Session, person_id: uuid.UUID, e: Entwurf, kommentar: str = "") -> None:
    if e.status != "offen":
        raise EntwurfFehler("Dieser Entwurf ist schon entschieden.")
    if e.geloescht is not None:
        raise EntwurfFehler("Dieser Entwurf liegt im Papierkorb.")
    if not darf_bearbeiten(s, person_id, e.klasse_id, e.pfad):
        raise EntwurfFehler("Verwerfen können nur Moderatoren der Klasse und die Lehrkraft "
                            "des Fachs.")
    e.status, e.entschieden_von, e.entschieden = "verworfen", person_id, _jetzt()
    e.kommentar = " ".join(kommentar.split())[:500] or None
    _ereignis(s, "entwurf_verworfen", person_id, e)


def liste(s: Session, person_id: uuid.UUID, offen: bool | None = None) -> list[Entwurf]:
    """Drafts of the classes [person_id] moderates and of the subjects she
    teaches, open first, newest first (not those in the wastebasket)."""
    faecher = {k.id: lehrkraft.bearbeiter_faecher(s, person_id, k.id)
               for k in lehrkraft.bearbeitbare_klassen(s, person_id)}
    if not faecher:
        return []
    abfrage = select(Entwurf).where(Entwurf.klasse_id.in_(faecher), Entwurf.geloescht.is_(None))
    if offen is True:
        abfrage = abfrage.where(Entwurf.status == "offen")
    return [e for e in s.scalars(abfrage.order_by((Entwurf.status != "offen"),
                                                  Entwurf.geaendert.desc()))
            if faecher[e.klasse_id] is None or fach_von(e.pfad) in faecher[e.klasse_id]]


# ------------------------------------------------- editing in the browser

def versionen(s: Session, d: Dokument) -> list[DokumentVersion]:
    """All approved versions of [d], newest first (each approval or import
    adds one; none is ever overwritten)."""
    return s.scalars(select(DokumentVersion).where(DokumentVersion.dokument_id == d.id)
                     .order_by(DokumentVersion.version.desc())).all()


def mit_thema(d: Dokument, markdown: str) -> str:
    """[markdown] with the topic and notebook [d] has now in its header –
    both change in the browser without a new version, the file must say so
    (editor, MCP, a later change must not lose them)."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    if not kopf:
        return markdown
    # the notebook too: an entry moved into another one keeps it
    kopf.pop("heft", None)
    if (d.heft or 1) > 1:
        kopf = {**{k: v for k, v in kopf.items() if k in ("fach", "art", "schuljahr",
                                                            "jahrgang", "klasse")},
                "heft": str(d.heft),
                **{k: v for k, v in kopf.items() if k not in ("fach", "art", "schuljahr",
                                                                "jahrgang", "klasse")}}
    # page and date too: an entry that followed its photos (mitziehen)
    if d.heftseite is not None and "heftseite" in kopf:
        kopf["heftseite"] = str(d.heftseite)
    if d.datum is not None and "datum" in kopf:
        kopf["datum"] = d.datum.isoformat()
    neu = {}
    for schluessel, wert in kopf.items():
        if schluessel in ("thema", "themanummer"):
            continue
        if schluessel == "titel" and d.thema is not None:
            if d.thema.nummer:
                neu["themanummer"] = d.thema.nummer
            neu["thema"] = d.thema.name
        neu[schluessel] = wert
    if d.thema is not None and "thema" not in neu:
        if d.thema.nummer:
            neu["themanummer"] = d.thema.nummer
        neu["thema"] = d.thema.name
    return fmt.datei_schreiben(neu, rumpf)


def text_von(s: Session, d: Dokument, version: int | None = None) -> str:
    """Complete Markdown (header and text) of [d], the current or an older
    [version]; the current one with the topic it has now."""
    v = s.get(DokumentVersion, (d.id, version or d.version))
    if v is None:
        raise EntwurfFehler(f"Version {version} gibt es nicht.")
    if v.version == d.version:
        return mit_thema(d, v.markdown_komplett)
    return v.markdown_komplett


def kurzname(text: str, laenge: int = 40) -> str:
    """For file names: lower case, umlauts written out, hyphens."""
    text = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:laenge].rstrip("-") or "eintrag"


def neuer_pfad(s: Session, k: Klasse, pfad: str) -> str:
    """[pfad], or with -2, -3 … if an entry already has it (a new file never
    overwrites another entry)."""
    stamm, n = pfad.removesuffix(".md"), 2
    kandidat = pfad
    while dokument_zu(s, k, kandidat) is not None:
        kandidat, n = f"{stamm}-{n}.md", n + 1
    return kandidat


def titel(e: Entwurf) -> str:
    """How pages name a draft: the title of its header, the file only
    without one (review of the interface, 27.11.2026: lists showed paths)."""
    try:
        kopf, _ = fmt.kopf_lesen(e.markdown or "")
    except Exception:                       # a broken header: the file name
        kopf = None
    t = str((kopf or {}).get("titel") or "").strip()
    return t if t and t != "Titel" else e.pfad


def karte_speichern(s: Session, person_id: uuid.UUID, e: Entwurf, inhalte: Path,
                    karten_id: str, **aenderung) -> dict:
    """One card of the open draft [e] changed (karte_aendern.py) and saved
    as a new state of the same draft, checked like every save (no commit).
    Returns the check (hinweise). EntwurfFehler / KarteFehler as they are."""
    from heftpilot_server import karte_aendern
    if e.status != "offen" or e.geloescht is not None:
        raise EntwurfFehler("Nur offene Entwürfe lassen sich ändern.")
    neu = karte_aendern.aendern(e.markdown, karten_id, **aenderung)
    k = s.get(Klasse, e.klasse_id)
    _, pruefung = speichern(s, person_id, k, inhalte, e.pfad, neu, scan_ids=e.scans or [],
                            weiter=e)
    _ereignis(s, "karte_geaendert", person_id, e, karte=karten_id,
              geloescht=bool(aenderung.get("loeschen")))
    return pruefung


def karte_anfuegen(s: Session, person_id: uuid.UUID, e: Entwurf, inhalte: Path,
                   **karte) -> tuple[dict, str]:
    """A new card at the end of the open draft [e] (karte_aendern.anfuegen),
    saved like karte_speichern. Returns (check, id of the card)."""
    from heftpilot_server import karte_aendern
    if e.status != "offen" or e.geloescht is not None:
        raise EntwurfFehler("Nur offene Entwürfe lassen sich ändern.")
    neu, kid = karte_aendern.anfuegen(e.markdown, **karte)
    k = s.get(Klasse, e.klasse_id)
    _, pruefung = speichern(s, person_id, k, inhalte, e.pfad, neu, scan_ids=e.scans or [],
                            weiter=e)
    _ereignis(s, "karte_angefuegt", person_id, e, karte=kid)
    return pruefung, kid


def wieder_oeffnen(s: Session, person_id: uuid.UUID, e: Entwurf) -> None:
    """A discarded draft open again, to edit and approve it after all."""
    if e.status != "verworfen":
        raise EntwurfFehler("Nur verworfene Entwürfe lassen sich wieder öffnen.")
    if e.geloescht is not None:
        raise EntwurfFehler("Dieser Entwurf liegt im Papierkorb.")
    if not darf_bearbeiten(s, person_id, e.klasse_id, e.pfad):
        raise EntwurfFehler("Wieder öffnen können nur Moderatoren der Klasse und die "
                            "Lehrkraft des Fachs.")
    e.status, e.entschieden_von, e.entschieden = "offen", None, None
    _ereignis(s, "entwurf_wieder_geoeffnet", person_id, e)


def pfad_nach_titel(markdown: str, pfad: str) -> str:
    """A new entry by date is called `<datum>-thema.md` until it has a
    title; then `<datum>-<titel>.md` (Römische Zahlzeichen →
    2026-10-13-roemische-zahlzeichen.md)."""
    ordner, _, name = pfad.rpartition("/")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}-thema\.md", name):
        return pfad
    kopf, _ = fmt.kopf_lesen(markdown)
    titel = str((kopf or {}).get("titel") or "").strip()
    if not titel or titel == "Titel":
        return pfad
    return f"{ordner}/{name[:10]}-{kurzname(titel)}.md"


def ist_vokabelheft(heft: Heft) -> bool:
    """A notebook by page number of vocabulary – „Vokabelheft …“, or a
    language notebook still called „Heft 1“; a workbook by page number
    („Arbeitsheft“) holds entries."""
    if heft.ordnung != "seite":
        return False
    name = heft.name.lower()
    return "vokabel" in name or (re.fullmatch(r"heft \d+", name) is not None
                                 and heft.fach_id in scans.SPRACHEN)


def vorlage_fuer_stelle(k: Klasse, heft: Heft, st: Heftstelle | None) -> tuple[str, str]:
    """(path, Markdown) for a new transcription of a spot in a notebook: the
    header is filled in (subject, class, page or date), the moderator writes
    the title and the contents."""
    kopf = {"fach": heft.fach_id, "art": "vokabeln" if ist_vokabelheft(heft) else "eintrag",
            "schuljahr": k.schuljahr, "jahrgang": str(k.jahrgang), "klasse": k.name}
    if heft.nummer > 1:
        kopf["heft"] = str(heft.nummer)
    if kopf["art"] == "vokabeln":
        seite = st.seite if st and st.seite else 1
        kopf["heftseite"] = str(seite)
        name = f"vokabeln-{'h%d-' % heft.nummer if heft.nummer > 1 else ''}s{seite:02d}.md"
        rumpf = (f"# Titel\n\n| {fmt.fachname(heft.fach_id)} | Deutsch | Hinweis |\n"
                 "|---|---|---|\n| word | Wort |  |\n")
    elif st and st.seite:
        # a workbook by page number: the notebook and the page make the name
        # (two pages on the same day no longer get the same file)
        kopf["datum"] = date.today().isoformat()
        kopf["heftseite"] = str(st.seite)
        kopf["quelle"] = "heft"
        name = f"{kurzname(heft.name, 30)}-s{st.seite:02d}.md"
        rumpf = ("# Titel\n\nText des Eintrags.\n\n## Karten\n\n"
                 "- F: Frage?\n  A: Antwort.\n")
    else:
        datum = st.datum.isoformat() if st and st.datum else date.today().isoformat()
        kopf["datum"] = datum
        kopf["quelle"] = "heft"
        name = f"{datum}-thema.md"
        rumpf = ("# Titel\n\nText des Hefteintrags.\n\n## Karten\n\n"
                 "- F: Frage?\n  A: Antwort.\n")
    kopf["titel"] = "Titel"
    return f"{heft.fach_id}/{name}", fmt.datei_schreiben(kopf, rumpf)


def _heftstelle(s: Session, k: Klasse, fach: str | None, nummer: int, seite: int | None,
                datum: date | None) -> tuple[Heft | None, Heftstelle | None]:
    """Notebook and spot (if there is one) of a page number resp. date."""
    h = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach,
                                    Heft.nummer == nummer))
    if h is None:
        return None, None
    try:
        return h, seiten.stelle_holen(s, h, seite if h.ordnung == "seite" else None,
                                      None if h.ordnung == "seite" else datum)
    except seiten.SeitenFehler:
        return h, None


def fotos_des_eintrags(s: Session, k: Klasse, d: Dokument) -> list[ScanSeite]:
    """The photos of [d] in order: the linked ones, else (entries from before
    the links) those at its spot in its notebook (the newest stand of every
    part)."""
    verbunden = [x for x in seiten.seiten_des_eintrags(s, d) if not x.original.gesperrt]
    if verbunden:
        return verbunden
    _, st = _heftstelle(s, k, d.fach_id, d.heft or 1, d.heftseite, d.datum)
    return seiten.teile(s, st) if st else []


def scans_des_eintrags(s: Session, k: Klasse, d: Dokument) -> list[str]:
    """Ids of the scans of [d] (its photos) – linked when an entry is edited
    in the browser, so the draft has its scans without uploading them again."""
    return list(dict.fromkeys(str(x.original_id) for x in fotos_des_eintrags(s, k, d)))


def ort(s: Session, e: Entwurf) -> tuple[Heft | None, Heftstelle | None]:
    """Notebook and spot of the transcription [e], from its header."""
    fach, nummer, seite, _ = stelle(e)
    kopf, _ = fmt.kopf_lesen(e.markdown)
    try:
        datum = date.fromisoformat(str(kopf["datum"])) if kopf and kopf.get("datum") else None
    except ValueError:
        datum = None
    return _heftstelle(s, s.get(Klasse, e.klasse_id), fach, nummer, seite, datum)


def fotos_des_entwurfs(s: Session, e: Entwurf) -> tuple[list[ScanSeite], list[ScanSeite]]:
    """(the photos of [e] at its spot, in the order of the parts; the other
    pages of its scans). Without a fitting spot all pages count as its
    photos."""
    k = s.get(Klasse, e.klasse_id)
    ids = [str(o.id) for o in (gueltiger_scan(s, k, sid) for sid in e.scans or []) if o]
    alle = [x for i in ids for x in s.scalars(select(ScanSeite).where(
        ScanSeite.original_id == uuid.UUID(i)).order_by(ScanSeite.nr))]
    _, st = ort(s, e)
    an_stelle = [x for x in seiten.teile(s, st) if str(x.original_id) in ids] if st else []
    if not an_stelle:
        return alle, []
    return an_stelle, [x for x in alle if x not in an_stelle]


def naechste_stelle(s: Session, k: Klasse, h: Heft, ausser: Heftstelle | None = None
                    ) -> "Aufgabe | None":
    """The next spot of notebook [h] that still needs a transcription, in
    the order of the notebook (not [ausser]); without one a page still to
    place."""
    liste = [a for a in im_heft(s, k, h)
             if ausser is None or a.seite.heftstelle_id != ausser.id]
    return (next((a for a in liste if a.stand in ("abschreiben", "vergleichen")), None)
            or next((a for a in liste if a.stand == "zuordnen"), None))


def zaehler(liste: list) -> dict[str, int]:
    """How many spots of a work list are in which state (pages without a
    spot count one each) – the same numbers everywhere."""
    zahlen = {stand: 0 for stand in STAENDE}
    for a in liste:
        zahlen[a.stand] += 1
    return zahlen


# ------------------------------------------------- what is left to transcribe

# order on the page: what the moderator does next, then what waits, then done
STAENDE = ("zuordnen", "abschreiben", "vergleichen", "freigeben", "erledigt", "ausgelassen")


@dataclass
class Aufgabe:
    seite: ScanSeite                 # the page, or the first part of the spot
    stand: str                       # one of STAENDE
    teile: list = field(default_factory=list)    # current photos of the spot, in order
    entwurf: Entwurf | None = None
    abschrift: Dokument | None = None


def arbeitsliste(s: Session, k: Klasse, heft_id: uuid.UUID | None = None) -> list[Aufgabe]:
    """What is left to do with the scans of [k] (not locked): every page
    without a spot (zuordnen), and every spot with its current photos – no
    transcription (abschreiben), a transcription that does not know all
    of them (vergleichen – a new stand or another part), a draft waiting
    (freigeben), approved with all photos (erledigt), marked as nothing
    to transcribe (ausgelassen). Oldest first, as
    they were written into the notebook; [heft_id]: only one notebook."""
    abfrage = select(ScanSeite).join(Original).where(
        Original.klasse_id == k.id, Original.gesperrt.is_(False))
    if heft_id is not None:
        abfrage = abfrage.where(Original.heft_id == heft_id)
    seiten_ = s.scalars(abfrage.order_by(Original.hochgeladen, ScanSeite.nr)).all()
    entwuerfe = s.scalars(select(Entwurf).where(
        Entwurf.klasse_id == k.id, Entwurf.status.in_(("offen", "freigegeben")),
        Entwurf.geloescht.is_(None)).order_by(Entwurf.geaendert.desc())).all()
    stellen = {e.id: stelle(e) for e in entwuerfe}
    ergebnis, gesehen = [], set()
    for x in seiten_:
        st = x.heftstelle
        if st is None:
            if x.ohne_abschrift:
                stand = "ausgelassen"
            elif seiten.verbundene(s, [x]):
                stand = "erledigt"               # belongs to an entry already
            else:
                stand = "zuordnen"
            ergebnis.append(Aufgabe(x, stand, [x]))
            continue
        if st.id in gesehen:
            continue
        gesehen.add(st.id)
        aktuell = seiten.teile(s, st)
        if not aktuell:                          # only locked photos at this spot
            continue
        ids = {str(y.original_id) for y in aktuell if not y.ohne_abschrift}
        ungeprueft = [y for y in aktuell if not y.ohne_abschrift]
        verbunden = {z for (z,) in s.execute(
            select(DokumentSeite.scan_seite_id)
            .join(Dokument, Dokument.id == DokumentSeite.dokument_id)
            .where(DokumentSeite.scan_seite_id.in_([y.id for y in ungeprueft]),
                   Dokument.status == "freigegeben"))}
        h = st.heft
        passend = [e for e in entwuerfe
                   if stellen[e.id] == (h.fach_id, h.nummer, st.seite, st.datum)]
        offen = next((e for e in passend if e.status == "offen"), None)
        bekannt = {i for e in passend if e.status == "freigegeben" for i in (e.scans or [])}
        d = seiten.abschrift(s, h, st)
        if all(y.ohne_abschrift for y in aktuell) and not offen:
            ergebnis.append(Aufgabe(aktuell[0], "ausgelassen", aktuell, abschrift=d))
        elif offen:
            ergebnis.append(Aufgabe(aktuell[0], "freigeben", aktuell, entwurf=offen,
                                    abschrift=d))
        elif ungeprueft and all(y.id in verbunden for y in ungeprueft):
            ergebnis.append(Aufgabe(aktuell[0], "erledigt", aktuell, abschrift=d))
        elif bekannt and ids <= bekannt and (d is not None or k.quelle != "db"):
            # an approved draft named these scans – in a db class only while
            # its entry is still in the app (deleted for good: to transcribe
            # again); a git class gets the entry with the next import
            ergebnis.append(Aufgabe(aktuell[0], "erledigt", aktuell, abschrift=d))
        else:
            ergebnis.append(Aufgabe(aktuell[0], "vergleichen" if d else "abschreiben",
                                    aktuell, abschrift=d))
    return ergebnis


def offen_zu_tun(s: Session, k: Klasse) -> int:
    """Pages and spots a moderator still has to do something with (tile)."""
    return sum(a.stand in ("zuordnen", "abschreiben", "vergleichen")
               for a in arbeitsliste(s, k))


def im_heft(s: Session, k: Klasse, h: Heft) -> list[Aufgabe]:
    """The work list of one notebook in its own order: pages without a
    spot first, then the spots by page number or date."""
    liste = arbeitsliste(s, k, h.id)

    def ordnung(a: Aufgabe):
        st = a.seite.heftstelle
        if st is None:
            return (0, 0, date.min)
        return (1, st.seite or 0, st.datum or date.min)
    return sorted(liste, key=ordnung)


# ------------------------------------------------- out of the app and back

def sichtbarkeit(s: Session, person_id: uuid.UUID, d: Dokument, in_app: bool) -> None:
    """Take an approved entry out of the app and the reading pages (status
    `gesperrt`, all versions stay, learning progress on the devices stays) –
    or put it back (no commit). Any moderator, the teacher of the subject;
    recorded."""
    if not lehrkraft.darf_fach(s, person_id, d.klasse_id, d.fach_id):
        raise EntwurfFehler("Das können nur Moderatoren der Klasse und die Lehrkraft des Fachs.")
    d.status = "freigegeben" if in_app else "gesperrt"
    s.add(Ereignis(person_id=person_id, aktion="eintrag_wieder_in_app" if in_app
                   else "eintrag_aus_app", objekt="dokument", objekt_id=d.id,
                   daten={"pfad": f"{d.schluessel}.md"}))


def aus_der_app(s: Session, k: Klasse) -> list[Dokument]:
    """Entries of [k] taken out of the app."""
    return s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.status == "gesperrt")
                     .order_by(Dokument.schluessel)).all()


# ------------------------------------------------------------ wastebasket
# Entries: „aus der App nehmen“ puts them into the wastebasket (status
# `gesperrt`); drafts: `geloescht`. From there back, or gone for good.
# Nothing is emptied automatically (entwurf-themen.md, decision 14).

def entwurf_loeschen(s: Session, person_id: uuid.UUID, e: Entwurf, zurueck: bool = False):
    """A draft into the wastebasket of its class – any status – or back
    [zurueck] (no commit). Any moderator, the teacher of the subject;
    recorded."""
    if not darf_bearbeiten(s, person_id, e.klasse_id, e.pfad):
        raise EntwurfFehler("Das können nur Moderatoren der Klasse und die Lehrkraft des Fachs.")
    if zurueck:
        e.geloescht, e.geloescht_von = None, None
    else:
        e.geloescht, e.geloescht_von = _jetzt(), person_id
    _ereignis(s, "entwurf_wiederhergestellt" if zurueck else "entwurf_geloescht", person_id, e)


def endgueltig_loeschen(s: Session, person_id: uuid.UUID, x: Entwurf | Dokument) -> str:
    """Delete a draft or an entry from the wastebasket for good (no commit):
    an entry with all its versions, words and cards – afterwards only in the
    nightly backup. Returns its name, for the page."""
    if not scans.ist_moderator(s, person_id, x.klasse_id):
        raise EntwurfFehler("Das können nur Moderatoren der Klasse.")
    if isinstance(x, Entwurf):
        if x.geloescht is None:
            raise EntwurfFehler("Nur Entwürfe im Papierkorb lassen sich endgültig löschen.")
        _ereignis(s, "entwurf_endgueltig_geloescht", person_id, x)
        loeschliste.merken(s, "entwurf", x.id)
        s.delete(x)
        return x.pfad
    if x.status != "gesperrt":
        raise EntwurfFehler("Nur Einträge im Papierkorb (aus der App genommen) lassen sich "
                            "endgültig löschen.")
    if s.get(Klasse, x.klasse_id).quelle != "db":
        raise EntwurfFehler("Die Klasse kommt aus einem Git-Repo – die Datei dort löschen, der "
                            "nächste Import nimmt den Eintrag heraus.")
    s.add(Ereignis(person_id=person_id, aktion="eintrag_endgueltig_geloescht", objekt="dokument",
                   objekt_id=x.id, daten={"pfad": f"{x.schluessel}.md", "titel": x.titel,
                                          "version": x.version}))
    loeschliste.merken(s, "dokument", x.id)
    s.delete(x)
    return x.titel


@dataclass
class ImPapierkorb:
    was: Entwurf | Dokument
    seit: datetime | None
    von: uuid.UUID | None


def papierkorb(s: Session, k: Klasse) -> list[ImPapierkorb]:
    """Entries taken out of the app and drafts deleted in [k], newest first –
    with when and by whom (for entries from the audit log)."""
    liste = []
    for d in aus_der_app(s, k):
        ev = s.scalar(select(Ereignis).where(Ereignis.objekt == "dokument",
                                             Ereignis.objekt_id == d.id,
                                             Ereignis.aktion == "eintrag_aus_app")
                      .order_by(Ereignis.id.desc()).limit(1))
        liste.append(ImPapierkorb(d, ev.zeit if ev else None, ev.person_id if ev else None))
    for e in s.scalars(select(Entwurf).where(Entwurf.klasse_id == k.id,
                                             Entwurf.geloescht.is_not(None))):
        liste.append(ImPapierkorb(e, e.geloescht, e.geloescht_von))
    return sorted(liste, key=lambda x: _zeit(x.seit), reverse=True)


def _zeit(t: datetime | None) -> datetime:
    """Comparable also for times read back from SQLite (without zone)."""
    if t is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def stimmt_so(s: Session, person_id: uuid.UUID, st: Heftstelle) -> Dokument:
    """„stimmt so“: the current photos of [st] belong to its transcription as
    it is – linked without a new version or approval (no commit)."""
    if not scans.ist_moderator(s, person_id, st.heft.klasse_id):
        raise EntwurfFehler("Das können nur Moderatoren der Klasse.")
    d = seiten.abschrift(s, st.heft, st)
    if d is None:
        raise EntwurfFehler("Zu dieser Stelle gibt es noch keine Abschrift.")
    neu = seiten.verbinden(s, d, seiten.teile(s, st))
    s.add(Ereignis(person_id=person_id, aktion="stimmt_so", objekt="dokument", objekt_id=d.id,
                   daten={"stelle": seiten.stelle_text(st), "fotos": neu}))
    return d
