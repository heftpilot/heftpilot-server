"""Reading pages: class → subjects → documents → content.

Plain HTML from Jinja2 templates, no JavaScript. Two entrances to the same
pages (`lesen_router`):

- /heftpilot/lesen/<klasse>/… behind nginx Basic Auth per class, the class
  is checked like the API does (`zugang`);
- /heftpilot/konto/lesen/<klasse>/… for signed-in parents (no Basic Auth,
  the service checks session and role itself, `konto`).

Nothing can be changed here and nothing is stored about children.

Markdown from the class repo is rendered without raw HTML (contributions
will come from parents later). Media: files packed into the app packages
are served from the class repo, server media (large videos, worksheets)
from the static class folder (read-only mount, else a redirect there),
YouTube only as a link.
"""
import base64
import re
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

import heftpilot_format as fmt
from heftpilot_server import anrede, quellen
from heftpilot_server.config import einstellungen
from heftpilot_server.db import sitzung_api
from heftpilot_server.importer import mime_typ
from heftpilot_server.zeit import zeit_text
from heftpilot_server.models import (Arbeitsblatt, Dokument, Fach, Karte,
                                     KarteMedium, Klasse, Medium)
from heftpilot_server.zugang import klasse_pruefen

HIER = Path(__file__).resolve().parent
vorlagen = Jinja2Templates(directory=HIER / "vorlagen")
# app icon in the page header, embedded like on the info page (no request)
ICON = base64.b64encode((HIER / "statisch" / "icon.png").read_bytes()).decode("ascii")

# commonmark without raw HTML; tables for the notebook entries
_md = MarkdownIt("commonmark", {"html": False}).enable("table")

KOPFZEILEN = {
    # no scripts, nothing from other sites; media only from here (data: for
    # the embedded icon)
    "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; media-src 'self'; "
                               "style-src 'unsafe-inline'; base-uri 'none'; "
                               "form-action 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
}

# shown next to each worksheet, so nobody passes it on beyond the class
RECHT_TEXT = {
    "selbst": "selbst erstellt",
    "frei": "freie Lizenz",
    "lehrkraft": "Blatt der Lehrkraft, mit ihrer Zustimmung – nur für die Klasse",
    "privat": "nur für die eigene Familie",
}

FACH_ZEICHEN = re.compile(r"^[a-z0-9-]{1,40}$")
PFAD_ZEICHEN = re.compile(r"^(/[a-z0-9-]+)*/?$")


def oeffentlicher_pfad(request: Request) -> str:
    """'/heftpilot' or '' – where Heftpilot is on this host. From nginx
    (X-Heftpilot-Pfad, set per server block, a value from the browser is
    overwritten there), else from the settings."""
    kopf = request.headers.get("x-heftpilot-pfad")
    if kopf is not None and PFAD_ZEICHEN.match(kopf):
        return kopf.rstrip("/")
    return einstellungen().pfad.rstrip("/")


