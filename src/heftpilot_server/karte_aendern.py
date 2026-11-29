"""Change one card of a draft by its id, without editing the Markdown
(27.11.2026, decided with Michael): what one notices while trying a draft out
in the app – a wrong answer, an unclear question, a poor gap, an odd choice –
goes in with a few fields. The id stays, so does the learning progress.

A card in the Markdown (heftpilot_format, section „## Karten“):

    - F: question
      id: card-id
      B: medien/bild.jpg "Quelle: …"     (media before the answer: front)
      A: answer, [gap] words
          more lines, indented
      T: …                               (media after the answer: back)
      X: wrong | wrong
    or R: right | right  (several right answers) instead of A:

Only F, A/R and X are rewritten; media and other lines stay where they were.
The format check runs when the draft is saved (entwuerfe.speichern).
"""
import re
from dataclasses import dataclass, field

import heftpilot_format as fmt
from heftpilot_format.parser import id_vorschlag

_KARTE = re.compile(r"^\s*- F:")
_UEBERSCHRIFT = re.compile(r"^## ")
_SCHLUESSEL = re.compile(r"^\s*(?:- )?([A-Z]{1,2}|id):(?:\s|$)")


class KarteFehler(Exception):
    """Shown as it is."""


@dataclass
class Karte:
    id: str
    frage: str
    schluessel: str = ""                    # as in the app: the id, else from the question
    antwort: str | None = None              # None: R: instead (several right answers)
    richtig: list[str] = field(default_factory=list)
    falsch: list[str] = field(default_factory=list)
    vorne: list[str] = field(default_factory=list)    # lines before the answer, as they are
    hinten: list[str] = field(default_factory=list)   # lines after it, as they are


def _bloecke(zeilen: list[str]) -> list[tuple[int, int]]:
    """(first, end) line of every card in the section „## Karten“."""
    erg, in_karten, anfang = [], False, None
    for i, z in enumerate(zeilen):
        if _UEBERSCHRIFT.match(z):
            if anfang is not None:
                erg.append((anfang, i))
                anfang = None
            in_karten = z[3:].strip().lower() == "karten"
            continue
        if in_karten and _KARTE.match(z):
            if anfang is not None:
                erg.append((anfang, i))
            anfang = i
    if anfang is not None:
        erg.append((anfang, len(zeilen)))
    return erg


def _liste(text: str) -> list[str]:
    return [x.strip() for x in text.split("|") if x.strip()]


def _lesen(block: list[str]) -> Karte:
    k = Karte(id="", frage=block[0].split("F:", 1)[1].strip())
    antwort_da, in_antwort = False, False
    for z in block[1:]:
        s = z.strip()
        m = _SCHLUESSEL.match(z)
        if in_antwort and s and not m:
            k.antwort += "\n" + s                     # a further line of the answer
            continue
        in_antwort = False
        if not s:
            continue
        if m and m.group(1) == "id":
            k.id = s[3:].strip()
        elif m and m.group(1) == "A":
            k.antwort, antwort_da, in_antwort = s[2:].strip(), True, True
        elif m and m.group(1) == "R":
            k.richtig, antwort_da = _liste(s[2:]), True
        elif m and m.group(1) == "X":
            k.falsch = _liste(s[2:])
        else:
            (k.hinten if antwort_da else k.vorne).append(z)
    k.schluessel = fmt.karte_schluessel(k.frage, k.id or None)
    return k


def liste(markdown: str) -> list[Karte]:
    """Every card of [markdown] in order (id empty where there is none)."""
    zeilen = markdown.splitlines()
    return [_lesen(zeilen[a:b]) for a, b in _bloecke(zeilen)]


def karten(markdown: str) -> dict[str, Karte]:
    """The cards of [markdown] by their id (cards without id are left out)."""
    zeilen = markdown.splitlines()
    erg = {}
    for a, b in _bloecke(zeilen):
        k = _lesen([z for z in zeilen[a:b]])
        if k.id:
            erg[k.id] = k
    return erg


_YOUTUBE = re.compile(r"(?:youtu\.be/|[?&]v=|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})")
_VIDEO_ZEILE = re.compile(r"^\s*V:\s*youtube:")


def video_id(text: str) -> str:
    """The YouTube id from a link (watch?v=, youtu.be/, shorts/, embed/) or
    the bare 11 characters; KarteFehler otherwise."""
    text = text.strip()
    if fmt.YOUTUBE_ID.match(text):
        return text
    m = _YOUTUBE.search(text)
    if m and re.match(r"^https?://([a-z0-9-]+\.)*(youtube\.com|youtu\.be|youtube-nocookie\.com)/",
                      text):
        return m.group(1)
    raise KarteFehler("Video: nur ein YouTube-Link oder die 11 Zeichen der Video-ID.")


def video(k: Karte) -> str | None:
    """The YouTube id on the card (front or back), if there is one."""
    for z in k.vorne + k.hinten:
        if _VIDEO_ZEILE.match(z):
            ziel = z.split("youtube:", 1)[1].split()
            return ziel[0] if ziel else None
    return None


def _video_setzen(k: Karte, text: str) -> None:
    """The card's YouTube video replaced by [text] (empty: taken out); on the
    front, as the app shows it before the question is answered."""
    k.vorne = [z for z in k.vorne if not _VIDEO_ZEILE.match(z)]
    k.hinten = [z for z in k.hinten if not _VIDEO_ZEILE.match(z)]
    if text.strip():
        k.vorne.append(f'  V: youtube:{video_id(text)} "Quelle: YouTube"')


_ZEILE_MIT_SCHLUESSEL = re.compile(r"^(- F:|[A-Z]{1,2}:|id:)")


