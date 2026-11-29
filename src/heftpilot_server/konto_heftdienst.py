"""Heftdienst page (entwurf-heftdienst.md, H1): weeks × subjects up to the
next holidays; families take and give back duties, moderators choose the
subjects and assign; rules in `heftdienst`."""
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import heftdienst, rollen
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _gepruefter, _seite, _zur, person_voll, zurueck
from heftpilot_server.models import Fach, Klasse

router = APIRouter(prefix="/konto/heftdienst")


def _klasse(s: Session, person_id: uuid.UUID, ordner: str) -> tuple[Klasse, bool]:
    """The class and whether [person_id] moderates it; the class teacher
    comes in for the timetable (entwurf-stundenplan.md S1)."""
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    moderator = k is not None and rollen.hat_rolle(s, person_id, k.id, "moderator")
    verwalten = k is not None and heftdienst.darf_stundenplan(s, person_id, k)
    if k is None or not (verwalten or heftdienst.darf_dienst(s, person_id, k)):
        raise HTTPException(404, "Die Heftcrew sehen die Familien der Klasse.")
    if not verwalten and not heftdienst.ist_an(k):
        raise HTTPException(404, "In dieser Klasse gibt es (noch) keine Heftcrew.")
    return k, moderator


WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag")


def luecken_text(s: Session, k: Klasse, nur: uuid.UUID | None = None) -> list[str]:
    """Lessons of last week and this week without a photo, as lines; with
    [nur] only those of the subjects that person photographs that week."""
    if not heftdienst.ist_an(k):
        return []
    diese = heftdienst.woche_von(heftdienst.heute())
    letzte = heftdienst.woche_von(diese.montag - timedelta(days=7))
    zeilen = []
    for w in (letzte, diese):
        for x in heftdienst.luecken(s, k, w):
            if nur is not None and heftdienst.zustaendig(s, k, x.fach, w) != nur:
                continue
            f = s.get(Fach, x.fach)
            zeilen.append(f"{f.name if f else x.fach}, {WOCHENTAGE[x.tag.weekday()]} "
                          f"{x.tag:%d.%m.}")
    return zeilen


def _webuntis_faecher(s: Session, k: Klasse) -> str:
    """Subjects recognised in the lessons read (so the moderator sees the
    mapping works)."""
    from heftpilot_server.models import Stunde
    ids = sorted(set(s.scalars(select(Stunde.fach_id).where(Stunde.klasse_id == k.id))))
    return ", ".join(s.get(Fach, f).name for f in ids)


