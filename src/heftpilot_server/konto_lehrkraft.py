"""Overview for the class teacher (plan step 20, entwurf-lehrkraft.md): per
subject what was entered and approved when, and how many drafts are open –
without names of families and without anything about single children."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import entwuerfe, lehrkraft, scans
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _seite, _zur, person_voll
from heftpilot_server.models import Dokument, DokumentVersion, Entwurf, Fach, Klasse

router = APIRouter(prefix="/konto")


@router.get("/ueberblick/")
def ueberblick(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = s.scalar(select(Klasse).where(Klasse.ordner == klasse))
    if k is None or not (lehrkraft.ist_klassenleitung(s, p.id, k.id)
                         or scans.ist_moderator(s, p.id, k.id)):
        raise HTTPException(403, "Den Verlauf sehen die Klassenleitung und die Moderatoren.")
    offen: dict[str, int] = {}
    for e in s.scalars(select(Entwurf).where(Entwurf.klasse_id == k.id,
                                             Entwurf.status == "offen",
                                             Entwurf.geloescht.is_(None))):
        f = entwuerfe.fach_von(e.pfad)
        offen[f] = offen.get(f, 0) + 1
    lehrer: dict[str, int] = {}
    for _, faecher, _ in lehrkraft.lehrkraefte(s, k):
        for f in faecher:
            lehrer[f] = lehrer.get(f, 0) + 1
    je_fach: dict[str, list] = {}
    for d in s.scalars(select(Dokument).where(Dokument.klasse_id == k.id)):
        erst = s.scalar(select(func.min(DokumentVersion.geaendert_am)).where(
            DokumentVersion.dokument_id == d.id))
        zuletzt = s.scalar(select(func.max(DokumentVersion.geaendert_am)).where(
            DokumentVersion.dokument_id == d.id))
        je_fach.setdefault(d.fach_id, []).append({"d": d, "erst": erst, "zuletzt": zuletzt})
    faecher = []
    for f in sorted(set(je_fach) | set(offen), key=lambda x: (s.get(Fach, x).name
                                                                if s.get(Fach, x) else x)):
        eintraege = sorted(je_fach.get(f, []), key=lambda x: x["zuletzt"] or x["erst"] or 0,
                           reverse=True) if je_fach.get(f) else []
        faecher.append({"fach": s.get(Fach, f), "id": f, "eintraege": eintraege,
                        "offen": offen.get(f, 0), "lehrkraefte": lehrer.get(f, 0)})
    return _seite(request, "konto_ueberblick.html", klasse=k, faecher=faecher,
                  angemeldet_als=p.anzeigename)
