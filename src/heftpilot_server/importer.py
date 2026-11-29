"""Import the class repo (Markdown) into PostgreSQL – idempotent.

The repo stays the source (Phase 0). Parsing and checks are not duplicated:
the import uses `heftpilot_format`, as does `tools/bauen.py` in the class
repo, so the app packages and the database see the same rules. No code from
the class repo is run here – the repo only supplies data. A file with errors
stops the whole import (as `bauen.py` would).

Per document: unchanged content (SHA-256 of text + media) is skipped;
changed content gets a new version; documents no longer in the repo are
removed. Every change is written to the audit log (`ereignis`).
"""
import hashlib
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server.models import (Arbeitsblatt, Dokument, DokumentVersion,
                                     Ereignis, Fach, Karte, KarteMedium, Klasse,
                                     Medium, Schule, Vokabel)


# media types of the allowed endings (parser: MEDIEN_ARTEN, worksheets PDF),
# fixed here: the slim image has no /etc/mime.types, without it Python does
# not know .m4a, and an iPhone does not play a sound without audio/mp4
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
        ".mp4": "video/mp4", ".pdf": "application/pdf"}


def mime_typ(name: str | None) -> str | None:
    return MIME.get(Path(name).suffix.lower()) if name else None


class ImportFehler(Exception):
    def __init__(self, fehler: list[str]):
        super().__init__(f"{len(fehler)} Fehler im Klassen-Repo")
        self.fehler = fehler


@dataclass
class Ergebnis:
    neu: int = 0
    geaendert: int = 0
    unveraendert: int = 0
    entfernt: int = 0
    klassen: list[str] = field(default_factory=list)
    hinweise: list[str] = field(default_factory=list)
    # new or changed documents: (class folder, key, "neu" | "geaendert"),
    # e.g. for the mail "neue Inhalte"
    aenderungen: list[tuple[str, str, str]] = field(default_factory=list)


def sha256(daten: bytes | str) -> str:
    if isinstance(daten, str):
        daten = daten.encode("utf-8")
    return hashlib.sha256(daten).hexdigest()


def _git(inhalte: Path, *args: str) -> str | None:
    """Output of a git command in the class repo, None if it fails.
    safe.directory: in the container the clone belongs to another user."""
    try:
        aus = subprocess.run(["git", "-c", f"safe.directory={inhalte}", "-C", str(inhalte),
                              *args], capture_output=True, text=True, check=True)
        return aus.stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def git_commit(inhalte: Path, datei: Path) -> str | None:
    return _git(inhalte, "log", "-1", "--format=%H", "--", str(datei))


def ist_vorfahr(inhalte: Path, alt: str, neu: str) -> bool:
    """True if commit [alt] is [neu] or comes before it."""
    try:
        return subprocess.run(["git", "-c", f"safe.directory={inhalte}", "-C", str(inhalte),
                               "merge-base", "--is-ancestor", alt, neu],
                              capture_output=True).returncode == 0
    except OSError:
        return False


def _int(wert) -> int | None:
    try:
        return int(wert)
    except (TypeError, ValueError):
        return None


def _datum(wert) -> date | None:
    try:
        return date.fromisoformat(wert) if wert else None
    except ValueError:
        return None


def herkunft_aus(kopf: dict) -> str:
    """Origin of an entry without herkunft: in the header – a transcription,
    or the content of a worksheet."""
    return "arbeitsblatt-inhalt" if kopf.get("quelle") == "arbeitsblatt" else "abschrift"