def _antwort_pruefen(antwort: str) -> None:
    """A further line of the answer must not look like a line of its own
    (X: …, - F: …) – the parser would read it as one (28.11.2026)."""
    for z in antwort.splitlines()[1:]:
        if _ZEILE_MIT_SCHLUESSEL.match(z.strip()):
            raise KarteFehler(f"Eine Zeile der Antwort darf nicht mit „{z.strip()[:6]}“ "
                              "beginnen – das liest Heftpilot als eigene Zeile der Karte.")


def _antworten(werte: list[str], name: str) -> list[str]:
    """Right or wrong answers without blanks; | is the separator, so not in one."""
    erg = [x for x in (w.strip() for w in werte) if x]
    if any("|" in x for x in erg):
        raise KarteFehler(f"{name}: das Zeichen | trennt die Antworten – bitte je Antwort "
                          "ein eigenes Feld.")
    return erg


def _schreiben(k: Karte) -> list[str]:
    zeilen = [f"- F: {k.frage}", f"  id: {k.id}", *k.vorne]
    if k.richtig and k.antwort is None:
        zeilen.append("  R: " + " | ".join(k.richtig))
    else:
        teile = [t.strip() for t in (k.antwort or "").splitlines() if t.strip()]
        zeilen.append("  A: " + (teile[0] if teile else ""))
        zeilen += ["      " + t for t in teile[1:]]
    zeilen += k.hinten
    if k.falsch:
        zeilen.append("  X: " + " | ".join(k.falsch))
    return zeilen


def aendern(markdown: str, karten_id: str, frage: str | None = None,
            antwort: str | None = None, falsch: list[str] | None = None,
            richtig: list[str] | None = None, loeschen: bool = False,
            video: str | None = None) -> str:
    """[markdown] with the card [karten_id] changed (None: stays) or, with
    [loeschen], taken out. [video]: YouTube link or id, empty takes it out."""
    zeilen = markdown.splitlines()
    vergeben = {x.id for x in liste(markdown) if x.id}
    for a, b in _bloecke(zeilen):
        k = _lesen(zeilen[a:b])
        if karten_id not in (k.id, k.schluessel) or not karten_id:
            continue
        if not k.id:
            # a card without id (its key came from the question): it gets one now,
            # so it keeps its name when the question changes
            k.id = id_vorschlag(k.frage, vergeben)
        # blank lines at the end of the block stay between the cards
        ende = b
        while ende > a + 1 and not zeilen[ende - 1].strip():
            ende -= 1
        if loeschen:
            neu = []
        else:
            if frage is not None:
                if not frage.strip() or "\n" in frage.strip():
                    raise KarteFehler("Die Frage braucht eine Zeile Text.")
                k.frage = frage.strip()
            if richtig is not None and k.antwort is None:
                k.richtig = _antworten(richtig, "Richtig")
                if not k.richtig:
                    raise KarteFehler("Mindestens eine richtige Antwort angeben.")
            elif antwort is not None:
                if not antwort.strip():
                    raise KarteFehler("Die Antwort fehlt.")
                _antwort_pruefen(antwort.strip())
                k.antwort = antwort.strip()
            if falsch is not None:
                k.falsch = _antworten(falsch, "Falsch")
            if video is not None:
                _video_setzen(k, video)
            neu = _schreiben(k)
        zeilen[a:ende] = neu
        text = "\n".join(zeilen)
        return text + "\n" if markdown.endswith("\n") else text
    raise KarteFehler("Diese Karte gibt es im Entwurf nicht (mehr).")


def anfuegen(markdown: str, frage: str | None, antwort: str | None = None,
             richtig: list[str] | None = None,
             falsch: list[str] | None = None, video: str | None = None) -> tuple[str, str]:
    """[markdown] with a new card at the end of „## Karten“ (the section is
    added at the end if there is none) and its new id (27.11.2026, from the
    app's trial area). [richtig] (several right answers) instead of [antwort];
    [video]: YouTube link or id."""
    frage = (frage or "").strip()
    if not frage or "\n" in frage:
        raise KarteFehler("Die Frage braucht eine Zeile Text.")
    richtig = _antworten(richtig or [], "Richtig")
    antwort = (antwort or "").strip()
    if not richtig and not antwort:
        raise KarteFehler("Die Antwort fehlt.")
    _antwort_pruefen(antwort)
    vergeben = {x.id for x in liste(markdown) if x.id}
    k = Karte(id=id_vorschlag(frage, vergeben), frage=frage,
              antwort=None if richtig else antwort, richtig=richtig,
              falsch=_antworten(falsch or [], "Falsch"))
    if video:
        _video_setzen(k, video)
    neu = _schreiben(k)
    zeilen = markdown.splitlines()
    anfang = next((i for i, z in enumerate(zeilen)
                   if _UEBERSCHRIFT.match(z) and z[3:].strip().lower() == "karten"), None)
    if anfang is None:
        while zeilen and not zeilen[-1].strip():
            zeilen.pop()
        zeilen += ["", "## Karten", "", *neu]
    else:
        ende = next((i for i in range(anfang + 1, len(zeilen)) if _UEBERSCHRIFT.match(zeilen[i])),
                    len(zeilen))
        while ende > anfang + 1 and not zeilen[ende - 1].strip():
            ende -= 1
        # the cards of the draft are written with or without a blank line between: keep it
        bloecke = [b for b in _bloecke(zeilen) if anfang < b[0] < ende]
        leer = bool(bloecke) and any(not zeilen[b - 1].strip() for _, b in bloecke[:-1])
        zeilen[ende:ende] = ([""] if leer or not bloecke else []) + neu
    return "\n".join(zeilen) + "\n", k.id
