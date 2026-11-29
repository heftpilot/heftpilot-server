"""Editing in the browser for moderators (stage 1 of step 19b,
entwurf-klassenverwaltung.md „Bearbeiten im Browser“) and the versions of
an entry.

A plain text field with the Markdown, „Prüfen“ (the same check as MCP
`pruefen`, with a preview) and „Als Entwurf speichern“ – then the approval
as for every draft (four eyes, scan). No JavaScript; works on a phone.
Versions: every approved state stays; „wiederherstellen“ opens an old one
in the editor, so restoring is a draft that goes through the approval too.
"""
import hashlib
import io
import uuid
import zipfile
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import anmeldung as an
from heftpilot_server import (anrede, ausgabe, entwuerfe, lehrkraft, medien, prompt, scans,
                              seiten, themen, videos)
from heftpilot_server.config import einstellungen as konfiguration
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _gepruefter, _seite, _zur, person_voll
from heftpilot_server.konto_entwuerfe import _name, _unterschiede
from heftpilot_server.lesen import markdown_html, oeffentlicher_pfad
from heftpilot_server.models import (Entwurf, Ereignis, Heft, Heftstelle, Klasse, Original,
                                     ScanSeite)

router = APIRouter(prefix="/konto")


def _klasse(s: Session, person_id: uuid.UUID, ordner: str, pfad: str | None = None,
            nur_moderator: bool = False) -> Klasse:
    """Moderators of the class; teachers for the entries of their subjects
    ([pfad] given: checked for its subject)."""
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None:
        raise HTTPException(403, "Bearbeiten können nur Moderatoren der Klasse.")
    if scans.ist_moderator(s, person_id, k.id):
        return k
    lehr = lehrkraft.lehr_faecher(s, person_id, k.id)
    if nur_moderator or not lehr or (pfad and entwuerfe.fach_von(pfad) not in lehr):
        raise HTTPException(403, "Bearbeiten können nur Moderatoren der Klasse und die "
                                 "Lehrkraft des Fachs.")
    return k


def _scan_ids(wert: str) -> list[str]:
    return [x for x in (wert or "").split(",") if x.strip()][:20]


def _themen_des_hefts(s: Session, k: Klasse, markdown: str) -> list[str]:
    """Topics of the notebook the file belongs to (subject and `heft:` of its
    header), for the prompt."""
    kopf, _ = fmt.kopf_lesen(markdown)
    if not kopf or not kopf.get("fach"):
        return []
    h = themen.heft_von(s, k, kopf["fach"], int(kopf.get("heft") or 1))
    return [themen.anzeige(t) for t in themen.themen(s, h)] if h else []


def _fotos(s: Session, k: Klasse, wert: str) -> list[ScanSeite]:
    """Pages of scans of [k] by id, in the given order (the photos of a
    spot in the editor, for the downloads)."""
    fotos = []
    for teil in (wert or "").split(",")[:seiten.MAX_TEIL]:
        try:
            x = s.get(ScanSeite, uuid.UUID(teil.strip()))
        except ValueError:
            continue
        if x is not None and x.original.klasse_id == k.id and not x.original.gesperrt:
            fotos.append(x)
    return fotos


