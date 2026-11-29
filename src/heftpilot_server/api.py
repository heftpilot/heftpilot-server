"""Read-only API, Phase 0.

Behind nginx under /heftpilot/api/, with the same login per class as the
packages. nginx sets the header X-Heftpilot-Klasse after the login; the API
only answers for that class (or for every class when HEFTPILOT_NGINX_KOPF is
false, e.g. locally). Nothing can be changed here yet.
"""
import uuid
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from heftpilot_server import (app_anmeldung, konto, konto_anki, konto_app, konto_bearbeiten, konto_entwuerfe,
                              konto_heftdienst, konto_lehrkraft, konto_mitglieder, konto_scans,
                              konto_videos, konto_vorschau, lesen, probe, umfrage)
from heftpilot_server.db import sitzung_api
from heftpilot_server.models import Dokument, Fach, Klasse
from heftpilot_server import zugang
from heftpilot_server.zugang import klasse_pruefen

@asynccontextmanager
async def _lebenszeit(_app):
    # mails "neue Inhalte" of approvals from before a restart (deploy)
    from heftpilot_server import benachrichtigung
    from heftpilot_server.config import einstellungen
    if einstellungen().mail_warten > 0:
        benachrichtigung.spaeter_senden(5)
    # and drafts saved before it, for the other moderators
    if einstellungen().freigabe_mail_warten > 0:
        from heftpilot_server import freigabe_mail
        freigabe_mail.spaeter_senden(30)
    yield


app = FastAPI(title="Heftpilot", version="0.1.0",
              description="Lerninhalte aus dem eigenen Heft – lesende Schnittstelle (Phase 0)",
              root_path="/heftpilot/api", lifespan=_lebenszeit)
# reading pages for people (/heftpilot/lesen/<klasse>/…), same access rule
app.include_router(lesen.router)
# parents' accounts (/heftpilot/konto/…): sign in by magic link, account
# page and the same reading pages for signed-in parents
# survey before the crowdfunding, open to everyone (/konto/umfrage)
app.include_router(umfrage.router)
app.include_router(konto.router)
app.include_router(konto_scans.router)
app.include_router(konto_scans.hochladen_router)
app.include_router(konto_entwuerfe.router)
app.include_router(konto_bearbeiten.router)
app.include_router(konto_mitglieder.router)
app.include_router(konto_lehrkraft.router)
app.include_router(konto_heftdienst.router)
app.include_router(konto_videos.router)
app.include_router(konto_vorschau.router)
app.include_router(probe.router)           # drafts tried out in the app (27.11.2026)
app.include_router(app_anmeldung.router)   # the app's web view signs in (27.11.2026)
app.include_router(konto_anki.router)
app.include_router(konto_app.router)
app.include_router(konto_app.verbinden_router)
app.include_router(konto.lesen)
app.include_router(zugang.router)
app.add_exception_handler(StarletteHTTPException, lesen.fehler_behandeln)


@app.exception_handler(konto.BestaetigungNoetig)
async def _bestaetigen(request, exc):
    """Moderator functions in a session from another browser: confirm first."""
    from fastapi.responses import RedirectResponse
    return RedirectResponse(f"{lesen.oeffentlicher_pfad(request)}/konto/bestaetigen",
                            status_code=303)


@app.middleware("http")
async def _zuletzt_klasse(request, call_next):
    """Remember the class whose pages this browser opened last (any account
    page with ?klasse=…, or the reading page of a class): the overview opens
    that class next time. Only the folder name, in a cookie of its own."""
    antwort = await call_next(request)
    pfad = request.url.path
    if request.method == "GET" and antwort.status_code == 200 and "/konto/" in pfad:
        ordner = request.query_params.get("klasse") or (
            m.group(1) if (m := konto.LESEN_KLASSE.search(pfad)) else "")
        if ordner and konto.ORDNER.match(ordner) and \
                request.cookies.get(konto.COOKIE_KLASSE) != ordner:
            from heftpilot_server import anmeldung
            anmeldung.cookie_setzen(antwort, lesen.oeffentlicher_pfad(request),
                                    konto.COOKIE_KLASSE, ordner, 180 * 86400)
    return antwort


class KlasseAus(BaseModel):
    ordner: str
    schule: str | None
    schuljahr: str
    jahrgang: int
    name: str
    stundenplan: list | None


class FachAus(BaseModel):
    id: str
    name: str
    dokumente: int


