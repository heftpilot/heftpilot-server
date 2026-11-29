"""Packages of a class from the database into the web folder (MCP part M3b).

For classes whose contents come from the database (klasse.quelle 'db') the
approval of a draft is followed at once by a new build of the app packages
– the same build as `heftpilot bauen` and `bauen.py` – into
<www>/<klasse>/, the folder the app loads from (Inhalte-Server). As in
`hochladen.sh`: packages first, catalogue last, each file written next to
its place and renamed, so the app never sees a catalogue pointing to a
package that is not there yet. Worksheets (`server:`) already lie in the
class folder; pictures in drafts are not supported yet.

`sichern` writes the documents of all db classes as Markdown into a folder
the nightly backup takes along (decision 2 of „Klasse ohne Repo“).
"""
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import export, pakete
from heftpilot_server.models import Klasse

log = logging.getLogger(__name__)


class AusgabeFehler(Exception):
    pass


def _ersetzen(quelle: Path, ziel: Path):
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(f".{ziel.name}.{uuid.uuid4().hex}")
    shutil.copyfile(quelle, tmp)
    os.replace(tmp, ziel)


def veroeffentlichen(s: Session, k: Klasse, www: Path, inhalte: Path | None = None,
                     heute=None) -> list[str]:
    """Build the packages of [k] from the database and put them into
    <www>/<ordner>/ ([inhalte]: class repos, for media of cards while a
    moved class still has its repo). Returns the package files written."""
    from heftpilot_server.entwuerfe import klassenordner
    if k.quelle != "db":
        raise AusgabeFehler(f"{k.ordner}: Pakete kommen aus dem Klassen-Repo (hochladen.sh)")
    ziel = Path(www) / k.ordner
    with klassenordner(s, k, inhalte) as (root, _), \
            tempfile.TemporaryDirectory(prefix="heftpilot-pakete-") as tmp:
        ordner = pakete.bauen(s, k.ordner, root, Path(tmp), heute)
        katalog = ordner / "katalog.json"
        if not katalog.exists():
            raise AusgabeFehler(f"{k.ordner}: kein katalog.json gebaut")
        geschrieben = []
        try:
            for z in sorted((ordner / "pakete").glob("*.zip")):
                _ersetzen(z, ziel / "pakete" / z.name)
                geschrieben.append(f"pakete/{z.name}")
            _ersetzen(katalog, ziel / "katalog.json")
            # large videos of the media store where the app fetches server: media
            from heftpilot_server import medien
            geschrieben += medien.in_www(s, k, Path(www))
        except OSError as e:
            log.exception("Pakete nicht geschrieben: %s", ziel)
            raise AusgabeFehler(f"Webordner {ziel} nicht beschreibbar ({e.strerror})") from None
    geschrieben.append("katalog.json")
    return geschrieben


def sichern(s: Session, ziel: Path) -> list[str]:
    """Markdown of every db class into <ziel>/<ordner>/ (replaced as a whole,
    so removed documents disappear from the backup copy too)."""
    gesichert = []
    for k in s.scalars(select(Klasse).where(Klasse.quelle == "db").order_by(Klasse.ordner)):
        neu = Path(ziel) / f".{k.ordner}.neu"
        if neu.exists():
            shutil.rmtree(neu)
        neu.mkdir(parents=True)
        for pfad, text in export.dateien(s, k).items():
            datei = neu / pfad
            datei.parent.mkdir(parents=True, exist_ok=True)
            datei.write_text(text, encoding="utf-8")
        alt = Path(ziel) / k.ordner
        if alt.exists():
            shutil.rmtree(alt)
        neu.rename(alt)
        gesichert.append(k.ordner)
    return gesichert
