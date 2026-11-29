"""Explanation videos per lasting class (plan-fachkanaele, decided 21.10.2026).

Per subject the class names YouTube channels in order: the main channel the
children know, then fallbacks for topics the main one has not. A video comes
into the list of the class when an entry with it is approved – the approval
by a second moderator is the check. The AI asks for channels and list first
(MCP `videos`, prompt in the editor); a draft with a video outside the list
or from another channel gets a hint, never an error.

What YouTube says about a video (title, channel, whether it exists and may be
embedded) comes from oEmbed – no key, no cookies, only the video id leaves
the server – and is kept in `youtube_info`, so each video is asked once.
No channel names in the public repos: they live in the database of a class.
"""
import json
import logging
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server.models import (Dokument, Fach, Fachkanal, Klasse, Video,
                                     YoutubeInfo)

log = logging.getLogger(__name__)

MAX_KANAELE = 5
OEMBED = "https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v="
ZEITLIMIT = 3                      # seconds; a check must not hang on YouTube
GUELTIG = timedelta(days=30)       # titles change rarely; a missing video is asked again
_V = re.compile(r'^\s*V:\s*youtube:([A-Za-z0-9_-]{11})\s+"Quelle:\s*([^"]*)"')


class VideoFehler(Exception):
    """Shown as it is."""


def _jetzt() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- channels

def kanaele(s: Session, k: Klasse, fach: str) -> list[str]:
    """Channels of [fach] in the class, main channel first."""
    return list(s.scalars(select(Fachkanal.kanal).where(
        Fachkanal.gruppe_id == k.gruppe_id, Fachkanal.fach_id == fach).order_by(Fachkanal.rang)))


def alle_kanaele(s: Session, k: Klasse) -> dict[str, list[str]]:
    ergebnis: dict[str, list[str]] = {}
    for x in s.scalars(select(Fachkanal).where(Fachkanal.gruppe_id == k.gruppe_id)
                       .order_by(Fachkanal.fach_id, Fachkanal.rang)):
        ergebnis.setdefault(x.fach_id, []).append(x.kanal)
    return ergebnis


def kanaele_setzen(s: Session, k: Klasse, fach: str, liste: list[str]) -> list[str]:
    """Replace the channels of [fach] by [liste] (in order; empty: none)."""
    _fach(s, fach)
    neu: list[str] = []
    for x in liste:
        x = " ".join(str(x).split())
        if x and x.casefold() not in {n.casefold() for n in neu}:
            if len(x) > 100:
                raise VideoFehler(f"Kanalname zu lang: {x[:40]}…")
            neu.append(x)
    if len(neu) > MAX_KANAELE:
        raise VideoFehler(f"Höchstens {MAX_KANAELE} Kanäle je Fach.")
    s.execute(delete(Fachkanal).where(Fachkanal.gruppe_id == k.gruppe_id,
                                      Fachkanal.fach_id == fach))
    for rang, kanal in enumerate(neu, 1):
        s.add(Fachkanal(gruppe_id=k.gruppe_id, fach_id=fach, rang=rang, kanal=kanal))
    s.flush()
    return neu


def _fach(s: Session, fach: str) -> Fach:
    """A subject of the format; its row is made when first needed (as the
    import and the scan archive do)."""
    f = s.get(Fach, fach)
    if f is None:
        if fach not in dict(fmt.FAECHER):
            raise VideoFehler(f"Fach „{fach}“ gibt es nicht.")
        f = Fach(id=fach, name=fmt.fachname(fach))
        s.add(f)
        s.flush()
    return f


def _gleich(a: str | None, b: str | None) -> bool:
    return " ".join((a or "").split()).casefold() == " ".join((b or "").split()).casefold()


# ------------------------------------------------------------------ list

def liste(s: Session, k: Klasse, fach: str | None = None, suche: str | None = None,
          ) -> list[Video]:
    """Videos of the class (one subject), by topic; [suche]: words that
    must all be in topic, title or channel."""
    abfrage = select(Video).where(Video.gruppe_id == k.gruppe_id)
    if fach:
        abfrage = abfrage.where(Video.fach_id == fach)
    videos = s.scalars(abfrage.order_by(Video.fach_id, Video.thema, Video.titel)).all()
    woerter = (suche or "").casefold().split()
    return [v for v in videos
            if all(w in f"{v.thema} {v.titel} {v.kanal}".casefold() for w in woerter)]