class Import:
    def __init__(self, s: Session, inhalte: Path, erzwingen: bool = False,
                 quelle: str = "git", person_id=None):
        """[quelle] 'db': one document from an approved draft (entwuerfe.py),
        written with its author and without a git commit."""
        self.s = s
        self.inhalte = inhalte.resolve()
        self.erzwingen = erzwingen
        self.quelle = quelle
        self.person_id = person_id
        self.erg = Ergebnis()
        self._medien: dict[str, Medium] = {}

    # ----------------------------------------------------------- reading

    def lesen(self):
        b = fmt.Bericht(self.inhalte)
        eintraege = fmt.repo_lesen(self.inhalte, b)
        if b.fehler:
            raise ImportFehler(b.fehler)
        self.erg.hinweise = b.warnungen
        return eintraege

    # -------------------------------------------------------- structure

    def fach(self, fach_id: str) -> Fach:
        f = self.s.get(Fach, fach_id)
        if f is None:
            f = Fach(id=fach_id, name=fmt.fachname(fach_id))
            self.s.add(f)
        return f

    def klasse(self, datei: Path, kopf: dict) -> Klasse:
        """Class from a file of it; klasse.md (if any) supplies school etc."""
        ordner = fmt.klassen_id(self.inhalte, datei)
        k = self.s.scalar(select(Klasse).where(Klasse.ordner == ordner))
        kk = fmt.klasse_kopf(self.inhalte, datei)
        if k is None:
            k = Klasse(ordner=ordner, schuljahr=kopf["schuljahr"],
                       jahrgang=int(kopf["jahrgang"]), name=kopf["klasse"])
            self.s.add(k)
            self._ereignis("klasse_angelegt", "klasse", k, {"ordner": ordner})
        if kk.get("schule"):
            schule = self.s.scalar(select(Schule).where(Schule.kuerzel == kk["schule"]))
            if schule is None:
                schule = Schule(kuerzel=kk["schule"])
                self.s.add(schule)
            k.schule = schule
            # the lasting class may have been created (flush) before the school was known
            if k.gruppe is not None and k.gruppe.schule is None:
                k.gruppe.schule = schule
        k.zugang = kk.get("zugang", "klasse")
        if ordner not in self.erg.klassen:
            self.erg.klassen.append(ordner)
        return k

    def stundenplan(self, klasse: Klasse, rumpf: str):
        zeilen = []
        for kopfzeile, daten in fmt.tabellen(rumpf):
            for z in daten:
                zeilen.append(dict(zip(kopfzeile, z)))
        klasse.stundenplan = zeilen or None
        klasse.rumpf_markdown = rumpf

    # ------------------------------------------------------------ media

    def medium(self, m: dict, ordner: str, art: str | None = None) -> Medium:
        if "lokal" in m:
            pfad = Path(m["lokal"])
            inhalt = pfad.read_bytes()
            schl, ablage, alt = sha256(inhalt), "paket", f"medien/{pfad.name}"
            groesse, mime = len(inhalt), mime_typ(pfad.name)
        elif "server" in m:
            lokal = self.inhalte / "server-medien" / ordner / m["server"]
            if lokal.exists():
                inhalt = lokal.read_bytes()
                schl, groesse = sha256(inhalt), len(inhalt)
            else:   # not on this machine: identify by its server path
                schl, groesse = sha256(f"server:{ordner}/{m['server']}"), None
            ablage, alt = "server", m["server"]
            mime = mime_typ(m["server"])
        else:       # YouTube
            schl, ablage, alt = sha256(f"youtube:{m['id']}"), "extern", None
            groesse, mime = None, None
        med = self._medien.get(schl) or self.s.scalar(select(Medium).where(Medium.sha256 == schl))
        if med is None:
            med = Medium(sha256=schl)
            self.s.add(med)
        med.art = art or m["art"]
        med.ablage, med.pfad_alt, med.groesse, med.mime = ablage, alt, groesse, mime
        med.youtube_id = m.get("id")
        med.quelle = m.get("quelle", "")
        if m.get("recht"):
            med.recht = m["recht"]
        self._medien[schl] = med
        return med

    def thema(self, klasse: Klasse, kopf: dict, nummer: int):
        """Topic of the header (Format 9) in its notebook – found by number
        or name, created if missing (also the notebook, if the class has none
        of this number yet)."""
        if not kopf.get("thema") and not kopf.get("themanummer"):
            return None
        from heftpilot_server import themen
        from heftpilot_server.models import Heft
        h = themen.heft_von(self.s, klasse, kopf["fach"], nummer)
        if h is None:
            self.fach(kopf["fach"])
            h = Heft(klasse_id=klasse.id, fach_id=kopf["fach"], nummer=nummer,
                     name=f"Heft {nummer}", ordnung="seite" if kopf.get("heftseite") else "datum")
            self.s.add(h)
        return themen.finden_oder_anlegen(self.s, h, kopf.get("themanummer"), kopf.get("thema"),
                                          speichern=False)

    # -------------------------------------------------------- documents

    def dokument(self, e: dict, klasse: Klasse) -> str:
        # fill everything first, write at the end (no half documents)
        with self.s.no_autoflush:
            return self._dokument(e, klasse)

    def _dokument(self, e: dict, klasse: Klasse) -> str:
        datei: Path = e["datei"]
        kopf, art = e["kopf"], e["art"]
        teile = datei.relative_to(self.inhalte).parts
        schluessel = fmt.dokument_schluessel(self.inhalte, datei)  # 'geographie/2026-10-02-…'
        text = datei.read_text(encoding="utf-8")

        medien_sha = []
        for _, _, me, *_ in e.get("karten", []):
            for seite in ("vorne", "hinten"):
                for m in me[seite]:
                    medien_sha.append(self.medium(m, klasse.ordner).sha256)
        for a in e.get("arbeitsblaetter", []):
            medien_sha.append(self.medium({**a, "art": "pdf"}, klasse.ordner, "pdf").sha256)
        digest = sha256(text + "\n" + "\n".join(sorted(medien_sha)))

        d = self.s.scalar(select(Dokument).where(Dokument.klasse_id == klasse.id,
                                                 Dokument.schluessel == schluessel))
        if d is not None and d.inhalt_sha256 == digest:
            self.erg.unveraendert += 1
            return schluessel
        neu = d is None
        if neu:
            d = Dokument(klasse=klasse, schluessel=schluessel, version=1)
            self.s.add(d)
        else:
            d.version += 1
            # words and cards are kept by key (same id, progress stays);
            # positions out of the way first (unique per document)
            for i, x in enumerate(d.vokabeln, 1):
                x.pos = -i
            for i, x in enumerate(d.karten, 1):
                x.pos = -i
                x.medien.clear()
            d.arbeitsblaetter.clear()
            self.s.flush()
        alte_vok = {v.schluessel: v for v in d.vokabeln}
        alte_karten = {k.schluessel: k for k in d.karten}

        d.fach = self.fach(kopf["fach"])
        d.art = art
        d.titel = kopf.get("titel", schluessel)
        d.datum = _datum(kopf.get("datum"))
        d.heftseite = _int(kopf.get("heftseite"))
        d.heft = _int(kopf.get("heft")) or 1
        d.thema = self.thema(klasse, kopf, d.heft)
        d.nummer = _int(kopf.get("nummer"))
        d.sprache = kopf.get("sprache")
        d.quelle_art = kopf.get("quelle")
        d.herkunft = kopf.get("herkunft") or herkunft_aus(kopf)
        # which AI helped (header ki:, the program's name), shown as a hint
        d.ki_modell = str(kopf["ki"]).strip() if kopf.get("ki") else None
        d.ki_unterstuetzt = d.ki_modell is not None
        d.status = "freigegeben"
        d.rumpf_markdown = e["rumpf"]
        d.quelle_system = self.quelle
        d.git_pfad = "/".join(teile)
        d.git_commit = git_commit(self.inhalte, datei) if self.quelle == "git" else None
        d.inhalt_sha256 = digest

        vokabeln = []
        for i, w in enumerate(e.get("woerter", []), 1):
            schl = fmt.vokabel_schluessel(w["fs"], w["de"])
            v = alte_vok.pop(schl, None) or Vokabel(schluessel=schl)
            v.pos, v.fremd, v.deutsch = i, w["fs"], w["de"]
            v.hinweis, v.sprache = w["hinweis"] or None, w["sprache"]
            vokabeln.append(v)
        d.vokabeln[:] = vokabeln          # words no longer there are deleted

        karten = []
        for i, (frage, antwort, me, kid, pruefung) in enumerate(e.get("karten", []), 1):
            schl = fmt.karte_schluessel(frage, kid)
            karte = alte_karten.pop(schl, None) or Karte(schluessel=schl)
            karte.pos, karte.frage, karte.antwort = i, frage, antwort
            karte.typ = "mehrfach" if (pruefung or {}).get("richtig") else "frage"
            karte.extra = pruefung or None   # gaps, wrong answers for the choice
            for seite in ("vorne", "hinten"):
                for j, m in enumerate(me[seite], 1):
                    karte.medien.append(KarteMedium(seite=seite, pos=j,
                                                    medium=self.medium(m, klasse.ordner)))
            karten.append(karte)
        d.karten[:] = karten
        for a in e.get("arbeitsblaetter", []):
            d.arbeitsblaetter.append(Arbeitsblatt(
                medium=self.medium({**a, "art": "pdf"}, klasse.ordner, "pdf"),
                titel=a["titel"], quelle=a["quelle"], recht=a["recht"]))

        self.s.flush()
        self.s.add(DokumentVersion(dokument_id=d.id, version=d.version,
                                   markdown_komplett=text, git_commit=d.git_commit,
                                   geaendert_von=self.person_id))
        daten = {"schluessel": schluessel, "version": d.version}
        if alte_vok or alte_karten:
            daten["entfernt"] = sorted(alte_vok) + sorted(alte_karten)
        self._ereignis("dokument_neu" if neu else "dokument_geaendert", "dokument", d, daten)
        if neu:
            self.erg.neu += 1
        else:
            self.erg.geaendert += 1
        self.erg.aenderungen.append((klasse.ordner, schluessel, "neu" if neu else "geaendert"))
        return schluessel

    def _ereignis(self, aktion: str, objekt: str, ding, daten: dict):
        self.s.flush()
        self.s.add(Ereignis(aktion=aktion, objekt=objekt, person_id=self.person_id,
                            objekt_id=getattr(ding, "id", None), daten=daten))

    # -------------------------------------------------------------- run

    def stand_pruefen(self, eintraege) -> str | None:
        """Refuse a repo state older than the last import of a class (an old
        clone would turn the contents back). Returns the commit to note."""
        kopf = _git(self.inhalte, "rev-parse", "HEAD")
        if kopf is None or self.erzwingen:
            return kopf
        ordner = {fmt.klassen_id(self.inhalte, e["datei"]) for e in eintraege}
        fehler = []
        for k in self.s.scalars(select(Klasse).where(Klasse.ordner.in_(ordner))):
            alt = k.letzter_import_commit
            if alt and not ist_vorfahr(self.inhalte, alt, kopf):
                wie = "älter als" if ist_vorfahr(self.inhalte, kopf, alt) else \
                    "nicht der Nachfolger von"
                fehler.append(f"{k.ordner}: Repo-Stand {kopf[:10]} ist {wie} dem zuletzt "
                              f"importierten {alt[:10]} – erst git pull "
                              "(oder bewusst: heftpilot import --erzwingen)")
        if fehler:
            raise ImportFehler(fehler)
        return kopf

    def ausfuehren(self) -> Ergebnis:
        eintraege = self.lesen()
        # classes whose contents come from the database: not from the repo
        db_klassen = set(self.s.scalars(select(Klasse.ordner).where(Klasse.quelle == "db")))
        uebersprungen = {fmt.klassen_id(self.inhalte, e["datei"]) for e in eintraege} & db_klassen
        for ordner in sorted(uebersprungen):
            self.erg.hinweise.append(f"{ordner}: übersprungen – Inhalte kommen aus der "
                                     "Datenbank (Quelle db)")
        eintraege = [e for e in eintraege
                     if fmt.klassen_id(self.inhalte, e["datei"]) not in db_klassen]
        kopf = self.stand_pruefen(eintraege)
        # class files first: school and access before the contents
        for e in sorted(eintraege, key=lambda e: e["art"] != "klasse"):
            if e["art"] == "klasse":
                self.stundenplan(self.klasse(e["datei"], e["kopf"]), e["rumpf"])
        gesehen: dict[str, set[str]] = {}
        for e in eintraege:
            if e["art"] == "klasse":
                continue
            k = self.klasse(e["datei"], e["kopf"])
            self.s.flush()
            gesehen.setdefault(k.ordner, set()).add(self.dokument(e, k))
        # documents of imported classes that left the repo
        for ordner, schluessel in gesehen.items():
            k = self.s.scalar(select(Klasse).where(Klasse.ordner == ordner))
            for d in self.s.scalars(select(Dokument).where(
                    Dokument.klasse_id == k.id, Dokument.quelle_system == "git")):
                if d.schluessel not in schluessel:
                    self._ereignis("dokument_entfernt", "dokument", d,
                                   {"schluessel": d.schluessel})
                    self.s.delete(d)
                    self.erg.entfernt += 1
        if kopf:
            for k in self.s.scalars(select(Klasse).where(Klasse.ordner.in_(self.erg.klassen))):
                k.letzter_import_commit = kopf
        self.s.commit()
        return self.erg


def importieren(s: Session, inhalte: Path, erzwingen: bool = False) -> Ergebnis:
    return Import(s, inhalte, erzwingen).ausfuehren()
