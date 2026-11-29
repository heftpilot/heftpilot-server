"""Draft pages under /konto/entwuerfe (MCP part M3a).

Moderators see the drafts of their classes, with a preview, the changes
against the current version and the scans the draft comes from, and
approve or reject them (four eyes as soon as a class has more than one
moderator; rules in `entwuerfe`). In a git class the approved file is
downloaded and committed to the class repo. A draft without a scan says so
and takes the photos on its page; approving without one needs a
confirmation.
"""
import difflib
import logging
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from markupsafe import Markup, escape
from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import anmeldung as an
from heftpilot_server import ausgabe, bedingungen, entwuerfe, lehrkraft, medien, scans, seiten
from heftpilot_server.config import einstellungen as konfiguration
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import (KONTO_KOPFZEILEN, _gepruefter, _seite, _zur,
                                    person_voll)
from heftpilot_server.konto_scans import MAX_DATEIEN
from heftpilot_server.konto_vorschau import mit_rahmen
from heftpilot_server.lesen import markdown_html
from heftpilot_server.lesen import vorlagen as _vorlagen

# pages name a draft by its title, not its file (27.11.2026)
_vorlagen.env.filters["entwurf_titel"] = entwuerfe.titel
from heftpilot_server.models import (Dokument, DokumentVersion, Entwurf, Klasse, Original,
                                     Person, ScanSeite)

router = APIRouter(prefix="/konto/entwuerfe")
log = logging.getLogger(__name__)


def _name(s: Session, person_id) -> str:
    p = s.get(Person, person_id) if person_id else None
    return p.anzeigename if p else "gelöschtes Konto"


def _entwurf(s: Session, person_id: uuid.UUID, eid: str) -> Entwurf:
    try:
        e = s.get(Entwurf, uuid.UUID(eid))
    except ValueError:
        e = None
    if e is None or not entwuerfe.darf_bearbeiten(s, person_id, e.klasse_id, e.pfad):
        raise HTTPException(404, "Diesen Entwurf gibt es nicht (oder nicht für dieses Konto).")
    return e


def _unterschiede(alt: str, neu: str) -> list[tuple[str, str]]:
    """Lines of a unified diff as (kind, text): + new, - old, @ position."""
    zeilen = []
    for z in list(difflib.unified_diff(alt.splitlines(), neu.splitlines(), lineterm="",
                                       n=2))[2:]:
        art = {"+": "plus", "-": "minus", "@": "stelle"}.get(z[:1], "")
        zeilen.append((art, z))
    return zeilen


