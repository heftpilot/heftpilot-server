"""Account pages for parents: sign in by magic link, account, reading pages.

Under /heftpilot/konto/ without Basic Auth (nginx removes X-Heftpilot-Klasse
there); the service checks session and role itself. Pages as plain HTML
forms, no JavaScript; every form carries a CSRF token (double submit).
Sign-in logic: `anmeldung`; accounts are created by the operator
(`heftpilot eltern anlegen`), there is no self-registration.

Moderators also allow AI programs here (/konto/mcp/<token>, the consent
step of the OAuth flow of the MCP service, mcp_dienst.py) and remove them
again.
"""
import re
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import (anrede, app_zugang, bedingungen, entwuerfe, heftdienst, konten,
                              lehrkraft, mail, pruefzugang, scans)
from heftpilot_server.config import einstellungen as konfiguration
from heftpilot_server.db import sitzung_api
from heftpilot_server.lesen import KOPFZEILEN, lesen_router, oeffentlicher_pfad, seite
from heftpilot_server.lesen import vorlagen as lesen_vorlagen
from heftpilot_server.models import (LESER, AppZugang, Benachrichtigung, BrowserSitzung,
                                     Ereignis, Klasse,
                                     OAuthAnfrage, OAuthClient, OAuthCode, Person,
                                     Rollenzuweisung, Verbindung)

router = APIRouter(prefix="/konto")

# forms post to this page; nothing may be cached (personal pages)
KONTO_KOPFZEILEN = {**KOPFZEILEN,
                    "Content-Security-Policy": KOPFZEILEN["Content-Security-Policy"]
                    .replace("form-action 'none'", "form-action 'self'")
                    # only our own scripts (copy button, dragging), nothing inline;
                    # dragging saves the new order with fetch (connect-src)
                    + "; script-src 'self'; connect-src 'self'",
                    "Cache-Control": "no-store"}

KLAPPEN_JS = """// Folded areas (<details>) of the account pages (basis.html):
// – what the address points to (#anchor, also after a form came back here,
//   e.g. a deleted scan) is opened together with the areas around it;
// – what was opened or closed stays so on this page (this tab only), so the
//   way back after an action finds the same areas open;
// – closing a long area brings its title back into view.
(function () {
  var schluessel = 'klappen:' + location.pathname + location.search.replace(/[?&]ok=[^&]*/, '');
  var stand = {};
  try { stand = JSON.parse(sessionStorage.getItem(schluessel) || '{}'); } catch (e) { stand = {}; }
  function merken() {
    try { sessionStorage.setItem(schluessel, JSON.stringify(stand)); } catch (e) {}
  }
  document.querySelectorAll('details[id]').forEach(function (d) {
    if (stand.hasOwnProperty(d.id)) d.open = stand[d.id];
  });
  function hin() {
    var id = decodeURIComponent(location.hash.slice(1));
    var ziel = id && document.getElementById(id);
    if (!ziel) return;
    for (var x = ziel; x; x = x.parentElement) {
      if (x.tagName === 'DETAILS' && !x.open) x.open = true;
    }
    ziel.scrollIntoView();
  }
  hin();
  window.addEventListener('hashchange', hin);
  // in the app's parents' area (WebView, lesen.in_app): own links open in
  // the same view – a new tab does not exist there; other sites keep
  // target=_blank, the app opens them in the system browser
  if (document.body.classList.contains('in-app')) {
    document.querySelectorAll('a[target="_blank"]').forEach(function (a) {
      if (a.origin === location.origin) a.removeAttribute('target');
    });
  }
  document.addEventListener('toggle', function (e) {
    var d = e.target;
    if (d.tagName !== 'DETAILS') return;
    if (d.id) { stand[d.id] = d.open; merken(); }
    var titel = d.querySelector('summary');
    if (!d.open && titel && titel.getBoundingClientRect().top < 0) titel.scrollIntoView();
  }, true);
  // tapping a photo (links to …/gross): the big picture over the page, not a
  // new page – a form with photos taken or text typed stays as it is
  // (27.11.2026); a tap or ✕ closes it, two fingers zoom on a phone
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href$="/gross"]');
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    var gross = document.createElement('div');
    gross.className = 'bild-gross';
    gross.setAttribute('role', 'dialog');
    gross.setAttribute('aria-label', 'Foto groß – antippen zum Schließen');
    var zu = document.createElement('button');
    zu.type = 'button';
    zu.className = 'zu';
    zu.textContent = '✕';
    zu.setAttribute('aria-label', 'Schließen');
    var bild = document.createElement('img');
    bild.src = a.href;
    bild.alt = 'Foto groß';
    gross.appendChild(zu);
    gross.appendChild(bild);
    function schliessen() { gross.remove(); document.removeEventListener('keydown', taste); }
    function taste(ev) { if (ev.key === 'Escape') schliessen(); }
    zu.addEventListener('click', schliessen);
    gross.addEventListener('click', function (ev) { if (ev.target === gross) schliessen(); });
    document.addEventListener('keydown', taste);
    document.body.appendChild(gross);
    zu.focus();
  });
  // the upload buttons (_fotos_waehlen.html): with script the file fields
  // hide behind their buttons; after choosing, a line says what is chosen,
  // „Neu wählen“ empties it, the upload button of the form stands out.
  // A camera field takes one photo; after each a fresh field takes its place
  // (same id, so the button opens the camera again), the photo stays.
  document.documentElement.classList.add('mit-skript');
  function stand(kasten) {
    var namen = [], fotos = 0;
    kasten.querySelectorAll('input[type=file]').forEach(function (f) {
      for (var i = 0; i < f.files.length; i++) {
        if (f.classList.contains('kamera')) { fotos += 1; } else { namen.push(f.files[i].name); }
      }
    });
    var zeile = kasten.querySelector('.fotos-stand');
    var form = kasten.closest('form');
    var zahl = namen.length + fotos;
    if (form) form.classList.toggle('dateien-gewaehlt', zahl > 0);
    if (!zeile) return;
    zeile.hidden = zahl === 0;
    zeile.textContent = '';
    if (!zahl) return;
    var text = zahl + (zahl === 1 ? ' Datei' : ' Dateien') + ' gewählt: ' +
      namen.concat(fotos ? [fotos + (fotos === 1 ? ' Foto' : ' Fotos') + ' aufgenommen'] : [])
        .join(', ');
    zeile.appendChild(document.createTextNode(text + ' '));
    var neu = document.createElement('button');
    neu.type = 'button';
    neu.className = 'klein leise';
    neu.textContent = 'Neu wählen';
    neu.addEventListener('click', function () {
      var kameras = kasten.querySelectorAll('input.kamera');
      kameras.forEach(function (f, i) { if (i < kameras.length - 1) f.remove(); });
      kasten.querySelectorAll('input[type=file]').forEach(function (f) { f.value = ''; });
      stand(kasten);
    });
    zeile.appendChild(neu);
  }
  // the upload on top: only the date or the page field, as the notebook needs
  function ordnung(auswahl) {
    var form = auswahl.closest('form');
    var o = auswahl.selectedOptions[0] ? auswahl.selectedOptions[0].dataset.ordnung : '';
    form.querySelectorAll('.fuer-ordnung').forEach(function (d) {
      d.hidden = !!o && d.dataset.ordnung !== o;
    });
  }
  document.querySelectorAll('select[name=heft]').forEach(function (a) {
    if (a.closest('form').querySelector('.fuer-ordnung')) {
      ordnung(a);
      a.addEventListener('change', function () { ordnung(a); });
    }
  });
  document.addEventListener('change', function (e) {
    var feld = e.target;
    var kasten = feld.closest && feld.closest('.fotos-waehlen');
    if (!kasten || feld.type !== 'file') return;
    if (feld.classList.contains('kamera') && feld.files.length) {
      var neu = feld.cloneNode();
      neu.value = '';
      var id = feld.id;
      feld.id = id + '-' + kasten.querySelectorAll('input.kamera').length;
      feld.parentNode.insertBefore(neu, feld.nextSibling);
      neu.id = id;
    }
    stand(kasten);
  }, true);
})();
"""
KLAPPEN_JS_VERSION = __import__("hashlib").sha256(KLAPPEN_JS.encode()).hexdigest()[:8]
# in the address of the script in basis.html, so a changed one loads at once
lesen_vorlagen.env.globals["klappen_js_version"] = KLAPPEN_JS_VERSION


