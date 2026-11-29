"""Duplicates in a class (step 7 of entwurf-themen.md, decided 15.10.2026):
the same page scanned twice, the same word on several vocabulary pages, the
same question in several entries, entries that say nearly the same.

Only suggestions with a reason – a person decides. Corrections go through
normal drafts; deleting scans or entries happens in the browser
(wastebasket). Used by the MCP tool `dopplungen` and the page „Dopplungen“.
"""
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_format.parser import normalisieren
from heftpilot_server import seiten
from heftpilot_server.models import Dokument, Klasse, Original, ScanSeite

# entries count as nearly the same from this share of common words
AEHNLICH_AB = 0.6
# vocabulary pages: worth a look from this many common words
WOERTER_AB = 3
WORT = re.compile(r"[a-zäöüß0-9]{4,}")


@dataclass
class Dopplung:
    art: str                       # scan | vokabel | karte | eintrag
    titel: str                     # what is doubled, short
    begruendung: str
    vorschlag: str
    eintraege: list = field(default_factory=list)      # Dokument
    fotos: list = field(default_factory=list)          # ScanSeite

    def als_dict(self) -> dict:
        return {"art": self.art, "titel": self.titel, "begruendung": self.begruendung,
                "vorschlag": self.vorschlag,
                **({"eintraege": [f"{d.schluessel}.md" for d in self.eintraege]}
                   if self.eintraege else {}),
                **({"fotos": [{"scan_id": str(x.original_id), "seite": x.nr,
                               "heft": f"{x.original.heft.fach.name} – {x.original.heft.name}"
                               if x.original.heft else None,
                               "im_heft": seiten.stelle_teil_text(x)} for x in self.fotos]}
                   if self.fotos else {})}


def _name(d: Dokument) -> str:
    if d.heftseite:
        ort = f"S. {d.heftseite}" + (f" (Heft {d.heft})" if (d.heft or 1) > 1 else "")
    elif d.datum:
        ort = d.datum.strftime("%d.%m.")
    else:
        ort = ""
    return f"„{d.titel}“" + (f" ({ort})" if ort else "")


def scans_doppelt(s: Session, k: Klasse, fach: str | None = None) -> list[Dopplung]:
    """Pages that look the same (same fingerprint) – also across notebooks;
    locked scans are left out."""
    abfrage = (select(ScanSeite).join(Original)
               .where(Original.klasse_id == k.id, Original.gesperrt.is_(False))
               .order_by(Original.hochgeladen, ScanSeite.nr))
    if fach:
        abfrage = abfrage.where(Original.fach_id == fach)
    alle = s.scalars(abfrage).all()
    gruppen: list[list[ScanSeite]] = []
    for x in alle:
        for g in gruppen:
            if seiten.vergleich(x.hash, x.streifen, g[0])[0]:
                g.append(x)
                break
        else:
            gruppen.append([x])
    ergebnis = []
    for g in gruppen:
        if len(g) < 2:
            continue
        hefte = {x.original.heft_id for x in g}
        stellen = {seiten.stelle_text(x.heftstelle) for x in g}
        ergebnis.append(Dopplung(
            "scan", f"{len(g)} gleiche Fotos",
            "Die Bilder sind fast gleich (Fingerabdruck)"
            + (" – in verschiedenen Heften" if len(hefte) > 1 else "")
            + (f", zugeordnet: {', '.join(sorted(stellen))}" if len(stellen) > 1 else "") + ".",
            "Das ältere bzw. falsch zugeordnete Foto auf der Seite des Scans löschen oder "
            "sperren – die Abschrift bleibt.", fotos=g))
    return ergebnis


def _dokumente(s: Session, k: Klasse, fach: str | None) -> list[Dokument]:
    abfrage = select(Dokument).where(Dokument.klasse_id == k.id,
                                     Dokument.status == "freigegeben")
    if fach:
        abfrage = abfrage.where(Dokument.fach_id == fach)
    return s.scalars(abfrage.order_by(Dokument.schluessel)).all()


