"""Scan archive pages under /konto/scans (MCP part M2a).

Parents and moderators of a class upload scans and photos of notebook
pages (also from the phone, a plain form without JavaScript); the files are
checked, cleaned of metadata and stored by `scans`. Moderators see all
scans of the class, lock or delete them and keep the list of notebooks;
everybody else sees only what they uploaded themselves.
"""
import logging
import uuid
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import (bedingungen, entwuerfe, heftkalender, hervorheben, lehrkraft,
                              scans, seiten, themen)
from heftpilot_server.config import einstellungen as konfiguration
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import (KONTO_KOPFZEILEN, _gepruefter, _seite, _zur,
                                    person_voll, zurueck)
from heftpilot_server.models import (Ereignis, Heft, Heftstelle, Klasse, Original,
                                     Person, ScanSeite, Verbindung)
from heftpilot_server.lesen import oeffentlicher_pfad
from heftpilot_server.zeit import zeit_text

router = APIRouter(prefix="/konto/scans")
log = logging.getLogger(__name__)
# upload by link (MCP upload_link): no sign-in, the token in the address is
# the permission; also for Claude Code (curl, answer as JSON)
hochladen_router = APIRouter(prefix="/konto/hochladen")

MAX_DATEIEN = 20
ZUSTIMMUNG = scans.ZUSTIMMUNG


def _klasse(s: Session, person_id: uuid.UUID, ordner: str | None) -> Klasse:
    erlaubt = scans.klassen(s, person_id)
    if not erlaubt:
        raise HTTPException(403, "Scannen können Eltern, Moderatoren und Lehrkräfte einer Klasse.")
    for k in erlaubt:
        if k.ordner == ordner:
            return k
    if ordner:
        raise HTTPException(403, "Diese Klasse gehört nicht zu diesem Konto.")
    # without a choice: where this person uploaded last, else the first real
    # class – never by alphabet (demo-… comes before other schools)
    zuletzt = scans.zuletzt_genutzte_klasse(s, person_id)
    return next((k for k in erlaubt if k.id == zuletzt), erlaubt[0])


def _scan(s: Session, person_id: uuid.UUID, sid: str) -> Original:
    try:
        o = s.get(Original, uuid.UUID(sid))
    except ValueError:
        o = None
    if o is None or not scans.sichtbar(s, person_id, o):
        raise HTTPException(404, "Diesen Scan gibt es nicht (mehr).")
    return o


def _scanseite(s: Session, person_id: uuid.UUID, sid: str) -> ScanSeite:
    try:
        x = s.get(ScanSeite, uuid.UUID(sid))
    except ValueError:
        x = None
    if x is None or not scans.sichtbar(s, person_id, s.get(Original, x.original_id)):
        raise HTTPException(404, "Diese Seite gibt es nicht (mehr).")
    return x


def _treffer_text(s: Session, name: str, o: Original, t: seiten.Treffer) -> str:
    alt = s.get(Original, t.alt.original_id)
    wo = f"{name}, Seite {t.seite.nr}" if (o.seiten or 1) > 1 else name
    am = zeit_text(alt.hochgeladen, "%d.%m.%Y", "früher")
    art = "oben gleich, unten neu (Nachtrag?)" if t.nachtrag else "sieht gleich aus"
    stelle = seiten.stelle_text(t.alt.heftstelle)
    return f"{wo}: {art} wie der Scan vom {am} ({stelle}) – bitte prüfen"


def _bild(daten: bytes, allein: bool = False) -> Response:
    """A JPEG; [allein]: opened on its own (zoom), the browser shows it in an
    image page of its own, which needs img-src 'self'."""
    csp = "default-src 'none'; frame-ancestors 'self'" + ("; img-src 'self'" if allein else "")
    return Response(daten, media_type="image/jpeg", headers={
        **{k: v for k, v in KONTO_KOPFZEILEN.items() if k != "Content-Security-Policy"},
        "Content-Security-Policy": csp,
        "Cache-Control": "private, no-store"})


def _uuid(wert: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(wert) if wert else None
    except ValueError:
        return None


def _uebersicht(request: Request, s: Session, p, k: Klasse, heft_filter: uuid.UUID | None = None,
                meldungen: list | None = None, status: int = 200, hochgeladen: bool = False):
    moderator = scans.ist_moderator(s, p.id, k.id)
    # a subject teacher uploads only into her subjects
    erlaubt = scans.hochlade_faecher(s, p.id, k.id)
    alle_hefte = scans.hefte(s, k)
    mit_stellen = set(s.scalars(select(Heftstelle.heft_id).where(
        Heftstelle.heft_id.in_([h.id for h in alle_hefte]))).all())
    offen = [h for h in alle_hefte if not h.abgeschlossen
             and (erlaubt is None or h.fach_id in erlaubt)]
    mit_heft = {h.fach_id for h in offen}
    ohne_heft = [f for f in scans.faecher(s, k) if f.id not in mit_heft
                 and (erlaubt is None or f.id in erlaubt)]
    eintraege = [(o, scans.name_von(s, o.hochgeladen_von))
                 for o in scans.liste(s, p.id, k, heft_filter)]
    # „continue scanning“ on top (decision 2): per open notebook where to go
    # on, with an upload of its own; the strip shows only photos she may see
    weiter = seiten.weiter_scannen(s, offen)
    for w in weiter:
        w.verlauf = [x for x in w.verlauf if scans.sichtbar(s, p.id, x.original)]
    lehr_faecher = {f for _, faecher, _ in lehrkraft.lehrkraefte(s, k) for f in faecher}
    from heftpilot_server.konto_heftdienst import luecken_text
    luecken = luecken_text(s, k)
    s.commit()     # subjects added by faecher()
    return _seite(request, "konto_scans.html", status, klasse=k, demo=scans.ist_demo(k),
                  weiter=weiter, luecken=luecken, lehr_faecher=lehr_faecher,
                  stelle_text=seiten.stelle_text, stelle_teil_text=seiten.stelle_teil_text,
                  klassen=[(x, scans.ist_demo(x)) for x in scans.klassen(s, p.id)],
                  moderator=moderator, hefte=alle_hefte, hochgeladen=hochgeladen,
                  ist_lehrkraft=not moderator and lehrkraft.ist_lehrkraft(s, p.id, k.id),
                  zu_tun=entwuerfe.offen_zu_tun(s, k) if moderator else 0,
                  offen=offen, ohne_heft=ohne_heft, mit_stellen=mit_stellen,
                  auswahl=scans.heft_auswahl(offen, ohne_heft, mit_heften=False),
                  # the upload on top: every open notebook and new subjects
                  alle_hefte_auswahl=scans.heft_auswahl(offen, ohne_heft),
                  # by date or by page: which field the upload on top shows
                  ordnungen={str(h.id): h.ordnung for h in offen},
                  vorbelegt=str(heft_filter if heft_filter in {h.id for h in offen}
                                else scans.zuletzt_genutztes_heft(s, p.id, k) or ""),
                  heft_filter=str(heft_filter or ""), eintraege=eintraege,
                  **dict(zip(("foto_stand", "erste_seite"),
                             foto_staende(s, k, [o for o, _ in eintraege]))),
                  meldungen=meldungen or [], zustimmung=ZUSTIMMUNG,
                  max_mb=scans.MAX_BYTES // (1024 * 1024), max_dateien=MAX_DATEIEN,
                  lehrkraefte=lehrkraft.faecher_text(s, lehr_faecher),
                  bedingungen_ok=bedingungen.bestaetigt(p),
                  angemeldet_als=p.anzeigename)


# where a photo is on its way into the app (27.11.2026: after the upload it
# looked as if nothing happened) – the earliest step of its pages counts
FOTO_REIHE = ("zuordnen", "abschreiben", "vergleichen", "freigeben", "erledigt")
FOTO_STAND = {"zuordnen": "hochgeladen – wird zugeordnet",
              "abschreiben": "zugeordnet – wird abgeschrieben",
              "vergleichen": "zugeordnet – wird abgeschrieben",
              "freigeben": "abgeschrieben – wartet auf Freigabe",
              "erledigt": "in der App",
              "ausgelassen": "nichts abzuschreiben",
              "alter_stand": "durch ein neueres Foto ersetzt"}


def foto_staende(s: Session, k: Klasse, originale: list[Original]
                 ) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, uuid.UUID]]:
    """({scan id: how far it is}, {scan id: its first page}) for the list of
    photos – the page for a small picture beside the name (27.11.2026)."""
    if not originale:
        return {}, {}
    stand = {y.id: a.stand for a in entwuerfe.arbeitsliste(s, k) for y in a.teile}
    je_foto: dict[uuid.UUID, list[str]] = {}
    erste: dict[uuid.UUID, ScanSeite] = {}
    for x in s.scalars(select(ScanSeite).where(
            ScanSeite.original_id.in_([o.id for o in originale]))):
        je_foto.setdefault(x.original_id, []).append(stand.get(x.id, "alter_stand"))
        if x.original_id not in erste or x.nr < erste[x.original_id].nr:
            erste[x.original_id] = x
    erg = {}
    for oid, liste in je_foto.items():
        offen = [st for st in FOTO_REIHE if st in liste]
        erg[oid] = FOTO_STAND[offen[0] if offen else liste[0]]
    return erg, {oid: x.id for oid, x in erste.items()}


def _ok(ok: str) -> list:
    """The message of the way back after an action (?ok=…, e.g. a scan deleted)."""
    return [("ok", ok[:200])] if ok else []


@router.get("/")
def uebersicht(request: Request, klasse: str | None = None, heft: str | None = None,
               ok: str = "", s: Session = Depends(sitzung_api)):
    """„Fotos“ (decided 18.10.2026): one page for every role – who may upload
    gets the upload and the photos she may see; a teacher without that the
    photos of her subjects to compare."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    # teachers too: they scan in their subjects and see the photos of them
    # (without who uploaded them) – one page for every role (21.10.2026)
    return _uebersicht(request, s, p, _klasse(s, p.id, klasse), _uuid(heft), _ok(ok))


@router.get("/lehrkraft")
def fuer_lehrkraft(request: Request, klasse: str = ""):
    """The teacher's view is part of „Scannen“ now."""
    return _zur(request, f"scans/?klasse={klasse}")