class DokumentKurz(BaseModel):
    id: uuid.UUID
    fach: str
    art: str
    titel: str
    datum: date | None
    heftseite: int | None
    version: int


class MediumAus(BaseModel):
    seite: str
    art: str
    ablage: str
    pfad: str | None
    youtube_id: str | None
    quelle: str


class KarteAus(BaseModel):
    frage: str
    antwort: str
    medien: list[MediumAus]


class VokabelAus(BaseModel):
    fremd: str
    deutsch: str
    hinweis: str | None
    sprache: str | None


class ArbeitsblattAus(BaseModel):
    titel: str
    pfad: str | None
    quelle: str
    recht: str


class DokumentAus(DokumentKurz):
    text: str
    vokabeln: list[VokabelAus]
    karten: list[KarteAus]
    arbeitsblaetter: list[ArbeitsblattAus]


def _kurz(d: Dokument) -> DokumentKurz:
    return DokumentKurz(id=d.id, fach=d.fach_id, art=d.art, titel=d.titel, datum=d.datum,
                        heftseite=d.heftseite, version=d.version)


@app.get("/v1/healthcheck")
def healthcheck(s: Session = Depends(sitzung_api)):
    """For deploys and the monitoring: the server answers and reaches its
    database (503 if not – the process alone running is not enough)."""
    from fastapi.responses import JSONResponse
    from sqlalchemy import text
    try:
        s.execute(text("SELECT 1"))
    except Exception:                   # noqa: BLE001 – any database error
        return JSONResponse({"ok": False, "datenbank": False}, status_code=503)
    return {"ok": True, "datenbank": True}


@app.get("/v1/klassen/{ordner}", response_model=KlasseAus)
def klasse(k: Klasse = Depends(klasse_pruefen)):
    return KlasseAus(ordner=k.ordner, schule=k.schule.kuerzel if k.schule else None,
                     schuljahr=k.schuljahr, jahrgang=k.jahrgang, name=k.name,
                     stundenplan=k.stundenplan)


@app.get("/v1/klassen/{ordner}/faecher", response_model=list[FachAus])
def faecher(k: Klasse = Depends(klasse_pruefen), s: Session = Depends(sitzung_api)):
    dokumente = s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                                 Dokument.status == "freigegeben")).all()
    zahl: dict[str, int] = {}
    for d in dokumente:
        zahl[d.fach_id] = zahl.get(d.fach_id, 0) + 1
    return [FachAus(id=f, name=s.get(Fach, f).name, dokumente=n) for f, n in sorted(zahl.items())]


@app.get("/v1/klassen/{ordner}/dokumente", response_model=list[DokumentKurz])
def dokumente(fach: str | None = None, k: Klasse = Depends(klasse_pruefen),
              s: Session = Depends(sitzung_api)):
    abfrage = select(Dokument).where(Dokument.klasse_id == k.id,
                                     Dokument.status == "freigegeben")
    if fach:
        abfrage = abfrage.where(Dokument.fach_id == fach)
    return [_kurz(d) for d in s.scalars(abfrage.order_by(Dokument.fach_id, Dokument.schluessel))]


@app.get("/v1/klassen/{ordner}/dokumente/{dokument_id}", response_model=DokumentAus)
def dokument(dokument_id: uuid.UUID, k: Klasse = Depends(klasse_pruefen),
             s: Session = Depends(sitzung_api)):
    d = s.get(Dokument, dokument_id)
    if d is None or d.klasse_id != k.id or d.status != "freigegeben":
        raise HTTPException(404, "Dokument nicht gefunden")
    return DokumentAus(
        **_kurz(d).model_dump(), text=d.rumpf_markdown,
        vokabeln=[VokabelAus(fremd=v.fremd, deutsch=v.deutsch, hinweis=v.hinweis,
                             sprache=v.sprache) for v in d.vokabeln],
        karten=[KarteAus(frage=c.frage, antwort=c.antwort, medien=[
            MediumAus(seite=km.seite, art=km.medium.art, ablage=km.medium.ablage,
                      pfad=km.medium.pfad_alt, youtube_id=km.medium.youtube_id,
                      quelle=km.medium.quelle) for km in c.medien]) for c in d.karten],
        arbeitsblaetter=[ArbeitsblattAus(titel=a.titel, pfad=a.medium.pfad_alt,
                                         quelle=a.quelle, recht=a.recht)
                         for a in d.arbeitsblaetter])