def vokabeln_doppelt(dokumente: list[Dokument]) -> list[Dopplung]:
    """The same word with the same meaning on several pages; pages with
    several such words come as one suggestion."""
    wo: dict[tuple, list[Dokument]] = {}
    for d in dokumente:
        for v in d.vokabeln:
            schluessel = (d.fach_id, normalisieren(v.fremd), normalisieren(v.deutsch))
            if d not in wo.setdefault(schluessel, []):
                wo[schluessel].append(d)
    paare: dict[tuple, list[str]] = {}
    for (_, fremd, deutsch), liste in wo.items():
        if len(liste) > 1:
            paare.setdefault(tuple(liste), []).append(f"{fremd} = {deutsch}")
    ergebnis = []
    for liste, woerter in paare.items():
        # words from a worksheet that are in the vocabulary book too go there
        blatt = next((d for d in liste if d.quelle_art == "arbeitsblatt"), None)
        if blatt is not None:
            vorschlag = (f"In {_name(blatt)} (Arbeitsblatt) streichen – die Wörter stehen "
                         "schon im Heft.")
        elif len(woerter) >= WOERTER_AB:
            vorschlag = ("Prüfen, ob die Seiten dasselbe zeigen (dieselbe Seite zweimal "
                         "abgeschrieben?) – sonst die Wörter in einer Liste streichen.")
        else:
            vorschlag = ("Prüfen, ob das Wort zweimal geübt werden soll – sonst in einer "
                         "Liste streichen.")
        ergebnis.append(Dopplung(
            "vokabel", f"{len(woerter)} gleiche Vokabel{'n' if len(woerter) != 1 else ''}",
            f"{' und '.join(_name(d) for d in liste)} haben {len(woerter)} gleiche "
            f"Wörter: {', '.join(woerter[:12])}{' …' if len(woerter) > 12 else ''}.",
            vorschlag, eintraege=list(liste)))
    return sorted(ergebnis, key=lambda x: -int(x.titel.split()[0]))     # most words first


def karten_doppelt(dokumente: list[Dokument]) -> list[Dopplung]:
    """The same question on cards of several entries of a subject."""
    wo: dict[tuple, list[Dokument]] = {}
    fragen: dict[tuple, str] = {}
    for d in dokumente:
        for c in d.karten:
            if c.typ == "vokabel":
                continue
            schluessel = (d.fach_id, normalisieren(c.frage))
            fragen.setdefault(schluessel, c.frage)
            if d not in wo.setdefault(schluessel, []):
                wo[schluessel].append(d)
    return [Dopplung("karte", f"Frage „{fragen[sch]}“",
                     f"Dieselbe Frage steht in {' und '.join(_name(d) for d in liste)}.",
                     "In einem der Einträge streichen oder umformulieren (dann bleibt der "
                     "Lernstand der anderen Karte erhalten).", eintraege=liste)
            for sch, liste in wo.items() if len(liste) > 1]


def _woerter(d: Dokument) -> set[str]:
    text = normalisieren(d.rumpf_markdown)
    return set(WORT.findall(text)) | {normalisieren(v.fremd) for v in d.vokabeln}


def eintraege_aehnlich(dokumente: list[Dokument], schon: set) -> list[Dopplung]:
    """Entries of a subject that say nearly the same (share of common words);
    pairs already named for words or cards are left out."""
    ergebnis = []
    woerter = {d.id: _woerter(d) for d in dokumente}
    for i, a in enumerate(dokumente):
        for b in dokumente[i + 1:]:
            if a.fach_id != b.fach_id or frozenset((a.id, b.id)) in schon:
                continue
            wa, wb = woerter[a.id], woerter[b.id]
            if len(wa) < 8 or len(wb) < 8:
                continue
            anteil = len(wa & wb) / min(len(wa), len(wb))
            if anteil >= AEHNLICH_AB:
                ergebnis.append(Dopplung(
                    "eintrag", f"{_name(a)} und {_name(b)}",
                    f"{round(anteil * 100)} % der Wörter des kürzeren Eintrags stehen auch im "
                    "anderen.",
                    "Beide lesen: Ist es derselbe Stoff (z. B. Tafelbild und Hefteintrag), den "
                    "Inhalt in einem Eintrag zusammenführen (Entwurf) und den anderen in den "
                    "Papierkorb legen.", eintraege=[a, b]))
    return ergebnis


def finden(s: Session, k: Klasse, fach: str | None = None) -> list[Dopplung]:
    """All suggestions for [k] (optionally one subject): scans, words,
    cards, then similar entries."""
    dokumente = _dokumente(s, k, fach)
    ergebnis = scans_doppelt(s, k, fach)
    inhalte = vokabeln_doppelt(dokumente) + karten_doppelt(dokumente)
    schon = {frozenset(d.id for d in x.eintraege) for x in inhalte if len(x.eintraege) == 2}
    return ergebnis + inhalte + eintraege_aehnlich(dokumente, schon)
