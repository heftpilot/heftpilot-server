"""Deletion list (Löschkonzept, Datenschutz-Paket): whatever a person or
the retention deletes is noted with its id in a file next to the database,
not in it. If a database backup has to be played back, the dump is from
the night before – accounts, members, devices, scans and drafts deleted
since then would be back. `heftpilot loeschliste anwenden --seit <time of
the dump>` deletes them again (RECOVERY.md, Abschnitt Heftpilot).

Only ids and the time, nothing personal. Written after the commit (never
for something that was rolled back), one JSON line per deletion; entries
older than the backups (31 days, plus a margin) go with `fristen`.
The file is on the Pi itself: it helps when the database must go back
(failed migration, broken data), not when the whole disk is lost.
"""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from heftpilot_server.config import einstellungen

log = logging.getLogger(__name__)

AUFBEWAHREN = timedelta(days=40)
ARTEN = ("person", "mitglied", "app_zugang", "original", "entwurf", "dokument", "medium")


def _datei() -> Path | None:
    return einstellungen().loeschliste


def merken(s: Session, art: str, id_: uuid.UUID, **dazu) -> None:
    """Note a deletion in this session; written when it is committed."""
    if art not in ARTEN:
        raise ValueError(art)
    if s.info.get("loeschliste_aus") or _datei() is None:
        return
    s.info.setdefault("loeschliste", []).append(
        {"art": art, "id": str(id_), **{k: str(v) for k, v in dazu.items()}})


@event.listens_for(Session, "after_commit")
def _schreiben(s: Session) -> None:
    eintraege, datei = s.info.pop("loeschliste", None), _datei()
    if not eintraege or datei is None:
        return
    zeit = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        with open(datei, "a", encoding="utf-8") as f:
            for e in eintraege:
                f.write(json.dumps({"zeit": zeit, **e}) + "\n")
    except OSError as f:
        # the deletion itself happened; only the replay after a restore lacks it
        log.error("Löschliste %s nicht geschrieben: %s", datei, f)


@event.listens_for(Session, "after_rollback")
def _verwerfen(s: Session) -> None:
    s.info.pop("loeschliste", None)


def lesen(seit: datetime | None = None) -> list[dict]:
    datei = _datei()
    if datei is None or not datei.exists():
        return []
    eintraege = []
    for zeile in datei.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(zeile)
            e["zeit"] = datetime.fromisoformat(e["zeit"])
        except (ValueError, KeyError, TypeError):
            continue
        if seit is None or e["zeit"] >= seit:
            eintraege.append(e)
    return eintraege


def aufraeumen(jetzt: datetime | None = None) -> int:
    """Entries older than the backups go (from `fristen`); returns how many."""
    datei = _datei()
    if datei is None or not datei.exists():
        return 0
    grenze = (jetzt or datetime.now(timezone.utc)) - AUFBEWAHREN
    alle = lesen()
    bleiben = [e for e in alle if e["zeit"] >= grenze]
    if len(bleiben) == len(alle):
        return 0
    neu = datei.with_suffix(".tmp")
    neu.write_text("".join(json.dumps({**e, "zeit": e["zeit"].isoformat(timespec="seconds")})
                           + "\n" for e in bleiben), encoding="utf-8")
    neu.replace(datei)
    return len(alle) - len(bleiben)


def anwenden(s: Session, wurzel: Path, seit: datetime) -> list[str]:
    """Delete again what was deleted since [seit] (the time of the dump that
    was played back); commits. Returns one line per deletion done."""
    from heftpilot_server import konten, mitglieder, scans
    from heftpilot_server.models import (Ablagemedium, AppZugang, Dokument, Entwurf, Klasse,
                                         Original, Person)
    s.info["loeschliste_aus"] = True            # replaying writes nothing new
    getan = []
    try:
        for e in lesen(seit):
            try:
                i = uuid.UUID(e["id"])
            except (ValueError, KeyError):
                continue
            art = e.get("art")
            if art == "person" and (p := s.get(Person, i)) is not None:
                konten.konto_entfernen(s, p)
            elif art == "mitglied" and (p := s.get(Person, i)) is not None:
                k = s.scalar(select(Klasse).where(Klasse.gruppe_id == uuid.UUID(e["gruppe"]))
                             .limit(1))
                if k is None:
                    continue
                mitglieder.rollen_nehmen(s, p, k)
            elif art == "app_zugang" and (z := s.get(AppZugang, i)) is not None:
                s.delete(z)
            elif art == "original" and (o := s.get(Original, i)) is not None:
                scans.original_weg(s, Path(wurzel), o)
            elif art == "entwurf" and (x := s.get(Entwurf, i)) is not None:
                s.delete(x)
            elif art == "dokument" and (x := s.get(Dokument, i)) is not None:
                s.delete(x)
            elif art == "medium" and (x := s.get(Ablagemedium, i)) is not None:
                s.delete(x)            # the file goes with the next store clean-up
            else:
                continue
            s.flush()
            getan.append(f"{e['zeit']:%d.%m.%Y %H:%M}  {art}  {i}")
        s.commit()
    finally:
        s.info.pop("loeschliste_aus", None)
    return getan