def _seite_heftdienst(request: Request, s: Session, p, k: Klasse, moderator: bool,
                      meldungen=None, status: int = 200):
    wochen = heftdienst.wochen(heftdienst.heute())
    plan = heftdienst.plan(s, k, wochen)
    namen = {}
    if moderator:
        namen = {f.id: f.anzeigename for f in heftdienst.familien(s, k)}
    gewaehlt = set(k.heftdienst_faecher or heftdienst.vorschlag(s, k))
    verwalten = heftdienst.darf_stundenplan(s, p.id, k)
    diese = heftdienst.woche_von(heftdienst.heute())
    letzte = heftdienst.woche_von(diese.montag - timedelta(days=7))
    # families see only the lessons of their own subjects (to report one
    # that did not take place), moderators all
    stunden = ([(w, [x for x in heftdienst.wochenstunden(s, k, w, p.id)
                     if moderator or x["darf"]]) for w in (letzte, diese)]
               if heftdienst.ist_an(k) else [])
    return _seite(request, "konto_heftdienst.html", status, klasse=k, moderator=moderator,
                  verwalten=verwalten,
                  raster={nr: {t: heftdienst.zelle_text(liste) for t, liste in tage.items()}
                          for nr, tage in heftdienst.raster(s, k).items()} if verwalten else {},
                  stunden=heftdienst.STUNDEN, tage=heftdienst.TAGE,
                  wochenstunden=stunden, wochentage=WOCHENTAGE,
                  namen_faecher=dict(heftdienst.alle_faecher(s)),
                  luecken=luecken_text(s, k, None if moderator else p.id),
                  paten=heftdienst.paten(s, k),
                  webuntis_faecher=_webuntis_faecher(s, k) if verwalten else "",
                  wochen=wochen, faecher=heftdienst.faecher(s, k), plan=plan, ich=p.id,
                  namen=namen, familien=heftdienst.familien(s, k) if moderator else [],
                  alle_faecher=heftdienst.alle_faecher(s),
                  gewaehlt=gewaehlt, an=heftdienst.ist_an(k),
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/")
def seite(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, klasse)
    return _seite_heftdienst(request, s, p, k, moderator)


@router.post("/bitte")
async def bitte_fotografieren(request: Request, s: Session = Depends(sitzung_api)):
    """„Bitte fotografieren“ (K6): a family asks for the pages of a lesson it
    missed – from the state of the notebooks; back there with a note."""
    from heftpilot_server import bitte
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = s.scalar(select(Klasse).where(Klasse.ordner == str(formular.get("klasse", ""))))
    fach = str(formular.get("fach", ""))
    if k is None:
        raise HTTPException(404, "Diese Klasse gibt es nicht.")
    try:
        tag = date.fromisoformat(str(formular.get("tag", "")))
        bitte.anfragen(s, p.id, k, fach, tag)
    except ValueError:
        raise HTTPException(400, "Bitte eine Stunde auswählen.") from None
    except bitte.BitteFehler as e:
        raise HTTPException(403, str(e)) from None
    s.commit()
    return zurueck(request, formular) or \
        _zur(request, f"lesen/{k.ordner}/{fach}/stand?angefragt={tag.isoformat()}")


@router.post("/faecher")
async def faecher(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    auswahl = [n[5:] for n, v in formular.items() if n.startswith("fach_") and v == "ja"]
    try:
        heftdienst.faecher_setzen(s, p.id, k, auswahl)
    except heftdienst.DienstFehler as f:
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 403)
    s.commit()
    text = "Heftcrew eingeschaltet." if auswahl else "Heftcrew ausgeschaltet."
    return _seite_heftdienst(request, s, p, k, moderator, [("ok", text)])


@router.post("/eintragen")
async def eintragen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    try:
        jahr, woche = int(formular.get("jahr", "")), int(formular.get("woche", ""))
        w = heftdienst.woche_von(date.fromisocalendar(jahr, woche, 1))
        fuer = uuid.UUID(formular["fuer"]) if formular.get("fuer") else None
    except (ValueError, KeyError):
        raise HTTPException(400, "Woche oder Familie fehlt.") from None
    try:
        heftdienst.eintragen(s, p.id, k, str(formular.get("fach", "")), w, fuer=fuer)
    except heftdienst.DienstFehler as f:
        s.rollback()
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 400)
    s.commit()
    return _seite_heftdienst(request, s, p, k, moderator, [("ok", f"Eingetragen: {w.text}.")])


@router.post("/freigeben")
async def freigeben(request: Request, s: Session = Depends(sitzung_api)):
    """One week back – with a Fachpate it stays free for someone to cover."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    try:
        w = heftdienst.woche_von(date.fromisocalendar(int(formular.get("jahr", "")),
                                                      int(formular.get("woche", "")), 1))
    except ValueError:
        raise HTTPException(400, "Woche fehlt.") from None
    try:
        heftdienst.woche_freigeben(s, p.id, k, str(formular.get("fach", "")), w)
    except heftdienst.DienstFehler as f:
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 403)
    s.commit()
    return _seite_heftdienst(request, s, p, k, moderator,
                             [("ok", f"{w.text} abgegeben – sie ist wieder frei.")])


@router.post("/stundenplan")
async def stundenplan(request: Request, s: Session = Depends(sitzung_api)):
    """The timetable grid (moderators, class teacher): z_<lesson>_<weekday>."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    zellen = {}
    for name, wert in formular.items():
        teile = name.split("_")
        if len(teile) == 3 and teile[0] == "z" and wert:
            try:
                nr, tag = int(teile[1]), int(teile[2])
            except ValueError:
                continue
            if 1 <= nr <= heftdienst.STUNDEN and 0 <= tag < len(heftdienst.TAGE):
                zellen[(nr, tag)] = wert
    try:
        ohne_fach = heftdienst.stundenplan_setzen(s, p.id, k, zellen)
    except heftdienst.DienstFehler as f:
        s.rollback()
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 400)
    s.commit()
    text = "Stundenplan gespeichert."
    if ohne_fach:
        # a typo would silently become a lesson without photos
        text += (" Ohne Heft (kein Foto nötig): " + ", ".join(ohne_fach) +
                 ". Ist ein Fach mit Heft dabei, bitte die Schreibweise korrigieren.")
    return _seite_heftdienst(request, s, p, k, moderator, [("ok", text)])