def entfernen(s: Session, k: Klasse, youtube_id: str) -> Video:
    v = s.scalar(select(Video).where(Video.gruppe_id == k.gruppe_id,
                                     Video.youtube_id == youtube_id))
    if v is None:
        raise VideoFehler("Dieses Video steht nicht in der Liste der Klasse.")
    s.delete(v)
    s.flush()
    return v


def im_text(markdown: str) -> list[tuple[str, str]]:
    """(video id, source) of the YouTube lines of an entry, in order."""
    return [(m.group(1), m.group(2).strip()) for z in markdown.splitlines()
            if (m := _V.match(z))]


def aus_quelle(quelle: str) -> tuple[str, str]:
    """'YouTube, Kanal, Titel' -> ('Kanal', 'Titel') – as the rule writes it."""
    teile = [t.strip() for t in quelle.split(",", 2)]
    if teile and teile[0].casefold() == "youtube":
        teile = teile[1:]
    return (teile[0] if teile else ""), (teile[1] if len(teile) > 1 else "")


def aufnehmen(s: Session, k: Klasse, fach: str, markdown: str, thema: str,
              person_id=None, wann: datetime | None = None, abfragen: bool = True) -> list[Video]:
    """The videos of an approved entry into the list of the class (those
    already in stay as they are). Title and channel as YouTube names them,
    else from the source line."""
    neu = []
    for vid, quelle in im_text(markdown):
        _fach(s, fach)
        if s.scalar(select(Video.id).where(Video.gruppe_id == k.gruppe_id,
                                           Video.youtube_id == vid)):
            continue
        kanal, titel = aus_quelle(quelle)
        i = info(s, vid) if abfragen else None
        if i is not None and i.stand == "ok":
            kanal, titel = i.kanal or kanal, i.titel or titel
        v = Video(gruppe_id=k.gruppe_id, fach_id=fach, youtube_id=vid, titel=titel or vid,
                  kanal=kanal or "?", thema=thema, jahrgang=k.jahrgang,
                  geprueft_von=person_id, geprueft_am=wann or _jetzt())
        s.add(v)
        s.flush()
        neu.append(v)
    return neu


def aus_freigabe(s: Session, k: Klasse, markdown: str, person_id) -> list[Video]:
    kopf, rumpf = fmt.kopf_lesen(markdown)
    kopf = kopf or {}
    if not kopf.get("fach"):
        return []
    return aufnehmen(s, k, kopf["fach"], rumpf or "", str(kopf.get("titel") or ""), person_id)


def uebernehmen(s: Session, k: Klasse, abfragen: bool = True) -> list[Video]:
    """Once, for a class that had videos before the list existed: the videos
    of all its approved entries (all school years of the lasting class)."""
    neu = []
    jahre = s.scalars(select(Klasse.id).where(Klasse.gruppe_id == k.gruppe_id)).all()
    for d in s.scalars(select(Dokument).where(Dokument.klasse_id.in_(jahre),
                                              Dokument.status == "freigegeben")
                       .order_by(Dokument.datum)):
        neu += aufnehmen(s, k, d.fach_id, d.rumpf_markdown or "", d.titel, d.geprueft_von,
                         d.geprueft_am, abfragen)
    return neu


# --------------------------------------------------------------- YouTube

def _abrufen(youtube_id: str) -> tuple[str, str | None, str | None] | None:
    """oEmbed for one video: ('ok', title, channel), ('fehlt'|'gesperrt',
    None, None), or None if YouTube cannot be reached."""
    anfrage = urllib.request.Request(OEMBED + youtube_id,
                                     headers={"User-Agent": "Heftpilot (Videoprüfung)"})
    try:
        with urllib.request.urlopen(anfrage, timeout=ZEITLIMIT) as antwort:
            daten = json.loads(antwort.read(65536).decode("utf-8"))
        return "ok", str(daten.get("title") or ""), str(daten.get("author_name") or "")
    except urllib.error.HTTPError as f:
        if f.code in (400, 404):
            return "fehlt", None, None
        if f.code in (401, 403):
            return "gesperrt", None, None
        log.warning("oEmbed %s: HTTP %s", youtube_id, f.code)
    except (OSError, ValueError) as f:
        log.warning("oEmbed %s nicht erreichbar: %s", youtube_id, f)
    return None