@__import__("jinja2").pass_context
def _bedingungen_punkte(ctx) -> list[tuple[str, str]]:
    """The contribution conditions folded right at the upload (27.11.2026): a
    link to their page left the form – in the app the photos were gone."""
    return bedingungen.punkte_fuer(bool(ctx.get("sie")))


lesen_vorlagen.env.globals["bedingungen_punkte"] = _bedingungen_punkte


@router.get("/klappen.js")
def klappen_js():
    return Response(KLAPPEN_JS, media_type="text/javascript", headers={
        "Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})


def _seite(request: Request, vorlage: str, status: int = 200,
           kopfzeilen: dict | None = None, **daten):
    """Account page; makes sure the browser has a CSRF cookie."""
    csrf = request.cookies.get(an.COOKIE_CSRF) or an.zufall()
    antwort = seite(request, vorlage, status, bereich="/konto/lesen",
                    kopfzeilen=kopfzeilen or KONTO_KOPFZEILEN, csrf=csrf, **daten)
    if request.cookies.get(an.COOKIE_CSRF) != csrf:
        an.cookie_setzen(antwort, oeffentlicher_pfad(request), an.COOKIE_CSRF, csrf, 86400)
    return antwort


def _zur(request: Request, weg: str) -> RedirectResponse:
    return RedirectResponse(f"{oeffentlicher_pfad(request)}/konto/{weg}", status_code=303)


# where a form on the page of a lesson or notebook page sends back to
# (heftkalender, 13.11.2026) – only that page, never another address
_ZURUECK = re.compile(r"lesen/[a-z0-9-]+/[a-z-]+/(tag/\d{4}-\d\d-\d\d|seite/\d{1,2}/\d{1,3})"
                      r"(#[a-z0-9-]+)?")


def zurueck(request: Request, formular, zusatz: str = "") -> RedirectResponse | None:
    """Back to the page of the lesson the form came from (field `zurueck`);
    [zusatz]: a query for the message there, e.g. „hochgeladen=2“."""
    weg = str(formular.get("zurueck", "") or "")
    if not _ZURUECK.fullmatch(weg):
        return None
    if zusatz:
        seite, _, anker = weg.partition("#")
        weg = f"{seite}?{zusatz}" + (f"#{anker}" if anker else "")
    return _zur(request, weg)


# a whole entry from the editor, URL-encoded (umlauts and line breaks take
# several bytes each); until 17.11.2026 10 000 bytes cut long entries off
FORMULAR_MAX = 2_000_000


async def _formular(request: Request) -> dict:
    """application/x-www-form-urlencoded, without an extra library. Too
    large: an error, never a silently shortened text."""
    roh = await request.body()
    if len(roh) > FORMULAR_MAX:
        raise HTTPException(413, "Der Text ist zu lang zum Speichern.")
    return {k: v[0] for k, v in parse_qs(roh.decode("utf-8", "replace")).items()}


async def _gepruefter(request: Request) -> dict:
    formular = await _formular(request)
    if not an.csrf_ok(request, formular):
        raise HTTPException(403, "Das Formular ist abgelaufen – bitte die Seite neu laden.")
    return formular


def _person(request: Request, s: Session) -> tuple[Person, BrowserSitzung]:
    treffer = an.angemeldet(request, s)
    if treffer is None:
        raise HTTPException(401)
    return treffer


def _klassen(s: Session, p: Person) -> list[Klasse]:
    """Classes this person reads, real ones first, the demo class last."""
    alle = s.scalars(select(Klasse).join(Rollenzuweisung,
                                         Rollenzuweisung.gruppe_id == Klasse.gruppe_id)
                     .where(Rollenzuweisung.person_id == p.id,
                            Rollenzuweisung.rolle.in_(LESER))
                     .distinct()).all()
    return sorted(alle, key=lambda k: (bool(k.schule and k.schule.kuerzel == "demo"), k.ordner))


def klasse_mit_sitzung(ordner: str, request: Request,
                       s: Session = Depends(sitzung_api)) -> Klasse:
    """Class for the reading pages under /konto/lesen: signed in and parent
    of this class. The header X-Heftpilot-Klasse counts for nothing here."""
    p, _ = _person(request, s)
    request.state.angemeldet_als = p.anzeigename     # for the page header
    for k in _klassen(s, p) + lehrkraft.klassen(s, p.id):
        if k.ordner == ordner:
            # moderators get „Bearbeiten“ and „Versionen“ on the entry pages,
            # teachers for their subjects; teachers read only their subjects
            request.state.moderator = scans.ist_moderator(s, p.id, k.id)
            request.state.bearbeiten_faecher = lehrkraft.lehr_faecher(s, p.id, k.id)
            request.state.faecher = lehrkraft.lese_faecher(s, p.id, k)
            return k
    raise HTTPException(403, "Diese Klasse gehört nicht zu deinem Konto.")


# reading pages for signed-in parents, same pages as /lesen
lesen = lesen_router("/konto/lesen", klasse_mit_sitzung,
                     angemeldet_als=lambda r: getattr(r.state, "angemeldet_als", None),
                     bearbeiten=lambda r: getattr(r.state, "moderator", False),
                     bearbeiten_faecher=lambda r: getattr(r.state, "bearbeiten_faecher", set()))


# ---------------------------------------------------------------- sign in

@router.get("/anmelden")
def anmelden_formular(request: Request, s: Session = Depends(sitzung_api)):
    # already signed in (e.g. „Anmelden“ on the info page): straight to the overview
    if an.angemeldet(request, s) is not None:
        return _zur(request, "")
    # the app review cannot get a mail: while the review access is on, a link
    # to its sign-in (28.11.2026) – the app's demo opens exactly this page
    antwort = _seite(request, "konto_anmelden.html", pruefzugang=konfiguration().pruefzugang)
    if not request.cookies.get(an.COOKIE_BINDUNG):
        an.cookie_setzen(antwort, oeffentlicher_pfad(request), an.COOKIE_BINDUNG, an.zufall(),
                         86400)
    return antwort


@router.post("/anmelden")
async def anmelden(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    pfad = oeffentlicher_pfad(request)
    bindung = request.cookies.get(an.COOKIE_BINDUNG) or an.zufall()
    _link_mail(request, s, formular.get("mail", ""), bindung,
               fuer_ki=WEITER.match(request.cookies.get(COOKIE_WEITER, "")) is not None)
    antwort = _seite(request, "konto_code.html", titel="Mail ist unterwegs",
                     meldung="Wenn die Adresse bei Heftpilot bekannt ist, kommt gleich eine "
                             "Mail mit einem Anmelde-Link und einem Code. Beides gilt "
                             f"{an.LINK_MINUTEN} Minuten.")
    if not request.cookies.get(an.COOKIE_BINDUNG):
        an.cookie_setzen(antwort, pfad, an.COOKIE_BINDUNG, bindung, 86400)
    return antwort


@router.get("/pruefung")
def pruefung_formular(request: Request):
    """Sign-in for the app review (pruefzugang.py): not linked anywhere, only
    named in the review notes; 404 unless switched on."""
    if not konfiguration().pruefzugang:
        raise HTTPException(404)
    return _seite(request, "konto_pruefung.html")


@router.post("/pruefung")
async def pruefung(request: Request, s: Session = Depends(sitzung_api)):
    if not konfiguration().pruefzugang:
        raise HTTPException(404)
    formular = await _gepruefter(request)
    p = pruefzugang.anmelden(s, formular.get("benutzer", ""), formular.get("passwort", ""))
    if p is None:
        return _seite(request, "konto_pruefung.html", 400,
                      fehler="User name or password is wrong, or the access has expired.")
    token = an.sitzung_starten(s, p.id, an.browser_kurz(request.headers.get("user-agent")))
    s.commit()
    antwort = _zur(request, "")
    an.cookie_setzen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG, token,
                     an.SITZUNG_TAGE * 86400)
    return antwort


def _link_mail(request: Request, s: Session, adresse: str, bindung: str,
               bestaetigen: bool = False, fuer_ki: bool = False):
    """Mail with link and code (the same answer whether the address is known).
    [fuer_ki]: the sign-in started on the consent page of an AI program –
    the mail says so, so it does not look like a stranger's sign-in."""
    treffer = an.link_anfordern(s, adresse, bindung)
    if not treffer:
        return
    p, token, code = treffer
    url = an.adresse(request, f"{oeffentlicher_pfad(request)}/konto/link/{token}")
    wozu = ("zum Bestätigen dieses Browsers" if bestaetigen else "zum Anmelden")
    t = lambda du, sie: anrede.text(p, du, sie)  # noqa: E731
    anlass = (t("Du verbindest gerade ein KI-Programm mit Heftpilot. Dafür meldest du "
                "dich zuerst im Browser an; danach fragt Heftpilot, ob du das Programm "
                "erlaubst.\n\n",
                "Sie verbinden gerade ein KI-Programm mit Heftpilot. Dafür melden Sie "
                "sich zuerst im Browser an; danach fragt Heftpilot, ob Sie das Programm "
                "erlauben.\n\n") if fuer_ki else "")
    try:
        mail.senden("Heftpilot: Anmelde-Link" if not bestaetigen else "Heftpilot: Bestätigung",
                    t(f"Hallo {p.anzeigename},\n\n{anlass}hier ist dein Link",
                      f"Guten Tag {p.anzeigename},\n\n{anlass}hier ist Ihr Link")
                    + f" {wozu} bei Heftpilot:\n\n{url}\n\n"
                    + t("Oder gib in dem Browser, in dem du ihn angefordert hast, diesen Code ein",
                        "Oder geben Sie in dem Browser, in dem Sie ihn angefordert haben, "
                        "diesen Code ein")
                    + f": {code[:3]} {code[3:]}\n\n"
                    f"Beides gilt {an.LINK_MINUTEN} Minuten und nur einmal.\n\n"
                    + t("Hast du das nicht angefordert, kannst du diese Mail ignorieren.\n",
                        "Haben Sie das nicht angefordert, können Sie diese Mail ignorieren.\n"),
                    p.email)
    except mail.MailFehler:
        pass    # the same answer as always; the operator sees it in the log


def _neue_sitzung(request: Request, s: Session, link, stufe: str) -> RedirectResponse:
    """Session from a link or code; mail "neue Anmeldung"; back to where the
    sign-in started (consent page of an AI program)."""
    browser = an.browser_kurz(request.headers.get("user-agent"))
    alt = an.angemeldet(request, s)
    if alt and alt[0].id == link.person_id and alt[1].app_zugang_id and stufe == "voll":
        # the app's web view, signed in with its access (app_anmeldung.py):
        # the code confirms this device for good, the session stays a day
        link.benutzt_am = an.jetzt()
        alt[1].stufe = "voll"
        z = s.get(AppZugang, alt[1].app_zugang_id)
        if z is not None:
            z.bestaetigt = an.jetzt()
        s.commit()
        return _zur(request, "")
    token = an.link_einloesen(s, link, browser, stufe)
    if alt and alt[0].id == link.person_id:      # a confirmation replaces the old session
        s.delete(alt[1])
        s.commit()
    p = s.get(Person, link.person_id)
    pfad = oeffentlicher_pfad(request)
    weiter = request.cookies.get(COOKIE_WEITER, "")
    t = lambda du, sie: anrede.text(p, du, sie)  # noqa: E731
    anlass = (" – im Zuge der Verbindung eines KI-Programms; ob "
              + t("du das Programm erlaubst", "Sie das Programm erlauben")
              + ", fragt Heftpilot gleich danach" if WEITER.match(weiter) else "")
    try:
        mail.senden("Heftpilot: neue Anmeldung",
                    t(f"Hallo {p.anzeigename},", f"Guten Tag {p.anzeigename},")
                    + "\n\nbei Heftpilot hat sich gerade ein Browser mit "
                    + t("deinem", "Ihrem") + f" Konto angemeldet ({browser}"
                    f"{', eingeschränkt' if stufe != 'voll' else ''}){anlass}.\n\n"
                    + t("Warst du das nicht?", "Waren Sie das nicht?") + " Unter\n"
                    f"{an.adresse(request, f'{pfad}/konto/')}\n"
                    + t("kannst du", "können Sie") + " alle Browser abmelden.\n", p.email)
    except mail.MailFehler:
        pass
    antwort = _zur(request, weiter if WEITER.match(weiter) else "")
    an.cookie_setzen(antwort, pfad, an.COOKIE_SITZUNG, token, an.SITZUNG_TAGE * 86400)
    if stufe == "voll":
        an.cookie_loeschen(antwort, pfad, an.COOKIE_BINDUNG)
    an.cookie_loeschen(antwort, pfad, COOKIE_WEITER)
    return antwort


@router.post("/code")
async def code_einloesen(request: Request, s: Session = Depends(sitzung_api)):
    """The code from the mail, in the browser that asked for it."""
    formular = await _gepruefter(request)
    link = an.code_pruefen(s, request.cookies.get(an.COOKIE_BINDUNG), formular.get("code", ""))
    if link is None:
        return _seite(request, "konto_code.html", 400, titel="Code stimmt nicht",
                      meldung="Der Code stimmt nicht oder ist abgelaufen. Nach fünf falschen "
                              "Versuchen gilt er nicht mehr – dann einen neuen Link anfordern.",
                      fehler=True)
    return _neue_sitzung(request, s, link, "voll")


ABGELAUFEN = ("Dieser Link ist abgelaufen oder schon benutzt. Einfach einen neuen "
              "anfordern.")


@router.get("/link/{token}")
def link_seite(request: Request, token: str, s: Session = Depends(sitzung_api)):
    """Only shows a button: mail scanners open links, that must not sign in.
    In another browser than the one that asked: a question first, and the
    session gets the level 'eltern'."""
    link = an.link_finden(s, token)
    if link is None:
        return _seite(request, "konto_hinweis.html", titel="Anmelden nicht möglich",
                      meldung=ABGELAUFEN, neu_anfordern=True)
    anders = not an.gleicher_browser(link, request.cookies.get(an.COOKIE_BINDUNG))
    return _seite(request, "konto_link.html", token=token, anders=anders)


@router.post("/link")
async def link_einloesen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    link = an.link_finden(s, formular.get("token", ""))
    if link is None:
        return _seite(request, "konto_hinweis.html", 400, titel="Anmelden nicht möglich",
                      meldung=ABGELAUFEN, neu_anfordern=True)
    if an.gleicher_browser(link, request.cookies.get(an.COOKIE_BINDUNG)):
        return _neue_sitzung(request, s, link, "voll")
    if formular.get("anderer_browser") != "ja":
        return _seite(request, "konto_link.html", 400, token=formular.get("token", ""),
                      anders=True)
    return _neue_sitzung(request, s, link, "eltern")


# ------------------------------------------------- confirm a limited session

class BestaetigungNoetig(Exception):
    """A moderator function in a session signed in from another browser."""


def person_voll(request: Request, s: Session) -> tuple[Person, BrowserSitzung]:
    """Signed in with the full level (moderator functions, scans)."""
    p, sitz = _person(request, s)
    if sitz.stufe != "voll":
        raise BestaetigungNoetig()
    return p, sitz


@router.get("/bestaetigen")
def bestaetigen_seite(request: Request, s: Session = Depends(sitzung_api)):
    p, sitz = _person(request, s)
    if sitz.stufe == "voll":
        return _zur(request, "")
    return _seite(request, "konto_bestaetigen.html", person=p, angemeldet_als=p.anzeigename,
                  app_sitzung=sitz.app_zugang_id is not None)


@router.post("/bestaetigen")
async def bestaetigen(request: Request, s: Session = Depends(sitzung_api)):
    """A new mail with link and code for this browser; either of them makes
    the session full."""
    await _gepruefter(request)
    p, _ = _person(request, s)
    bindung = request.cookies.get(an.COOKIE_BINDUNG) or an.zufall()
    _link_mail(request, s, p.email, bindung, bestaetigen=True)
    antwort = _seite(request, "konto_code.html", titel="Mail ist unterwegs",
                     meldung="Gleich kommt eine Mail mit einem Link und einem Code. "
                             + anrede.text(p, "Gib den Code hier ein oder öffne",
                                           "Geben Sie den Code hier ein oder öffnen Sie")
                             + " den Link in diesem Browser.",
                     angemeldet_als=p.anzeigename)
    if not request.cookies.get(an.COOKIE_BINDUNG):
        an.cookie_setzen(antwort, oeffentlicher_pfad(request), an.COOKIE_BINDUNG, bindung,
                         86400)
    return antwort


# ---------------------------------------------------------------- account

@router.get("/")
def konto(request: Request, s: Session = Depends(sitzung_api)):
    treffer = an.angemeldet(request, s)
    if treffer is None:
        return _zur(request, "anmelden")
    p, aktuell = treffer
    sitzungen = s.scalars(select(BrowserSitzung).where(BrowserSitzung.person_id == p.id)
                          .order_by(BrowserSitzung.zuletzt_genutzt.desc())).all()
    b = s.get(Benachrichtigung, p.id)
    verbindungen = s.scalars(select(Verbindung).where(Verbindung.person_id == p.id)
                             .order_by(Verbindung.erstellt)).all()
    # MCP runs on the own domain only (not below /heftpilot on a shared host)
    mcp_adresse = f"{konfiguration().basis_url.rstrip('/')}/mcp" if _mcp_darf(s, p) else None
    return _seite(request, "konto.html", person=p, klassen=_klassen(s, p),
                  uebersicht=_uebersicht(s, p, bool(mcp_adresse),
                                         request.cookies.get(COOKIE_KLASSE)), gruppen=GRUPPEN, ki_offen=request.query_params.get("ki") == "1",
                  eingeschraenkt=aktuell.stufe != "voll",
                  meldungen={"gespeichert": [("ok", "Gespeichert.")],
                             "favoriten": [("ok", "Favoriten gespeichert.")]}.get(
                      request.query_params.get("ok", ""), []),
                  neue_inhalte=bool(b and b.neue_inhalte), sitzungen=sitzungen,
                  # only when one of the classes has a Heftdienst
                  heftdienst_mails=(bool(b is None or b.heftdienst) if any(
                      heftdienst.ist_an(k) for k in _klassen(s, p)) else None),
                  # only for moderators of a class
                  entwurf_mails=(bool(b is None or b.entwuerfe) if any(
                      scans.ist_moderator(s, p.id, k.id) for k in _klassen(s, p)) else None),
                  aktuell=aktuell.id, angemeldet_als=p.anzeigename,
                  verbindungen=verbindungen, mcp_adresse=mcp_adresse,
                  scans=bool(scans.klassen(s, p.id)), datenschutz=konfiguration().datenschutz(),
                  offene_entwuerfe=len(entwuerfe.liste(s, p.id, offen=True)) if mcp_adresse else 0)


# tiles of a class on the overview: key → group, title (favourites keep the
# key; the order here is the order on the page). The same groups for every
# role, named by what one does (decided 18.10.2026): what is open first, then
# reading, taking part, keeping the class, setting up once; each role sees
# the tiles it may use, empty groups go. „Hefte“ is keeping the class for
# moderators (they create the books), taking part for families.
GRUPPEN = ("Zu tun", "Lesen", "Mitmachen", "Klasse verwalten", "Einrichten")
# Order as in the row of areas on every page (navigation.py): read, then the
# steps of the work – scan, transcribe, approve – then notebooks and
# Heftcrew (decided 21.10.2026); favourites keep it too. The steps are named
# by what one does, the overviews by what they show; a subtitle says what
# one does there, for the role. „Weiter scannen“ is the top of „Scannen“,
# teachers scan too (no tile of their own any more)
KACHELN = {
    "lesen": ("Lesen", "Lesen"),
    "zeitraum": ("Lesen", "Was war wann?"),
    "hochladen": ("Mitmachen", "Scannen"),
    "abschreiben": ("Mitmachen", "Abschreiben"),
    "entwuerfe": ("Mitmachen", "Freigeben"),
    "hefte": ("Mitmachen", "Hefte"),
    "wochenplan": ("Mitmachen", "Wochenplan"),
    "heftdienst": ("Mitmachen", "Heftcrew"),
    "mitglieder": ("Klasse verwalten", "Mitglieder"),
    "stundenplan": ("Klasse verwalten", "Stundenplan"),
    "ueberblick": ("Klasse verwalten", "Verlauf"),
    "app": ("Einrichten", "App verbinden"),
    "anki": ("Einrichten", "Nach Anki"),
    "ki": ("Einrichten", "KI verbinden"),
}


def _zu_tun(b: dict) -> list[dict]:
    """What is open for this person in the class, as tiles on top (not
    favourites – they come and go)."""
    erg = []
    if b["mein_dienst"]:
        erg.append({"titel": f"Diese Woche: {b['mein_dienst']}", "text": "fotografieren und "
                    "hochladen", "weg": f"/konto/scans/?klasse={b['klasse'].ordner}"})
    if b["moderator"] and b["zu_tun"]:
        n = b["zu_tun"]
        erg.append({"titel": f"{n} Seite{'n' if n > 1 else ''} abschreiben",
                    "text": "hochgeladen, noch ohne Abschrift",
                    "weg": f"/konto/scans/abschreiben?klasse={b['klasse'].ordner}"})
    if (b["moderator"] or b["lehrkraft"]) and b["offen"]:
        n = b["offen"]
        erg.append({"titel": f"{n} Entw{'ürfe' if n > 1 else 'urf'} freigeben",
                    "text": "prüfen und in die App geben", "weg": "/konto/entwuerfe/"})
    return [{**x, "schluessel": "", "gruppe": "Zu tun", "zahl": 0} for x in erg]


def favoriten_von(p: Person) -> list[str]:
    return [x for x in (p.favoriten or "").split(",") if x in KACHELN]


def _kacheln(b: dict, mcp: bool) -> list[dict]:
    """The tiles this person sees in the class of block [b], in page order;
    `weg` starting with / gets the public path in front."""
    ordner = b["klasse"].ordner
    mod = b["moderator"]
    verwalten = mod or b["klassenleitung"]
    eigene = b["nur_lehrkraft"] and not b["klassenleitung"]      # a subject teacher
    geraete = b["app_geraete"]
    moegliche = [
        ("lesen", b["lesen"], f"/konto/lesen/{ordner}/",
         "Einträge der eigenen Fächer" if eigene else "alle Hefteinträge"),
        ("zeitraum", b["lesen"], f"/konto/lesen/{ordner}/zeitraum",
         "gefehlt? zum Nachtragen, auch als PDF"),
        ("hochladen", b["hochladen"], f"/konto/scans/?klasse={ordner}",
         "wo es weitergeht, hochladen" if mod else "Heftseiten hochladen"),
        ("abschreiben", mod, f"/konto/scans/abschreiben?klasse={ordner}",
         "Seiten abschreiben" if b["zu_tun"] else "nichts offen", b["zu_tun"]),
        ("entwuerfe", mod or b["lehrkraft"], "/konto/entwuerfe/",
         ("Entwürfe prüfen" if b["offen"] else "nichts offen") if mod
         else "Entwürfe der eigenen Fächer", b["offen"]),
        ("hefte", b["hochladen"], f"/konto/scans/hefte?klasse={ordner}",
         "Themen und Reihenfolge" if mod else "alle Hefte ansehen"),
        ("wochenplan", mod, f"/konto/scans/hervorheben?klasse={ordner}",
         "was die App diese Woche vorschlägt, Schulaufgaben"),
        ("heftdienst", b["heftdienst"], f"/konto/heftdienst/?klasse={ordner}",
         "wer welches Fach fotografiert"),
        ("mitglieder", mod, f"/konto/mitglieder/?klasse={ordner}", "einladen und verwalten"),
        ("stundenplan", verwalten, f"/konto/heftdienst/?klasse={ordner}#stundenplan",
         "Fächer je Tag, Ausfälle"),
        ("ueberblick", verwalten, f"/konto/ueberblick/?klasse={ordner}", "was wann dazukam"),
        ("app", b["lesen"] and b["app_zugang"], f"/konto/app/?klasse={ordner}",
         "1 Gerät verbunden" if geraete == 1 else f"{geraete} Geräte verbunden" if geraete
         else "Handy per QR-Code"),
        ("anki", b["lesen"], f"/konto/anki/?klasse={ordner}", "Karten als Anki-Stapel"),
        ("ki", mod and mcp, "?ki=1#ki", "mit KI abschreiben"),
    ]
    return [{"schluessel": t[0], "titel": KACHELN[t[0]][1],
             "gruppe": "Klasse verwalten" if t[0] == "hefte" and mod else KACHELN[t[0]][0],
             "weg": t[2], "text": t[3], "zahl": t[4] if len(t) > 4 else 0}
            for t in moegliche if t[1]]


# the class whose pages this browser opened last (folder name only)
COOKIE_KLASSE = "hp_klasse"
ORDNER = re.compile(r"^[a-z0-9-]{4,60}$")
LESEN_KLASSE = re.compile(r"/konto/lesen/([a-z0-9-]{4,60})/")


def _uebersicht(s: Session, p: Person, mcp: bool = False,
                zuletzt_klasse: str | None = None) -> list[dict]:
    """One block per class on the overview (/konto/), with what this person may do
    there: everybody reads and uploads, moderators also find drafts, scans
    of the class and „Weiter scannen“ (later: teachers their subjects)."""
    rollen: dict = {}
    for r in s.scalars(select(Rollenzuweisung).where(Rollenzuweisung.person_id == p.id)):
        rollen.setdefault(r.gruppe_id, set()).add(r.rolle)
    offen: dict = {}
    for e in entwuerfe.liste(s, p.id, offen=True):
        offen[e.klasse_id] = offen.get(e.klasse_id, 0) + 1
    basis = konfiguration().basis_url.rstrip("/")
    bloecke = []
    klassen = _klassen(s, p)
    klassen += [k for k in konten.moderierte_klassen(s, p.id) + lehrkraft.klassen(s, p.id)
                if k.id not in {x.id for x in klassen}]
    for k in klassen:
        r = rollen.get(k.gruppe_id, set())
        # teacher of this school year: her subjects, class teacher
        lehr = lehrkraft.lehr_faecher(s, p.id, k.id)
        leitung = lehrkraft.ist_klassenleitung(s, p.id, k.id)
        etiketten = (["Moderator"] if "moderator" in r else
                     ["Schüler/in"] if "schueler" in r else ["Eltern"] if r & set(LESER) else [])
        if lehr:
            etiketten.append(f"Lehrkraft {lehrkraft.faecher_text(s, lehr)}")
        if leitung:
            etiketten.append("Klassenleitung")
        # Heftdienst: own duties this week (families), the page (also moderators)
        familie = bool(r & {"eltern", "schueler", "moderator"})
        mein_dienst = (heftdienst.meine(s, p.id, k, heftdienst.woche_von(heftdienst.heute()))
                       if familie and heftdienst.ist_an(k) else [])
        bloecke.append({"klasse": k, "moderator": "moderator" in r, "offen_zeigen": False,
                        "heftdienst": familie and (heftdienst.ist_an(k) or "moderator" in r),
                        "mein_dienst": ", ".join(f.name for f in mein_dienst),
                        "zu_tun": entwuerfe.offen_zu_tun(s, k) if "moderator" in r else 0,
                        "rolle": " · ".join(etiketten),
                        "lehrkraft": bool(lehr), "klassenleitung": leitung,
                        "nur_lehrkraft": not r,
                        "lesen": bool(r & set(LESER)) or bool(lehr) or leitung,
                        "offen": offen.get(k.id, 0),
                        "hochladen": scans.darf_hochladen(s, p.id, k.id),
                        # the lasting key, not the school year: the app keeps its address
                        "app_adresse": f"{basis}/{k.gruppe.kennung}/",
                        # own app access per family (19a M4b), if set up here
                        "app_zugang": konfiguration().app_zugang,
                        "app_geraete": len(app_zugang.zugaenge(s, p.id, k))})
    favoriten = favoriten_von(p)
    for b in bloecke:
        b["kacheln"] = _kacheln(b, mcp)
        b["favoriten"] = [t for t in b["kacheln"] if t["schluessel"] in favoriten]
        b["zu_tun_kacheln"] = _zu_tun(b)
    # several classes: only one block open – the class whose pages this
    # browser opened last (cookie, set by api._zuletzt_klasse), else one with
    # something to do, else the first real class (the demo class comes last)
    if bloecke:
        offen_ = (next((b for b in bloecke if b["klasse"].ordner == zuletzt_klasse), None)
                  or next((b for b in bloecke if b["zu_tun_kacheln"]), None) or bloecke[0])
        offen_["offen_zeigen"] = True
    return bloecke


@router.get("/favoriten")
def favoriten_seite(request: Request, s: Session = Depends(sitzung_api)):
    """Choose the tiles shown first on the overview (for all classes)."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = _person(request, s)
    da: dict = {}                       # every tile this person has in some class
    for b in _uebersicht(s, p, _mcp_darf(s, p)):
        for t in b["kacheln"]:
            da.setdefault(t["schluessel"], t)
    gewaehlt = set(favoriten_von(p))
    return _seite(request, "konto_favoriten.html", angemeldet_als=p.anzeigename,
                  gruppen=[(g, [dict(da[x], an=x in gewaehlt) for x in KACHELN
                                if x in da and da[x]["gruppe"] == g]) for g in GRUPPEN])


@router.post("/favoriten")
async def favoriten_speichern(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    neu = [x for x in KACHELN if formular.get(f"f_{x}") == "1"]
    p.favoriten = ",".join(neu) or None
    s.commit()
    return _zur(request, "?ok=favoriten")


@router.post("/einstellungen")
async def einstellungen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    b = s.get(Benachrichtigung, p.id) or Benachrichtigung(person_id=p.id)
    # each form changes only its own setting
    if "neue_inhalte" in formular:
        b.neue_inhalte = formular.get("neue_inhalte") == "ja"
    if "heftdienst" in formular:
        b.heftdienst = formular.get("heftdienst") == "ja"
    if "entwuerfe" in formular:
        b.entwuerfe = formular.get("entwuerfe") == "ja"
    wo = "mails"
    if formular.get("anrede") in anrede.ANREDEN:
        p.anrede = formular["anrede"]
        wo = "anrede"
    s.add(b)
    s.commit()
    # back with a message, the section open again (27.11.2026: no sign it worked)
    return _zur(request, f"?ok=gespeichert#{wo}")


@router.get("/meine-daten.zip")
def meine_daten_herunterladen(request: Request, s: Session = Depends(sitzung_api)):
    """Art. 15/20: everything stored about the signed-in person, as ZIP. Only
    with a full session (not from a link opened in another browser)."""
    from starlette.background import BackgroundTask

    from heftpilot_server import meine_daten
    p, _ = person_voll(request, s)
    datei = meine_daten.zip_datei(s, p, konfiguration().scans)
    s.add(Ereignis(person_id=p.id, aktion="meine_daten_heruntergeladen", objekt="person",
                   objekt_id=p.id))
    s.commit()
    return FileResponse(datei, media_type="application/zip",
                        filename=f"heftpilot-meine-daten-{an.jetzt():%Y-%m-%d}.zip",
                        background=BackgroundTask(datei.unlink, missing_ok=True),
                        headers={"Cache-Control": "private, no-store"})


@router.get("/bedingungen")
def bedingungen_seite(request: Request, s: Session = Depends(sitzung_api)):
    """Contribution conditions (Datenschutz-Paket, section 11)."""
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = _person(request, s)
    return _seite(request, "konto_bedingungen.html", person=p, punkte=bedingungen.punkte(p),
                  fassung=bedingungen.FASSUNG, bestaetigt=bedingungen.bestaetigt(p),
                  datenschutz=konfiguration().datenschutz(), angemeldet_als=p.anzeigename)


@router.post("/bedingungen")
async def bedingungen_bestaetigen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    if formular.get("zusage") == "ja" and not bedingungen.bestaetigt(p):
        bedingungen.bestaetigen(s, p)
        s.commit()
    return _zur(request, "bedingungen")


@router.post("/sitzung/beenden")
async def sitzung_beenden(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, aktuell = _person(request, s)
    try:
        sid = uuid.UUID(formular.get("sitzung", ""))
    except ValueError:
        raise HTTPException(404) from None
    ziel = s.get(BrowserSitzung, sid)
    if ziel is None or ziel.person_id != p.id:
        raise HTTPException(404)
    s.delete(ziel)
    s.commit()
    antwort = _zur(request, "" if sid != aktuell.id else "anmelden")
    if sid == aktuell.id:
        an.cookie_loeschen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG)
    return antwort


@router.post("/abmelden")
async def abmelden(request: Request, s: Session = Depends(sitzung_api)):
    await _gepruefter(request)
    treffer = an.angemeldet(request, s)
    if treffer:
        s.delete(treffer[1])
        s.commit()
    antwort = _zur(request, "anmelden")
    an.cookie_loeschen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG)
    return antwort


@router.get("/loeschen")
def loeschen_frage(request: Request, s: Session = Depends(sitzung_api)):
    p, _ = _person(request, s)
    return _seite(request, "konto_loeschen.html", person=p, angemeldet_als=p.anzeigename)


@router.post("/loeschen")
async def loeschen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    if formular.get("bestaetigt") != "ja":
        return _zur(request, "loeschen")
    sie = anrede.sie(p)                          # read before the account goes
    # by the person, not the mail: the review account has none (pruefzugang.py)
    konten.konto_entfernen(s, p)
    s.commit()
    antwort = _seite(request, "konto_hinweis.html", titel="Konto gelöscht", sie=sie,
                     meldung=anrede.text(sie, "Dein Konto ist gelöscht", "Ihr Konto ist gelöscht")
                     + " – mit allen Anmeldungen und Einstellungen. Es ist nichts mehr von "
                     + anrede.text(sie, "dir", "Ihnen") + " gespeichert.")
    an.cookie_loeschen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG)
    return antwort


# ------------------------------------------------------ AI programs (MCP)

COOKIE_WEITER = "hp_weiter"
WEITER = re.compile(r"^mcp/[A-Za-z0-9_-]{20,100}$")
CODE_MINUTEN = 5


def _moderiert(s: Session, p: Person) -> list[Klasse]:
    return konten.moderierte_klassen(s, p.id)


@router.get("/ki-verbinden")
def ki_verbinden(request: Request, s: Session = Depends(sitzung_api)):
    """How to add Heftpilot to an AI program as a connector (claude.ai and
    others) – readable without signing in; the MCP address opened in a
    browser leads here (mcp_dienst.mit_hilfeseite)."""
    treffer = an.angemeldet(request, s)
    return _seite(request, "konto_ki.html",
                  mcp_adresse=f"{konfiguration().basis_url.rstrip('/')}/mcp",
                  darf=bool(treffer and _mcp_darf(s, treffer[0])), angemeldet=bool(treffer),
                  angemeldet_als=treffer[0].anzeigename if treffer else None)


def _mcp_darf(s: Session, p: Person) -> bool:
    """Moderator, and allowed to connect an AI program (HEFTPILOT_MCP_NUR)."""
    return bool(_moderiert(s, p)) and konfiguration().mcp_erlaubt(p.email)


def _anfrage(s: Session, token: str) -> OAuthAnfrage | None:
    if not an.TOKEN_ZEICHEN.match(token or ""):
        return None
    a = s.scalar(select(OAuthAnfrage).where(OAuthAnfrage.token_sha256 == an.streuwert(token)))
    if a is None or an.utc(a.gueltig_bis) < an.jetzt():
        return None
    return a


def _zurueck(redirect_uri: str, **werte) -> RedirectResponse:
    """Back to the program with code or error (RFC 6749 4.1.2)."""
    teile = urlparse(redirect_uri)
    query = "&".join(x for x in (teile.query, urlencode(
        {k: v for k, v in werte.items() if v is not None})) if x)
    return RedirectResponse(teile._replace(query=query).geturl(), status_code=303)


def _ohne_anfrage(request: Request, status: int = 200):
    return _seite(request, "konto_hinweis.html", status, titel="Verbinden nicht möglich",
                  meldung="Diese Anfrage ist abgelaufen oder schon erledigt. Das Verbinden "
                          "im KI-Programm bitte noch einmal starten.")


@router.get("/mcp/{token}")
def mcp_zustimmung(request: Request, token: str, s: Session = Depends(sitzung_api)):
    """Consent step: who is signed in, may [the program] use Heftpilot?
    Not signed in: sign in first, the link brings you back here."""
    a = _anfrage(s, token)
    if a is None:
        return _ohne_anfrage(request)
    treffer = an.angemeldet(request, s)
    if treffer is None:
        antwort = _zur(request, "anmelden")
        an.cookie_setzen(antwort, oeffentlicher_pfad(request), COOKIE_WEITER, f"mcp/{token}",
                         30 * 60)
        return antwort
    p, sitz = treffer
    if sitz.stufe != "voll":
        raise BestaetigungNoetig()
    klassen = _moderiert(s, p)
    if not klassen:
        return _seite(request, "konto_hinweis.html", 403, titel="Nur für Moderatoren",
                      meldung="KI-Programme können nur Moderatoren einer Klasse verbinden.")
    if not _mcp_darf(s, p):
        return _seite(request, "konto_hinweis.html", 403, titel="Im Moment nicht möglich",
                      meldung="In der Testphase verbindet nur der Betreiber ein KI-Programm, "
                              "weil noch geklärt wird, wer für Fotos mit Kinderhandschrift beim "
                              "Anbieter der KI verantwortlich ist. Abschriften prüfen und "
                              "freigeben geht wie gewohnt im Browser.")
    client = s.get(OAuthClient, a.client_id)
    ziel = urlparse(a.daten["redirect_uri"])
    # the form answers with a redirect to the program: allowed as form target
    kopf = {**KONTO_KOPFZEILEN, "Content-Security-Policy":
            KONTO_KOPFZEILEN["Content-Security-Policy"].replace(
                "form-action 'self'", f"form-action 'self' {ziel.scheme}://{ziel.netloc}")}
    return _seite(request, "konto_mcp.html", kopfzeilen=kopf, token=token,
                  name=(client.daten.get("client_name") or "Ein KI-Programm")[:80],
                  ziel=ziel.netloc, klassen=klassen, angemeldet_als=p.anzeigename)


@router.post("/mcp")
async def mcp_entscheiden(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    a = _anfrage(s, formular.get("anfrage", ""))
    if a is None:
        return _ohne_anfrage(request, 400)
    daten = dict(a.daten)
    s.delete(a)
    if formular.get("entscheidung") != "erlauben" or not _mcp_darf(s, p):
        s.commit()
        return _zurueck(daten["redirect_uri"], error="access_denied", state=daten.get("state"))
    client = s.get(OAuthClient, a.client_id)
    v = s.scalar(select(Verbindung).where(Verbindung.person_id == p.id,
                                          Verbindung.client_id == client.client_id))
    if v is None:
        v = Verbindung(person_id=p.id, client_id=client.client_id,
                       name=(client.daten.get("client_name") or "KI-Programm")[:80],
                       scopes=" ".join(daten.get("scopes") or ["inhalte"]),
                       erstellt=an.jetzt(), zuletzt_genutzt=an.jetzt())
        s.add(v)
        s.flush()
        konten._ereignis(s, "mcp_verbunden", p.id, {"programm": v.name})
        try:
            t = lambda du, sie: anrede.text(p, du, sie)  # noqa: E731
            mail.senden("Heftpilot: KI-Programm verbunden",
                        t(f"Hallo {p.anzeigename},", f"Guten Tag {p.anzeigename},")
                        + f"\n\n„{v.name}“ ist jetzt mit " + t("deinem", "Ihrem")
                        + " Heftpilot-Konto verbunden (Rückleitung an "
                        f"{urlparse(daten['redirect_uri']).netloc}). Es kann in den Klassen, "
                        "die " + t("du moderierst", "Sie moderieren") + ", Einträge und Scans "
                        "lesen, Scans zuordnen, Upload-Links erzeugen und Entwürfe speichern – "
                        "freigeben kann nur ein Mensch im Browser.\n\n"
                        + t("Warst du das nicht?", "Waren Sie das nicht?") + " Unter\n"
                        f"{an.adresse(request, f'{oeffentlicher_pfad(request)}/konto/')}\n"
                        + t("kannst du", "können Sie") + " die Verbindung trennen und alle "
                        "Browser abmelden.\n", p.email)
        except mail.MailFehler:
            pass
    code = an.zufall()
    s.add(OAuthCode(code_sha256=an.streuwert(code), verbindung_id=v.id,
                    gueltig_bis=an.jetzt() + timedelta(minutes=CODE_MINUTEN),
                    daten={k: daten.get(k) for k in ("code_challenge", "redirect_uri",
                                                     "redirect_uri_provided_explicitly",
                                                     "resource")}))
    s.commit()
    return _zurueck(daten["redirect_uri"], code=code, state=daten.get("state"))


@router.post("/mcp/trennen")
async def mcp_trennen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    try:
        vid = uuid.UUID(formular.get("verbindung", ""))
    except ValueError:
        raise HTTPException(404) from None
    v = s.get(Verbindung, vid)
    if v is None or v.person_id != p.id:
        raise HTTPException(404)
    konten.verbindung_trennen(s, v)
    konten._ereignis(s, "mcp_getrennt", p.id)
    s.commit()
    return _zur(request, "")
