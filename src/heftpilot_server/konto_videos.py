"""Explanation videos of a class (videos.py): moderators set the channels
per subject and look after the list that grows with each approval."""
import re
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import heftdienst, medien, scans, videos
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _gepruefter, _seite, _zur, person_voll
from heftpilot_server.models import Ablagemedium, Dokument, Fach, Klasse

router = APIRouter(prefix="/konto/videos")


def _klasse(s: Session, person_id: uuid.UUID, ordner: str) -> Klasse:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None or not scans.ist_moderator(s, person_id, k.id):
        raise HTTPException(403, "Die Videos der Klasse verwalten Moderatoren.")
    return k


def _faecher(s: Session, k: Klasse) -> list[Fach]:
    """Subjects of the class: with a notebook, with entries, with channels
    or videos."""
    ids = set(heftdienst.vorschlag(s, k)) | set(videos.alle_kanaele(s, k))
    ids |= set(s.scalars(select(Dokument.fach_id).where(Dokument.klasse_id == k.id)))
    ids |= {v.fach_id for v in videos.liste(s, k)}
    ids |= {m.fach_id for m in medien.liste(s, k)}
    return sorted((f for f in (s.get(Fach, x) for x in ids) if f), key=lambda f: f.name)


def _ansicht(request: Request, s: Session, p, k: Klasse, meldungen=None, status: int = 200,
             offen: str = "", nur_ungenutzt: bool = False):
    """Each subject folded (the one just changed open); [nur_ungenutzt]: only
    the media no entry uses, of all subjects, to clear them up."""
    faecher = []
    for f in _faecher(s, k):
        # the media store: pictures, sounds, videos of the cards (medien.py)
        alle = [(m, medien.in_gebrauch(s, k, m)) for m in medien.liste(s, k, f.id)]
        ungenutzt = [x for x in alle if not x[1]]
        if nur_ungenutzt and not ungenutzt:
            continue
        faecher.append({"fach": f, "kanaele": videos.kanaele(s, k, f.id),
                        "videos": videos.liste(s, k, f.id),
                        "medien": ungenutzt if nur_ungenutzt else alle,
                        "anzahl_medien": len(alle), "ungenutzt": len(ungenutzt)})
    # with a subject open the message stands there, where the page scrolls to
    vor_ort = list(meldungen or []) if offen else []
    return _seite(request, "konto_videos.html", status, klasse=k, faecher=faecher,
                  max_kanaele=videos.MAX_KANAELE, meldungen=[] if offen else meldungen or [],
                  vor_ort=vor_ort, offen=offen,
                  nur_ungenutzt=nur_ungenutzt,
                  alle_ungenutzt=sum(x["ungenutzt"] for x in faecher) if nur_ungenutzt else
                  sum(1 for m in medien.liste(s, k) if not medien.in_gebrauch(s, k, m)),
                  angemeldet_als=p.anzeigename)


@router.get("/")
def ansehen(request: Request, klasse: str, fach: str = "", nur: str = "", ok: str = "",
            s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    # after a change (redirect): its message, the subject open
    return _ansicht(request, s, p, _klasse(s, p.id, klasse), [("ok", ok[:300])] if ok else None,
                    offen=fach, nur_ungenutzt=nur == "ungenutzt")


@router.post("/")
async def aendern(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    fach = str(formular.get("fach", ""))
    nur = "ungenutzt" if formular.get("nur") == "ungenutzt" else ""
    # where the page goes on after the change: the next card or the section
    anker = re.sub(r"[^a-z0-9-]", "", str(formular.get("anker", "")))
    try:
        if formular.get("aktion") == "entfernen":
            v = videos.entfernen(s, k, str(formular.get("video", "")))
            meldung = f"„{v.titel}“ ist nicht mehr in der Liste."
        elif formular.get("aktion") == "medium_entfernen":
            m = medien.entfernen(s, k, _uuid(str(formular.get("medium", ""))))
            meldung = f"{m.name} ist aus den Medien der Klasse gelöscht."
        elif formular.get("aktion") == "ungenutzte_entfernen":
            if formular.get("bestaetigt") != "ja":
                raise medien.MedienFehler("Zum Löschen aller ungenutzten Medien bitte das "
                                          "Häkchen setzen.")
            weg = [medien.entfernen(s, k, m.id) for m in medien.liste(s, k)
                   if not medien.in_gebrauch(s, k, m)]
            meldung, fach, nur, anker = (f"{len(weg)} ungenutzte(s) Medium/Medien gelöscht.", "",
                                         "", "")
        else:
            neu = videos.kanaele_setzen(s, k, fach, str(formular.get("kanaele", ""))
                                        .splitlines())
            name = s.get(Fach, fach).name
            meldung = (f"Kanäle für {name}: {', '.join(neu)}." if neu
                       else f"Für {name} sind keine Kanäle mehr festgelegt.")
    except (videos.VideoFehler, medien.MedienFehler) as f:
        s.rollback()
        return _ansicht(request, s, p, k, [("fehler", str(f))], 400, offen=fach,
                        nur_ungenutzt=bool(nur))
    s.commit()
    # back to the same place (Post/Redirect/Get: reloading does not repeat it)
    ziel = (f"videos/?klasse={quote(k.ordner)}&fach={quote(fach)}&nur={nur}"
            f"&ok={quote(meldung)}" + (f"#{anker}" if anker else f"#fach-{fach}" if fach else ""))
    return _zur(request, ziel)


def _uuid(text: str):
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


@router.get("/medium/{mid}")
def medium_datei(request: Request, mid: str, s: Session = Depends(sitzung_api)):
    """A file of the media store, for moderators of its class (preview)."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    m = s.get(Ablagemedium, _uuid(mid)) if _uuid(mid) else None
    k = m and s.scalar(select(Klasse).where(Klasse.gruppe_id == m.gruppe_id).limit(1))
    if m is None or k is None or not scans.ist_moderator(s, p.id, k.id) \
            or (pfad := medien.datei(m.sha256)) is None:
        raise HTTPException(404, "Dieses Medium gibt es nicht.")
    from fastapi.responses import FileResponse
    from heftpilot_server.importer import mime_typ
    return FileResponse(pfad, media_type=mime_typ(m.name),
                        headers={"Cache-Control": "private", "X-Content-Type-Options": "nosniff"})
