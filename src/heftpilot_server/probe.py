"""A draft tried out in the app before the approval (plan-entwurf-ausprobieren,
27.11.2026): the moderator taps „In dieser App ausprobieren“ on the draft page
in the app's web view; the app loads the draft's package with its own app
access and keeps it in a trial area apart from the class contents. On each
sync it asks for the state of its trial drafts and tidies up.

The app has no browser sign-in, only its app access (Basic Auth, one per
family or person). nginx checks that access for the class (auth_request); here
the person behind it must also be allowed to edit the draft – a moderator of
the class or the teacher of the subject. The package is the same as the one
of the web preview (vorschau.py, konto_vorschau.py)."""
import re
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import app_zugang, entwuerfe, vorschau
from heftpilot_server.config import einstellungen
from heftpilot_server.db import sitzung_api
from heftpilot_server.models import AppZugang, Entwurf, Klasse, Klassengruppe, Person
from heftpilot_server.zugang import _anmeldung

router = APIRouter(prefix="/v1/klassen/{kennung}/entwuerfe")

STAND_HOECHSTENS = 50          # ids per question


def _person(request: Request, s: Session, kennung: str) -> tuple[Person, Klassengruppe]:
    """The person behind the app access of this request, in the class [kennung]."""
    if einstellungen().nginx_kopf and request.headers.get("x-heftpilot-klasse") != kennung:
        raise HTTPException(403, "Kein Zugang zu dieser Klasse")
    anmeldung = _anmeldung(request.headers.get("authorization"))
    if anmeldung is None or not app_zugang.pruefen(s, kennung, *anmeldung):
        raise HTTPException(401, "Bitte mit dem App-Zugang anmelden.")
    g = app_zugang.gruppe_von(s, kennung)
    z = s.scalar(select(AppZugang).where(AppZugang.gruppe_id == g.id,
                                         AppZugang.benutzer == anmeldung[0]))
    p = s.get(Person, z.person_id) if z is not None and z.person_id else None
    if p is None:          # a shared access without a person (e.g. the open demo)
        raise HTTPException(403, "Entwürfe ausprobieren geht nur mit dem eigenen App-Zugang "
                                 "eines Moderators.")
    return p, g


def _darf(s: Session, p: Person, g: Klassengruppe, e: Entwurf | None) -> bool:
    if e is None or e.geloescht is not None:
        return False
    k = s.get(Klasse, e.klasse_id)
    return k is not None and k.gruppe_id == g.id and \
        entwuerfe.darf_bearbeiten(s, p.id, e.klasse_id, e.pfad)


def _entwurf(request: Request, s: Session, kennung: str, eid: str) -> tuple[Entwurf, Klasse]:
    p, g = _person(request, s, kennung)
    try:
        e = s.get(Entwurf, uuid.UUID(eid))
    except ValueError:
        e = None
    if not _darf(s, p, g, e) or e.status != "offen":
        raise HTTPException(404, "Diesen Entwurf gibt es nicht (mehr) zum Ausprobieren – "
                                 "vielleicht ist er schon freigegeben.")
    return e, s.get(Klasse, e.klasse_id)


def _vorschau(request: Request, s: Session, kennung: str, eid: str):
    e, k = _entwurf(request, s, kennung, eid)
    try:
        return vorschau.fuer_entwurf(s, e, einstellungen().inhalte), e, k
    except vorschau.VorschauFehler as f:
        raise HTTPException(409, {"text": str(f), "fehler": f.fehler}) from None


@router.get("/stand")
def stand(request: Request, kennung: str, ids: str = "", s: Session = Depends(sitzung_api)):
    """The state of the app's trial drafts: offen | freigegeben | verworfen |
    geloescht (also: unknown or not for this person), with the time of the
    last change – the app replaces, drops or reloads its copies."""
    p, g = _person(request, s, kennung)
    erg = {}
    for eid in [x for x in ids.split(",") if x][:STAND_HOECHSTENS]:
        try:
            e = s.get(Entwurf, uuid.UUID(eid))
        except ValueError:
            e = None
        if e is not None and e.geloescht is None and _darf(s, p, g, e):
            erg[eid] = {"stand": e.status, "geaendert": e.geaendert.isoformat(),
                        "titel": entwuerfe.titel(e), "pfad": e.pfad}
        else:
            erg[eid] = {"stand": "geloescht"}
    return JSONResponse(erg, headers={"Cache-Control": "no-store"},
                        media_type="application/json; charset=utf-8")


@router.get("/{eid}/katalog.json")
def katalog(request: Request, kennung: str, eid: str, s: Session = Depends(sitzung_api)):
    from heftpilot_server.konto_vorschau import DATEN_KOPF
    from heftpilot_server import karte_aendern
    v, e, _ = _vorschau(request, s, kennung, eid)
    # the cards as written, by their key (27.11.2026): the form „Karte ändern“
    # starts from these – with the gaps in [brackets] where they really are
    roh = {k.schluessel: {"frage": k.frage, "antwort": k.antwort, "richtig": k.richtig,
                          "falsch": k.falsch, "video": karte_aendern.video(k)}
           for k in karte_aendern.liste(e.markdown)}
    return JSONResponse({**vorschau.katalog(v), "vorschau": {"eintrag": v.eintrag},
                         "probe": {"entwurf": str(e.id), "pfad": e.pfad,
                                   "titel": entwuerfe.titel(e),
                                   "geaendert": e.geaendert.isoformat(),
                                   "karten": roh}},
                        headers=DATEN_KOPF, media_type="application/json; charset=utf-8")


