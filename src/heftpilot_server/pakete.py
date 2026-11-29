"""App packages from the database (`heftpilot bauen`) and their comparison.

The build itself is `heftpilot_format.pakete_bauen`, the same one
`tools/bauen.py` uses on the Markdown. Here the documents are rebuilt from
the database into exactly the structure the parser returns (`repo_lesen`),
so both ways must give the same packages – `vergleichen` checks that.

Still needed from the class repo: the media files packed into the ZIPs and
the commit dates for the package versions (as `bauen.py` takes them).
"""
import json
import re
import zipfile
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server.models import Dokument, DokumentVersion, Klasse
from heftpilot_server.zeit import ortszeit

HASH_LAENGE = 64   # card key without `id:`: SHA-256 of the question


def kopf(d: Dokument) -> dict[str, str]:
    """Header of a document as the parser reads it (all values text), in the
    order the files use."""
    k = d.klasse
    werte = {
        "fach": d.fach_id, "art": d.art, "schuljahr": k.schuljahr,
        "jahrgang": str(k.jahrgang), "klasse": k.name,
        "heft": None if (d.heft or 1) == 1 else str(d.heft),
        "themanummer": d.thema.nummer if d.thema else None,
        "thema": d.thema.name if d.thema else None,
        "heftseite": None if d.heftseite is None else str(d.heftseite),
        "datum": d.datum.isoformat() if d.datum else None,
        "nummer": None if d.nummer is None else str(d.nummer),
        "sprache": d.sprache, "quelle": d.quelle_art,
        # only when it is not what the header says anyway (round trip)
        "herkunft": None if d.herkunft == ("arbeitsblatt-inhalt" if d.quelle_art == "arbeitsblatt"
                                           else "abschrift") else d.herkunft,
        "ki": d.ki_modell if d.ki_unterstuetzt else None,
        "titel": d.titel,
    }
    return {s: w for s, w in werte.items() if w is not None}


def klassen_pfad(k: Klasse) -> PurePosixPath:
    """'2026-27/5/5c' – folder of the class in the repo."""
    return PurePosixPath(k.schuljahr.replace("/", "-"), str(k.jahrgang), k.name)


def datei_pfad(d: Dokument) -> PurePosixPath:
    return PurePosixPath(d.git_pfad) if d.git_pfad else \
        klassen_pfad(d.klasse) / f"{d.schluessel}.md"


def _medium(km_medium, dokument_ordner: Path) -> dict:
    m = km_medium
    if m.ablage == "extern":
        return {"art": "youtube", "id": m.youtube_id, "quelle": m.quelle}
    if m.ablage == "server":
        return {"art": m.art, "server": m.pfad_alt, "quelle": m.quelle}
    return {"art": m.art, "lokal": (dokument_ordner / m.pfad_alt).resolve(),
            "quelle": m.quelle}


def eintraege(s: Session, k: Klasse, inhalte: Path) -> list[dict]:
    """Documents of class [k] as `heftpilot_format.repo_lesen` returns them
    (same order: by path)."""
    inhalte = Path(inhalte).resolve()
    dokumente = s.scalars(select(Dokument).where(
        Dokument.klasse_id == k.id, Dokument.status == "freigegeben")).all()
    # klasse.md as well: the build reads `zugang` from it (worksheet rights)
    ergebnis = [{"datei": inhalte / klassen_pfad(k) / "klasse.md", "art": "klasse",
                 "rumpf": k.rumpf_markdown or "",
                 "kopf": {"art": "klasse", "schuljahr": k.schuljahr,
                          "jahrgang": str(k.jahrgang), "klasse": k.name,
                          "zugang": k.zugang}}]
    for d in sorted(dokumente, key=lambda d: str(datei_pfad(d))):
        datei = inhalte / datei_pfad(d)
        e = {"datei": datei, "kopf": kopf(d), "rumpf": d.rumpf_markdown, "art": d.art}
        # when its content last changed (the „Stand“ of its list in the app),
        # not the day of the build
        v = s.get(DokumentVersion, (d.id, d.version))
        if v is not None and v.geaendert_am is not None:
            e["geaendert"] = ortszeit(v.geaendert_am).date().isoformat()
        if d.art == "vokabeln":
            e["woerter"] = [{"fs": v.fremd, "de": v.deutsch, "hinweis": v.hinweis or "",
                             "sprache": v.sprache} for v in d.vokabeln]
        else:
            karten = []
            for c in d.karten:
                medien = {"vorne": [], "hinten": []}
                for km in c.medien:
                    medien[km.seite].append(_medium(km.medium, datei.parent))
                extra = c.extra or {}
                # same key order as the parser (JSONB does not keep it)
                pruefung = {n: extra[n] for n in ("luecken", "falsch", "richtig") if n in extra}
                kid = None if len(c.schluessel) == HASH_LAENGE else c.schluessel
                karten.append((c.frage, c.antwort, medien, kid, pruefung))
            e["karten"] = karten
            e["arbeitsblaetter"] = [{"server": a.medium.pfad_alt, "titel": a.titel,
                                     "quelle": a.quelle, "recht": a.recht}
                                    for a in d.arbeitsblaetter]
        ergebnis.append(e)
    return ergebnis


