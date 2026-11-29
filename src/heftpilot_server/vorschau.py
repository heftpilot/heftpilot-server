"""Preview in the web app (plan-web-vorschau, decided 22.10.2026).

The Flutter web build of the app opens a draft (or an approved entry) in the
browser to practise it, without installing the app. The server gives it the
same interface the app knows – `katalog.json` and `pakete/<fach>.zip` below a
base address – only below /konto/vorschau/… and protected by the sign-in of
the browser instead of the app access. Inside: the whole subject as in the
app, with the draft in place of its approved version. Nothing is stored on
the device.

Packages are built on demand into a temporary folder, one per draft state
(or document version), and kept for a day.
"""
import hashlib
import json
import shutil
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import entwuerfe, medien, pakete
from heftpilot_server.models import Dokument, Entwurf, Klasse

HALTEN = 24 * 3600          # a built preview is kept this long (seconds)


class VorschauFehler(Exception):
    """The draft cannot be shown; [fehler]: what the check says."""

    def __init__(self, text: str, fehler: list[str] | None = None):
        super().__init__(text)
        self.fehler = fehler or []


@dataclass
class Vorschau:
    ordner: Path          # katalog.json and pakete/<fach>.zip
    fach: str
    eintrag: str          # the document key the app opens ('mathe/2026-10-06-runden')

    @property
    def katalog(self) -> Path:
        return self.ordner / "katalog.json"

    def paket(self) -> Path:
        return self.ordner / "pakete" / f"{self.fach}.zip"


def _zwischenablage() -> Path:
    return Path(tempfile.gettempdir()) / "heftpilot-vorschau"


def _aufraeumen(jetzt: float | None = None) -> None:
    wurzel = _zwischenablage()
    if not wurzel.is_dir():
        return
    grenze = (jetzt or time.time()) - HALTEN
    for d in wurzel.iterdir():
        try:
            if d.stat().st_mtime < grenze:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _bauen(s: Session, k: Klasse, inhalte: Path | None, fach: str, schluessel: str,
           markdown: str | None, pfad: str) -> Path:
    """Build the package of [fach] of [k] into the cache folder [schluessel];
    with [markdown]: that text in place of the entry at [pfad]."""
    ziel = _zwischenablage() / schluessel
    if (ziel / "katalog.json").exists():
        return ziel
    _aufraeumen()
    with entwuerfe.klassenordner(s, k, inhalte) as (root, rel), \
            tempfile.TemporaryDirectory(prefix="heftpilot-vorschau-bau-") as tmp:
        liste = pakete.eintraege(s, k, root)
        if markdown is not None:
            datei = root / rel / pfad
            datei.parent.mkdir(parents=True, exist_ok=True)
            datei.write_text(medien.angleichen(s, k, markdown), encoding="utf-8")
            b = fmt.Bericht(root)
            neu = next((x for x in fmt.repo_lesen(root, b) if x["datei"] == datei), None)
            name = f"{rel.as_posix()}/{pfad}"
            fehler = [f for f in b.fehler if f" {name}:" in f]
            if fehler or neu is None:
                raise VorschauFehler("Der Entwurf hat noch Fehler – erst beheben.", fehler)
            ziel_datei = datei.resolve()
            liste = [x for x in liste if Path(x["datei"]).resolve() != ziel_datei] + [neu]
        liste = [x for x in liste if x["art"] == "klasse" or x["kopf"].get("fach") == fach]
        if len(liste) < 2:
            raise VorschauFehler("In diesem Fach gibt es nichts zu zeigen.")
        fmt.pakete_bauen(root, liste, Path(tmp), fmt.Bericht(root), None,
                         pakete.gliederung(s, k, root, liste))
        gebaut = Path(tmp) / k.schuljahr.replace("/", "-") / k.name
        if not (gebaut / "katalog.json").exists():
            raise VorschauFehler("Die Vorschau ließ sich nicht bauen.")
        halb = ziel.with_name(ziel.name + ".neu")
        shutil.rmtree(halb, ignore_errors=True)
        halb.mkdir(parents=True)
        shutil.copy2(gebaut / "katalog.json", halb / "katalog.json")
        (halb / "pakete").mkdir()
        for z in (gebaut / "pakete").glob("*.zip"):
            shutil.copy2(z, halb / "pakete" / z.name)
        shutil.rmtree(ziel, ignore_errors=True)
        halb.rename(ziel)
    return ziel


def fuer_entwurf(s: Session, e: Entwurf, inhalte: Path | None) -> Vorschau:
    """The subject of draft [e] with the draft in place of its approved
    version (or added, if it is a new entry)."""
    k = s.get(Klasse, e.klasse_id)
    kopf, _ = fmt.kopf_lesen(e.markdown)
    fach = (kopf or {}).get("fach") or entwuerfe.fach_von(e.pfad)
    stand = hashlib.sha256(f"{e.markdown}\n{e.geaendert}".encode()).hexdigest()[:16]
    ordner = _bauen(s, k, inhalte, fach, f"e-{e.id}-{stand}", e.markdown, e.pfad)
    return Vorschau(ordner, fach, e.pfad.removesuffix(".md"))


