"""Mirror of a db class into its class repo (MCP part M3c; decision 2 of
„Klasse ohne Repo“ in entwurf-klassenverwaltung.md).

When a class's contents come from the database (klasse.quelle 'db'), its
class repo becomes a mirror: `heftpilot spiegeln` writes the documents as
Markdown into the class folder of a writable clone, commits the change and
pushes it – the history stays visible in Git, nobody else writes there.
Only Markdown files below the class folder are touched; media files and
everything else in the repo stay as they are. The clone lives outside the
read-only content repos (HEFTPILOT_SPIEGEL, on the Pi /srv/heftpilot/spiegel)
and pushes with a deploy key that may write to this one repo only.
"""
import os
import subprocess
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import export, quellen
from heftpilot_server.models import Klasse
from heftpilot_server.pakete import klassen_pfad


class SpiegelFehler(Exception):
    pass


def _git(repo: Path, *args: str, umgebung: dict | None = None) -> str:
    erg = subprocess.run(["git", "-c", f"safe.directory={repo}", "-C", str(repo), *args],
                         capture_output=True, text=True,
                         env={**os.environ, **(umgebung or {})})
    if erg.returncode != 0:
        raise SpiegelFehler(f"git {args[0]}: {(erg.stderr or erg.stdout).strip()[:300]}")
    return erg.stdout


def _autor(autor: str) -> dict:
    """'Name <mail>' as git author and committer."""
    if "<" not in autor or not autor.endswith(">"):
        raise SpiegelFehler("HEFTPILOT_SPIEGEL_AUTOR wie „Vorname Nachname <adresse>“")
    name, mail = autor[:-1].split("<", 1)
    name, mail = name.strip(), mail.strip()
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": mail,
            "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": mail}


def spiegeln(s: Session, k: Klasse, repo: Path, autor: str, push: bool = True) -> str | None:
    """Write the documents of [k] into [repo], commit and push. Returns a
    line about the commit, or None if nothing changed."""
    if k.quelle != "db":
        raise SpiegelFehler(f"{k.ordner}: Quelle git – das Repo ist die Quelle, kein Spiegel")
    repo = Path(repo)
    umgebung = _autor(autor)
    hat_remote = bool(_git(repo, "remote").strip())
    if push and hat_remote:
        _git(repo, "pull", "--ff-only", "-q")
    rel = Path(klassen_pfad(k))
    soll = export.dateien(s, k)                     # {repo path: text}
    ordner = repo / rel
    ordner.mkdir(parents=True, exist_ok=True)
    for datei in ordner.rglob("*.md"):
        if datei.relative_to(repo).as_posix() not in soll:
            datei.unlink()
    for pfad, text in soll.items():
        ziel = repo / pfad
        ziel.parent.mkdir(parents=True, exist_ok=True)
        if not ziel.exists() or ziel.read_text(encoding="utf-8") != text:
            ziel.write_bytes(text.encode("utf-8"))
    _git(repo, "add", "-A", "--", rel.as_posix())
    geaendert = [z[3:] for z in _git(repo, "status", "--porcelain", "--", rel.as_posix())
                 .splitlines() if z.strip()]
    if not geaendert:
        return None
    namen = [Path(p.split(" -> ")[-1]).relative_to(rel).as_posix() for p in geaendert]
    kurz = ", ".join(namen[:5]) + (f" und {len(namen) - 5} weitere" if len(namen) > 5 else "")
    nachricht = (f"Heftpilot: Stand aus der Datenbank ({len(namen)} Datei(en))\n\n{kurz}\n\n"
                 "Geschrieben von `heftpilot spiegeln`: Die Inhalte dieser Klasse kommen "
                 "aus der Datenbank (Entwürfe, im Browser freigegeben); dieses Repo ist ihr "
                 "Spiegel – bitte hier nichts von Hand ändern.\n")
    _git(repo, "commit", "-q", "-m", nachricht, umgebung=umgebung)
    commit = _git(repo, "rev-parse", "--short", "HEAD").strip()
    if push and hat_remote:
        _git(repo, "push", "-q")
    return f"{k.ordner}: {commit} ({len(namen)} Datei(en): {kurz})"


def alle(s: Session, wurzel: Path, autor: str, push: bool = True) -> list[str]:
    """Mirror every db class whose repo is below [wurzel]; classes without a
    clone there are reported."""
    zeilen = []
    for k in s.scalars(select(Klasse).where(Klasse.quelle == "db").order_by(Klasse.ordner)):
        repo = quellen.repo_fuer(k.ordner, wurzel)
        if repo is None:
            zeilen.append(f"{k.ordner}: kein Klon unter {wurzel} – übersprungen")
            continue
        zeilen.append(spiegeln(s, k, repo, autor, push) or f"{k.ordner}: unverändert")
    return zeilen
