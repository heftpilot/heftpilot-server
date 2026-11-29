"""Anki export in the account (entwurf-heftdienst.md S2): everyone who reads
a class downloads its cards and vocabulary as Anki package – teachers only
their subjects."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anki, lehrkraft
from heftpilot_server import anmeldung as an
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import KONTO_KOPFZEILEN, _seite, _zur, _klassen, person_voll
from heftpilot_server.models import Dokument, Fach, Klasse

router = APIRouter(prefix="/konto/anki")


def _klasse(s: Session, p, ordner: str) -> tuple[Klasse, set[str] | None]:
    for k in _klassen(s, p) + lehrkraft.klassen(s, p.id):
        if k.ordner == ordner:
            return k, lehrkraft.lese_faecher(s, p.id, k)
    raise HTTPException(404, "Diese Klasse gehört nicht zu deinem Konto.")


@router.get("/")
def seite(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k, erlaubt = _klasse(s, p, klasse)
    zahl: dict[str, int] = {}
    for d in s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                              Dokument.status == "freigegeben")):
        if erlaubt is None or d.fach_id in erlaubt:
            zahl[d.fach_id] = zahl.get(d.fach_id, 0) + 1
    faecher = sorted(((s.get(Fach, f), n) for f, n in zahl.items()), key=lambda x: x[0].name)
    return _seite(request, "konto_anki.html", klasse=k, faecher=faecher,
                  angemeldet_als=p.anzeigename)


@router.get("/heftpilot-{ordner}.apkg")
def herunterladen(request: Request, ordner: str, fach: str = "",
                  s: Session = Depends(sitzung_api)):
    p, _ = person_voll(request, s)
    k, erlaubt = _klasse(s, p, ordner)
    faecher = erlaubt
    if fach:
        if erlaubt is not None and fach not in erlaubt:
            raise HTTPException(404, "Dieses Fach gibt es hier nicht.")
        faecher = {fach}
    daten = anki.paket(s, k, faecher)
    name = f"heftpilot-{k.ordner}{'-' + fach if fach else ''}.apkg"
    return Response(daten, media_type="application/octet-stream", headers={
        **{x: v for x, v in KONTO_KOPFZEILEN.items() if x != "Content-Security-Policy"},
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "private, no-store"})