@router.get("/{eid}/pakete/{datei}")
def paket(request: Request, kennung: str, eid: str, datei: str,
          s: Session = Depends(sitzung_api)):
    from heftpilot_server.konto_vorschau import DATEN_KOPF
    v, _, _ = _vorschau(request, s, kennung, eid)
    if datei != f"{v.fach}.zip" or not v.paket().is_file():
        raise HTTPException(404, "Dieses Paket gibt es zum Ausprobieren nicht.")
    return FileResponse(v.paket(), media_type="application/zip", headers=DATEN_KOPF)


def _karten_felder(daten: dict) -> tuple[dict, list[str]]:
    """The fields of a card from the app's JSON and the hint on fields the
    server does not know (named, not dropped silently)."""
    def text(name):
        wert = daten.get(name)
        return wert if isinstance(wert, str) else None

    def liste(name):
        # a list, or one text with the answers on lines or split by | (27.11.2026:
        # a string was ignored without a word)
        wert = daten.get(name)
        if isinstance(wert, str):
            wert = re.split(r"\n|\|", wert)
        return [str(x) for x in wert] if isinstance(wert, list) else None
    unbekannt = sorted(set(daten) - {"frage", "antwort", "richtig", "falsch", "loeschen",
                                     "video"})
    hinweise = [f"Nicht übernommen (unbekannte Felder): {', '.join(unbekannt)}"] \
        if unbekannt else []
    # video (28.11.2026, optional): YouTube link or id, "" takes it out
    return ({"frage": text("frage"), "antwort": text("antwort"), "richtig": liste("richtig"),
             "falsch": liste("falsch"), "video": text("video")}, hinweise)


def _karte_antwort(s: Session, e: Entwurf, arbeit) -> JSONResponse:
    """Runs [arbeit] (a card saved) and answers like both card routes."""
    from heftpilot_server import karte_aendern as ka
    try:
        erg = arbeit()
    except (entwuerfe.EntwurfFehler, ka.KarteFehler) as f:
        s.rollback()
        return JSONResponse({"fehler": str(f)}, status_code=400,
                            headers={"Cache-Control": "no-store"})
    s.commit()
    return JSONResponse({"geaendert": e.geaendert.isoformat(), **erg},
                        headers={"Cache-Control": "no-store"})


@router.post("/{eid}/karten")
def karte_anfuegen(request: Request, kennung: str, eid: str,
                   daten: dict = Body(...), s: Session = Depends(sitzung_api)):
    """A new card at the end of the draft from the app's trial area
    (27.11.2026): JSON {frage, antwort | richtig: [..], falsch?: [..]}. Answer:
    {geaendert, hinweise, schluessel} – the key of the new card in
    probe.karten; 400 {fehler} if the card is not valid."""
    import heftpilot_format as fmt
    e, _ = _entwurf(request, s, kennung, eid)
    p, _ = _person(request, s, kennung)
    felder, hinweise = _karten_felder(daten)

    def arbeit():
        pruefung, kid = entwuerfe.karte_anfuegen(s, p.id, e, einstellungen().inhalte, **felder)
        return {"hinweise": pruefung.get("hinweise", []) + hinweise,
                "schluessel": fmt.karte_schluessel(felder["frage"].strip(), kid)}
    return _karte_antwort(s, e, arbeit)


@router.post("/{eid}/karten/{karten_id}")
def karte_aendern(request: Request, kennung: str, eid: str, karten_id: str,
                  daten: dict = Body(...), s: Session = Depends(sitzung_api)):
    """One card of the draft changed from the app's trial area (27.11.2026):
    JSON {frage?, antwort?, richtig?: [..], falsch?: [..], loeschen?: bool} –
    left out stays. Answer: {geaendert, hinweise} – the app reloads the draft
    (katalog.json, probe.geaendert); 400 {fehler} if the change is not valid."""
    e, _ = _entwurf(request, s, kennung, eid)
    p, _ = _person(request, s, kennung)
    felder, hinweise = _karten_felder(daten)
    aenderung = {"loeschen": True} if daten.get("loeschen") is True else felder

    def arbeit():
        pruefung = entwuerfe.karte_speichern(s, p.id, e, einstellungen().inhalte, karten_id,
                                             **aenderung)
        return {"hinweise": pruefung.get("hinweise", []) + hinweise}
    return _karte_antwort(s, e, arbeit)


@router.get("/{eid}/medien/{pfad:path}")
def server_medium(request: Request, kennung: str, eid: str, pfad: str,
                  s: Session = Depends(sitzung_api)):
    """A large video (server:) of the draft's subject."""
    from heftpilot_server.konto_vorschau import DATEN_KOPF, _mime
    v, _, k = _vorschau(request, s, kennung, eid)
    lokal = vorschau.server_datei(s, k, pfad, einstellungen().www)
    if lokal is None or f"/{v.fach}/" not in f"/{pfad}":
        raise HTTPException(404, "Dieses Video gibt es nicht.")
    return FileResponse(lokal, media_type=_mime(lokal.name), headers=DATEN_KOPF)