def fuer_dokument(s: Session, d: Dokument, inhalte: Path | None) -> Vorschau:
    """The subject of an approved entry, as it is in the app."""
    k = s.get(Klasse, d.klasse_id)
    ordner = _bauen(s, k, inhalte, d.fach_id, f"d-{d.id}-{d.version}", None, "")
    return Vorschau(ordner, d.fach_id, d.schluessel)


def katalog(v: Vorschau, kontakt: str | None = None) -> dict:
    daten = json.loads(v.katalog.read_text(encoding="utf-8"))
    daten["pakete"] = [p for p in daten.get("pakete", []) if p.get("id") == v.fach]
    if kontakt:
        daten["kontakt"] = kontakt
    return daten


def datei_aus_paket(v: Vorschau, pfad: str) -> bytes | None:
    """A file of the package ZIP by its path there (medien/<fach>/<name>)."""
    if ".." in pfad or pfad.startswith("/") or not pfad.startswith("medien/"):
        return None
    try:
        with zipfile.ZipFile(v.paket()) as z:
            return z.read(pfad)
    except (KeyError, OSError, zipfile.BadZipFile):
        return None


def app_einspielen(zip_datei: Path, ziel: Path) -> list[str]:
    """Install the Flutter web build (ZIP of build/web, also with one top
    folder) into [ziel]: unpacked next to it, checked, then switched; the
    state before stays once as <ziel>.alt (to go back). Returns lines."""
    ziel = Path(ziel)
    neu, alt = ziel.with_name(ziel.name + ".neu"), ziel.with_name(ziel.name + ".alt")
    shutil.rmtree(neu, ignore_errors=True)
    neu.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_datei) as z:
            for n in z.namelist():
                if n.startswith("/") or ".." in Path(n).parts:
                    raise VorschauFehler(f"Unerlaubter Pfad in der ZIP: {n}")
            z.extractall(neu)
    except zipfile.BadZipFile:
        shutil.rmtree(neu, ignore_errors=True)
        raise VorschauFehler(f"{zip_datei} ist keine ZIP-Datei.") from None
    inhalt = neu
    oben = [p for p in neu.iterdir() if not p.name.startswith(".")]
    if not (neu / "index.html").exists() and len(oben) == 1 and oben[0].is_dir():
        inhalt = oben[0]                      # build/web/… or web/… inside
    fehlt = [n for n in ("index.html", "flutter_bootstrap.js") if not (inhalt / n).exists()]
    if fehlt or not any((inhalt / n).exists() for n in ("main.dart.js", "main.dart.wasm")):
        shutil.rmtree(neu, ignore_errors=True)
        raise VorschauFehler("Das ist kein Flutter-Web-Build (es fehlt "
                             f"{', '.join(fehlt) or 'main.dart.js'}).")
    if inhalt != neu:
        fertig = neu.with_name(neu.name + "2")
        shutil.rmtree(fertig, ignore_errors=True)
        inhalt.rename(fertig)
        shutil.rmtree(neu)
        fertig.rename(neu)
    dateien = sum(1 for p in neu.rglob("*") if p.is_file())
    shutil.rmtree(alt, ignore_errors=True)
    if ziel.exists():
        ziel.rename(alt)
    neu.rename(ziel)
    zeilen = [f"Web-App eingespielt: {dateien} Dateien in {ziel}"]
    if (ziel / "version.json").exists():
        try:
            v = json.loads((ziel / "version.json").read_text(encoding="utf-8"))
            zeilen.append(f"Version {v.get('version')}+{v.get('build_number')}")
        except ValueError:
            pass
    if alt.exists():
        zeilen.append(f"Vorheriger Stand in {alt} (zurück: Ordner tauschen)")
    return zeilen


def server_datei(s: Session, k: Klasse, pfad: str, www: Path) -> Path | None:
    """A large video (server:) by its path below <class>/medien/:
    <year>/<subject>/<name> – from the media store, else the web folder."""
    teile = pfad.split("/")
    if len(teile) != 3 or ".." in teile or any(not t for t in teile):
        return None
    _, fach, name = teile
    from sqlalchemy import select
    m = s.scalar(select(medien.Ablagemedium).where(
        medien.Ablagemedium.gruppe_id == k.gruppe_id, medien.Ablagemedium.fach_id == fach,
        medien.Ablagemedium.name == name))
    if m is not None and (p := medien.datei(m.sha256)) is not None:
        return p
    p = (Path(www) / k.ordner / "medien" / pfad).resolve()
    basis = (Path(www) / k.ordner / "medien").resolve()
    return p if p.is_relative_to(basis) and p.is_file() else None