def gliederung(s: Session, k: Klasse, inhalte: Path, liste: list[dict], heute=None) -> dict:
    """Notebooks, topics and the order of the entries as the notebook page
    shows them (names, topics sorted by number or by hand, entries by page
    or date or by hand) – on top of what the headers say (notebooks without
    a row in the database keep „Heft n“)."""
    from heftpilot_server import themen
    from heftpilot_server.models import Heft
    g = fmt.gliederung_aus_koepfen(Path(inhalte).resolve(), liste)
    hefte = s.scalars(select(Heft).where(Heft.klasse_id == k.id)
                      .order_by(Heft.fach_id, Heft.nummer)).all()
    g["themen"] = {}
    for h in hefte:
        aus_db = {"nummer": h.nummer, "name": h.name, "ordnung": h.ordnung}
        liste_h = g["hefte"].setdefault(h.fach_id, [])
        for i, x in enumerate(liste_h):
            if x["nummer"] == h.nummer:
                liste_h[i] = aus_db
                break
        else:
            liste_h.append(aus_db)
        liste_h.sort(key=lambda x: x["nummer"])
        g["themen"].setdefault(h.fach_id, []).extend(
            {"id": f"t-{t.id}", "heft": h.nummer, "nummer": t.nummer, "name": t.name,
             "anzeige": themen.anzeige(t)} for t in themen.themen(s, h))
    dokumente = s.scalars(select(Dokument).where(
        Dokument.klasse_id == k.id, Dokument.status == "freigegeben")).all()
    gruppen: dict = {}
    for d in dokumente:
        tid = f"t-{d.thema_id}" if d.thema_id else None
        gruppen.setdefault((d.fach_id, d.heft or 1, tid), []).append(d)
    g["ort"] = {}
    for (_, _, tid), docs in gruppen.items():
        docs.sort(key=lambda d: (d.position is None, d.position or 0, d.heftseite or 0,
                                 d.datum.isoformat() if d.datum else "", d.schluessel))
        for i, d in enumerate(docs, 1):
            g["ort"][d.schluessel] = {"thema": tid, "reihenfolge": i}
    from heftpilot_server import hervorheben
    g["hervorgehoben"] = hervorheben.fuer_katalog(s, k, heute)
    # public contact for the app („Problem melden“ by mail), as in the imprint
    from heftpilot_server.config import einstellungen
    g["kontakt"] = einstellungen().kontakt_adresse()
    return g


def bauen(s: Session, ordner: str, inhalte: Path, ziel: Path, heute=None,
          mit_gliederung: bool = True) -> Path:
    """Packages of one class from the database into [ziel]; returns the
    folder (<ziel>/<schuljahr>/<klasse>/, as bauen.py writes it).
    mit_gliederung=False: the structure from the headers only, as bauen.py
    builds it from the Markdown (for `vergleichen`)."""
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None:
        raise LookupError(f"Klasse {ordner} nicht in der Datenbank")
    liste = eintraege(s, k, inhalte)
    if not liste:
        raise LookupError(f"Klasse {ordner} hat keine Dokumente")
    fmt.pakete_bauen(inhalte, liste, Path(ziel), fmt.Bericht(Path(inhalte)), heute,
                     gliederung(s, k, inhalte, liste, heute) if mit_gliederung else None)
    return Path(ziel) / k.schuljahr.replace("/", "-") / k.name


# ---------------------------------------------------------------- compare

# derived from the ZIP bytes, which carry file times: compared via the
# contents of the ZIPs instead; "stand" and "version" carry when the content
# last changed – from the database a version's date, from Markdown a commit's
NUR_AUS_ZIP = {"sha256", "groesse", "stand", "version"}
# the same date in the description of a list ("· Stand 13.10.2026")
_STAND = re.compile(rb"Stand \d{2}\.\d{2}\.\d{4}")


def _katalog(daten: dict) -> dict:
    # "kontakt" comes from the server's settings, not from the contents
    return {**{n: w for n, w in daten.items() if n != "kontakt"},
            "pakete": [{n: w for n, w in p.items() if n not in NUR_AUS_ZIP}
                       for p in daten.get("pakete", [])]}


def _zip_inhalt(pfad: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(pfad) as z:
        return {n: _STAND.sub(b"Stand", z.read(n)) for n in z.namelist()}


def vergleichen(a: Path, b: Path) -> list[str]:
    """Differences between two package folders (empty = the same). Files
    and their contents; ZIPs by their entries; katalog.json without the
    fields that only depend on the ZIP bytes."""
    a, b = Path(a), Path(b)
    unterschiede = []
    dateien_a = {p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file()}
    dateien_b = {p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file()}
    for n in sorted(dateien_a - dateien_b):
        unterschiede.append(f"nur in {a}: {n}")
    for n in sorted(dateien_b - dateien_a):
        unterschiede.append(f"nur in {b}: {n}")
    for n in sorted(dateien_a & dateien_b):
        pa, pb = a / n, b / n
        if n.endswith(".zip"):
            za, zb = _zip_inhalt(pa), _zip_inhalt(pb)
            if list(za) != list(zb):
                unterschiede.append(f"{n}: andere Einträge oder Reihenfolge "
                                    f"({list(za)} / {list(zb)})")
            for e in za.keys() & zb.keys():
                if za[e] != zb[e]:
                    unterschiede.append(f"{n}: {e} unterscheidet sich")
        elif PurePosixPath(n).name == "katalog.json":
            ka = _katalog(json.loads(pa.read_text(encoding="utf-8")))
            kb = _katalog(json.loads(pb.read_text(encoding="utf-8")))
            if ka != kb:
                unterschiede.append(f"{n} unterscheidet sich")
        elif pa.read_bytes() != pb.read_bytes():
            unterschiede.append(f"{n} unterscheidet sich")
    return unterschiede
