"""Database → Markdown (`heftpilot export`): the round trip.

Writes every document of a class and its klasse.md back as files, from the
fields in the database (header) and the stored text. Import → export must
give the source files again (`tests/test_export.py`); where it does not,
something from the Markdown is not in the database. Header fields the
database does not know cannot come back – the parser only allows the ones
in `heftpilot_format.ERLAUBT`.

Media files are not written: they stay in the class repo (the database
only knows their path and SHA-256).
"""
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server.models import Dokument, Klasse
from heftpilot_server.pakete import datei_pfad, klassen_pfad, kopf

def klasse_kopf(k: Klasse) -> dict[str, str]:
    # zugang always written, even the default "klasse": who reads the repo
    # sees who may open the class without knowing the import's default
    werte = {"art": "klasse", "schuljahr": k.schuljahr, "jahrgang": str(k.jahrgang),
             "klasse": k.name, "schule": k.schule.kuerzel if k.schule else None,
             "zugang": k.zugang}
    return {s: w for s, w in werte.items() if w is not None}


def dateien(s: Session, k: Klasse) -> dict[str, str]:
    """{path in the repo: file text} for class [k]."""
    ergebnis = {}
    if k.rumpf_markdown is not None:
        ergebnis[str(klassen_pfad(k) / "klasse.md")] = fmt.datei_schreiben(
            klasse_kopf(k), k.rumpf_markdown)
    for d in s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                              Dokument.status == "freigegeben")):
        ergebnis[str(datei_pfad(d))] = fmt.datei_schreiben(kopf(d), d.rumpf_markdown)
    return dict(sorted(ergebnis.items()))


def exportieren(s: Session, ordner: str, ziel: Path) -> list[Path]:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None:
        raise LookupError(f"Klasse {ordner} nicht in der Datenbank")
    geschrieben = []
    for pfad, text in dateien(s, k).items():
        datei = Path(ziel) / pfad
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_bytes(text.encode("utf-8"))
        geschrieben.append(datei)
    return geschrieben