def datum_de(d: date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


vorlagen.env.filters["datum_de"] = datum_de
WOCHENTAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
# „Dienstag, 10.11.2026“
vorlagen.env.filters["tag_de"] = lambda d: f"{WOCHENTAGE[d.weekday()]}, {datum_de(d)}" if d else ""
# times (stored in UTC) in local time: {{ o.hochgeladen|zeit }}, {{ x|zeit("%d.%m.%Y") }}
vorlagen.env.filters["zeit"] = zeit_text


def klassenname(k: Klasse) -> str:
    """How pages name a class: „Klasse 5c · Städtische Gesamtschule am
    Park (GAP) · Schuljahr 2026/27“ (only the code while no name is
    set), „Demo-Klasse 5x · Demo-Schule zum Ausprobieren · Schuljahr
    2026/27“ – one account can be in several."""
    if k.schule and k.schule.kuerzel == "demo":
        schule = k.schule.name or "Demo-Schule zum Ausprobieren"
        return f"Demo-Klasse {k.name} · {schule} · Schuljahr {k.schuljahr}"
    schule = None
    if k.schule:
        kurz = k.schule.kuerzel.upper()
        schule = f"{k.schule.name} ({kurz})" if k.schule.name else kurz
    return " · ".join(x for x in (f"Klasse {k.name}", schule, f"Schuljahr {k.schuljahr}") if x)


vorlagen.env.filters["klassenname"] = klassenname


# {{ a("Gib deine …", "Geben Sie Ihre …") }} – du or Sie for whoever is signed in
vorlagen.env.globals["a"] = anrede.waehlen


def markdown_html(text: str) -> str:
    return _md.render(text)


def rumpf_eintrag(d: Dokument) -> str:
    """Text of the entry as in the app: without the leading title and
    without the sections for cards and worksheets (shown separately)."""
    text = re.split(r"\n## (?:Karten|Arbeitsbl)", "\n" + d.rumpf_markdown)[0]
    zeilen = text.strip("\n").splitlines()
    if zeilen and zeilen[0].startswith("# "):
        zeilen = zeilen[1:]
    if d.art == "vokabeln":   # the table comes from the database
        zeilen = [z for z in zeilen if not z.lstrip().startswith("|")]
    return "\n".join(zeilen).strip()


def in_app(request: Request) -> bool:
    """Opened in the parents' area of the Heftpilot app (a WebView whose
    user agent says HeftpilotApp/<version>, plan-eltern-webview W6): the
    pages leave out downloads – the WebView keeps no files, and the system
    browser has no sign-in – and open own links in the same view."""
    return "HeftpilotApp/" in request.headers.get("user-agent", "")


def seite(request: Request, vorlage: str, status: int = 200, bereich: str = "/lesen",
          kopfzeilen: dict | None = None, **daten):
    """A page from a template; [bereich] is where its links point
    ('/lesen' behind Basic Auth, '/konto/lesen' for signed-in parents)."""
    pfad = oeffentlicher_pfad(request)
    e = einstellungen()
    if "sie" not in daten:
        # du or Sie for the person signed in (anrede.py); nobody: no address
        angemeldet = getattr(request.state, "heftpilot", None)
        daten["sie"] = bool(angemeldet) and anrede.sie(angemeldet[1])
    if bereich.startswith("/konto") and "wege" not in daten:
        # account area: the row of ways between the areas of the class
        from heftpilot_server import navigation
        daten["wege"] = navigation.wege(request, daten.get("klasse"))
    antwort = vorlagen.TemplateResponse(
        request, vorlage,
        {"basis": f"{pfad}{bereich}", "pfad": pfad, "icon": ICON, "betreiber": e.betreiber,
         "impressum": e.impressum(), "startseite": e.startseite(),
         "quelltext": e.quelltext_url, "in_app": in_app(request), **daten},
        status_code=status)
    antwort.headers.update(kopfzeilen or KOPFZEILEN)
    return antwort


async def fehler_behandeln(request: Request, exc: StarletteHTTPException):
    """HTTP errors as a page for the reading and account pages, as JSON for
    the API."""
    weg = request.url.path
    if not weg.startswith(("/lesen/", "/konto/")):
        return await http_exception_handler(request, exc)
    if "/konto/vorschau/" in weg:
        # the web app reads these: JSON ({"text", "fehler"} for a draft with errors)
        from fastapi.responses import JSONResponse
        detail = exc.detail if isinstance(exc.detail, dict) else {"text": str(exc.detail)}
        return JSONResponse(detail, status_code=exc.status_code,
                            headers={"Cache-Control": "no-store"},
                            media_type="application/json; charset=utf-8")
    anmelden = None
    if exc.status_code == 401:
        titel, meldung = ("Bitte anmelden", "Diese Seite gibt es nur für angemeldete Eltern "
                          "und Schüler ab 16.")
        anmelden = f"{oeffentlicher_pfad(request)}/konto/anmelden"
    elif exc.status_code == 403:
        titel = "Kein Zugang"
        meldung = exc.detail if weg.startswith("/konto/") and exc.detail != "Forbidden" \
            else "Für diese Klasse fehlt die Anmeldung."
    else:
        titel = "Nicht gefunden"
        meldung = exc.detail if exc.detail != "Not Found" else "Diese Seite gibt es nicht."
    # a way back instead of a dead end (review of the interface, 27.11.2026)
    return seite(request, "fehler.html", exc.status_code, titel=titel, meldung=meldung,
                 anmelden=anmelden, zur_uebersicht=weg.startswith("/konto/"))


def _dokumente(s: Session, k: Klasse, fach: str | None = None):
    abfrage = select(Dokument).where(Dokument.klasse_id == k.id,
                                     Dokument.status == "freigegeben")
    if fach:
        abfrage = abfrage.where(Dokument.fach_id == fach)
    return s.scalars(abfrage).all()


def _reihenfolge(d: Dokument):
    # notebook pages by page number, everything else by date
    return (d.heftseite is None, d.heft or 1, d.heftseite or 0, d.datum or date.min,
            d.nummer is None, d.nummer or 0, d.schluessel)


# ------------------------------------------- what came up in a time span

# longest span on one page: a year (15.11.2026 – 42 days were too few to
# fetch a whole subject afterwards; the ticks per subject keep it short)
MAX_TAGE = 365


def _heute() -> date:
    from datetime import datetime, timezone
    from heftpilot_server.zeit import ortszeit
    return ortszeit(datetime.now(timezone.utc)).date()


def zeitraeume(heute: date) -> list[tuple[str, date, date]]:
    """(label, from, to) of the quick choices on the page."""
    montag = heute - timedelta(days=heute.weekday())
    return [("heute", heute, heute),
            ("gestern", heute - timedelta(days=1), heute - timedelta(days=1)),
            ("diese Woche", montag, montag + timedelta(days=6)),
            ("letzte Woche", montag - timedelta(days=7), montag - timedelta(days=1))]


def heftnamen(s: Session, k: Klasse) -> dict[tuple[str, int], str]:
    """(subject, notebook number) → „Mathe – Schulheft“, for the notebooks
    the class has (`heftname` for the others)."""
    from heftpilot_server import scans
    return {(h.fach_id, h.nummer): f"{h.fach.name} – {h.name}" for h in scans.hefte(s, k)}


def heftname(namen: dict, d: Dokument) -> str:
    """Name of the notebook of [d]: from [namen], else „Mathe“ or „Mathe –
    Heft 2“ (an entry without a notebook row, e.g. imported)."""
    nr = d.heft or 1
    return namen.get((d.fach_id, nr)) or (d.fach.name if nr == 1 else f"{d.fach.name} – Heft {nr}")


def im_zeitraum(s: Session, k: Klasse, von: date, bis: date) -> list[tuple[date, str, Dokument]]:
    """(day, how, entry) of what a child who missed school from [von] to
    [bis] needs to copy into the notebook (11.11.2026): entries by the date
    of the lesson; vocabulary pages (by page number, they grow over weeks)
    by the day they were added or completed in Heftpilot – their lesson date
    is not known. [how]: „im Unterricht“, „neu“ or „ergänzt“. Sorted by day,
    then subject and order in the notebook."""
    from heftpilot_server.models import DokumentSeite, DokumentVersion, Heftstelle, ScanSeite
    from heftpilot_server.zeit import ortszeit
    # entries whose date the AI estimated (no date in the notebook, K3)
    ca = set(s.scalars(
        select(DokumentSeite.dokument_id).join(ScanSeite, ScanSeite.id ==
                                               DokumentSeite.scan_seite_id)
        .join(Heftstelle, Heftstelle.id == ScanSeite.heftstelle_id)
        .where(Heftstelle.datum_herkunft == "geschaetzt", Heftstelle.datum >= von,
               Heftstelle.datum <= bis)))
    treffer = []
    for d in _dokumente(s, k):
        if d.art != "vokabeln" and d.datum is not None:
            if von <= d.datum <= bis:
                treffer.append((d.datum, "im Unterricht (Datum ca.)" if d.id in ca
                                else "im Unterricht", d))
            continue
        v = s.get(DokumentVersion, (d.id, d.version))
        tag = ortszeit(v.geaendert_am).date() if v and v.geaendert_am else None
        if tag is not None and von <= tag <= bis:
            treffer.append((tag, "neu" if d.version == 1 else "ergänzt", d))
    return sorted(treffer, key=lambda t: (t[0], t[2].fach_id, _reihenfolge(t[2])))


def _medium_der_klasse(s: Session, k: Klasse, medium_id: str):
    """(medium, a document of class [k] that uses it) or (None, None). A
    worksheet only if its rights allow it for the class
    (heftpilot_format.arbeitsblatt_erlaubt, as in the app packages)."""
    try:
        m = s.get(Medium, uuid.UUID(medium_id))
    except ValueError:
        return None, None
    if m is None:
        return None, None
    d = s.scalar(select(Dokument).join(Karte).join(KarteMedium).where(
        KarteMedium.medium_id == m.id, Dokument.klasse_id == k.id,
        Dokument.status == "freigegeben").limit(1))
    if d is None:
        for a in s.scalars(select(Arbeitsblatt).join(Dokument).where(
                Arbeitsblatt.medium_id == m.id, Dokument.klasse_id == k.id,
                Dokument.status == "freigegeben")):
            if fmt.arbeitsblatt_erlaubt(a.recht, k.zugang):
                d = a.dokument
                break
    return (m, d) if d is not None else (None, None)


def blaetter(d: Dokument, k: Klasse) -> list[Arbeitsblatt]:
    """Worksheets of [d] everyone of class [k] may open and download."""
    return [a for a in d.arbeitsblaetter if fmt.arbeitsblatt_erlaubt(a.recht, k.zugang)]


def _datei_antwort(pfad: Path, wurzel: Path, mime: str | None, herunterladen: bool = False):
    pfad = pfad.resolve()
    if not pfad.is_relative_to(wurzel) or not pfad.is_file():
        return None
    # filename= makes it an attachment ("Herunterladen"), otherwise inline
    antwort = FileResponse(pfad, media_type=mime,
                           filename=pfad.name if herunterladen else None)
    antwort.headers.update(KOPFZEILEN)
    return antwort


# -------------------------------------------------------------- pages

def _fotos_zum_eintrag(request: Request, s: Session, d: Dokument) -> list:
    """The photographed notebook pages of [d] (in their order), as long as
    the photo exists and the signed-in person may see it (moderators all,
    the uploader hers, the teacher of the subject unless switched off) –
    shown with the entry to compare with the transcription."""
    from heftpilot_server import scans, seiten
    from heftpilot_server.models import Original
    angemeldet = getattr(request.state, "heftpilot", None)
    if angemeldet is None:
        return []
    _, p = angemeldet
    return [x for x in seiten.seiten_des_eintrags(s, d)
            if scans.sichtbar(s, p.id, s.get(Original, x.original_id))]


def _hefte_zum_fach(request: Request, s: Session, k: Klasse, fach: str) -> list[tuple[str, str]]:
    """(label, way) from the reading page of a subject to its notebooks:
    who photographs gets each notebook, a teacher of the subject her photos
    to compare; nobody else anything."""
    from heftpilot_server import lehrkraft, scans
    angemeldet = getattr(request.state, "heftpilot", None)
    if angemeldet is None:
        return []
    _, p = angemeldet
    hefte = [h for h in scans.hefte(s, k) if h.fach_id == fach]
    if scans.ist_moderator(s, p.id, k.id):
        return [(f"Heft: {h.name}", f"/konto/scans/hefte/{h.id}") for h in hefte]
    if scans.darf_hochladen(s, p.id, k.id):
        # families: the photos of each notebook (the notebook page is for moderators)
        return [(f"Fotos: {h.name}", f"/konto/scans/?klasse={k.ordner}&heft={h.id}")
                for h in hefte]
    if fach in lehrkraft.lehr_faecher(s, p.id, k.id):
        return [("Fotos zum Abgleich", f"/konto/scans/?klasse={k.ordner}")]
    return []


def lesen_router(bereich: str, zugang: Callable, **extra) -> APIRouter:
    """The reading pages under [bereich], [zugang] the dependency that gives
    the class (or raises 401/403/404). [extra]: more template variables from
    the request (e.g. the signed-in person for the header)."""
    router = APIRouter(prefix=bereich)

    def _fach_erlaubt(request, fach_id) -> bool:
        """A teacher reads only her subjects: [zugang] may set
        request.state.faecher (None = all)."""
        faecher = getattr(request.state, "faecher", None)
        return faecher is None or fach_id in faecher

    def _s(request, vorlage, **daten):
        for name, wert in extra.items():
            daten.setdefault(name, wert(request))
        return seite(request, vorlage, bereich=bereich, **daten)

    @router.get("/{ordner}")
    def klasse_ohne_strich(request: Request, ordner: str, k: Klasse = Depends(zugang)):
        return RedirectResponse(f"{oeffentlicher_pfad(request)}{bereich}/{k.ordner}/",
                                status_code=308)

    @router.get("/{ordner}/")
    def klasse(request: Request, k: Klasse = Depends(zugang),
               s: Session = Depends(sitzung_api)):
        zahl: dict[str, int] = {}
        for d in _dokumente(s, k):
            if _fach_erlaubt(request, d.fach_id):
                zahl[d.fach_id] = zahl.get(d.fach_id, 0) + 1
        faecher = [(s.get(Fach, f), n) for f, n in sorted(zahl.items())]
        # the state of the notebooks – also for subjects without entries yet
        from heftpilot_server import scans
        mit_heft = sorted({h.fach_id for h in scans.hefte(s, k)
                           if _fach_erlaubt(request, h.fach_id)})
        stand = [f for f in (s.get(Fach, x) for x in mit_heft) if f is not None]
        return _s(request, "klasse.html", klasse=k, faecher=faecher,
                  stand=sorted(stand, key=lambda f: f.name))

    def _zeitraum(request, s, k, von: str, bis: str, mit_text: bool,
                  faecher: list[str] | None = None):
        """(from, to, day → [(how, entry, text, hints)], count, message,
        quick choices, today, subjects in the span [(id, name, count)]) for
        the page and the PDF; [faecher]: only these (none: all)."""
        heute = _heute()
        schnell = zeitraeume(heute)
        try:
            v = date.fromisoformat(von) if von else schnell[2][1]
            b = date.fromisoformat(bis) if bis else (v if von else schnell[2][2])
        except ValueError:
            raise HTTPException(400, "Datum bitte als JJJJ-MM-TT angeben.") from None
        if b < v:
            v, b = b, v
        meldung = None
        if (b - v).days >= MAX_TAGE:
            b = v + timedelta(days=MAX_TAGE - 1)
            meldung = f"Höchstens {MAX_TAGE} Tage auf einmal – gezeigt bis {datum_de(b)}."
        alle = [t for t in im_zeitraum(s, k, v, b) if _fach_erlaubt(request, t[2].fach_id)]
        # the subjects of the span, to tick (15.11.2026: per subject, not all at once)
        zahl: dict[str, int] = {}
        for _, _, d in alle:
            zahl[d.fach_id] = zahl.get(d.fach_id, 0) + 1
        faecher_ = sorted(((f, s.get(Fach, f).name if s.get(Fach, f) else f, n)
                           for f, n in zahl.items()), key=lambda x: x[1])
        gewaehlt = {f for f in (faecher or []) if f in zahl}
        treffer = [t for t in alle if not gewaehlt or t[2].fach_id in gewaehlt]
        namen = heftnamen(s, k)
        tage: dict[date, list] = {}
        for tag, wie, d in treffer:
            tage.setdefault(tag, []).append(
                (wie, d, markdown_html(rumpf_eintrag(d)) if mit_text else None,
                 any(x.hinweis for x in d.vokabeln) if mit_text else False,
                 heftname(namen, d)))
        return v, b, tage, len(treffer), meldung, schnell, heute, faecher_, gewaehlt

    def _nach_heft(tage: dict) -> dict[str, list]:
        """To copy: notebook by notebook (one heading each), in it by day –
        one notebook after the other instead of switching all the time."""
        hefte: dict[str, list] = {}
        for tag, liste in tage.items():
            for wie, d, text, hinweise, heft in liste:
                hefte.setdefault(heft, []).append((tag, wie, d, text, hinweise))
        return dict(sorted(hefte.items()))

    @router.get("/{ordner}/zeitraum.pdf")
    def zeitraum_pdf(request: Request, von: str = "", bis: str = "",
                     fach: list[str] = Query(default=[]),
                     k: Klasse = Depends(zugang), s: Session = Depends(sitzung_api)):
        """„Zum Abschreiben“ as a PDF to save or print (abschrift_pdf.py)."""
        from heftpilot_server import abschrift_pdf
        v, b, tage, *_, gewaehlt = _zeitraum(request, s, k, von, bis, True, fach)
        try:
            daten = abschrift_pdf.pdf(k.name, v, b, _nach_heft(tage))
        except abschrift_pdf.PdfFehler as f:
            raise HTTPException(503, str(f)) from None
        name = f"heftpilot-{k.name}" + "".join(f"-{f}" for f in sorted(gewaehlt)) + \
            f"-{v.isoformat()}" + ("" if v == b else f"-bis-{b.isoformat()}")
        return Response(daten, media_type="application/pdf", headers={
            **KOPFZEILEN, "Content-Disposition": f'attachment; filename="{name}.pdf"',
            "Cache-Control": "private, no-store"})

    @router.get("/{ordner}/zeitraum")
    def zeitraum(request: Request, von: str = "", bis: str = "", abschreiben: bool = False,
                 fach: list[str] = Query(default=[]),
                 k: Klasse = Depends(zugang), s: Session = Depends(sitzung_api)):
        """Everything of a time span – to copy into the notebook after missing
        school (a day, a week …). ?abschreiben=1: the entries themselves,
        quietly, without cards, also for printing. ?fach=…: only these
        subjects (ticks on the page)."""
        v, b, tage, anzahl, meldung, schnell, heute, faecher_, gewaehlt = _zeitraum(
            request, s, k, von, bis, abschreiben, fach)
        # the choice of subjects goes along to „Zum Abschreiben“ and the PDF
        auswahl = "".join(f"&fach={f}" for f in sorted(gewaehlt))
        # the date fields send to this page (GET, same site); otherwise as everywhere
        kopf = {**KOPFZEILEN, "Content-Security-Policy": KOPFZEILEN[
            "Content-Security-Policy"].replace("form-action 'none'", "form-action 'self'")}
        return _s(request, "zeitraum_abschreiben.html" if abschreiben else "zeitraum.html",
                  kopfzeilen=kopf, klasse=k, von=v, bis=b, tage=tage, anzahl=anzahl,
                  hefte=_nach_heft(tage) if abschreiben else {},
                  meldung=meldung, schnell=schnell, heute=heute, faecher=faecher_,
                  gewaehlt=gewaehlt, auswahl=auswahl)

    @router.get("/{ordner}/datei/{medium_id}")
    def datei(request: Request, medium_id: str, herunterladen: bool = False,
              k: Klasse = Depends(zugang), s: Session = Depends(sitzung_api)):
        """A medium of a card or a worksheet – only if a document of this
        class uses it (worksheets only with rights for the class).
        ?herunterladen=1 sends it as a download."""
        m, d = _medium_der_klasse(s, k, medium_id)
        if m is None or not m.pfad_alt or not _fach_erlaubt(request, d.fach_id):
            raise HTTPException(404, "Datei nicht gefunden")
        e = einstellungen()
        mime = m.mime or mime_typ(m.pfad_alt)    # rows from before the table
        # from the media store of the classes (medien.py), by checksum
        from heftpilot_server import medien
        if m.ablage in ("paket", "server") and (lokal := medien.datei(m.sha256)) is not None:
            antwort = _datei_antwort(lokal, medien.wurzel().resolve(), mime, herunterladen)
            if antwort:
                return antwort
        if m.ablage == "server":
            # static class folder: from the read-only mount if there, else
            # a redirect to nginx (asks for the class login)
            www = Path(e.www).resolve()
            antwort = _datei_antwort(www / k.ordner / "medien" / m.pfad_alt, www, mime,
                                     herunterladen)
            if antwort:
                return antwort
            return RedirectResponse(
                f"{oeffentlicher_pfad(request)}/{k.ordner}/medien/{m.pfad_alt}", status_code=302)
        # packed into the app package: next to the document in the class repo
        wurzel = quellen.repo_fuer(k.ordner)
        antwort = wurzel and _datei_antwort(
            wurzel / PurePosixPath(d.git_pfad or "").parent / m.pfad_alt, wurzel, mime,
            herunterladen)
        if antwort is None:
            raise HTTPException(404, "Datei nicht gefunden")
        return antwort

    @router.get("/{ordner}/{fach}/")
    def fach(request: Request, fach: str, k: Klasse = Depends(zugang),
             s: Session = Depends(sitzung_api)):
        dokumente = _dokumente(s, k, fach) if FACH_ZEICHEN.match(fach) else []
        if not dokumente or not _fach_erlaubt(request, fach):
            raise HTTPException(404, "Dieses Fach gibt es hier nicht.")
        eintraege = sorted((d for d in dokumente if d.art == "eintrag"), key=_reihenfolge)
        vokabeln = sorted((d for d in dokumente if d.art == "vokabeln"), key=_reihenfolge)
        from heftpilot_server import scans
        return _s(request, "fach.html", klasse=k, fach=s.get(Fach, fach),
                  eintraege=eintraege, vokabeln=vokabeln,
                  # „Stand der Hefte“ only with a notebook (else it is a 404)
                  hat_heft=any(h.fach_id == fach for h in scans.hefte(s, k)),
                  hefte_links=_hefte_zum_fach(request, s, k, fach)
                  if bereich.startswith("/konto") else [])

    @router.get("/{ordner}/{fach}/stand")
    def stand(request: Request, fach: str, wochen: int = 0, angefragt: str = "",
              k: Klasse = Depends(zugang), s: Session = Depends(sitzung_api)):
        """How complete the notebooks of a subject are (heftkalender.py) –
        for everyone of the class, without photos; moderators get the way to
        the photo, who may upload the way to the upload."""
        from heftpilot_server import heftkalender, rollen, scans
        if not FACH_ZEICHEN.match(fach) or not _fach_erlaubt(request, fach) or \
                s.get(Fach, fach) is None:
            raise HTTPException(404, "Dieses Fach gibt es hier nicht.")
        wochen = min(max(wochen or heftkalender.WOCHEN_VORGABE, 1), heftkalender.WOCHEN_MAX)
        staende = heftkalender.fach_stand(s, k, fach, wochen=wochen)
        if not staende:
            raise HTTPException(404, "Für dieses Fach gibt es noch kein Heft.")
        moderator = hochladen = bitten = False
        angemeldet = getattr(request.state, "heftpilot", None)
        if angemeldet is not None and bereich.startswith("/konto"):
            p = angemeldet[1]
            moderator = scans.ist_moderator(s, p.id, k.id)
            hochladen = scans.darf_hochladen(s, p.id, k.id)
            # „Bitte fotografieren“ (K6): signed-in families of the class
            bitten = rollen.hat_rolle(s, p.id, k.id, "eltern", "moderator", "schueler")
        from heftpilot_server import bitte
        try:
            gerade = date.fromisoformat(angefragt) if angefragt else None
        except ValueError:
            gerade = None
        # in the account every field opens the page of its lesson (13.11.2026)
        klickbar = angemeldet is not None and bereich.startswith("/konto")
        return _s(request, "stand.html", klasse=k, fach=s.get(Fach, fach), staende=staende,
                  wochen=wochen,
                  wochen_max=heftkalender.WOCHEN_MAX, moderator=moderator,
                  hochladen=hochladen, bitten=bitten, angefragt=bitte.angefragt(s, k, fach),
                  gerade=gerade, klickbar=klickbar)

    def _rechte(request: Request, s: Session, k: Klasse) -> dict:
        """Signed in to the account: who may do what on the page of a lesson
        (else the page is not there – it is for working, not for the app)."""
        from heftpilot_server import rollen, scans
        from heftpilot_server.anmeldung import COOKIE_CSRF, zufall
        angemeldet = getattr(request.state, "heftpilot", None)
        if angemeldet is None or not bereich.startswith("/konto"):
            raise HTTPException(404, "Diese Seite gibt es nur im Konto.")
        from heftpilot_server import bedingungen
        p = angemeldet[1]
        return {"ich": p, "moderator": scans.ist_moderator(s, p.id, k.id),
                "zustimmung": scans.ZUSTIMMUNG, "bedingungen_ok": bedingungen.bestaetigt(p),
                "hochladen": scans.darf_hochladen(s, p.id, k.id),
                "bitten": rollen.hat_rolle(s, p.id, k.id, "eltern", "moderator", "schueler"),
                # the forms need the cookie; reached by a bookmark it may
                # have expired – then a new one is set with the page (review 16.11.)
                "csrf": request.cookies.get(COOKIE_CSRF) or zufall(),
                "kopfzeilen": {**KOPFZEILEN, "Content-Security-Policy": KOPFZEILEN[
                    "Content-Security-Policy"].replace("form-action 'none'",
                                                       "form-action 'self'")}}

    def _mit_csrf(request: Request, antwort, csrf: str):
        """Set the CSRF cookie with the page if it was missing (as konto._seite)."""
        from heftpilot_server.anmeldung import COOKIE_CSRF, cookie_setzen
        if request.cookies.get(COOKIE_CSRF) != csrf:
            cookie_setzen(antwort, oeffentlicher_pfad(request), COOKIE_CSRF, csrf, 86400)
        return antwort

    def _fach_pruefen(request: Request, s: Session, fach: str) -> Fach:
        if not FACH_ZEICHEN.match(fach) or not _fach_erlaubt(request, fach) or \
                s.get(Fach, fach) is None:
            raise HTTPException(404, "Dieses Fach gibt es hier nicht.")
        return s.get(Fach, fach)

    @router.get("/{ordner}/{fach}/tag/{datum}")
    def tag(request: Request, fach: str, datum: str, hochgeladen: int = 0,
            k: Klasse = Depends(zugang), s: Session = Depends(sitzung_api)):
        """One lesson of a subject (13.11.2026): each binder with its state,
        photos and entry, and what can be done right here – confirm the
        date, mark a gap, place a photo of this day, report „fiel aus“ or
        „nichts Neues“, upload for this day, ask for the pages."""
        from heftpilot_server import bitte, heftdienst, heftkalender, seiten
        f = _fach_pruefen(request, s, fach)
        try:
            tag_ = date.fromisoformat(datum)
        except ValueError:
            raise HTTPException(404, "Diesen Tag gibt es nicht.") from None
        # only days around this school year (9999-12-31 gave an error 500)
        if abs((tag_ - heftdienst.heute()).days) > 400:
            raise HTTPException(404, "Diesen Tag gibt es nicht.")
        rechte = _rechte(request, s, k)
        info = heftkalender.tag_info(s, k, fach, tag_)
        heftcrew = rechte["moderator"] or heftdienst.darf_ausfall(s, rechte["ich"].id, k, tag_,
                                                                   fach)
        return _mit_csrf(request, _s(
            request, "tag.html", klasse=k, fach=f, info=info, **rechte,
            heftcrew=heftcrew, angefragt=tag_ in bitte.angefragt(s, k, fach),
            anfragbar=bitte.anfragbar(s, k, fach, tag_),
            hochgeladen=max(0, min(hochgeladen, 99)),
            stelle_text=seiten.stelle_text, anschluss_texte=seiten.ANSCHLUSS,
            zurueck=f"lesen/{k.ordner}/{fach}/tag/{tag_.isoformat()}"), rechte["csrf"])

    @router.get("/{ordner}/{fach}/seite/{heft_nr}/{nr}")
    def heftseite(request: Request, fach: str, heft_nr: int, nr: int,
                  k: Klasse = Depends(zugang), s: Session = Depends(sitzung_api)):
        """One page of a notebook by page (vocabulary book): photos, entry,
        connection to the page before."""
        from heftpilot_server import heftkalender, scans, seiten
        f = _fach_pruefen(request, s, fach)
        h = next((x for x in scans.hefte(s, k) if x.fach_id == fach and x.nummer == heft_nr
                  and x.ordnung == "seite"), None)
        if h is None or not 1 <= nr <= 999:
            raise HTTPException(404, "Diese Heftseite gibt es nicht.")
        rechte = _rechte(request, s, k)
        return _mit_csrf(request, _s(
            request, "tag.html", klasse=k, fach=f, seite=heftkalender.seite_info(s, k, h, nr),
            heft=h, **rechte, stelle_text=seiten.stelle_text,
            anschluss_texte=seiten.ANSCHLUSS,
            zurueck=f"lesen/{k.ordner}/{fach}/seite/{heft_nr}/{nr}"), rechte["csrf"])

    @router.get("/{ordner}/{fach}/{name}/uebungsblatt.pdf")
    def uebungsblatt(request: Request, fach: str, name: str, k: Klasse = Depends(zugang),
                     s: Session = Depends(sitzung_api)):
        """The cards of an entry as a worksheet on paper, with the solutions
        at the end (uebungsblatt.py, 15.11.2026)."""
        from heftpilot_server import uebungsblatt as blatt
        d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.schluessel == f"{fach}/{name}",
                                            Dokument.status == "freigegeben"))
        if d is None or not _fach_erlaubt(request, d.fach_id) or \
                not (d.karten or d.vokabeln):
            raise HTTPException(404, "Diesen Eintrag gibt es hier nicht.")
        try:
            daten = blatt.pdf(k.name, d)
        except blatt.PdfFehler as f:
            raise HTTPException(503, str(f)) from None
        return Response(daten, media_type="application/pdf", headers={
            **KOPFZEILEN, "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="uebungsblatt-{fach}-{name}.pdf"'})

    @router.get("/{ordner}/{fach}/{name}")
    def dokument(request: Request, fach: str, name: str, k: Klasse = Depends(zugang),
                 s: Session = Depends(sitzung_api)):
        d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.schluessel == f"{fach}/{name}",
                                            Dokument.status == "freigegeben"))
        if d is None or not _fach_erlaubt(request, d.fach_id):
            raise HTTPException(404, "Diesen Eintrag gibt es hier nicht.")
        # signed in: the page may embed the web app (preview, konto_vorschau.py)
        if bereich.startswith("/konto"):
            from heftpilot_server.konto_vorschau import mit_rahmen
            extra_kopf = {"kopfzeilen": mit_rahmen(KOPFZEILEN)}
        else:
            extra_kopf = {}
        return _s(request, "dokument.html", **extra_kopf, klasse=k, fach=d.fach, d=d,
                  fotos=_fotos_zum_eintrag(request, s, d) if bereich.startswith("/konto") else [],
                  text=markdown_html(rumpf_eintrag(d)),
                  hinweise=any(v.hinweis for v in d.vokabeln),
                  blaetter=blaetter(d, k), rechte=RECHT_TEXT)

    return router


# behind nginx Basic Auth per class
router = lesen_router("/lesen", klasse_pruefen)