@router.post("/{sid}/fuer-lehrkraft")
async def fuer_lehrkraft_schalten(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Whoever uploaded a scan decides whether the teacher of the subject
    sees it (default yes) – also afterwards."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    if o.hochgeladen_von != p.id:
        raise HTTPException(403, "Das entscheidet, wer den Scan hochgeladen hat.")
    o.fuer_lehrkraft = formular.get("ja") == "ja"
    s.add(Ereignis(person_id=p.id, aktion="scan_fuer_lehrkraft" if o.fuer_lehrkraft
                   else "scan_nicht_fuer_lehrkraft", objekt="original", objekt_id=o.id))
    s.commit()
    return _zur(request, f"scans/{o.id}")


def _datum_vorschlag(formular) -> date | None:
    """„Aus der Stunde am …“ (optional, K3): only a plausible day – not in
    the future, at most a school year back."""
    try:
        tag = date.fromisoformat(str(formular.get("datum_vorschlag") or ""))
    except ValueError:
        return None
    heute = date.today()
    return tag if heute - timedelta(days=366) <= tag <= heute else None


def _seite_vorschlag(formular) -> int | None:
    """The page number given when uploading (optional, 27.11.2026): 1–999."""
    wert = str(formular.get("seite_vorschlag") or "").strip()
    return int(wert) if wert.isdigit() and 1 <= int(wert) <= 999 else None


@router.post("/")
async def hochladen(request: Request, s: Session = Depends(sitzung_api)):
    p, _ = person_voll(request, s)
    formular = await request.form(max_files=MAX_DATEIEN, max_fields=20)
    if not an.csrf_ok(request, {"csrf": str(formular.get("csrf", ""))}):
        raise HTTPException(403, "Das Formular ist abgelaufen – bitte die Seite neu laden.")
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    dateien = [d for d in formular.getlist("dateien") if getattr(d, "filename", None)]
    meldungen = []
    gespeichert = []                         # (file name, scan id) of the new ones
    if not dateien:
        meldungen.append(("fehler", "Bitte mindestens eine Datei auswählen."))
    elif formular.get("zustimmung") != "ja":
        meldungen.append(("fehler", "Bitte vorher bestätigen, was auf den Scans zu sehen ist."))
    elif fehlt := bedingungen.beim_hochladen(s, p, formular):
        meldungen.append(("fehler", fehlt))
    else:
        wahl = str(formular.get("heft", ""))
        unklar = scans.heft_unklar(wahl)
        try:
            heft = scans.heft_waehlen(s, p.id, k, wahl)
        except scans.ScanFehler as e:
            meldungen.append(("fehler", str(e)))
            dateien = []
        wurzel = konfiguration().scans
        wo = ""
        for d in dateien:
            daten = await d.read(scans.MAX_BYTES + 1)
            try:
                e = scans.speichern(s, wurzel, p, k, heft, daten, unklar=unklar)
            except scans.ScanFehler as fehler:
                meldungen.append(("fehler", f"{d.filename}: {fehler}"))
                continue
            if e.neu:
                # the teacher of the subject sees it unless switched off here
                e.original.fuer_lehrkraft = (formular.get("lehrkraft_gefragt") != "ja"
                                             or formular.get("fuer_lehrkraft") == "ja")
                e.original.datum_vorschlag = _datum_vorschlag(formular)
                if heft.ordnung == "seite":
                    e.original.seite_vorschlag = _seite_vorschlag(formular)
                wo = (f"{heft.fach.name}, Heft noch offen – ein Moderator ordnet es zu"
                      if unklar else f"{heft.fach.name}, {heft.name}")
                gespeichert.append((d.filename, e.original.id))
                hinweis = heftkalender.fenster_hinweis(s, k, e.original)
                if hinweis and ("hinweis", hinweis) not in meldungen:     # once per upload
                    meldungen.append(("hinweis", hinweis))
                for t in e.treffer:
                    meldungen.append(("hinweis", _treffer_text(s, d.filename, e.original, t)))
            else:
                am = zeit_text(e.original.hochgeladen, "%d.%m.%Y", "früher")
                meldungen.append(("hinweis", f"{d.filename}: schon da, hochgeladen am {am}"))
        # a moderator who gives the page number of one photo: assigned at once,
        # no extra step (27.11.2026); several photos or parents: a suggestion
        nummer = _seite_vorschlag(formular)
        if (nummer and len(gespeichert) == 1 and not unklar and heft.ordnung == "seite"
                and scans.ist_moderator(s, p.id, k.id)):
            o = s.get(Original, gespeichert[0][1])
            try:
                seiten.zuordnen_alle(s, p.id, list(s.scalars(select(ScanSeite).where(
                    ScanSeite.original_id == o.id).order_by(ScanSeite.nr))), nummer)
                meldungen.append(("hinweis", f"Gleich zugeordnet: S. {nummer}."))
            except seiten.SeitenFehler as f:
                meldungen.append(("hinweis", f"Nicht gleich zugeordnet: {f}"))
        s.commit()
        if gespeichert:
            # one message for the upload, on top; each photo straight to its page,
            # to look at it or delete it at once (27.11.2026)
            ziel = f"{oeffentlicher_pfad(request)}/konto/scans"
            if len(gespeichert) == 1:
                name, sid = gespeichert[0]
                ok = ("ok", f"{name}: gespeichert ({wo})",
                      [("Ansehen oder löschen", f"{ziel}/{sid}")])
            else:
                ok = ("ok", f"{len(gespeichert)} Fotos gespeichert ({wo})",
                      [(f"{name}: ansehen oder löschen", f"{ziel}/{sid}")
                       for name, sid in gespeichert])
            meldungen.insert(0, ok)
    status = 400 if meldungen and all(m[0] == "fehler" for m in meldungen) else 200
    # from the page of a lesson: back there when everything went in
    if meldungen and all(m[0] == "ok" for m in meldungen) and \
            (weg := zurueck(request, formular, f"hochgeladen={len(gespeichert)}")):
        return weg
    return _uebersicht(request, s, p, k, meldungen=meldungen, status=status,
                       hochgeladen=any(m[0] == "ok" for m in meldungen))


@router.post("/hefte")
async def heft_bearbeiten(request: Request, s: Session = Depends(sitzung_api)):
    """Moderators: new notebook of a subject, rename one, close one that is
    full, or change its order while no page has a spot yet."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, formular.get("klasse"))
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Hefte verwalten können nur Moderatoren der Klasse.")
    meldungen = []
    aktion = formular.get("aktion")
    if aktion == "loeschen":
        h = s.get(Heft, _uuid(formular.get("heft"))) if _uuid(formular.get("heft")) else None
        if h is None or h.klasse_id != k.id:
            raise HTTPException(404)
        try:
            name = f"{h.fach.name} – {h.name}"
            scans.heft_loeschen(s, p.id, h)
            meldungen.append(("ok", f"{name}: gelöscht"))
        except scans.ScanFehler as e:
            meldungen.append(("fehler", str(e)))
    elif aktion == "umbenennen":
        h = s.get(Heft, _uuid(formular.get("heft"))) if _uuid(formular.get("heft")) else None
        if h is None or h.klasse_id != k.id:
            raise HTTPException(404)
        try:
            alt = h.name
            scans.heft_umbenennen(s, p.id, h, formular.get("name", ""))
            meldungen.append(("ok", f"{h.fach.name}: „{alt}“ heißt jetzt „{h.name}“"))
        except scans.ScanFehler as e:
            meldungen.append(("fehler", str(e)))
    elif aktion in ("abschliessen", "ordnung"):
        h = s.get(Heft, _uuid(formular.get("heft"))) if _uuid(formular.get("heft")) else None
        if h is None or h.klasse_id != k.id:
            raise HTTPException(404)
        if aktion == "abschliessen":
            h.abgeschlossen = True
            meldungen.append(("ok", f"{h.fach.name}, {h.name}: abgeschlossen"))
        else:
            try:
                scans.ordnung_aendern(s, p.id, h, formular.get("ordnung", ""),
                                      formular.get("zuruecksetzen") == "ja")
                meldungen.append(("ok", f"{h.fach.name}, {h.name}: jetzt nach "
                                        f"{'Seite' if h.ordnung == 'seite' else 'Datum'}"))
            except scans.ScanFehler as e:
                meldungen.append(("fehler", str(e)))
    else:
        try:
            h = scans.heft_anlegen(s, p.id, k, formular.get("fach", ""),
                                   formular.get("name", ""), formular.get("ordnung") or None)
            meldungen.append(("ok", f"{h.fach.name}, {h.name}: angelegt"))
        except scans.ScanFehler as e:
            meldungen.append(("fehler", str(e)))
    s.commit()
    if aktion == "umbenennen" and not any(m[0] == "fehler" for m in meldungen):
        meldungen += _app_aktualisieren(s, k)        # the app shows notebook names now
    # the subject that was worked on stays open
    h_ = s.get(Heft, _uuid(formular.get("heft"))) if _uuid(formular.get("heft")) else None
    return _hefte_seite(request, s, p, k, meldungen,
                        offen_fach=h_.fach_id if h_ else formular.get("fach"))


def _hefte_seite(request: Request, s: Session, p, k: Klasse, meldungen=None, status: int = 200,
                 offen_fach: str | None = None):
    moderator = scans.ist_moderator(s, p.id, k.id)
    offen: dict = {}
    erledigt: dict = {}
    if moderator:
        for a in entwuerfe.arbeitsliste(s, k):
            hid = a.seite.original.heft_id
            if a.stand in ("zuordnen", "abschreiben", "vergleichen", "freigeben"):
                offen[hid] = offen.get(hid, 0) + 1
            else:
                erledigt[hid] = erledigt.get(hid, 0) + 1
    faecher_ = scans.heft_uebersicht(s, p.id, k)
    mit_heft = {f["fach"].id for f in faecher_}
    ohne_heft = [f for f in scans.faecher(s, k) if f.id not in mit_heft]
    mit_stellen = set(s.scalars(select(Heftstelle.heft_id).where(
        Heftstelle.heft_id.in_([h["heft"].id for f in faecher_ for h in f["hefte"]]))).all())
    s.commit()     # subjects added by faecher()
    return _seite(request, "konto_hefte.html", status, klasse=k, demo=scans.ist_demo(k),
                  moderator=moderator, faecher=faecher_, ohne_heft=ohne_heft, offen=offen,
                  erledigt=erledigt,
                  mit_stellen=mit_stellen, stelle_text=seiten.stelle_text,
                  offen_fach=offen_fach,
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/hefte")
def hefte_seite(request: Request, klasse: str | None = None, s: Session = Depends(sitzung_api)):
    """The notebooks of the class by subject: everybody sees them with their
    own scans, moderators also manage them."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    return _hefte_seite(request, s, p, _klasse(s, p.id, klasse))


@router.get("/hefte/{hid}")
def heft_seite(request: Request, hid: str, ok: str = "", s: Session = Depends(sitzung_api)):
    """Moderators: one notebook page by page in its order – what is done,
    what is still to place, to transcribe or to approve."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    h = s.get(Heft, _uuid(hid)) if _uuid(hid) else None
    if h is None:
        raise HTTPException(404, "Dieses Heft gibt es nicht.")
    k = _klasse(s, p.id, s.get(Klasse, h.klasse_id).ordner)
    if not scans.ist_moderator(s, p.id, k.id):
        return _zur(request, f"scans/?klasse={k.ordner}&heft={h.id}")
    return _heft_ansicht(request, s, p, k, h, _ok(ok))


def _offene_seiten(s: Session, h: Heft) -> list[ScanSeite]:
    """Pages of notebook [h] without page number or date yet, in the order
    they were uploaded (pages of a PDF in their order); locked scans left out."""
    return list(s.scalars(select(ScanSeite).join(Original).where(
        Original.heft_id == h.id, ScanSeite.heftstelle_id.is_(None),
        Original.gesperrt.is_(False)).order_by(Original.hochgeladen, ScanSeite.nr)))


def _moderiertes_heft(request: Request, s: Session, hid: str) -> tuple:
    p, _ = person_voll(request, s)
    h = s.get(Heft, _uuid(hid)) if _uuid(hid) else None
    if h is None:
        raise HTTPException(404, "Dieses Heft gibt es nicht.")
    k = _klasse(s, p.id, s.get(Klasse, h.klasse_id).ordner)
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Zuordnen können nur Moderatoren der Klasse.")
    return p, k, h


def _zuordnen_seite(request: Request, s: Session, p, k: Klasse, h: Heft, meldungen=None,
                    status: int = 200, werte: dict | None = None):
    liste = _offene_seiten(s, h)
    # the window of each upload once, at its first page (step K2)
    fenster = {o.id: heftkalender.fenster_text(s, k, o) for o in {x.original for x in liste}}
    return _seite(request, "konto_zuordnen.html", status, klasse=k, heft=h,
                  liste=liste, fenster=fenster, meldungen=meldungen or [],
                  # the day given at the upload, prefilled (K3) – saving confirms it
                  werte=werte if werte is not None else {
                      str(x.id): x.original.datum_vorschlag.isoformat() for x in liste
                      if h.ordnung != "seite" and x.original.datum_vorschlag},
                  angemeldet_als=p.anzeigename)


@router.get("/hefte/{hid}/zuordnen")
def heft_zuordnen(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Moderators: all pages of a notebook still to place, on one page – a
    page number or date for each, saved at once."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, k, h = _moderiertes_heft(request, s, hid)
    return _zuordnen_seite(request, s, p, k, h)


@router.post("/hefte/{hid}/zuordnen")
async def heft_zuordnen_speichern(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Each filled-in page on its own (an empty field: left for later); a
    page that fails keeps its value in the form, the others are saved."""
    formular = await _gepruefter(request)
    p, k, h = _moderiertes_heft(request, s, hid)
    fertig, fehler, werte = 0, [], {}
    for x in _offene_seiten(s, h):
        roh = str(formular.get(f"s_{x.id}", "")).strip()
        if not roh:
            continue
        try:
            with s.begin_nested():
                if h.ordnung == "seite":
                    seiten.zuordnen(s, p.id, x, int(roh), None, None, False)
                else:
                    seiten.zuordnen(s, p.id, x, None, date.fromisoformat(roh), None, False)
            fertig += 1
        except (ValueError, seiten.SeitenFehler) as f:
            werte[str(x.id)] = roh
            name = f"{x.original.dateiname or 'Foto'}" + (f", Seite {x.nr}"
                                                         if (x.original.seiten or 1) > 1 else "")
            fehler.append(f"{name}: " + (str(f) if isinstance(f, seiten.SeitenFehler) else
                                         "Seitenzahl als Zahl angeben" if h.ordnung == "seite"
                                         else "Datum angeben"))
    s.commit()
    meldungen = ([("ok", f"{fertig} Foto(s) zugeordnet.")] if fertig else []) + \
        [("fehler", f) for f in fehler]
    if not fertig and not fehler:
        meldungen = [("hinweis", "Nichts eingetragen.")]
    if not fehler and not _offene_seiten(s, h):
        return _zur(request, f"scans/hefte/{h.id}")
    return _zuordnen_seite(request, s, p, k, h, meldungen, 400 if fehler and not fertig else 200,
                           werte)


def _heft_ansicht(request: Request, s: Session, p, k: Klasse, h: Heft, meldungen=None,
                  status: int = 200):
    liste = entwuerfe.im_heft(s, k, h)
    zahlen = entwuerfe.zaehler(liste)
    # pages marked „nicht abschreiben“ apart, folded at the end with their
    # reason (23.10.2026: among the topics they looked like work left)
    alle, gruppen = _gruppen(s, h, [a for a in liste if a.stand != "ausgelassen"])
    ausgelassen = [a for a in liste if a.stand == "ausgelassen"]
    andere = [x for x in scans.hefte(s, k) if x.fach_id == h.fach_id and x.id != h.id]
    return _seite(request, "konto_heft.html", status, klasse=k, heft=h, liste=liste,
                  gruppen=gruppen, themen=alle, andere_hefte=andere, ausgelassen=ausgelassen,
                  gruende=seiten.OHNE_ABSCHRIFT,
                  anlaesse=[x for x in hervorheben.alle(s, k) if x.bis >= date.today()],
                  ordnen_version=ORDNEN_VERSION,
                  zahlen=zahlen, stelle_text=seiten.stelle_text, anzeige=themen.anzeige,
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


def _gruppen(s: Session, h: Heft, liste: list) -> tuple[list, list]:
    """The rows of a notebook by topic (the topic of the entry of each row),
    then „ohne Thema“; within a topic sorted by hand if someone did, else in
    the order of the notebook."""
    alle = themen.themen(s, h)
    gruppen: dict = {t.id: (t, []) for t in alle}
    ohne: list = []
    for a in liste:
        t = a.abschrift.thema if a.abschrift is not None else None
        (gruppen[t.id][1] if t is not None and t.id in gruppen else ohne).append(a)
    ergebnis = []
    for t, aufgaben in list(gruppen.values()) + [(None, ohne)]:
        reihe = {id(a): i for i, a in enumerate(aufgaben)}
        aufgaben.sort(key=lambda a: (a.abschrift is None or a.abschrift.position is None,
                                     a.abschrift.position if a.abschrift is not None
                                     and a.abschrift.position is not None else 0,
                                     reihe[id(a)]))
        ergebnis.append((t, aufgaben))
    return alle, ergebnis


@router.post("/hefte/{hid}/ordnen")
async def heft_ordnen(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Moderators: order topics, or the entries of a topic, by hand – one
    step up or down (↑↓, no script), or a whole new order (dragged)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, h = _heft_moderator(request, s, p, hid)
    alle, gruppen = _gruppen(s, h, entwuerfe.im_heft(s, k, h))
    art, ziel = formular.get("art"), formular.get("id", "")
    if formular.get("schieben"):                 # ↑↓ button: "art:id:richtung"
        art, ziel, formular["richtung"] = (formular["schieben"].split(":") + ["", ""])[:3]
    if art == "eintrag" and formular.get("thema") and formular.get("reihenfolge"):
        # dragged into another topic: it gets that topic first
        from heftpilot_server.models import Dokument, Thema
        d = s.get(Dokument, _uuid(ziel)) if _uuid(ziel) else None
        wert = formular["thema"]
        t_neu = None if wert == "ohne" else (s.get(Thema, _uuid(wert)) if _uuid(wert) else None)
        if d is None or d.klasse_id != k.id or (wert != "ohne" and (
                t_neu is None or t_neu.heft_id != h.id)):
            raise HTTPException(404, "Das gibt es in diesem Heft nicht.")
        if d.thema_id != (t_neu.id if t_neu else None):
            themen.zuweisen(s, p.id, [d], t_neu)
            s.flush()
            alle, gruppen = _gruppen(s, h, entwuerfe.im_heft(s, k, h))
    if art == "thema":
        liste = alle
    elif art == "eintrag":
        # the entries of the topic the moved one (or the first dragged) is in
        gesucht = ziel or formular.get("reihenfolge", "").split(",")[0]
        liste = []
        for _, aufgaben in gruppen:
            eintraege = list(dict.fromkeys(a.abschrift for a in aufgaben
                                           if a.abschrift is not None))
            if any(str(d.id) == gesucht for d in eintraege):
                liste = eintraege
                break
    else:
        raise HTTPException(400, "Was soll sortiert werden?")
    nach_id = {str(o.id): o for o in liste}
    if formular.get("reihenfolge"):
        neu = [nach_id[i] for i in formular["reihenfolge"].split(",") if i in nach_id]
        neu += [o for o in liste if o not in neu]
    elif ziel in nach_id:
        richtung = -1 if formular.get("richtung") == "hoch" else 1
        obj = nach_id[ziel]
        rand = liste.index(obj) == (0 if richtung < 0 else len(liste) - 1)
        if art == "eintrag" and rand:
            # at the edge of a topic: into the topic above (at its end) or below
            # (at its start), „ohne Thema“ last
            reihe = [t_ for t_, _ in gruppen]
            jetzt = next(i for i, (t_, aufgaben) in enumerate(gruppen)
                         if any(a.abschrift is obj for a in aufgaben))
            if 0 <= jetzt + richtung < len(reihe):
                nachbar_t, nachbar = gruppen[jetzt + richtung]
                themen.zuweisen(s, p.id, [obj], nachbar_t)
                andere = list(dict.fromkeys(a.abschrift for a in nachbar
                                            if a.abschrift is not None and a.abschrift is not obj))
                themen.neu_ordnen(s, p.id, andere + [obj] if richtung < 0 else [obj] + andere,
                                  art)
                s.commit()
                return _heft_ansicht(request, s, p, k, h, _app_aktualisieren(s, k))
        neu = themen.verschoben(liste, obj, richtung)
    else:
        raise HTTPException(404, "Das gibt es in diesem Heft nicht.")
    themen.neu_ordnen(s, p.id, neu, art)
    s.commit()
    hinweise = _app_aktualisieren(s, k)
    if request.headers.get("accept", "").startswith("application/json"):
        return JSONResponse({"ok": True})
    return _heft_ansicht(request, s, p, k, h, hinweise)


def _app_aktualisieren(s: Session, k: Klasse) -> list:
    """After a change of the structure (topics, order, notebooks, occasions):
    build the packages again, so the app shows it (Katalog format 2) – a
    class with Quelle db only; a failure is only a hint, the change stays."""
    if k.quelle != "db":
        return []
    from heftpilot_server import ausgabe
    try:
        ausgabe.veroeffentlichen(s, k, konfiguration().www, konfiguration().inhalte)
    except (ausgabe.AusgabeFehler, LookupError, OSError) as f:
        log.exception("Pakete nach Änderung der Gliederung nicht gebaut: %s", k.ordner)
        return [("hinweis", f"Die App sieht es erst nach dem nächsten Bauen der Pakete: {f}")]
    return []


def _heft_moderator(request: Request, s: Session, p, hid: str) -> tuple[Klasse, Heft]:
    h = s.get(Heft, _uuid(hid)) if _uuid(hid) else None
    if h is None:
        raise HTTPException(404, "Dieses Heft gibt es nicht.")
    k = s.get(Klasse, h.klasse_id)
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Das können nur Moderatoren der Klasse.")
    return k, h


@router.post("/hefte/{hid}/thema")
async def heft_thema(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Moderators: create a topic of the notebook, change its number and
    name, or delete an empty one."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, h = _heft_moderator(request, s, p, hid)
    aktion = formular.get("aktion", "anlegen")
    try:
        if aktion == "anlegen":
            t = themen.anlegen(s, p.id, h, formular.get("nummer", ""), formular.get("name", ""))
            meldung = f"Thema „{themen.anzeige(t)}“ angelegt."
        else:
            from heftpilot_server.models import Thema
            t = s.get(Thema, _uuid(formular.get("thema"))) if _uuid(formular.get("thema")) else None
            if t is None or t.heft_id != h.id:
                raise HTTPException(404, "Dieses Thema gibt es nicht.")
            if aktion == "loeschen":
                name = themen.anzeige(t)
                themen.loeschen(s, p.id, t)
                meldung = f"Thema „{name}“ gelöscht."
            else:
                themen.aendern(s, p.id, t, formular.get("nummer", ""), formular.get("name", ""))
                meldung = f"Thema heißt jetzt „{themen.anzeige(t)}“."
    except themen.ThemaFehler as e:
        s.rollback()
        return _heft_ansicht(request, s, p, k, h, [("fehler", str(e))], 400)
    s.commit()
    return _heft_ansicht(request, s, p, k, h, [("ok", meldung)] + _app_aktualisieren(s, k))


@router.post("/hefte/{hid}/eintraege-verschieben")
async def heft_eintraege_verschieben(request: Request, hid: str,
                                     s: Session = Depends(sitzung_api)):
    """Moderators: the entries of the ticked rows, with their photos, into
    another notebook of the subject."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, h = _heft_moderator(request, s, p, hid)
    ziel = s.get(Heft, _uuid(formular.get("ziel_heft"))) if _uuid(formular.get("ziel_heft")) \
        else None
    if ziel is None or ziel.klasse_id != k.id or ziel.id == h.id:
        return _heft_ansicht(request, s, p, k, h, [("fehler", "Bitte ein anderes Heft wählen.")],
                             400)
    dokumente = {}
    for a in entwuerfe.im_heft(s, k, h):
        if formular.get(f"zeile_{a.seite.id}") == "ja":
            for d in seiten.verbundene(s, a.teile or [a.seite], nur_in_app=False):
                dokumente[d.id] = d
    if not dokumente:
        return _heft_ansicht(request, s, p, k, h, [("fehler", "Bitte Zeilen mit Abschrift "
                                                              "markieren.")], 400)
    try:
        n = scans.eintraege_in_heft(s, konfiguration().scans, p.id, list(dokumente.values()),
                                    ziel)
    except scans.ScanFehler as e:
        s.rollback()
        return _heft_ansicht(request, s, p, k, h, [("fehler", str(e))], 400)
    s.commit()
    weiter = f"{oeffentlicher_pfad(request)}/konto/scans/hefte/{ziel.id}"
    return _heft_ansicht(request, s, p, k, h, [(
        "ok", f"{n} Eintrag/Einträge mit ihren Fotos jetzt in {ziel.fach.name} – {ziel.name}.",
        [(f"zu {ziel.name}", weiter)])] + _app_aktualisieren(s, k))


@router.post("/hefte/{hid}/thema-zuweisen")
async def heft_thema_zuweisen(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Moderators: the entries of the ticked rows into a topic."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, h = _heft_moderator(request, s, p, hid)
    from heftpilot_server.models import Thema
    wert = formular.get("ziel_thema", "")
    t = None
    if wert != "ohne":
        t = s.get(Thema, _uuid(wert)) if _uuid(wert) else None
        if t is None or t.heft_id != h.id:
            return _heft_ansicht(request, s, p, k, h, [("fehler", "Bitte ein Thema wählen.")], 400)
    dokumente, ohne_abschrift = {}, 0
    for a in entwuerfe.im_heft(s, k, h):
        if formular.get(f"zeile_{a.seite.id}") != "ja":
            continue
        verbunden = seiten.verbundene(s, a.teile or [a.seite], nur_in_app=False)
        for d in verbunden or ([a.abschrift] if a.abschrift else []):
            dokumente[d.id] = d
        if not verbunden and not a.abschrift:
            ohne_abschrift += 1
    if not dokumente:
        return _heft_ansicht(request, s, p, k, h, [("fehler", "Bitte Zeilen mit Abschrift "
                                                              "markieren.")], 400)
    n = themen.zuweisen(s, p.id, list(dokumente.values()), t)
    s.commit()
    meldungen = [("ok", f"{n} Eintrag/Einträge jetzt in „{themen.anzeige(t)}“.")]
    meldungen += _app_aktualisieren(s, k)
    if ohne_abschrift:
        meldungen.append(("hinweis", f"{ohne_abschrift} markierte Zeile(n) ohne Abschrift – das "
                                     "Thema kommt beim Abschreiben dazu."))
    return _heft_ansicht(request, s, p, k, h, meldungen)


@router.post("/hefte/{hid}/zusammen")
async def heft_zusammen(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Moderators: ticked rows of a notebook are one entry – their pages
    become the parts of the first one, then the editor with all photos."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    h = s.get(Heft, _uuid(hid)) if _uuid(hid) else None
    if h is None:
        raise HTTPException(404, "Dieses Heft gibt es nicht.")
    k = s.get(Klasse, h.klasse_id)
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Das können nur Moderatoren der Klasse.")
    if formular.get("ein_eintrag") != "ja":
        return _heft_ansicht(request, s, p, k, h, [(
            "hinweis", "Zum Zusammenfassen bitte bestätigen, dass die markierten Seiten ein "
                       "Eintrag sind – nichts geändert.")], 400)
    # rows in the order of the page, each with its pages in order
    liste: list[ScanSeite] = []
    for a in entwuerfe.im_heft(s, k, h):
        if formular.get(f"zeile_{a.seite.id}") == "ja":
            liste.extend(y for y in (a.teile or [a.seite]) if y not in liste)
    try:
        _, betroffen = seiten.zusammenfassen(s, p.id, liste)
    except seiten.SeitenFehler as e:
        s.rollback()
        return _heft_ansicht(request, s, p, k, h, [("fehler", str(e))], 400)
    s.commit()
    erste = liste[0]
    weiter = (f"{oeffentlicher_pfad(request)}/konto/bearbeiten/?klasse={k.ordner}"
              f"&scan={erste.original_id}&seite={erste.nr}")
    if not betroffen:
        return RedirectResponse(weiter, status_code=303)
    # entries of the pages that were spots of their own: one entry now – say so
    return _heft_ansicht(request, s, p, k, h, [
        ("ok", f"{len(liste)} Fotos sind jetzt ein Eintrag.", [("Zusammen abschreiben", weiter)]),
        ("hinweis", "Zu einzelnen dieser Seiten gab es schon Abschriften – sie stehen noch "
                    "für sich in der App. Inhalt in den gemeinsamen Eintrag übernehmen und "
                    "die einzelnen danach unter „Versionen“ in den Papierkorb legen:",
         [(f"„{d.titel}“ öffnen", f"{oeffentlicher_pfad(request)}/konto/bearbeiten/?klasse="
                                   f"{k.ordner}&pfad={quote(d.schluessel + '.md')}")
          for d in betroffen])])


@router.post("/stimmt-so")
async def stimmt_so(request: Request, s: Session = Depends(sitzung_api)):
    """Moderators: the new photo of a spot brings nothing new – it belongs
    to the transcription as it is (no new version, no approval)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, str(formular.get("seite", "")))
    if x.heftstelle is None:
        raise HTTPException(400, "Die Seite ist noch keiner Stelle zugeordnet.")
    k = s.get(Klasse, x.original.klasse_id)
    h = x.heftstelle.heft
    try:
        d = entwuerfe.stimmt_so(s, p.id, x.heftstelle)
    except entwuerfe.EntwurfFehler as e:
        s.rollback()
        return _heft_ansicht(request, s, p, k, h, [("fehler", str(e))], 400)
    s.commit()
    meldung = [("ok", f"Fotos gehören jetzt zu „{d.titel}“ – erledigt.")]
    if formular.get("zurueck") == "abschreiben":
        return abschreiben(request, k.ordner, s, meldung)
    return _heft_ansicht(request, s, p, k, h, meldung)


# dragging rows by their handle ≡ (mouse and touch, pointer events on the
# document – no pointer capture, which not every browser keeps); without
# script the arrows ↑↓ do the same. The new order goes to /ordnen as JSON.
ORDNEN_JS = """(function () {
  var ziel = document.getElementById('ordnen');
  if (!ziel) return;
  function senden(daten) {
    daten.csrf = ziel.getAttribute('data-csrf');
    return fetch(ziel.getAttribute('data-url'), {method: 'POST',
      body: new URLSearchParams(daten), headers: {'Accept': 'application/json'},
      credentials: 'same-origin'});
  }
  document.addEventListener('pointerdown', function (ev) {
    var griff = ev.target.closest('.griff');
    if (!griff) return;
    var zeile = griff.closest('[data-id]');
    var liste = zeile && zeile.parentElement;
    if (!liste || !liste.hasAttribute('data-ziehen')) return;
    var art = liste.getAttribute('data-ziehen');
    ev.preventDefault();
    zeile.classList.add('zieht');
    var bewegt = false;
    function weiter(e) {
      e.preventDefault();
      zeile.style.visibility = 'hidden';
      var unter = document.elementFromPoint(e.clientX, e.clientY);
      zeile.style.visibility = '';
      if (!unter) return;
      var andere = unter.closest('[data-id]');
      var kasten = unter.closest('[data-ziehen="' + art + '"]');
      document.querySelectorAll('.ablage').forEach(function (k) { k.classList.remove('ablage'); });
      (kasten || zeile.parentElement).classList.add('ablage');   // where it will land
      if (andere && andere !== zeile && andere.parentElement.getAttribute('data-ziehen') === art) {
        var r = andere.getBoundingClientRect();
        andere.parentElement.insertBefore(zeile, e.clientY > r.top + r.height / 2 ?
                                          andere.nextSibling : andere);
        bewegt = true;
      } else if (kasten && kasten !== zeile.parentElement && art === 'eintrag') {
        kasten.appendChild(zeile);            // an empty topic, or below its last row
        bewegt = true;
      }
    }
    function fertig() {
      document.removeEventListener('pointermove', weiter);
      document.removeEventListener('pointerup', fertig);
      document.removeEventListener('pointercancel', fertig);
      zeile.classList.remove('zieht');
      document.querySelectorAll('.ablage').forEach(function (k) { k.classList.remove('ablage'); });
      if (!bewegt) return;
      var kasten = zeile.parentElement;
      var ids = Array.prototype.map.call(kasten.querySelectorAll(':scope > [data-id]'),
                                         function (z) { return z.getAttribute('data-id'); });
      var daten = {art: art, reihenfolge: ids.join(','), id: zeile.getAttribute('data-id')};
      if (kasten.hasAttribute('data-thema')) daten.thema = kasten.getAttribute('data-thema');
      senden(daten).then(function (a) {
        if (!a.ok) { alert('Reihenfolge nicht gespeichert – bitte neu laden.'); }
        if (!a.ok || liste !== kasten) location.reload();   // headings and counts anew
      }).catch(function () {
        alert('Reihenfolge nicht gespeichert – keine Verbindung zum Server.');
        location.reload();
      });
    }
    // on the whole document: the pointer leaves the small handle at once
    document.addEventListener('pointermove', weiter);
    document.addEventListener('pointerup', fertig);
    document.addEventListener('pointercancel', fertig);
  });
})();
"""


# version of the script in its address: a changed script is loaded at once
ORDNEN_VERSION = __import__("hashlib").sha256(ORDNEN_JS.encode()).hexdigest()[:8]


@router.get("/ordnen.js")
def ordnen_js():
    return Response(ORDNEN_JS, media_type="text/javascript", headers={
        "Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.get("/weiter")
def weiter(request: Request, klasse: str | None = None):
    """Continue scanning (decision 2) is the top of „Fotos“ now: per notebook
    where to go on, the last pages and an upload into it."""
    return _zur(request, f"scans/?klasse={quote(klasse)}" if klasse else "scans/")


@router.get("/abschreiben")
def abschreiben(request: Request, klasse: str | None = None, s: Session = Depends(sitzung_api),
                meldungen: list | None = None, ok: str = ""):
    """Moderators: every uploaded page with its next step – place it in the
    notebook, transcribe it, approve the draft – and how to transcribe."""
    meldungen = (meldungen or []) + _ok(ok)
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse)
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Die Liste zum Abschreiben ist für Moderatoren der Klasse.")
    nach_stand: dict = {st: [] for st in entwuerfe.STAENDE}
    for a in entwuerfe.arbeitsliste(s, k):
        nach_stand[a.stand].append(a)
    nach_stand["erledigt"].reverse()             # newest done first
    return _seite(request, "konto_abschreiben.html", klasse=k, demo=scans.ist_demo(k),
                  meldungen=meldungen or [],
                  nach_stand=nach_stand, stelle_text=seiten.stelle_text,
                  ki_verbunden=s.scalar(select(Verbindung.id).where(
                      Verbindung.person_id == p.id).limit(1)) is not None,
                  ki_erlaubt=konfiguration().mcp_erlaubt(p.email),
                  kopieren_version=__import__(
                      "heftpilot_server.konto_bearbeiten", fromlist=["x"]).KOPIEREN_VERSION,
                  angemeldet_als=p.anzeigename)


def _themen_zeitraum(info: list[dict]) -> dict:
    """Per topic: first and last notebook day of its entries and their number."""
    erg: dict = {}
    for e in info:
        d = e["dokument"]
        if d.thema_id:
            von, bis, n = erg.get(d.thema_id, (None, None, 0))
            t = e["sortdatum"]
            if t:
                von, bis = min(von or t, t), max(bis or t, t)
            erg[d.thema_id] = (von, bis, n + 1)
    return erg


def _hervorheben_seite(request: Request, s: Session, p, k: Klasse, meldungen=None,
                       status: int = 200, versatz: int = 0, vorschlag_fuer: date | None = None):
    hefte = scans.hefte(s, k)
    themen_je_heft = [(x, themen.themen(s, x)) for x in hefte]
    heute = date.today()
    info = hervorheben.eintraege_info(s, k, heute)
    # entries grouped by subject (folded on the page), newest first
    je_fach: list[tuple[str, list[dict]]] = []
    for e in info:
        name = e["dokument"].fach.name
        if not je_fach or je_fach[-1][0] != name:
            je_fach.append((name, []))
        je_fach[-1][1].append(e)
    vorschlag = {}
    if vorschlag_fuer:
        vorschlag = {d.id: grund for d, grund in hervorheben.vorschlag(s, k, vorschlag_fuer, info)}
    alle = hervorheben.alle(s, k)
    laufend, gruppen = hervorheben.gruppen(alle)
    # the last weekly plan, to copy into a week without one
    letzter_plan = next((h for h in sorted(alle, key=lambda h: h.bis, reverse=True)
                         if h.plan), None)
    woche = hervorheben.montag(vorschlag_fuer) if vorschlag_fuer else None
    # a new plan: this week until Friday, from Saturday the next one
    plan_montag = hervorheben.montag(heute) + timedelta(weeks=1 if heute.weekday() > 4 else 0)
    return _seite(request, "konto_hervorheben.html", status, klasse=k,
                  plan_montag=plan_montag, plan_freitag=plan_montag + timedelta(days=4),
                  laufend=laufend, gruppen=gruppen, heute=heute,
                  zeitleiste=hervorheben.zeitleiste(s, k, heute, versatz), versatz=versatz,
                  letzter_plan=letzter_plan, je_fach=je_fach, vorschlag=vorschlag,
                  vorschlag_woche=woche,
                  vorschlag_freitag=woche + timedelta(days=4) if woche else None,
                  vorschlag_kw=woche.isocalendar()[1] if woche else None,
                  themen_zeitraum=_themen_zeitraum(info),
                  kein_plan=not hervorheben.plan_laeuft(s, k),
                  kein_plan_text=hervorheben.KEIN_PLAN,
                  themen_je_heft=[(h, ts) for h, ts in themen_je_heft if ts],
                  anzeige=themen.anzeige,
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/hervorheben")
def hervorheben_seite(request: Request, klasse: str | None = None, woche: int = 0,
                      vorschlag: str = "", s: Session = Depends(sitzung_api)):
    """Moderators: weekly plans and occasions (e.g. a test) with the topics
    and entries the app shows at the top until their date. [woche]: the time
    line [woche] blocks later (negative: earlier); [vorschlag]: a Monday –
    the form for a new plan comes ticked with a proposal for that week."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse)
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Hervorheben können nur Moderatoren der Klasse.")
    try:
        fuer = date.fromisoformat(vorschlag) if vorschlag else None
    except ValueError:
        fuer = None
    return _hervorheben_seite(request, s, p, k, versatz=max(-12, min(12, woche)),
                              vorschlag_fuer=fuer)


def _ziele_aus(s: Session, k: Klasse, formular: dict) -> tuple[list, list]:
    """Ticked topics (thema_<id>) and entries (dok_<id>) of class [k]."""
    from heftpilot_server.models import Dokument, Thema
    ts, ds = [], []
    for name, wert in formular.items():
        if wert != "ja":
            continue
        art, _, i = name.partition("_")
        if art == "thema" and _uuid(i):
            t = s.get(Thema, _uuid(i))
            if t is not None and s.get(Heft, t.heft_id).klasse_id == k.id:
                ts.append(t)
        elif art == "dok" and _uuid(i):
            d = s.get(Dokument, _uuid(i))
            if d is not None and d.klasse_id == k.id:
                ds.append(d)
    return ts, ds


@router.post("/hervorheben")
async def hervorheben_aendern(request: Request, s: Session = Depends(sitzung_api)):
    from heftpilot_server.models import Hervorhebung
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, formular.get("klasse"))
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Hervorheben können nur Moderatoren der Klasse.")
    aktion = formular.get("aktion", "neu")
    h = None
    if aktion != "neu":
        h = s.get(Hervorhebung, _uuid(formular.get("id"))) if _uuid(formular.get("id")) else None
        if h is None or h.klasse_id != k.id:
            raise HTTPException(404, "Diesen Wochenplan oder Test gibt es nicht (mehr).")
    try:
        if aktion == "neu":
            h = hervorheben.anlegen(s, p.id, k, formular.get("anlass", ""),
                                    formular.get("bis", ""),
                                    plan=formular.get("plan") == "ja")
            ts, ds = _ziele_aus(s, k, formular)
            hervorheben.hinzufuegen(s, p.id, h, ts, ds)
            meldung = (f"Wochenplan „{h.anlass}“ angelegt – bis {h.bis:%d.%m.%Y} geht „Los "
                       f"geht's“ in dieser Reihenfolge vor." if h.plan else
                       f"„{h.anlass}“ angelegt – bis {h.bis:%d.%m.%Y} oben in der App.")
        elif aktion == "kopieren":
            neu = hervorheben.kopieren(s, p.id, h, formular.get("bis", ""),
                                       anlass=formular.get("anlass") or None)
            meldung = f"„{neu.anlass}“ kopiert – bis {neu.bis:%d.%m.%Y}."
            h = neu
        elif aktion == "aendern":
            hervorheben.aendern(s, p.id, h, formular.get("anlass", ""), formular.get("bis", ""))
            meldung = f"„{h.anlass}“ geändert."
        elif aktion == "ziele":
            ts, ds = _ziele_aus(s, k, formular)
            n = hervorheben.hinzufuegen(s, p.id, h, ts, ds)
            meldung = f"{n} dazu bei „{h.anlass}“."
        elif aktion == "ziel_weg":
            hervorheben.ziel_entfernen(s, p.id, h, _uuid(formular.get("ziel")))
            meldung = f"Aus „{h.anlass}“ entfernt."
        elif aktion in ("ziel_hoch", "ziel_runter"):
            hervorheben.ziel_verschieben(s, p.id, h, _uuid(formular.get("ziel")),
                                         -1 if aktion == "ziel_hoch" else 1)
            meldung = f"Reihenfolge von „{h.anlass}“ geändert."
        elif aktion == "loeschen":
            if formular.get("bestaetigt") != "ja":
                return _hervorheben_seite(request, s, p, k, [("hinweis", "Zum Löschen bitte das "
                                                                         "Häkchen setzen.")])
            name = h.anlass
            hervorheben.loeschen(s, p.id, h)
            meldung = f"„{name}“ gelöscht."
        else:
            raise HTTPException(400, "Was soll geändert werden?")
    except hervorheben.HervorhebenFehler as e:
        s.rollback()
        return _hervorheben_seite(request, s, p, k, [("fehler", str(e))], 400)
    # a weekly plan ending on a Monday or weeks ahead lands in another week of the app
    warnungen = ([("hinweis", w) for w in hervorheben.plan_hinweise(h)]
                 if aktion in ("neu", "kopieren", "aendern") else [])
    s.commit()
    return _hervorheben_seite(request, s, p, k, [("ok", meldung)] + warnungen
                              + _app_aktualisieren(s, k))


@router.post("/hefte/{hid}/hervorheben")
async def heft_hervorheben(request: Request, hid: str, s: Session = Depends(sitzung_api)):
    """Moderators: the entries of the ticked rows into an occasion (a new
    one or one that is there)."""
    from heftpilot_server.models import Hervorhebung
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k, h = _heft_moderator(request, s, p, hid)
    dokumente = {}
    for a in entwuerfe.im_heft(s, k, h):
        if formular.get(f"zeile_{a.seite.id}") == "ja":
            for d in seiten.verbundene(s, a.teile or [a.seite]) or (
                    [a.abschrift] if a.abschrift else []):
                dokumente[d.id] = d
    if not dokumente:
        return _heft_ansicht(request, s, p, k, h, [("fehler", "Bitte Zeilen mit Abschrift "
                                                              "markieren.")], 400)
    try:
        wert = formular.get("anlass_id", "neu")
        if wert == "neu":
            x = hervorheben.anlegen(s, p.id, k, formular.get("anlass", ""),
                                    formular.get("bis", ""))
        else:
            x = s.get(Hervorhebung, _uuid(wert)) if _uuid(wert) else None
            if x is None or x.klasse_id != k.id:
                raise hervorheben.HervorhebenFehler("Bitte einen Wochenplan oder Test wählen.")
        n = hervorheben.hinzufuegen(s, p.id, x, [], list(dokumente.values()))
    except hervorheben.HervorhebenFehler as e:
        s.rollback()
        return _heft_ansicht(request, s, p, k, h, [("fehler", str(e))], 400)
    s.commit()
    seite = f"{oeffentlicher_pfad(request)}/konto/scans/hervorheben?klasse={k.ordner}"
    return _heft_ansicht(request, s, p, k, h, [
        ("ok", f"{n} Eintrag/Einträge bei „{x.anlass}“ (bis {x.bis:%d.%m.%Y}).",
         [("Wochenpläne und Tests ansehen", seite)])] + _app_aktualisieren(s, k))


@router.get("/dopplungen")
def dopplungen_seite(request: Request, klasse: str | None = None, fach: str | None = None,
                     s: Session = Depends(sitzung_api)):
    """Moderators: duplicates in the class – same photos, words, questions,
    nearly the same entries – as suggestions (the same list as MCP)."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse)
    if not scans.ist_moderator(s, p.id, k.id):
        raise HTTPException(403, "Die Dopplungen sehen nur Moderatoren der Klasse.")
    from heftpilot_server import dopplungen
    return _seite(request, "konto_dopplungen.html", klasse=k,
                  liste=dopplungen.finden(s, k, fach or None),
                  stelle_teil_text=seiten.stelle_teil_text, angemeldet_als=p.anzeigename)


@router.get("/seite/{sid}/bild")
def seite_bild(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, sid)
    pfad = konfiguration().scans / x.pfad
    if not pfad.is_file():
        raise HTTPException(404, "Die Datei fehlt auf dem Server.")
    return _bild(seiten.bild_fuer_ki(konfiguration().scans, x))


@router.get("/seite/{sid}/gross")
def seite_gross(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """A page in full size (tapping a photo): opened on its own, the phone
    zooms it with two fingers – no script needed. Same rights as the photo."""
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, sid)
    if not (konfiguration().scans / x.pfad).is_file():
        raise HTTPException(404, "Die Datei fehlt auf dem Server.")
    return _bild(seiten.bild_gross(konfiguration().scans, x), allein=True)


@router.post("/seite/{sid}/zuordnen")
async def seite_zuordnen(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: page number or date of a scan page."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, sid)
    o = s.get(Original, x.original_id)
    if not scans.ist_moderator(s, p.id, o.klasse_id):
        raise HTTPException(403, "Zuordnen können nur Moderatoren der Klasse.")
    try:
        nummer = int(formular["seite"]) if formular.get("seite", "").strip() else None
        datum = date.fromisoformat(formular["datum"]) if formular.get("datum") else None
        wert = formular.get("teil", "")
        stand = wert.startswith("stand:")
        wert = wert.removeprefix("stand:")
        teil = int(wert) if wert.isdigit() else None
        seiten.zuordnen(s, p.id, x, nummer, datum, teil, stand)
    except (ValueError, seiten.SeitenFehler) as e:
        s.rollback()
        meldung = str(e) if isinstance(e, seiten.SeitenFehler) else \
            "Seitenzahl als Zahl, Datum als Datum angeben"
        return _ansehen(request, s, p, o, [("fehler", meldung)], 400)
    s.commit()
    return zurueck(request, formular) or _zur(request, f"scans/{o.id}#seite-{x.nr}")


@router.post("/seite/{sid}/datum-bestaetigen")
async def datum_bestaetigen(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: an estimated date (K3) is right – one tap."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, sid)
    o = s.get(Original, x.original_id)
    if x.heftstelle is None:
        raise HTTPException(404)
    try:
        seiten.datum_bestaetigen(s, p.id, x.heftstelle)
    except seiten.SeitenFehler as e:
        return _ansehen(request, s, p, o, [("fehler", str(e))], 403)
    s.commit()
    return zurueck(request, formular) or _zur(request, f"scans/{o.id}#seite-{x.nr}")


@router.post("/seite/{sid}/anschluss")
async def anschluss(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: does the spot follow on from the one before (K4)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, sid)
    o = s.get(Original, x.original_id)
    if x.heftstelle is None:
        raise HTTPException(404)
    try:
        seiten.anschluss_setzen(s, p.id, x.heftstelle, formular.get("anschluss") or None,
                                formular.get("notiz"))
    except seiten.SeitenFehler as e:
        return _ansehen(request, s, p, o, [("fehler", str(e))], 400)
    s.commit()
    return zurueck(request, formular) or _zur(request, f"scans/{o.id}#seite-{x.nr}")


@router.post("/{sid}/zuordnen-alle")
async def zuordnen_alle(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: several pages of a scan at once – one entry over all of
    them (by date) or consecutive pages (by page number)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    if not scans.ist_moderator(s, p.id, o.klasse_id):
        raise HTTPException(403, "Zuordnen können nur Moderatoren der Klasse.")
    alle = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                     .order_by(ScanSeite.nr)).all()
    markiert = {k[6:] for k, v in formular.items() if k.startswith("seite_") and v == "ja"}
    liste = [x for x in alle if str(x.nr) in markiert] or alle
    try:
        nummer = int(formular["ab_seite"]) if formular.get("ab_seite", "").strip() else None
        datum = date.fromisoformat(formular["datum"]) if formular.get("datum") else None
        seiten.zuordnen_alle(s, p.id, liste, nummer, datum,
                             formular.get("art") == "ein_eintrag")
    except (ValueError, seiten.SeitenFehler) as e:
        s.rollback()
        meldung = str(e) if isinstance(e, seiten.SeitenFehler) else \
            "Seitenzahl als Zahl, Datum als Datum angeben"
        return _ansehen(request, s, p, o, [("fehler", meldung)], 400)
    s.commit()
    return _ansehen(request, s, p, o, [("ok", f"{len(liste)} Seiten zugeordnet. Jetzt „Alle "
                                              "zusammen abschreiben“.")])


@router.post("/{sid}/ohne-abschrift")
async def ohne_abschrift(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: ticked pages (or one page) need no transcription – with
    a reason – or the mark goes again."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    if not scans.ist_moderator(s, p.id, o.klasse_id):
        raise HTTPException(403, "Das können nur Moderatoren der Klasse.")
    alle = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                     .order_by(ScanSeite.nr)).all()
    markiert = {k[6:] for k, v in formular.items() if k.startswith("seite_") and v == "ja"}
    if formular.get("seite", "").isdigit():
        markiert.add(formular["seite"])
    liste = [x for x in alle if str(x.nr) in markiert] or (alle if len(alle) == 1 else [])
    grund = formular.get("grund") or None
    if grund == "aufheben":
        grund = None
    try:
        seiten.ohne_abschrift_setzen(s, p.id, liste, grund)
    except seiten.SeitenFehler as e:
        s.rollback()
        return _ansehen(request, s, p, o, [("fehler", str(e))], 400)
    s.commit()
    nrs = ", ".join(str(x.nr) for x in liste)
    text = (f"Seite(n) {nrs}: nicht abschreiben – {seiten.OHNE_ABSCHRIFT[grund]}." if grund else
            f"Seite(n) {nrs}: wieder zum Abschreiben.")
    return _ansehen(request, s, p, o, [("ok", text)])


@router.post("/seite/{sid}/teil")
async def seite_teil(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: the place of a photo among the photos of its spot."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    x = _scanseite(s, p.id, sid)
    o = s.get(Original, x.original_id)
    if not scans.ist_moderator(s, p.id, o.klasse_id):
        raise HTTPException(403, "Teile ändern können nur Moderatoren der Klasse.")
    try:
        seiten.teil_setzen(s, p.id, x, int(formular.get("teil", "0") or 0))
    except (ValueError, seiten.SeitenFehler) as e:
        s.rollback()
        return _ansehen(request, s, p, o, [("fehler", str(e))], 400)
    s.commit()
    return _zur(request, f"scans/{o.id}#seite-{x.nr}")


def _ansehen(request: Request, s: Session, p, o: Original, meldungen: list | None = None,
             status: int = 200, zurueck: str = ""):
    k = s.get(Klasse, o.klasse_id)
    liste = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                      .order_by(ScanSeite.nr)).all()
    # per placed page: the photos of its spot in their order (parts)
    stellen = {x.id: seiten.teile(s, x.heftstelle) for x in liste if x.heftstelle}
    # the approved entries transcribed from this scan – to read them (a
    # teacher only in her subjects)
    from heftpilot_server.models import Dokument, DokumentSeite
    lesbar = lehrkraft.lese_faecher(s, p.id, k)
    eintraege = [d for d in s.scalars(
        select(Dokument).join(DokumentSeite, DokumentSeite.dokument_id == Dokument.id)
        .where(DokumentSeite.scan_seite_id.in_([x.id for x in liste]),
               Dokument.status == "freigegeben").distinct())
        if lesbar is None or d.fach_id in lesbar]
    return _seite(request, "konto_scan.html", status, o=o, klasse=k, eintraege=eintraege,
                  moderator=scans.ist_moderator(s, p.id, k.id), stellen=stellen,
                  hefte=[h for h in scans.hefte(s, k) if not h.abgeschlossen or h.id == o.heft_id],
                  von=scans.name_von(s, o.hochgeladen_von), seiten=liste,
                  stelle_text=seiten.stelle_text, meldungen=meldungen or [],
                  gruende=seiten.OHNE_ABSCHRIFT, fenster=heftkalender.fenster_text(s, k, o),
                  anschluss_texte=seiten.ANSCHLUSS,
                  zustimmung_text=scans.ZUSTIMMUNGEN.get(o.zustimmung_fassung or "", ""),
                  eigener=o.hochgeladen_von == p.id, angemeldet_als=p.anzeigename,
                  zurueck=zurueck if zurueck in RUECKWEGE else "")


@router.get("/{sid}")
def ansehen(request: Request, sid: str, zurueck: str = "", s: Session = Depends(sitzung_api)):
    """One scan; [zurueck]: the list it was opened from (heft, fotos,
    abschreiben) – deleting it leads back there."""
    p, _ = person_voll(request, s)
    return _ansehen(request, s, p, _scan(s, p.id, sid), zurueck=zurueck)


RUECKWEGE = ("heft", "fotos", "abschreiben")


def _rueckweg(s: Session, p, o: Original, k: Klasse, zurueck: str) -> str:
    """Where to go after deleting scan [o] (23.10.2026): the list it came from
    (moderators without one: the notebook page), at the row next to it – the
    folded area around that row opens there (klappen.js). Called before
    deleting, while the scan is still in the lists."""
    moderator = scans.ist_moderator(s, p.id, k.id)
    if zurueck not in RUECKWEGE:
        zurueck = "heft" if moderator and o.heft_id else "fotos"
    ok = "&ok=" + quote("Scan gelöscht.")
    if zurueck == "abschreiben" and moderator:
        return f"scans/abschreiben?klasse={quote(k.ordner)}{ok}"
    if zurueck == "heft" and moderator and o.heft_id:
        h = s.get(Heft, o.heft_id)
        liste = entwuerfe.im_heft(s, k, h)
        _, gruppen = _gruppen(s, h, [a for a in liste if a.stand != "ausgelassen"])
        zeilen = [(t, a) for t, aufgaben in gruppen for a in aufgaben] + [
            ("ausgelassen", a) for a in liste if a.stand == "ausgelassen"]
        return f"scans/hefte/{h.id}?{ok[1:]}" + _nachbar(
            zeilen, lambda a: a.seite.original_id == o.id, lambda a: f"zeile-{a.seite.id}",
            lambda t: "nicht-abschreiben" if t == "ausgelassen"
            else f"thema-{t.id if t else 'ohne'}")
    reihe = [(o2.heft_id, o2) for o2 in scans.liste(s, p.id, k, None)]
    return f"scans/?klasse={quote(k.ordner)}{ok}" + _nachbar(
        reihe, lambda x: x.id == o.id, lambda x: f"foto-{x.id}",
        lambda hid: f"fotos-{hid or 'ohne'}")


def _nachbar(zeilen: list, ist_weg, zeile_id, gruppe_id) -> str:
    """The anchor of the row after the deleted ones (else the one before) in
    the same group; no row left there: the group itself."""
    stellen = [i for i, (_, x) in enumerate(zeilen) if ist_weg(x)]
    if not stellen:
        return ""
    gruppe = zeilen[stellen[0]][0]
    nach = [x for i, (g, x) in enumerate(zeilen) if i > stellen[0] and g == gruppe
            and not ist_weg(x)]
    vor = [x for i, (g, x) in enumerate(zeilen) if i < stellen[0] and g == gruppe
           and not ist_weg(x)]
    if nach or vor:
        return "#" + zeile_id(nach[0] if nach else vor[-1])
    return "#" + gruppe_id(gruppe)


@router.get("/{sid}/datei")
def datei(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    pfad = scans.datei(konfiguration().scans, o)
    if not pfad.is_file():
        raise HTTPException(404, "Die Datei fehlt auf dem Server.")
    endung = pfad.suffix
    return FileResponse(pfad, media_type=o.mime, headers={
        **{k: v for k, v in KONTO_KOPFZEILEN.items() if k != "Content-Security-Policy"},
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
                                   "; frame-ancestors 'self'",
        "Cache-Control": "private, no-store",
        "Content-Disposition": f'inline; filename="scan{endung}"'})


@router.post("/{sid}/sperren")
async def sperren(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    try:
        scans.sperren(s, p.id, o, formular.get("gesperrt") == "ja")
    except scans.ScanFehler as e:
        raise HTTPException(403, str(e)) from None
    s.commit()
    return _zur(request, f"scans/{o.id}")


def _hinweis_eintraege(request: Request, k: Klasse, betroffen: list) -> list:
    """A message with links to the entries whose photos moved: their header
    (notebook, page, date) should follow."""
    if not betroffen:
        return []
    links = [(f"„{d.titel}“ – Kopf anpassen",
              f"{oeffentlicher_pfad(request)}/konto/bearbeiten/?klasse={k.ordner}"
              f"&pfad={quote(d.schluessel + '.md')}") for d in betroffen]
    return [("hinweis", "Zu den verschobenen Seiten gibt es schon Abschriften. Sie stehen "
                        "noch am alten Platz – bitte Heft, Seite bzw. Datum im Kopf anpassen:",
             links)]


def _ziel_heft(s: Session, person_id: uuid.UUID, o: Original, formular: dict) -> Heft:
    """Target notebook from the form: an existing one, or „neu“ – a new
    notebook of the scan's subject with name and order from the form."""
    if formular.get("heft") == "neu":
        if not scans.ist_moderator(s, person_id, o.klasse_id):
            raise scans.ScanFehler("Hefte anlegen können nur Moderatoren der Klasse.")
        if formular.get("ordnung") not in ("seite", "datum"):
            raise scans.ScanFehler("Neues Heft: bitte wählen, ob es nach Datum oder nach "
                                   "Seitenzahl geordnet ist.")
        return scans.heft_anlegen(s, person_id, s.get(Klasse, o.klasse_id), o.fach_id,
                                  formular.get("name", ""), formular["ordnung"])
    h = s.get(Heft, _uuid(formular.get("heft"))) if _uuid(formular.get("heft")) else None
    if h is None:
        raise HTTPException(404, "Dieses Heft gibt es nicht.")
    return h


@router.post("/{sid}/heft")
async def heft_wechseln(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: the scan belongs into another notebook (also a new one)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    try:
        h = _ziel_heft(s, p.id, o, formular)
        betroffen = scans.heft_wechseln(s, p.id, o, h)
    except scans.ScanFehler as e:
        s.rollback()
        return _ansehen(request, s, p, o, [("fehler", str(e))], 400)
    s.commit()
    k = s.get(Klasse, o.klasse_id)
    return _ansehen(request, s, p, o, [("ok", f"Jetzt in {h.fach.name} – {h.name}. Bitte die "
                                              "Seiten neu zuordnen.")]
                    + _hinweis_eintraege(request, k, betroffen))


@router.post("/{sid}/heft-bestaetigen")
async def heft_bestaetigen(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: a scan uploaded as „Heft weiß ich nicht“ stays where it is."""
    await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    try:
        scans.heft_bestaetigen(s, p.id, o)
    except scans.ScanFehler as e:
        return _ansehen(request, s, p, o, [("fehler", str(e))], 403)
    s.commit()
    return _ansehen(request, s, p, o, [("ok", f"Bleibt in {o.heft.fach.name} – {o.heft.name}.")])


@router.post("/{sid}/seiten-verschieben")
async def seiten_verschieben(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """Moderators: some pages of a PDF into another notebook (also a new
    one) – they become a scan of their own there."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    nrs = {int(k[6:]) for k, v in formular.items()
           if k.startswith("seite_") and k[6:].isdigit() and v == "ja"}
    try:
        h = _ziel_heft(s, p.id, o, formular)
        neu, betroffen = scans.seiten_verschieben(s, konfiguration().scans, p.id, o, nrs, h)
    except scans.ScanFehler as e:
        s.rollback()
        return _ansehen(request, s, p, o, [("fehler", str(e))], 400)
    s.commit()
    seiten_text = ", ".join(str(n) for n in sorted(nrs))
    return _ansehen(request, s, p, neu, [("ok", f"Seite(n) {seiten_text} sind jetzt ein eigener "
                                                f"Scan in {h.fach.name} – {h.name}. Bitte hier "
                                                "zuordnen.")]
                    + _hinweis_eintraege(request, s.get(Klasse, o.klasse_id), betroffen))


@router.post("/{sid}/seite-loeschen")
async def seite_loeschen(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    """One page of a PDF away (e.g. a page of the textbook)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    if formular.get("bestaetigt") != "ja":
        return _ansehen(request, s, p, o, [("hinweis", "Zum Löschen bitte das Häkchen „Ja, … "
                                                       "endgültig löschen“ setzen.")])
    nrs = {int(k[6:]) for k, v in formular.items()
           if k.startswith("seite_") and k[6:].isdigit() and v == "ja"}
    if formular.get("seite", "").isdigit():
        nrs.add(int(formular["seite"]))
    try:
        scans.seiten_loeschen(s, konfiguration().scans, p.id, o, nrs)
    except scans.ScanFehler as e:
        s.rollback()
        return _ansehen(request, s, p, o, [("fehler", str(e))], 400)
    s.commit()
    text = ", ".join(str(n) for n in sorted(nrs))
    return _ansehen(request, s, p, o, [("ok", f"Seite(n) {text} gelöscht – auch aus der "
                                              "PDF-Datei. Die übrigen rücken nach.")])


@router.post("/{sid}/loeschen")
async def loeschen(request: Request, sid: str, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    o = _scan(s, p.id, sid)
    k = s.get(Klasse, o.klasse_id)
    if formular.get("bestaetigt") != "ja":
        return _zur(request, f"scans/{o.id}")
    weg = _rueckweg(s, p, o, k, str(formular.get("zurueck", "")))
    try:
        scans.loeschen(s, konfiguration().scans, p.id, o)
    except scans.ScanFehler as e:
        raise HTTPException(403, str(e)) from None
    s.commit()
    return _zur(request, weg)


# ------------------------------------------------------------ upload links

def _link(s: Session, token: str):
    link = scans.link_finden(s, token)
    if link is None:
        raise HTTPException(404, "Dieser Upload-Link ist abgelaufen oder ungültig. Einen neuen "
                                 "gibt es im KI-Programm.")
    return link


def _link_seite(request: Request, s: Session, token: str, link, meldungen=None,
                status: int = 200):
    k = s.get(Klasse, link.klasse_id)
    offen = [h for h in scans.hefte(s, k, offen=True)
             if not link.fach_id or h.fach_id == link.fach_id]
    faecher = [f for f in scans.faecher(s, k) if not link.fach_id or f.id == link.fach_id]
    ohne_heft = [f for f in faecher if f.id not in {h.fach_id for h in offen}]
    vorbelegt = str(link.heft_id or scans.zuletzt_genutztes_heft(s, link.person_id, k) or "")
    s.commit()     # subjects added by faecher()
    kopf = {**KONTO_KOPFZEILEN, "Referrer-Policy": "no-referrer"}
    return _seite(request, "konto_hochladen.html", status, kopfzeilen=kopf, klasse=k,
                  demo=scans.ist_demo(k),
                  token=token, offen=offen, ohne_heft=ohne_heft, vorbelegt=vorbelegt,
                  auswahl=scans.heft_auswahl(offen, ohne_heft),
                  bis=an.utc(link.gueltig_bis), meldungen=meldungen or [],
                  zustimmung=ZUSTIMMUNG, max_mb=scans.MAX_BYTES // (1024 * 1024),
                  max_dateien=MAX_DATEIEN, von=scans.name_von(s, link.person_id),
                  bedingungen_ok=bedingungen.bestaetigt(s.get(Person, link.person_id)))


@hochladen_router.get("/{token}")
def link_formular(request: Request, token: str, s: Session = Depends(sitzung_api)):
    return _link_seite(request, s, token, _link(s, token))


@hochladen_router.post("/{token}")
async def link_hochladen(request: Request, token: str, s: Session = Depends(sitzung_api)):
    """No CSRF token: the permission is the token in the address, not a
    cookie, so a foreign page cannot use it without knowing it."""
    link = _link(s, token)
    k = s.get(Klasse, link.klasse_id)
    p = s.get(Person, link.person_id)
    json_ = "application/json" in request.headers.get("accept", "")
    formular = await request.form(max_files=MAX_DATEIEN, max_fields=20)
    dateien = [d for d in formular.getlist("dateien") if getattr(d, "filename", None)]
    ergebnisse, meldungen = [], []
    if not dateien:
        meldungen.append(("fehler", "Bitte mindestens eine Datei auswählen."))
    elif formular.get("zustimmung") != "ja":
        meldungen.append(("fehler", "Bitte vorher bestätigen, was auf den Scans zu sehen ist."))
    elif fehlt := bedingungen.beim_hochladen(s, p, formular):
        meldungen.append(("fehler", fehlt))
        ergebnisse.append({"fehler": fehlt})
    else:
        wahl = str(formular.get("heft") or "") or (str(link.heft_id) if link.heft_id else
                                                  f"neu:{link.fach_id}" if link.fach_id else "")
        unklar = scans.heft_unklar(wahl)
        try:
            heft = scans.heft_waehlen(s, p.id, k, wahl)
            if link.fach_id and heft.fach_id != link.fach_id:
                raise scans.ScanFehler("Dieser Link gilt nur für ein anderes Fach.")
        except scans.ScanFehler as e:
            meldungen.append(("fehler", str(e)))
            dateien = []
        for d in dateien:
            daten = await d.read(scans.MAX_BYTES + 1)
            try:
                e = scans.speichern(s, konfiguration().scans, p, k, heft, daten, unklar=unklar)
            except scans.ScanFehler as fehler:
                meldungen.append(("fehler", f"{d.filename}: {fehler}"))
                ergebnisse.append({"datei": d.filename, "fehler": str(fehler)})
                continue
            o = e.original
            if e.neu:
                o.datum_vorschlag = _datum_vorschlag(formular)
                if heft.ordnung == "seite":
                    o.seite_vorschlag = _seite_vorschlag(formular)
                wo = (f"{heft.fach.name}, Heft noch offen – ein Moderator ordnet es zu"
                      if unklar else f"{heft.fach.name}, {heft.name}")
                # straight to the photo: look at it or delete it at once (27.11.2026)
                meldungen.append(("ok", f"{d.filename}: gespeichert ({wo})", [
                    ("Ansehen oder löschen",
                     f"{oeffentlicher_pfad(request)}/konto/scans/{e.original.id}")]))
            else:
                meldungen.append(("hinweis", f"{d.filename}: schon da"))
            hinweise = [_treffer_text(s, d.filename, o, t) for t in e.treffer]
            if e.neu and (h := heftkalender.fenster_hinweis(s, k, o)) and \
                    ("hinweis", h) not in meldungen:
                hinweise.append(h)
            for h in hinweise:
                meldungen.append(("hinweis", h))
            ergebnisse.append({"datei": d.filename, "scan_id": str(o.id), "neu": e.neu,
                               "heft": f"{heft.fach.name} – {heft.name}",
                               "seiten": o.seiten, "hinweise": hinweise})
        s.commit()
    status = 400 if meldungen and all(m[0] == "fehler" for m in meldungen) else 200
    if json_:
        return JSONResponse({"ergebnisse": ergebnisse,
                             "fehler": [m[1] for m in meldungen if m[0] == "fehler"]},
                            status_code=status, headers={"Cache-Control": "no-store"})
    return _link_seite(request, s, token, link, meldungen, status)