@router.post("/ausfall")
async def ausfall(request: Request, s: Session = Depends(sitzung_api)):
    """A lesson (or with fach empty the whole day) did not take place, or did
    after all (aktion=nein)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    try:
        tag = date.fromisoformat(str(formular.get("tag", "")))
    except ValueError:
        raise HTTPException(400, "Tag fehlt.") from None
    fach = str(formular.get("fach", "")) or None
    art = {"ja": "ausfall", "ausfall": "ausfall", "nichts": "nichts", "nein": None}.get(
        str(formular.get("aktion", "ausfall")), "ausfall")
    try:
        heftdienst.ausfall_setzen(s, p.id, k, tag, fach, art)
    except heftdienst.DienstFehler as f:
        s.rollback()
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 403)
    s.commit()
    if weg := zurueck(request, formular):          # from the page of the lesson
        return weg
    was = "der ganze Tag" if fach is None else dict(heftdienst.alle_faecher(s)).get(fach, fach)
    text = {"ausfall": f"Vermerkt: {was} am {tag:%d.%m.} fiel aus.",
            "nichts": f"Vermerkt: {was} am {tag:%d.%m.} – nichts Neues im Heft.",
            None: f"Zurückgenommen: {was} am {tag:%d.%m.}."}[art]
    return _seite_heftdienst(request, s, p, k, moderator, [("ok", text)])


@router.post("/webuntis")
async def webuntis_setzen(request: Request, s: Session = Depends(sitzung_api)):
    """Moderator or class teacher enters the address of a calendar
    subscription (read at once) or removes it (aktion=entfernen)."""
    from heftpilot_server import webuntis
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    entfernen = formular.get("aktion") == "entfernen"
    try:
        webuntis.setzen(s, p.id, k, None if entfernen else str(formular.get("adresse", "")))
        s.commit()
        if entfernen:
            return _seite_heftdienst(request, s, p, k, moderator,
                                     [("ok", "Kalender-Abo entfernt – es gilt wieder der "
                                             "Stundenplan der Klasse.")])
        n = webuntis.lesen(s, k)
    except webuntis.WebuntisFehler as f:
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 400)
    return _seite_heftdienst(request, s, p, k, moderator,
                             [("ok", f"Kalender gelesen: {n} Stunden mit bekanntem Fach.")])


@router.post("/fach")
async def fach(request: Request, s: Session = Depends(sitzung_api)):
    """Take a subject for the school year (or a moderator gives it to a
    family), or give it back (aktion=abgeben)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, moderator = _klasse(s, p.id, str(formular.get("klasse", "")))
    fach_id = str(formular.get("fach", ""))
    try:
        if formular.get("aktion") == "abgeben":
            heftdienst.pate_abgeben(s, p.id, k, fach_id)
            text = "Fach abgegeben – die Wochen sind wieder frei."
        else:
            fuer = uuid.UUID(formular["fuer"]) if formular.get("fuer") else None
            heftdienst.pate_uebernehmen(s, p.id, k, fach_id, fuer=fuer)
            text = "Fach übernommen – für das ganze Schuljahr."
    except ValueError:
        raise HTTPException(400, "Familie fehlt.") from None
    except heftdienst.DienstFehler as f:
        s.rollback()
        return _seite_heftdienst(request, s, p, k, moderator, [("fehler", str(f))], 400)
    s.commit()
    return _seite_heftdienst(request, s, p, k, moderator, [("ok", text)])