def info(s: Session, youtube_id: str) -> YoutubeInfo | None:
    """What YouTube says about [youtube_id], from the store if fresh; None
    if never known and YouTube cannot be reached."""
    x = s.get(YoutubeInfo, youtube_id)
    if x is not None and x.stand == "ok" and _jetzt() - _utc(x.abgefragt) < GUELTIG:
        return x
    antwort = _abrufen(youtube_id)
    if antwort is None:
        return x
    if x is None:
        x = YoutubeInfo(youtube_id=youtube_id)
        s.add(x)
    x.stand, x.titel, x.kanal, x.abgefragt = *antwort, _jetzt()
    s.flush()
    return x


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def hinweise(s: Session, k: Klasse, markdown: str) -> list[str]:
    """Hints for the videos of a draft (never errors): no such video, no
    embedding, title or channel different from YouTube, not one of the
    channels of the subject, new for the class (to watch before approving)."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    fach = (kopf or {}).get("fach", "")
    eigene = kanaele(s, k, fach) if fach else []
    ergebnis = []
    for vid, quelle in im_text(rumpf or ""):
        kanal, titel = aus_quelle(quelle)
        i = info(s, vid)
        if i is not None and i.stand == "fehlt":
            ergebnis.append(f"HINWEIS Video youtube:{vid} gibt es auf YouTube nicht – die ID "
                            "aus einem echten Link nehmen, nie raten.")
            continue
        if i is not None and i.stand == "gesperrt":
            ergebnis.append(f"HINWEIS Video youtube:{vid} lässt sich nicht einbetten und spielt "
                            "in der App nicht – ein anderes Video nehmen.")
            continue
        if i is None:
            ergebnis.append(f"HINWEIS Video youtube:{vid}: YouTube gerade nicht erreichbar, "
                            "Titel und Kanal nicht geprüft.")
        else:
            if not _gleich(kanal, i.kanal):
                ergebnis.append(f"HINWEIS Video youtube:{vid}: Kanal laut YouTube „{i.kanal}“ "
                                f"(in der Quelle „{kanal}“).")
                kanal = i.kanal or kanal
            if not titel or " ".join(titel.split()).casefold() not in \
                    " ".join((i.titel or "").split()).casefold():
                ergebnis.append(f"HINWEIS Video youtube:{vid}: Titel laut YouTube „{i.titel}“ "
                                "– genau so in die Quelle übernehmen.")
        if eigene and not any(_gleich(kanal, e) for e in eigene):
            ergebnis.append(f"HINWEIS Video youtube:{vid} ist von „{kanal}“ – festgelegt für "
                            f"{fmt.fachname(fach)}: {', '.join(eigene)}. Nur nehmen, wenn "
                            "keiner dieser Kanäle das Thema hat.")
        if not s.scalar(select(Video.id).where(Video.gruppe_id == k.gruppe_id,
                                               Video.youtube_id == vid)):
            ergebnis.append(f"HINWEIS Video youtube:{vid} ist neu für die Klasse – vor der "
                            "Freigabe ansehen (auf der Seite des Entwurfs aufklappen); mit der "
                            "Freigabe kommt es in die Videoliste.")
    return ergebnis


def fuer_prompt(s: Session, k: Klasse, fach: str, titel: str = "", hoechstens: int = 15
                ) -> str:
    """Channels and the videos of the list that fit [titel] (else the
    newest), as lines for the prompt of the editor; empty without both."""
    eigene = kanaele(s, k, fach)
    alle = liste(s, k, fach)
    woerter = [w for w in re.findall(r"\w{4,}", titel.casefold())]
    passend = [v for v in alle if any(w in f"{v.thema} {v.titel}".casefold() for w in woerter)]
    auswahl = (passend or sorted(alle, key=lambda v: v.geprueft_am, reverse=True))[:hoechstens]
    if not eigene and not auswahl:
        return ""
    zeilen = []
    if eigene:
        zeilen.append("Kanäle dieser Klasse für das Fach, in dieser Reihenfolge (den ersten "
                      "nehmen, der das Thema hat; hat es keiner, kein Video): "
                      + "; ".join(eigene) + ".")
    if auswahl:
        zeilen.append("Videos, die in dieser Klasse schon geprüft sind – passt eins, genau "
                      "so übernehmen:")
        zeilen += [f'  V: youtube:{v.youtube_id} "Quelle: YouTube, {v.kanal}, {v.titel}" '
                   f"(Thema: {v.thema})" for v in auswahl]
    return "\n".join(zeilen)