def _editor(request: Request, s: Session, p, k: Klasse, pfad: str, markdown: str,
            scan_ids: list[str], meldungen=None, pruefung: dict | None = None,
            herkunft: str = "", status: int = 200, fotos: list | None = None,
            weiter: Entwurf | None = None):
    d = entwuerfe.dokument_zu(s, k, pfad) if pfad else None
    if weiter is not None and p.id not in entwuerfe.autoren(weiter):
        meldungen = list(meldungen or []) + [(
            "hinweis", f"Entwurf von {_name(s, weiter.erstellt_von)} – "
                       + anrede.text(p, "speicherst du, übernimmst du ihn: ihr seid",
                                     "speichern Sie, übernehmen Sie ihn: Sie sind")
                       + " dann beide Autoren, freigeben sollte ein dritter Moderator.")]
    kopf, rumpf = fmt.kopf_lesen(markdown)
    vorschau = markdown_html(rumpf) if pruefung is not None and rumpf else None
    return _seite(request, "konto_bearbeiten.html", status, klasse=k, pfad_datei=pfad,
                  markdown=markdown, scan_ids=",".join(scan_ids), anzahl_scans=len(scan_ids),
                  scan_liste=scan_ids, dokument=d, pruefung=pruefung, vorschau=vorschau,
                  herkunft=herkunft, fotos=fotos or [], weiter=weiter,
                  kopieren_version=KOPIEREN_VERSION,
                  pdfs=list({x.original_id: x.original for x in fotos or []
                             if x.original.mime == "application/pdf"}.values()),
                  # both, the checkbox „Lehrvideo“ switches between them (CSS only)
                  **{name: prompt.prompt(markdown, neu=d is None,
                                         fotos=len(fotos) if fotos else max(len(scan_ids), 1),
                                         themen=_themen_des_hefts(s, k, markdown), video=video,
                                         videoliste=videos.fuer_prompt(
                                             s, k, (kopf or {}).get("fach", ""),
                                             str((kopf or {}).get("titel") or ""))
                                         if video else "",
                                         medienliste="\n".join(
                                             "  " + medien.zeile(m) for m in medien.liste(
                                                 s, k, (kopf or {}).get("fach", ""),
                                                 nur_frei=True)[:20]) if video else "")
                     for name, video in (("ki_prompt", False), ("ki_prompt_video", True))},
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/bearbeiten/")
def bearbeiten(request: Request, klasse: str, pfad: str | None = None,
               version: int | None = None, entwurf: str | None = None,
               scan: str | None = None, seite: int = 1, s: Session = Depends(sitzung_api)):
    """Open the editor: an entry (pfad, optionally an older version), an
    open draft (entwurf), or a scanned page (scan, seite) – its
    transcription if there is one, else a new file with the header filled
    in and the scan linked."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse)
    scan_ids: list[str] = []
    fotos: list = []
    herkunft = ""
    weiter = None
    if entwurf:
        e = _offener_entwurf(s, k, entwurf)
        if e is None:
            raise HTTPException(404, "Diesen Entwurf gibt es nicht.")
        pfad, markdown, scan_ids = e.pfad, e.markdown, list(e.scans or [])
        fotos = entwuerfe.fotos_des_entwurfs(s, e)[0]
        herkunft = "Entwurf"
        weiter = e if e.status == "offen" and e.geloescht is None else None
    elif scan:
        try:
            o = s.get(Original, uuid.UUID(scan))
        except ValueError:
            o = None
        if o is None or o.klasse_id != k.id or o.heft is None or \
                not scans.sichtbar(s, p.id, o):
            raise HTTPException(404, "Diesen Scan gibt es nicht (oder ohne Heft).")
        x = s.scalar(select(ScanSeite).where(ScanSeite.original_id == o.id,
                                             ScanSeite.nr == seite))
        st = x.heftstelle if x else None
        d = seiten.abschrift(s, o.heft, st) if st else None
        # all photos of the spot in their order (an entry over two pages)
        fotos = (seiten.teile(s, st) if st else []) or ([x] if x else [])
        scan_ids = list(dict.fromkeys(str(y.original_id) for y in fotos)) or [str(o.id)]
        if d is not None:
            pfad, markdown = f"{d.schluessel}.md", entwuerfe.text_von(s, d)
            herkunft = "Abschrift dieser Heftstelle"
        else:
            pfad, markdown = entwuerfe.vorlage_fuer_stelle(k, o.heft, st)
            herkunft = "neu – Kopf aus der Heftstelle, Titel und Inhalt bitte ergänzen"
    elif pfad:
        d = entwuerfe.dokument_zu(s, k, pfad)
        if d is None:
            raise HTTPException(404, "Diesen Eintrag gibt es nicht.")
        try:
            markdown = entwuerfe.text_von(s, d, version)
        except entwuerfe.EntwurfFehler as f:
            raise HTTPException(404, str(f)) from None
        herkunft = (f"Version {version} (zum Wiederherstellen)" if version and version != d.version
                    else f"aktuelle Version {d.version}")
        fotos = entwuerfe.fotos_des_eintrags(s, k, d)
        scan_ids = list(dict.fromkeys(str(x.original_id) for x in fotos))
    else:
        raise HTTPException(400, "Was soll bearbeitet werden? (pfad, entwurf oder scan)")
    _klasse(s, p.id, klasse, pfad)                  # teachers: only their subjects
    return _editor(request, s, p, k, pfad, markdown, scan_ids, herkunft=herkunft,
                   fotos=fotos, weiter=weiter)


def _offener_entwurf(s: Session, k: Klasse, wert: str) -> Entwurf | None:
    """The draft [wert] of class [k] (None if there is none)."""
    try:
        e = s.get(Entwurf, uuid.UUID(str(wert)))
    except ValueError:
        return None
    return e if e is not None and e.klasse_id == k.id else None


@router.post("/bearbeiten/")
async def bearbeiten_absenden(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    pfad = str(formular.get("pfad", "")).strip()
    # an answer pasted from an AI program: only the file, without the
    # sentence and the code block around it
    markdown = prompt.aus_antwort(str(formular.get("markdown", "")))
    markdown, zu_kurz = prompt.kurze_luecken_loesen(markdown)
    # Commons placeholders and links of an AI program: fetched, finished lines
    markdown, geholt = medien.platzhalter_aufloesen(s, k, markdown, p.id)
    if geholt:
        s.commit()
    scan_ids = _scan_ids(str(formular.get("scans", "")))
    fotos = _fotos(s, k, str(formular.get("fotos", "")))
    herkunft = str(formular.get("herkunft", ""))[:200]
    weiter = _offener_entwurf(s, k, formular.get("entwurf", "")) if formular.get("entwurf") \
        else None
    if weiter is not None and (weiter.status != "offen" or weiter.geloescht is not None):
        weiter = None
    meldungen = list(geholt)
    if zu_kurz:
        liste = ", ".join(dict.fromkeys(zu_kurz))
        meldungen.append(("hinweis", f"Lücke {liste} zu kurz (mindestens zwei Zeichen) – als "
                                     "normale Antwort übernommen."))
    if formular.get("neu") == "ja":
        # a new entry: its name from date and title, and never the name of an
        # entry that exists (that would turn it into a change of the other one)
        vorher = pfad
        pfad = entwuerfe.neuer_pfad(s, k, entwuerfe.pfad_nach_titel(markdown, pfad))
        if pfad != vorher:
            meldungen.append(("hinweis", f"Datei heißt jetzt „{pfad}“."))
    try:
        entwuerfe.pfad_pruefen(pfad)
    except entwuerfe.EntwurfFehler as f:
        return _editor(request, s, p, k, pfad, markdown, scan_ids, [("fehler", str(f))],
                       herkunft=herkunft, status=400, fotos=fotos, weiter=weiter)
    if formular.get("aktion") == "speichern":
        try:
            e, _ = entwuerfe.speichern(s, p.id, k, konfiguration().inhalte, pfad, markdown,
                                       scan_ids, weiter)
        except entwuerfe.EntwurfFehler as f:
            s.rollback()
            pruefung = entwuerfe.pruefen(s, k, konfiguration().inhalte, pfad, markdown)
            return _editor(request, s, p, k, pfad, markdown, scan_ids, [("fehler", str(f))],
                           pruefung, herkunft, 400, fotos=fotos, weiter=weiter)
        s.commit()
        return RedirectResponse(f"{oeffentlicher_pfad(request)}/konto/entwuerfe/{e.id}",
                                status_code=303)
    pruefung = entwuerfe.pruefen(s, k, konfiguration().inhalte, pfad, markdown)
    if pruefung["ok"]:
        meldungen.append(("ok", "Keine Fehler – jetzt als Entwurf speichern."))
    if pruefung.get("text_mit_ids"):
        meldungen.append(("hinweis", "Karten ohne id: – die Namen sind jetzt eingetragen "
                                     "(damit der Lernstand bleibt)."))
        markdown = pruefung["text_mit_ids"]
    return _editor(request, s, p, k, pfad, markdown, scan_ids, meldungen, pruefung, herkunft,
                   fotos=fotos, weiter=weiter)


# ------------------------------------- all open spots of a notebook at once

# spots in one prompt – more photos and files than that, and free AI
# programs drop some
MAX_SAMMEL = 6


def _heft(s: Session, k: Klasse, hid: str) -> Heft:
    try:
        h = s.get(Heft, uuid.UUID(str(hid)))
    except ValueError:
        h = None
    if h is None or h.klasse_id != k.id:
        raise HTTPException(404, "Dieses Heft gibt es nicht.")
    return h


def _posten(s: Session, k: Klasse, h: Heft, stellen: list[str]) -> list[dict]:
    """The spots [stellen] of notebook [h] for the editor of several: their
    photos, and their transcription so far or a new file for them."""
    posten = []
    for sid in stellen[:MAX_SAMMEL]:
        try:
            st = s.get(Heftstelle, uuid.UUID(sid.strip()))
        except ValueError:
            continue
        if st is None or st.heft_id != h.id:
            continue
        fotos = seiten.teile(s, st)
        if not fotos:
            continue
        d = seiten.abschrift(s, h, st)
        if d is not None:
            pfad, markdown = f"{d.schluessel}.md", entwuerfe.text_von(s, d)
        else:
            pfad, markdown = entwuerfe.vorlage_fuer_stelle(k, h, st)
        posten.append({"stelle": st, "stelle_text": seiten.stelle_text(st), "fotos": fotos,
                       "dokument": d, "pfad": pfad, "markdown": markdown, "vorlage": markdown,
                       "scan_ids": list(dict.fromkeys(str(x.original_id) for x in fotos))})
    return posten


def _stelle_im_kopf(markdown: str) -> str:
    """Page (or else date) in the header – where in the notebook a file is."""
    kopf = fmt.kopf_lesen(markdown)[0] or {}
    return str(kopf.get("heftseite") or kopf.get("datum") or "").strip()


def _zuteilen(posten: list[dict], dateien: list[str]) -> list[str]:
    """The answer files in the order of [posten]: by the spot in their header
    if every spot is in exactly one of them, else in their order."""
    stellen = [_stelle_im_kopf(d) for d in dateien]
    gesucht = [_stelle_im_kopf(q["vorlage"]) for q in posten]
    if all(g and stellen.count(g) == 1 for g in gesucht):
        return [dateien[stellen.index(g)] for g in gesucht]
    return dateien


def _sammel_seite(request: Request, s: Session, p, k: Klasse, h: Heft, posten: list[dict],
                  antwort: str = "", meldungen=None, status: int = 200, rest: int = 0):
    fotos = [x for q in posten for x in q["fotos"]]
    ki_prompt = prompt.sammel_prompt(
        [(q["vorlage"], q["dokument"] is None, q["stelle_text"], len(q["fotos"]))
         for q in posten],
        themen=[themen.anzeige(t) for t in themen.themen(s, h)])
    return _seite(request, "konto_sammel.html", status, klasse=k, heft=h, posten=posten,
                  fotos=fotos, antwort=antwort, ki_prompt=ki_prompt, rest=rest,
                  stellen=",".join(str(q["stelle"].id) for q in posten),
                  kopieren_version=KOPIEREN_VERSION, meldungen=meldungen or [],
                  angemeldet_als=p.anzeigename)


@router.get("/bearbeiten/heft/")
def sammel(request: Request, klasse: str, heft: str, s: Session = Depends(sitzung_api)):
    """Moderators: every open spot of a notebook (to transcribe or to
    complete) in one prompt – a new upload of a vocabulary book has the rest
    of the half page and the next one, that is one round instead of two."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse, nur_moderator=True)
    h = _heft(s, k, heft)
    offen = [str(a.seite.heftstelle_id) for a in entwuerfe.im_heft(s, k, h)
             if a.stand in ("abschreiben", "vergleichen")]
    posten = _posten(s, k, h, offen)
    if not posten:
        return _zur(request, f"scans/abschreiben?klasse={quote(k.ordner)}&ok="
                             + quote("In diesem Heft ist nichts mehr abzuschreiben."))
    return _sammel_seite(request, s, p, k, h, posten, rest=max(len(offen) - MAX_SAMMEL, 0))


@router.post("/bearbeiten/heft/")
async def sammel_absenden(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")), nur_moderator=True)
    h = _heft(s, k, str(formular.get("heft", "")))
    posten = _posten(s, k, h, str(formular.get("stellen", "")).split(","))
    antwort = str(formular.get("antwort", ""))
    if not posten:
        raise HTTPException(404, "Diese Heftstellen gibt es nicht mehr.")
    dateien = prompt.dateien_aus_antwort(antwort)
    if len(dateien) != len(posten):
        return _sammel_seite(request, s, p, k, h, posten, antwort, [(
            "fehler", f"In der Antwort sind {len(dateien)} Dateien, erwartet sind "
                      f"{len(posten)} – jede beginnt mit einer Zeile ---. Bitte die ganze "
                      "Antwort des KI-Programms einfügen.")], 400)
    meldungen, alle_ok = [], True
    for q, markdown in zip(posten, _zuteilen(posten, dateien)):
        markdown, zu_kurz = prompt.kurze_luecken_loesen(markdown)
        markdown, geholt = medien.platzhalter_aufloesen(s, k, markdown, p.id)
        if geholt:
            s.commit()
        meldungen += geholt
        if zu_kurz:
            meldungen.append(("hinweis", f"{q['stelle_text']}: Lücke "
                                         f"{', '.join(dict.fromkeys(zu_kurz))} zu kurz – als "
                                         "normale Antwort übernommen."))
        if q["dokument"] is None:
            q["pfad"] = entwuerfe.neuer_pfad(s, k, entwuerfe.pfad_nach_titel(markdown, q["pfad"]))
        q["pruefung"] = entwuerfe.pruefen(s, k, konfiguration().inhalte, q["pfad"], markdown)
        markdown = q["pruefung"].get("text_mit_ids") or markdown
        q["markdown"] = markdown
        q["vorschau"] = markdown_html(fmt.kopf_lesen(markdown)[1] or "")
        alle_ok = alle_ok and q["pruefung"]["ok"]
    antwort = "\n".join(f"```\n{q['markdown'].rstrip()}\n```\n" for q in posten)
    if formular.get("aktion") == "speichern" and alle_ok:
        try:
            for q in posten:
                entwuerfe.speichern(s, p.id, k, konfiguration().inhalte, q["pfad"],
                                    q["markdown"], q["scan_ids"])
        except entwuerfe.EntwurfFehler as f:
            s.rollback()
            posten = _posten(s, k, h, str(formular.get("stellen", "")).split(","))
            return _sammel_seite(request, s, p, k, h, posten, antwort, [("fehler", str(f))], 400)
        s.commit()
        return _zur(request, f"scans/abschreiben?klasse={quote(k.ordner)}&ok="
                             + quote(f"{len(posten)} Entwürfe gespeichert – jetzt mit den "
                                     "Fotos vergleichen und freigeben."))
    if alle_ok:
        meldungen.append(("ok", "Keine Fehler – jetzt alle als Entwürfe speichern."))
    elif formular.get("aktion") == "speichern":
        meldungen.append(("fehler", "Nicht gespeichert – erst die Fehler unten beheben."))
    return _sammel_seite(request, s, p, k, h, posten, antwort, meldungen,
                         200 if alle_ok else 400)


@router.get("/bearbeiten/fotos.{art}")
def fotos_herunterladen(request: Request, art: str, klasse: str, fotos: str = "",
                        s: Session = Depends(sitzung_api)):
    """The photos of a spot for an AI program without MCP, in their order:
    one PDF (one upload, the order cannot get mixed up) or a ZIP with
    teil-1.jpg, teil-2.jpg …"""
    if art not in ("pdf", "zip"):
        raise HTTPException(404)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse, nur_moderator=True)
    liste = _fotos(s, k, fotos)
    if not liste:
        raise HTTPException(404, "Keine Fotos.")
    wurzel = konfiguration().scans
    try:
        bilder = [seiten.bild_fuer_ki(wurzel, x) for x in liste]
    except OSError:
        raise HTTPException(404, "Die Datei fehlt auf dem Server.") from None
    raus = io.BytesIO()
    if art == "pdf":
        from PIL import Image
        seiten_ = [Image.open(io.BytesIO(b)).convert("RGB") for b in bilder]
        seiten_[0].save(raus, "PDF", save_all=True, append_images=seiten_[1:], resolution=150)
        typ = "application/pdf"
    else:
        with zipfile.ZipFile(raus, "w") as z:
            for i, b in enumerate(bilder, 1):
                z.writestr(f"teil-{i}.jpg", b)
        typ = "application/zip"
    return Response(raus.getvalue(), media_type=typ, headers={
        "Content-Disposition": f'attachment; filename="{_dateiname(liste, art)}"',
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


def _dateiname(liste: list[ScanSeite], art: str) -> str:
    """„heftpilot-geographie-2026-10-30.pdf“ – not „heftseite.pdf“ every
    time: on an iPhone they piled up as „heftseite 2.pdf“ … and the right
    one was hard to find in the AI app (13.11.2026)."""
    x = liste[0]
    fach = x.original.heft.fach_id if x.original.heft else "heft"
    st = x.heftstelle
    stelle = (st.datum.isoformat() if st and st.datum else f"s{st.seite}" if st and st.seite
              else f"{x.original.hochgeladen:%Y-%m-%d-%H%M}" if x.original.hochgeladen
              else "fotos")
    return f"heftpilot-{fach}-{stelle}.{art}"


# a few lines without a framework: the copy button next to the prompt (the
# pages work without it, the button only shows with JavaScript)
# Copying first the old way within the tap (works on iPhones, where the
# clipboard API may refuse), then the clipboard API; if both fail the text
# stays selected and the button says so.
KOPIEREN_JS = """document.querySelectorAll('[data-kopieren]').forEach(function (k) {
  var feld = document.getElementById(k.getAttribute('data-kopieren'));
  if (!feld) return;
  var alt = k.textContent;
  function melden(text) {
    k.textContent = text;
    setTimeout(function () { k.textContent = alt; }, 2500);
  }
  function markieren() {
    var nurLesen = feld.readOnly;
    feld.readOnly = false;            // iPhone: a read-only field cannot be selected
    feld.focus();
    feld.select();
    feld.setSelectionRange(0, feld.value.length);
    feld.readOnly = nurLesen;
  }
  k.hidden = false;
  k.addEventListener('click', function () {
    markieren();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    if (ok) { feld.blur(); melden('✓ kopiert'); return; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(feld.value).then(function () {
        feld.blur(); melden('✓ kopiert');
      }, function () { markieren(); melden('markiert – jetzt kopieren'); });
    } else {
      melden('markiert – jetzt kopieren');
    }
  });
});
// „An KI-App teilen“: the PDF of the photos straight into the share sheet
// (iPhone: Gemini, ChatGPT …) instead of a download that ends up somewhere in
// „Dateien“ (13.11.2026). Loaded ahead: iOS shares only right on the tap.
document.querySelectorAll('[data-teilen]').forEach(function (k) {
  if (!navigator.canShare || !window.fetch) return;
  var datei = null;
  fetch(k.getAttribute('href'), {credentials: 'same-origin'}).then(function (r) {
    if (!r.ok) return null;
    var name = (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1]
      || 'heftpilot.pdf';
    return r.blob().then(function (b) {
      return new File([b], name, {type: b.type || 'application/pdf'});
    });
  }).then(function (f) {
    if (f && navigator.canShare({files: [f]})) { datei = f; k.hidden = false; }
  }).catch(function () {});
  k.addEventListener('click', function (ev) {
    if (!datei) return;                 // the plain download (href)
    ev.preventDefault();
    navigator.share({files: [datei]}).catch(function () {});
  });
});
// „alles markieren“: the whole text field selected, so pasting the answer of
// an AI program replaces the old text
document.querySelectorAll('[data-markieren]').forEach(function (k) {
  var feld = document.getElementById(k.getAttribute('data-markieren'));
  if (!feld) return;
  k.hidden = false;
  k.addEventListener('click', function () {
    feld.focus();
    feld.select();
    feld.setSelectionRange(0, feld.value.length);
  });
});
// „Antwort einfügen“ (27.11.2026): the copied answer of the AI program from
// the clipboard into the text field, which replaces the old text, and the
// page jumps there – no scrolling past photo and file name. Without access to
// the clipboard (refused, older browser) only the jump: the field selected,
// ready for pasting.
document.querySelectorAll('[data-einfuegen]').forEach(function (k) {
  var feld = document.getElementById(k.getAttribute('data-einfuegen'));
  if (!feld) return;
  k.hidden = false;
  function hin(text) {
    feld.scrollIntoView({block: 'start'});
    feld.focus();
    if (text) {
      feld.value = text;
      k.textContent = '✓ eingefügt – jetzt „Prüfen und Vorschau“';
    } else {
      feld.select();
      feld.setSelectionRange(0, feld.value.length);
      k.textContent = 'Feld markiert – jetzt einfügen';
    }
  }
  k.addEventListener('click', function () {
    if (navigator.clipboard && navigator.clipboard.readText) {
      navigator.clipboard.readText().then(function (t) { hin((t || '').trim()); },
                                          function () { hin(''); });
    } else {
      hin('');
    }
  });
});
"""
# in the address of the script, so a changed one is loaded at once
KOPIEREN_VERSION = hashlib.sha256(KOPIEREN_JS.encode()).hexdigest()[:8]


@router.get("/kopieren.js")
def kopieren_js():
    return Response(KOPIEREN_JS, media_type="text/javascript", headers={
        "Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.get("/hilfe")
def hilfe(request: Request, s: Session = Depends(sitzung_api)):
    """How a transcription is built (header, text, cards) and what the app
    makes of it – linked from the editor; readable without signing in."""
    p = an.angemeldet(request, s)
    return _seite(request, "konto_hilfe.html",
                  angemeldet_als=person_voll(request, s)[0].anzeigename if p else None)


@router.get("/versionen/")
def versionen(request: Request, klasse: str, pfad: str, s: Session = Depends(sitzung_api),
              meldungen: list | None = None):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse, pfad)
    d = entwuerfe.dokument_zu(s, k, pfad)
    if d is None:
        raise HTTPException(404, "Diesen Eintrag gibt es nicht.")
    alle = entwuerfe.versionen(s, d)
    liste = []
    for i, v in enumerate(alle):
        vorher = alle[i + 1] if i + 1 < len(alle) else None
        liste.append((v, _name(s, v.geaendert_von) if v.geaendert_von else "Import",
                      _unterschiede(vorher.markdown_komplett, v.markdown_komplett)
                      if vorher else []))
    return _seite(request, "konto_versionen.html", klasse=k, d=d, pfad_datei=pfad,
                  liste=liste, fotos=seiten.seiten_des_eintrags(s, d),
                  meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.post("/versionen/fotos")
async def eintrag_fotos(request: Request, s: Session = Depends(sitzung_api)):
    """Moderators: the photos of an entry – order (↑↓) or take one off
    (linked by mistake). The entry itself does not change."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")), nur_moderator=True)
    pfad = str(formular.get("pfad", ""))
    d = entwuerfe.dokument_zu(s, k, pfad)
    if d is None:
        raise HTTPException(404, "Diesen Eintrag gibt es nicht.")
    fotos = seiten.seiten_des_eintrags(s, d)
    aktion, _, sid = str(formular.get("foto", "")).partition(":")
    x = next((y for y in fotos if str(y.id) == sid), None)
    if x is None:
        raise HTTPException(404, "Dieses Foto gehört nicht (mehr) zum Eintrag.")
    if aktion == "loesen":
        seiten.foto_loesen(s, d, x)
        meldung = "Foto gehört nicht mehr zu diesem Eintrag – der Scan bleibt im Heft."
    else:
        seiten.fotos_ordnen(s, d, themen.verschoben(fotos, x, -1 if aktion == "hoch" else 1))
        meldung = "Reihenfolge der Fotos geändert."
    s.add(Ereignis(person_id=p.id, aktion=f"foto_{aktion}", objekt="dokument", objekt_id=d.id,
                   daten={"seite": sid}))
    s.commit()
    return versionen(request, k.ordner, pfad, s, [("ok", meldung)])


@router.post("/versionen/sichtbar")
async def sichtbar(request: Request, s: Session = Depends(sitzung_api)):
    """Moderators: an entry out of the app (all versions stay) or back."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    pfad = str(formular.get("pfad", ""))
    k = _klasse(s, p.id, str(formular.get("klasse", "")), pfad)
    d = entwuerfe.dokument_zu(s, k, pfad)
    if d is None:
        raise HTTPException(404, "Diesen Eintrag gibt es nicht.")
    in_app = formular.get("aktion") == "ein"
    if not in_app and formular.get("bestaetigt") != "ja":
        return versionen(request, k.ordner, pfad, s, [("hinweis", "Zum Herausnehmen bitte das "
                                                                  "Häkchen setzen.")])
    entwuerfe.sichtbarkeit(s, p.id, d, in_app)
    s.commit()
    meldungen = [("ok", f"„{d.titel}“ ist {'wieder in der App' if in_app else 'aus der App genommen und im Papierkorb – alle Versionen bleiben hier'}.")]
    try:
        ausgabe.veroeffentlichen(s, k, konfiguration().www, konfiguration().inhalte)
        from heftpilot_server.konto_entwuerfe import AKTUALISIEREN
        meldungen.append(("ok", AKTUALISIEREN))
    except (ausgabe.AusgabeFehler, LookupError, OSError) as f:
        meldungen.append(("fehler", f"App-Pakete nicht gebaut: {f} – bitte dem Betreiber "
                                    "melden."))
    return versionen(request, k.ordner, pfad, s, meldungen)