@router.get("/")
def uebersicht(request: Request, s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    bearbeitbar = lehrkraft.bearbeitbare_klassen(s, p.id)
    if not bearbeitbar:
        raise HTTPException(403, "Entwürfe sehen nur Moderatoren einer Klasse und Lehrkräfte.")
    # per class: open drafts on top, the decided ones folded below
    alle = entwuerfe.liste(s, p.id)
    klassen = []
    for k in bearbeitbar:
        eigene = [(e, _autoren(s, e)) for e in alle if e.klasse_id == k.id]
        moderator = scans.ist_moderator(s, p.id, k.id)
        klassen.append({"klasse": k,
                        "offen": [x for x in eigene if x[0].status == "offen"],
                        "erledigt": [x for x in eigene if x[0].status != "offen"][:200],
                        # the wastebasket of the class is for moderators
                        "papierkorb": len(entwuerfe.papierkorb(s, k)) if moderator else 0,
                        "faecher": None if moderator else
                        lehrkraft.faecher_text(s, lehrkraft.lehr_faecher(s, p.id, k.id))})
    return _seite(request, "konto_entwuerfe.html", klassen=klassen,
                  angemeldet_als=p.anzeigename)


def _autoren(s: Session, e: Entwurf) -> str:
    return ", ".join(_name(s, x) for x in entwuerfe.autoren(e)) or "gelöschtes Konto"


def _klasse(s: Session, person_id: uuid.UUID, ordner: str) -> Klasse:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None or not scans.ist_moderator(s, person_id, k.id):
        raise HTTPException(403, "Den Papierkorb sehen nur Moderatoren der Klasse.")
    return k


def _papierkorb(request: Request, s: Session, p, k: Klasse, meldungen=None, status: int = 200):
    liste = [(x, _name(s, x.von) if x.von else "", isinstance(x.was, Entwurf))
             for x in entwuerfe.papierkorb(s, k)]
    return _seite(request, "konto_papierkorb.html", status, klasse=k, liste=liste,
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/papierkorb")
def papierkorb(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    """Wastebasket of a class: entries taken out of the app and deleted
    drafts – back, or gone for good."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    return _papierkorb(request, s, p, _klasse(s, p.id, klasse))


@router.post("/papierkorb")
async def papierkorb_aendern(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    art, _, xid = str(formular.get("was", "")).partition(":")
    try:
        x = s.get(Entwurf if art == "entwurf" else Dokument, uuid.UUID(xid))
    except ValueError:
        x = None
    if x is None or x.klasse_id != k.id or art not in ("entwurf", "eintrag"):
        raise HTTPException(404, "Das gibt es nicht (mehr) im Papierkorb.")
    aktion = formular.get("aktion")
    try:
        if aktion == "endgueltig":
            if formular.get("bestaetigt") != "ja":
                return _papierkorb(request, s, p, k, [("hinweis", "Zum endgültigen Löschen "
                                                                  "bitte das Häkchen setzen.")])
            name = entwuerfe.endgueltig_loeschen(s, p.id, x)
            meldungen = [("ok", f"„{name}“ ist endgültig gelöscht.")]
        elif art == "entwurf":
            entwuerfe.entwurf_loeschen(s, p.id, x, zurueck=True)
            meldungen = [("ok", f"Entwurf {x.pfad} ist wieder in der Liste der Entwürfe.")]
        else:
            entwuerfe.sichtbarkeit(s, p.id, x, True)
            meldungen = [("ok", f"„{x.titel}“ ist wieder in der App.")]
    except entwuerfe.EntwurfFehler as f:
        s.rollback()
        return _papierkorb(request, s, p, k, [("fehler", str(f))], 400)
    s.commit()
    if art == "eintrag" and aktion != "endgueltig":
        try:
            ausgabe.veroeffentlichen(s, k, konfiguration().www, konfiguration().inhalte)
            meldungen.append(("ok", AKTUALISIEREN))
        except (ausgabe.AusgabeFehler, LookupError, OSError) as f:
            meldungen.append(("fehler", f"App-Pakete nicht gebaut: {f} – bitte dem Betreiber "
                                        "melden."))
    return _papierkorb(request, s, p, k, meldungen)


def _ansehen(request: Request, s: Session, p, e: Entwurf, meldungen=None, status: int = 200):
    k = s.get(Klasse, e.klasse_id)
    d = entwuerfe.dokument_zu(s, k, e.pfad)
    # what the draft is compared with: an open one with what is in the app
    # now (that is what approving changes), a decided one with the version
    # it was based on (after the approval the app has the draft itself)
    vergleich = (d.version if e.status == "offen" else e.basis_version) if d else None
    alt = s.get(DokumentVersion, (d.id, vergleich)) if vergleich else None
    veraltet = bool(d and e.basis_version and e.status == "offen" and e.basis_version != d.version)
    kopf, rumpf = fmt.kopf_lesen(e.markdown)
    text = rumpf or ""
    seiten_ = []
    for sid in e.scans or []:
        o = s.get(Original, uuid.UUID(sid))
        if o is not None and o.klasse_id == k.id:
            seiten_ += s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                                 .order_by(ScanSeite.nr)).all()
    fotos, uebrige = entwuerfe.fotos_des_entwurfs(s, e)
    # what comes next in this notebook (after saving and approving)
    heft, stelle = entwuerfe.ort(s, e)
    naechste = entwuerfe.naechste_stelle(s, k, heft, stelle) if heft else None
    zahlen = entwuerfe.zaehler(entwuerfe.im_heft(s, k, heft)) if heft else None
    # nothing left in this notebook: what is still to transcribe in the others
    zu_tun = entwuerfe.offen_zu_tun(s, k) if not naechste and scans.ist_moderator(s, p.id, k.id) \
        else 0
    grund = entwuerfe.darf_freigeben(s, p.id, e) if e.status == "offen" else None
    if e.geloescht is not None:
        grund = "Dieser Entwurf liegt im Papierkorb."
    naechster, noch_offen = _naechster(s, p.id, e) if e.status != "offen" or grund \
        else (None, 0)
    meldungen = list(meldungen or [])
    if e.status == "offen" and kopf and (kopf.get("thema") or kopf.get("themanummer")):
        from heftpilot_server import themen
        h = themen.heft_von(s, k, kopf.get("fach", ""), int(kopf.get("heft") or 1))
        namen = {(t.nummer or "", t.name.lower()) for t in themen.themen(s, h)} if h else set()
        nr, name = str(kopf.get("themanummer") or ""), str(kopf.get("thema") or "")
        if not any((nr and nr == n) or (not nr and name.lower() == m) for n, m in namen):
            meldungen.append(("hinweis", f"Neues Thema „{(nr + ' ' + name).strip()}“ – es wird "
                                         "mit der Freigabe im Heft angelegt."))
    text, karten_ = karten_vorschau(text)
    mit_video = any(m["art"] == "youtube" for c in karten_ for m in c["vorne"] + c["hinten"])
    return _seite(request, "konto_entwurf.html", status,
                  # the web app embedded (preview), YouTube players of cards
                  kopfzeilen=mit_rahmen(VIDEO_KOPFZEILEN if mit_video else KONTO_KOPFZEILEN),
                  karten=karten_,
                  # the raw cards in the same order, for „ändern“ (27.11.2026)
                  karten_roh=__import__("heftpilot_server.karte_aendern",
                                        fromlist=["x"]).liste(e.markdown),
                  e=e, klasse=k, kopf=kopf or {},
                  # the entry as it is in the app now (to compare before approving)
                  eintrag=d if d is not None and d.status == "freigegeben" else None,
                  vorschau=markdown_html(text), alt=alt,
                  fachname=fmt.fachname(kopf["fach"]) if kopf and kopf.get("fach") else "",
                  unterschiede=_unterschiede(alt.markdown_komplett, e.markdown) if alt else [],
                  veraltet=veraltet,
                  seiten=seiten_, fotos=fotos, uebrige=uebrige, heft=heft,
                  naechste=naechste, zahlen=zahlen, stelle_text=seiten.stelle_text,
                  von=_autoren(s, e),
                  geloescht_von=_name(s, e.geloescht_von) if e.geloescht_von else "",
                  entschieden_von=_name(s, e.entschieden_von) if e.entschieden_von else None,
                  grund=grund, vier_augen=entwuerfe.moderatoren(s, k) > 1,
                  andere_moderatoren=max(entwuerfe.moderatoren(s, k) - 1, 0),
                  naechster=naechster, noch_offen=noch_offen, zu_tun=zu_tun,
                  selbst=e.status == "offen" and entwuerfe.ohne_zweite_pruefung(s, p.id, e),
                  eigenes_material=e.status == "offen" and entwuerfe.eigenes_material(s, p.id, e),
                  zustimmung=scans.ZUSTIMMUNG, bedingungen_ok=bedingungen.bestaetigt(p),
                  probe=_probe_link(k, e),
                  meldungen=meldungen, angemeldet_als=p.anzeigename)


def _probe_link(k: Klasse, e: Entwurf) -> str:
    """„In dieser App ausprobieren“ (probe.py): the app's own scheme with the
    address of the draft's package and its id (plan-entwurf-ausprobieren)."""
    from urllib.parse import quote
    basis = konfiguration().basis_url.rstrip("/")
    adresse = f"{basis}/api/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/"
    return (f"heftpilot://probe?basis={quote(adresse, safe='')}&entwurf={e.id}"
            f"&klasse={quote(k.gruppe.kennung, safe='')}")


# the draft page may show the YouTube player to check a video before
# approving (21.10.2026) – only from youtube-nocookie, only that page
VIDEO_KOPFZEILEN = {**KONTO_KOPFZEILEN,
                    "Content-Security-Policy": KONTO_KOPFZEILEN["Content-Security-Policy"]
                    + "; frame-src https://www.youtube-nocookie.com"}
_MEDIUM = re.compile(r'^(?P<b>[BTV]):\s*(?P<ziel>\S+)\s+"Quelle:\s*(?P<quelle>[^"]*)"')
_LUECKE = re.compile(r"\[([^\[\]\n]+)\]")
MEDIEN_NAMEN = {"B": "Bild", "T": "Ton", "V": "Video"}


def _luecken(text: str) -> Markup:
    """An answer with its gaps marked (what the child types in)."""
    return Markup(_LUECKE.sub(r"<u>\1</u>", str(escape(text))))


def karten_vorschau(rumpf: str) -> tuple[str, list[dict]]:
    """The text of a draft without its cards, and the cards as on the
    reading page – question, media (a YouTube video to watch), answer with
    the gaps, the wrong answers – instead of the raw lines (21.10.2026).
    Only for looking at it; the format check stays in heftpilot_format."""
    teile = re.split(r"^(## .*)$", rumpf, flags=re.M)
    text, karten_, in_karten = [teile[0]], [], False
    for i in range(1, len(teile), 2):
        in_karten = teile[i][3:].strip().lower() == "karten"
        if not in_karten:
            text.append(teile[i] + teile[i + 1])
            continue
        k = None
        for zeile in teile[i + 1].splitlines():
            z = zeile.strip()
            if z.startswith("- F:"):
                k = {"frage": z[4:].strip(), "antwort": None, "richtig": [], "falsch": [],
                     "vorne": [], "hinten": []}
                karten_.append(k)
            elif k is None or not z:
                continue
            elif z.startswith("A:"):
                k["antwort"] = _luecken(z[2:].strip())
            elif z.startswith(("R:", "X:")):
                k["richtig" if z[0] == "R" else "falsch"] = [
                    x.strip() for x in z[2:].split("|") if x.strip()]
            elif m := _MEDIUM.match(z):
                ziel = m.group("ziel")
                youtube = ziel.startswith("youtube:") and m.group("b") == "V"
                name = ziel.split(":", 1)[1] if ziel.startswith("server:") else \
                    ziel.removeprefix("medien/") if ziel.startswith("medien/") else None
                (k["hinten"] if k["antwort"] is not None else k["vorne"]).append(
                    {"art": "youtube" if youtube else MEDIEN_NAMEN[m.group("b")],
                     "id": ziel[len("youtube:"):] if youtube else ziel,
                     # a file of the media store or the class repo, to show
                     "name": None if youtube or not name or "/" in name else name,
                     "quelle": m.group("quelle").strip()})
    return "".join(text), karten_


def _naechster(s: Session, person_id: uuid.UUID, e: Entwurf) -> tuple[Entwurf | None, int]:
    """The next open draft of the class of [e] (first one the person may
    approve with four eyes, i.e. not her own) and how many are open – to
    approve several in a row without going back to the list (21.10.2026)."""
    offen = [x for x in entwuerfe.liste(s, person_id, offen=True)
             if x.klasse_id == e.klasse_id and x.id != e.id]
    darf = [x for x in offen if entwuerfe.darf_freigeben(s, person_id, x) is None
            and not entwuerfe.ohne_zweite_pruefung(s, person_id, x)]
    return (darf or offen or [None])[0], len(offen)


# ------------------------------------------- all open drafts at once (12.11.)

def _sammel_klasse(s: Session, person_id: uuid.UUID, ordner: str) -> Klasse:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None or k not in lehrkraft.bearbeitbare_klassen(s, person_id):
        raise HTTPException(404, "Diese Klasse gibt es nicht (oder nicht für dieses Konto).")
    return k


def _sammel_liste(s: Session, person_id: uuid.UUID, k: Klasse) -> list[dict]:
    """The open drafts of [k] this person may approve, each with its
    changes against the app and its photos – what the single page shows,
    one below the other."""
    erg = []
    for e in entwuerfe.liste(s, person_id):
        if e.klasse_id != k.id or e.status != "offen" or e.geloescht is not None or \
                entwuerfe.darf_freigeben(s, person_id, e):
            continue
        d = entwuerfe.dokument_zu(s, k, e.pfad)
        alt = s.get(DokumentVersion, (d.id, d.version)) if d else None
        fotos, _ = entwuerfe.fotos_des_entwurfs(s, e)
        erg.append({"e": e, "neu": alt is None, "von": _autoren(s, e), "fotos": fotos,
                    "unterschiede": _unterschiede(alt.markdown_komplett, e.markdown)
                    if alt else [("plus", z) for z in e.markdown.splitlines()],
                    "selbst": entwuerfe.ohne_zweite_pruefung(s, person_id, e),
                    "ohne_scan": not fotos and not entwuerfe.eigenes_material(s, person_id, e)})
    return erg


def _sammel_seite(request: Request, s: Session, p, k: Klasse, meldungen=None,
                  status: int = 200):
    liste = _sammel_liste(s, p.id, k)
    return _seite(request, "konto_entwuerfe_alle.html", status, klasse=k, liste=liste,
                  selbst=any(x["selbst"] for x in liste),
                  ohne_scan=any(x["ohne_scan"] for x in liste),
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/alle")
def alle(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    """All open drafts of a class on one page – checked and approved with one
    button (two pages of a vocabulary book: one approval, 12.11.2026)."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    return _sammel_seite(request, s, p, _sammel_klasse(s, p.id, klasse))


@router.post("/alle")
async def alle_freigeben(request: Request, s: Session = Depends(sitzung_api)):
    """Approve the ticked drafts; each one as on its own page (same rules and
    confirmations), the packages and the mail once at the end."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _sammel_klasse(s, p.id, str(formular.get("klasse", "")))
    gewaehlt = {n[2:] for n, v in formular.items() if n.startswith("e_") and v == "ja"}
    meldungen, freigegeben = [], []
    for x in _sammel_liste(s, p.id, k):
        e = x["e"]
        if str(e.id) not in gewaehlt:
            continue
        try:
            was = entwuerfe.freigeben(s, p.id, e, konfiguration().inhalte,
                                      formular.get("ohne_zweite_pruefung") == "ja",
                                      formular.get("ohne_scan") == "ja")
        except entwuerfe.EntwurfFehler as f:
            s.rollback()
            meldungen.append(("fehler", f"{e.pfad}: {f}"))
            continue
        s.commit()
        meldungen.append(("ok", f"{e.pfad}: {was}"))
        freigegeben.append(e)
    if not gewaehlt:
        meldungen.append(("fehler", "Bitte mindestens einen Entwurf anhaken."))
    if freigegeben and k.quelle == "db":
        meldungen += nach_freigabe(s, k, freigegeben)
    status = 400 if meldungen and all(m[0] == "fehler" for m in meldungen) else 200
    return _sammel_seite(request, s, p, k, meldungen, status)


@router.get("/{eid}")
def ansehen(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    return _ansehen(request, s, p, _entwurf(s, p.id, eid))


@router.get("/{eid}/datei")
def datei(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    """The draft as a file, to commit to the class repo of a git class."""
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    name = e.pfad.rsplit("/", 1)[-1]
    return Response(e.markdown.encode("utf-8"), media_type="text/markdown; charset=utf-8",
                    headers={**{k: v for k, v in KONTO_KOPFZEILEN.items()
                                if k != "Content-Security-Policy"},
                             "Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/{eid}/freigeben")
async def freigeben(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    try:
        was = entwuerfe.freigeben(s, p.id, e, konfiguration().inhalte,
                                  formular.get("ohne_zweite_pruefung") == "ja",
                                  formular.get("ohne_scan") == "ja")
    except entwuerfe.EntwurfFehler as f:
        s.rollback()
        return _ansehen(request, s, p, e, [("fehler", str(f))], 400)
    s.commit()
    meldungen = [("ok", f"„{entwuerfe.titel(e)}“: {was}")]
    k = s.get(Klasse, e.klasse_id)
    if k.quelle == "db":
        meldungen += nach_freigabe(s, k, e)
    return _ansehen(request, s, p, e, meldungen)


@router.post("/{eid}/scans")
async def scans_hochladen(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    """Photos of the notebook page for this draft: into the scan archive of
    the class and linked to the draft – also after the approval. Needed
    because a photo attached in the chat of an AI program never reaches the
    server."""
    p, _ = person_voll(request, s)
    formular = await request.form(max_files=MAX_DATEIEN, max_fields=20)
    if not an.csrf_ok(request, {"csrf": str(formular.get("csrf", ""))}):
        raise HTTPException(403, "Das Formular ist abgelaufen – bitte die Seite neu laden.")
    e = _entwurf(s, p.id, eid)
    k = s.get(Klasse, e.klasse_id)
    dateien = [d for d in formular.getlist("dateien") if getattr(d, "filename", None)]
    if not dateien:
        return _ansehen(request, s, p, e, [("fehler", "Bitte mindestens eine Datei "
                                                      "auswählen.")], 400)
    if formular.get("zustimmung") != "ja":
        return _ansehen(request, s, p, e, [("fehler", "Bitte vorher bestätigen, was auf den "
                                                      "Scans zu sehen ist.")], 400)
    if fehlt := bedingungen.beim_hochladen(s, p, formular):
        return _ansehen(request, s, p, e, [("fehler", fehlt)], 400)
    try:
        heft = entwuerfe.heft_fuer(s, p.id, k, e)
    except entwuerfe.EntwurfFehler as f:
        return _ansehen(request, s, p, e, [("fehler", str(f))], 400)
    meldungen = []
    for d in dateien:
        daten = await d.read(scans.MAX_BYTES + 1)
        try:
            ergebnis = scans.speichern(s, konfiguration().scans, p, k, heft, daten)
            stelle = entwuerfe.scan_anhaengen(s, p.id, e, ergebnis.original)
        except (scans.ScanFehler, entwuerfe.EntwurfFehler) as f:
            meldungen.append(("fehler", f"{d.filename}: {f}"))
            continue
        text = f"{d.filename}: {'gespeichert' if ergebnis.neu else 'war schon im Archiv'}, " \
               "mit dem Entwurf verknüpft"
        if stelle:
            text += f" ({heft.fach.name}, {stelle})"
        elif ergebnis.original.seiten and ergebnis.original.seiten > 1:
            text += " – mehrere Seiten: bitte beim Scan zuordnen, welche Seite wohin gehört"
        meldungen.append(("ok", text))
    s.commit()
    status = 400 if all(m[0] == "fehler" for m in meldungen) else 200
    return _ansehen(request, s, p, e, meldungen, status)


@router.get("/{eid}/medium/{name}")
def medium_ansehen(request: Request, eid: str, name: str, s: Session = Depends(sitzung_api)):
    """A medium of the store the draft names, to look at it before approving."""
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    k = s.get(Klasse, e.klasse_id)
    kopf, _ = fmt.kopf_lesen(e.markdown)
    fach = (kopf or {}).get("fach") or entwuerfe.fach_von(e.pfad)
    m = s.scalar(select(medien.Ablagemedium).where(
        medien.Ablagemedium.gruppe_id == k.gruppe_id, medien.Ablagemedium.fach_id == fach,
        medien.Ablagemedium.name == name))
    pfad_ = medien.datei(m.sha256) if m else None
    if pfad_ is None:
        raise HTTPException(404, "Dieses Medium gibt es (noch) nicht.")
    from fastapi.responses import FileResponse
    from heftpilot_server.importer import mime_typ
    return FileResponse(pfad_, media_type=mime_typ(m.name),
                        headers={k_: v for k_, v in KONTO_KOPFZEILEN.items()
                                 if k_ != "Cache-Control"} | {"Cache-Control": "private"})


@router.post("/{eid}/medium")
async def medium_hinzufuegen(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    """A picture, sound or short video onto a card of an open draft: a file
    from Wikimedia Commons (link) or an own one (photo, voice memo) – the
    server makes it small and puts the finished line into the card
    (medien.py)."""
    p, _ = person_voll(request, s)
    formular = await request.form(max_files=1, max_fields=20)
    if not an.csrf_ok(request, {"csrf": str(formular.get("csrf", ""))}):
        raise HTTPException(403, "Das Formular ist abgelaufen – bitte die Seite neu laden.")
    e = _entwurf(s, p.id, eid)
    k = s.get(Klasse, e.klasse_id)
    if e.status != "offen" or e.geloescht is not None:
        return _ansehen(request, s, p, e, [("fehler", "Medien nur bei offenen Entwürfen.")], 400)
    kopf, _ = fmt.kopf_lesen(e.markdown)
    fach = (kopf or {}).get("fach") or entwuerfe.fach_von(e.pfad)
    link = str(formular.get("commons", "")).strip()
    hoch = formular.get("datei")
    try:
        karte = int(str(formular.get("karte", "")))
        if link:
            m = medien.aus_commons(s, k, fach, link, p.id)
        elif getattr(hoch, "filename", None):
            if formular.get("selbst") != "ja":
                raise medien.MedienFehler("Bitte bestätigen: selbst gemacht, ohne Kinder, "
                                          "Gesichter und Namen.")
            daten = await hoch.read(medien.LADEN_MAX + 1)
            if len(daten) > medien.LADEN_MAX:
                raise medien.MedienFehler("Die Datei ist zu groß (höchstens 300 MB).")
            art = medien.art_von(hoch.filename)
            quelle = {"bild": "selbst fotografiert", "ton": "selbst aufgenommen",
                      "video": "selbst gefilmt"}[art]
            m = medien.speichern(s, k, fach, hoch.filename, daten, quelle, "selbst", p.id)
        else:
            raise medien.MedienFehler("Bitte einen Commons-Link angeben oder eine Datei wählen.")
        e.markdown = medien.einfuegen(e.markdown, karte, medien.zeile(m))
    except ValueError:
        return _ansehen(request, s, p, e, [("fehler", "Bitte eine Karte wählen.")], 400)
    except medien.MedienFehler as f:
        s.rollback()
        return _ansehen(request, s, p, e, [("fehler", str(f))], 400)
    if p.id not in entwuerfe.autoren(e):
        e.mitautoren = [*(e.mitautoren or []), str(p.id)]
    e.geaendert = entwuerfe._jetzt()
    pruefung = entwuerfe.pruefen(s, k, konfiguration().inhalte, e.pfad, e.markdown)
    e.hinweise = (pruefung["fehler"] + pruefung["hinweise"]) or None
    s.commit()
    text = f"{m.name} an Karte {karte + 1} gesetzt ({m.quelle})"
    if m.stand == "umwandeln":
        text += " – das Video wird noch umgewandelt; vor der Freigabe die Seite neu laden."
    return _ansehen(request, s, p, e, [("ok", text)])


AKTUALISIEREN = ("Fertig – in der App ist es nach dem Aktualisieren da: auf der Startseite "
                 "nach unten ziehen (die App holt es sonst von selbst).")


def nach_freigabe(s: Session, k: Klasse, e: Entwurf | list[Entwurf]) -> list[tuple[str, str]]:
    """Packages for the app at once, then the mail "neue Inhalte" – once
    for several drafts approved together. The approval stays even if one of
    them fails (the operator sees it in the log; `heftpilot bauen
    --veroeffentlichen` repeats the packages)."""
    liste = e if isinstance(e, list) else [e]
    meldungen = []
    try:
        dateien = ausgabe.veroeffentlichen(s, k, konfiguration().www, konfiguration().inhalte)
        # what to do, not how it works inside (27.11.2026)
        meldungen.append(("ok", AKTUALISIEREN))
    except (ausgabe.AusgabeFehler, LookupError, OSError) as f:
        log.exception("Pakete nach Freigabe nicht gebaut: %s", k.ordner)
        meldungen.append(("fehler", f"App-Pakete nicht gebaut: {f} – bitte dem Betreiber "
                                    "melden."))
    from heftpilot_server import benachrichtigung
    from heftpilot_server.importer import Ergebnis
    aenderungen = [(x.pfad.removesuffix(".md"), "geaendert" if x.basis_version else "neu")
                   for x in liste]
    warten = konfiguration().mail_warten
    if warten > 0:
        # approvals in a row: one mail, a minute after the last one
        if benachrichtigung.empfaenger(s, k):
            benachrichtigung.vormerken(s, k, aenderungen)
            s.commit()
            benachrichtigung.spaeter_senden()
            meldungen.append(("ok", f"Mail „neue Inhalte“ geht in etwa {warten} Sekunden raus – "
                                    "weitere Freigaben bis dahin kommen in dieselbe Mail."))
        return meldungen
    b = benachrichtigung.benachrichtigen(s, Ergebnis(aenderungen=[(k.ordner, *a)
                                                                  for a in aenderungen]))
    if b.gesendet or b.fehler:
        meldungen.append(("ok" if not b.fehler else "hinweis",
                          f"Mail „neue Inhalte“: {b.gesendet} gesendet"
                          + (f", {b.fehler} fehlgeschlagen" if b.fehler else "")))
    return meldungen


@router.post("/{eid}/verwerfen")
async def verwerfen(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    if formular.get("bestaetigt") != "ja":         # cannot be undone (27.11.2026)
        return _ansehen(request, s, p, e, [("hinweis", "Zum Verwerfen bitte das Häkchen "
                                                       "setzen.")], 400)
    try:
        entwuerfe.verwerfen(s, p.id, e, formular.get("kommentar", ""))
    except entwuerfe.EntwurfFehler as f:
        return _ansehen(request, s, p, e, [("fehler", str(f))], 400)
    s.commit()
    return _ansehen(request, s, p, e, [("ok", f"„{entwuerfe.titel(e)}“: verworfen – lässt "
                                             "sich wieder öffnen")])


@router.post("/{eid}/karte")
async def karte(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    """One card changed with a few fields instead of the Markdown (karte_aendern.py,
    27.11.2026): question, answer, wrong answers (one per line), or taken out."""
    from heftpilot_server import karte_aendern
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    kid = formular.get("karte", "")
    aenderung = {"loeschen": formular.get("loeschen") == "ja"}
    if not aenderung["loeschen"]:
        aenderung["frage"] = formular.get("frage")
        if "richtig" in formular:
            aenderung["richtig"] = formular.get("richtig", "").splitlines()
        else:
            aenderung["antwort"] = formular.get("antwort")
        aenderung["falsch"] = formular.get("falsch", "").splitlines()
    try:
        pruefung = entwuerfe.karte_speichern(s, p.id, e, konfiguration().inhalte, kid,
                                             **aenderung)
    except (entwuerfe.EntwurfFehler, karte_aendern.KarteFehler) as f:
        s.rollback()
        return _ansehen(request, s, p, e, [("fehler", str(f))], 400)
    s.commit()
    meldung = "Karte gestrichen." if aenderung["loeschen"] else "Karte geändert."
    return _ansehen(request, s, p, e, [("ok", meldung)] + [
        ("hinweis", h) for h in pruefung.get("hinweise", [])[:3]])


@router.post("/{eid}/wieder-oeffnen")
async def wieder_oeffnen(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    """A discarded draft open again (review of the interface, 27.11.2026)."""
    await _gepruefter(request)
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    try:
        entwuerfe.wieder_oeffnen(s, p.id, e)
    except entwuerfe.EntwurfFehler as f:
        return _ansehen(request, s, p, e, [("fehler", str(f))], 400)
    s.commit()
    return _ansehen(request, s, p, e, [("ok", f"„{entwuerfe.titel(e)}“: wieder offen")])


@router.post("/{eid}/loeschen")
async def loeschen(request: Request, eid: str, s: Session = Depends(sitzung_api)):
    """A draft into the wastebasket of its class (an approved one too: the
    entry in the app stays, only the draft goes)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    e = _entwurf(s, p.id, eid)
    if formular.get("bestaetigt") != "ja":
        return _ansehen(request, s, p, e, [("hinweis", "Zum Löschen bitte das Häkchen "
                                                       "setzen.")], 400)
    entwuerfe.entwurf_loeschen(s, p.id, e)
    s.commit()
    return _ansehen(request, s, p, e, [("ok", f"{e.pfad}: im Papierkorb")])
