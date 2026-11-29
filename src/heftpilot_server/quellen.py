"""Where the contents come from: one or more content repos.

Every real class has its own private repo (heftpilot_<schule>-<schuljahr>-
<klasse>); the public repo heftpilot-inhalte holds the rules, the templates,
the tools and the demo class. HEFTPILOT_INHALTE is either one such repo (it
has a school-year folder like 2026-27/) or a folder holding several of them
(every subfolder that has one) – on the Pi /srv/heftpilot/inhalte/, mounted
read-only as /inhalte.

The rules for whoever writes (CLAUDE.md, MITMACHEN.md, vorlagen/) come from
HEFTPILOT_REGELN or the first repo that has MITMACHEN.md.
"""
from pathlib import Path

import heftpilot_format as fmt
from heftpilot_server.config import einstellungen


def ist_repo(pfad: Path) -> bool:
    return pfad.is_dir() and any(p.is_dir() and fmt.SCHULJAHR_DIR.match(p.name)
                                 for p in pfad.iterdir())


def repos(wurzel: Path | None = None) -> list[Path]:
    """The content repos below [wurzel] (default HEFTPILOT_INHALTE)."""
    wurzel = Path(wurzel or einstellungen().inhalte).resolve()
    if ist_repo(wurzel):
        return [wurzel]
    if not wurzel.is_dir():
        return []
    return sorted(p for p in wurzel.iterdir() if not p.name.startswith(".") and ist_repo(p))


def klassen(repo: Path) -> dict[str, Path]:
    """{class folder: path in the repo}, e.g. {'gap-2026-27-5c': …/2026-27/5/5c}."""
    ergebnis = {}
    for sj in sorted(p for p in repo.iterdir() if p.is_dir() and fmt.SCHULJAHR_DIR.match(p.name)):
        for ordner in sorted(p for p in sj.glob("*/*") if p.is_dir()):
            ergebnis[fmt.klassen_id(repo, ordner / "klasse.md")] = ordner
    return ergebnis


def repo_fuer(ordner: str, wurzel: Path | None = None) -> Path | None:
    """The repo that holds class [ordner] (e.g. gap-2026-27-5c): by its name
    heftpilot_<ordner> – a class with quelle db keeps only its media there,
    without any Markdown, not even klasse.md – else by its klasse.md."""
    w = Path(wurzel or einstellungen().inhalte).resolve()
    benannt = w / f"heftpilot_{ordner}"
    if benannt.is_dir() and ist_repo(benannt):
        return benannt
    for repo in repos(wurzel):
        if ordner in klassen(repo):
            return repo
    return None


def regeln(wurzel: Path | None = None) -> Path | None:
    """The repo with the rules (MITMACHEN.md)."""
    e = einstellungen()
    if e.regeln:
        return Path(e.regeln)
    return next((r for r in repos(wurzel) if (r / "MITMACHEN.md").exists()), None)
