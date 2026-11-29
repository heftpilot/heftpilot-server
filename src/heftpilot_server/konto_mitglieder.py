"""Members page for moderators and the page to accept an invitation
(step 19a, M4a; rules in `mitglieder`)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import anrede, lehrkraft, mail, mitglieder, rollen
from heftpilot_server.config import einstellungen as konfiguration
from heftpilot_server.db import sitzung_api
from heftpilot_server.konto import _gepruefter, _person, _seite, _zur, person_voll
from heftpilot_server.lesen import klassenname, oeffentlicher_pfad
from heftpilot_server.models import Einladung, Fach, Klasse, Person

router = APIRouter(prefix="/konto")


def _klasse(s: Session, person_id: uuid.UUID, ordner: str) -> Klasse:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None or not rollen.hat_rolle(s, person_id, k.id, "moderator"):
        raise HTTPException(403, "Mitglieder verwalten können nur Moderatoren der Klasse.")
    return k


def _liste(request: Request, s: Session, p, k: Klasse, meldungen=None, status: int = 200):
    faecher = s.scalars(select(Fach).order_by(Fach.name)).all()
    return _seite(request, "konto_mitglieder.html", status, klasse=k,
                  mitglieder=mitglieder.mitglieder(s, k), offene=mitglieder.offene(s, k),
                  rollennamen=mitglieder.ROLLEN, gueltig_tage=mitglieder.GUELTIG_TAGE,
                  faecher=faecher, fachnamen={f.id: f.name for f in faecher},
                  moderatoren=rollen.anzahl(s, k, "moderator"),
                  ich=p.id, meldungen=meldungen or [], angemeldet_als=p.anzeigename)


@router.get("/mitglieder/")
def liste(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    if not klasse:
        return _zur(request, "")
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse)
    seite = _liste(request, s, p, k)
    s.commit()                                   # expired invitations removed
    return seite


@router.post("/mitglieder/einladen")
async def einladen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    try:
        e, token = mitglieder.einladen(s, p.id, k, str(formular.get("mail", "")),
                                       str(formular.get("name", "")),
                                       str(formular.get("rolle", "eltern")),
                                       formular.get("ab16") == "ja",
                                       [n[5:] for n, v in formular.items()
                                        if n.startswith("fach_") and v == "ja"],
                                       formular.get("klassenleitung") == "ja",
                                       str(formular.get("anrede", "")) or None)
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _liste(request, s, p, k, [("fehler", str(f))], 400)
    link = an.adresse(request, f"{oeffentlicher_pfad(request)}/konto/einladung/{token}")
    gesendet = mitglieder.einladung_schicken(s, e, k, p.anzeigename, link)
    s.commit()
    meldung = (("ok", f"Einladung an {e.email} verschickt.") if gesendet else
               ("hinweis", f"Einladung für {e.email} angelegt, aber die Mail ging nicht raus – "
                           "bitte dem Betreiber melden."))
    return _liste(request, s, p, k, [meldung])


@router.post("/mitglieder/zurueckziehen")
async def zurueckziehen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    try:
        e = s.get(Einladung, uuid.UUID(str(formular.get("einladung", ""))))
    except ValueError:
        e = None
    if e is None:
        raise HTTPException(404, "Diese Einladung gibt es nicht mehr.")
    k = mitglieder.klasse_von(s, e)
    _klasse(s, p.id, k.ordner)
    mitglieder.zurueckziehen(s, p.id, e)
    s.commit()
    return _liste(request, s, p, k, [("ok", "Einladung zurückgezogen, Adresse gelöscht.")])


def _mitglied(s: Session, wert) -> Person:
    try:
        p = s.get(Person, uuid.UUID(str(wert or "")))
    except ValueError:
        p = None
    if p is None:
        raise HTTPException(404, "Diese Person gibt es nicht mehr.")
    return p


def _hinweis_scans(k: Klasse, wer: Person | bool) -> str:
    return anrede.text(wer, "Hochgeladene Heftseiten bleiben als Inhalt der Klasse, ohne "
                            "deinen Namen. Sollen sie gelöscht werden, schreib bitte den "
                            "Moderatoren der Klasse oder dem Betreiber: ",
                       "Hochgeladene Heftseiten bleiben als Inhalt der Klasse, ohne Ihren "
                       "Namen. Sollen sie gelöscht werden, schreiben Sie bitte den "
                       "Moderatoren der Klasse oder dem Betreiber: ") + konfiguration().impressum()


@router.get("/mitglieder/entfernen")
def entfernen_frage(request: Request, klasse: str = "", person: str = "",
                    s: Session = Depends(sitzung_api)):
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, klasse)
    m = _mitglied(s, person)
    return _seite(request, "konto_frage.html", titel="Mitglied entfernen",
                  absaetze=[f"Soll {m.anzeigename} ({m.email}) aus der {klassenname(k)} "
                            "entfernt werden?",
                            "Die Person kann danach nichts mehr in der Klasse lesen oder "
                            "hochladen und bekommt eine kurze Mail. Hat sie keine andere "
                            "Klasse, wird ihr Konto gelöscht. Von ihr hochgeladene Heftseiten "
                            "bleiben als Inhalt der Klasse."],
                  ziel="/konto/mitglieder/entfernen", knopf="Ja, entfernen",
                  felder={"klasse": k.ordner, "person": m.id},
                  zurueck=f"/konto/mitglieder/?klasse={k.ordner}",
                  angemeldet_als=p.anzeigename)


@router.post("/mitglieder/entfernen")
async def entfernen(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    m = _mitglied(s, formular.get("person"))
    if formular.get("bestaetigt") != "ja":
        return _liste(request, s, p, k)
    name, adresse = m.anzeigename, m.email
    sie = anrede.sie(m)                          # read before the account goes
    t = lambda du, sie_: anrede.text(sie, du, sie_)  # noqa: E731
    hinweis = _hinweis_scans(k, sie)
    try:
        konto_weg = mitglieder.entfernen(s, p.id, k, m.id)
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _liste(request, s, p, k, [("fehler", str(f))], 400)
    s.commit()
    try:
        mail.senden(f"Heftpilot: nicht mehr in der {klassenname(k)}",
                    t(f"Hallo {name},\n\ndie Moderatoren haben dich",
                      f"Guten Tag {name},\n\ndie Moderatoren haben Sie")
                    + f" bei Heftpilot aus der {klassenname(k)} genommen. "
                    + (t("Da du in keiner anderen Klasse bist, ist dein Konto gelöscht",
                         "Da Sie in keiner anderen Klasse sind, ist Ihr Konto gelöscht")
                       + " – mit allen Anmeldungen und Einstellungen.\n\n" if konto_weg else
                       t("Dein Konto bleibt für deine anderen Klassen.\n\n",
                         "Ihr Konto bleibt für Ihre anderen Klassen.\n\n"))
                    + hinweis + "\n", adresse)
    except mail.MailFehler:
        pass
    return _liste(request, s, p, k, [("ok", f"{name} ist nicht mehr in der Klasse"
                                            + (", das Konto ist gelöscht." if konto_weg
                                               else "."))])


@router.post("/mitglieder/rolle")
async def rolle(request: Request, s: Session = Depends(sitzung_api)):
    """Parent ↔ pupil from 16."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    m = _mitglied(s, formular.get("person"))
    try:
        mitglieder.leserolle_setzen(s, p.id, k, m.id, str(formular.get("rolle", "")),
                                    formular.get("ab16") == "ja")
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _liste(request, s, p, k, [("fehler", str(f))], 400)
    s.commit()
    return _liste(request, s, p, k, [("ok", f"{m.anzeigename}: jetzt "
                                            f"{mitglieder.ROLLEN[formular.get('rolle')]}.")])


@router.post("/mitglieder/anrede")
async def anrede_aendern(request: Request, s: Session = Depends(sitzung_api)):
    """du or Sie for a member (pages and mails)."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    m = _mitglied(s, formular.get("person"))
    wert = str(formular.get("anrede", ""))
    try:
        mitglieder.anrede_setzen(s, p.id, k, m.id, wert)
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _liste(request, s, p, k, [("fehler", str(f))], 400)
    s.commit()
    return _liste(request, s, p, k, [("ok", f"{m.anzeigename}: Anrede jetzt "
                                            f"„{anrede.ANREDEN[wert]}“.")])


@router.post("/mitglieder/lehrauftrag")
async def lehrauftrag(request: Request, s: Session = Depends(sitzung_api)):
    """Subjects and class teacher of a teacher."""
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    m = _mitglied(s, formular.get("person"))
    faecher = [n[5:] for n, v in formular.items() if n.startswith("fach_") and v == "ja"]
    try:
        weg = mitglieder.lehrauftrag_setzen(s, p.id, k, m.id, faecher,
                                            formular.get("klassenleitung") == "ja")
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _liste(request, s, p, k, [("fehler", str(f))], 400)
    s.commit()
    text = (f"{m.anzeigename} ist ohne Fächer nicht mehr in der Klasse." if weg else
            f"Fächer von {m.anzeigename} gespeichert.")
    return _liste(request, s, p, k, [("ok", text)])


@router.post("/mitglieder/moderator")
async def moderator(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = person_voll(request, s)
    k = _klasse(s, p.id, str(formular.get("klasse", "")))
    m = _mitglied(s, formular.get("person"))
    ja = formular.get("ja") == "ja"
    if (not ja and m.id == p.id and formular.get("bestaetigt") != "ja"
            and rollen.anzahl(s, k, "moderator") > 1):
        # one's own role: ask first (it happened by mistake once)
        return _seite(request, "konto_frage.html", titel="Moderator-Rolle abgeben",
                      absaetze=[anrede.text(p, "Willst du", "Wollen Sie") + " in der "
                                f"{klassenname(k)} wirklich kein Moderator mehr sein?",
                                anrede.text(p, "Du kannst", "Sie können") + " dann keine "
                                "Mitglieder, Scans und Entwürfe mehr verwalten und nichts mehr "
                                "freigeben. Zurück geht es nur, wenn "
                                + anrede.text(p, "dich", "Sie") + " ein anderer Moderator "
                                "wieder ernennt."],
                      ziel="/konto/mitglieder/moderator", knopf="Ja, Rolle abgeben",
                      felder={"klasse": k.ordner, "person": m.id, "ja": "nein"},
                      zurueck=f"/konto/mitglieder/?klasse={k.ordner}",
                      angemeldet_als=p.anzeigename)
    try:
        mitglieder.moderator_setzen(s, p.id, k, m.id, ja)
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _liste(request, s, p, k, [("fehler", str(f))], 400)
    s.commit()
    if not ja and m.id == p.id:                  # no longer allowed on this page
        return _zur(request, "")
    return _liste(request, s, p, k, [("ok", f"{m.anzeigename} ist jetzt Moderator." if ja else
                                            f"{m.anzeigename} ist kein Moderator mehr.")])


# --------------------------------------------------------------- leaving

def _eigene_klasse(s: Session, p: Person, ordner: str) -> Klasse:
    k = s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if k is None or not mitglieder.ist_mitglied(s, p.id, k):
        raise HTTPException(404, anrede.text(p, "In dieser Klasse bist du nicht.",
                                             "In dieser Klasse sind Sie nicht."))
    return k


@router.get("/austreten")
def austreten_frage(request: Request, klasse: str = "", s: Session = Depends(sitzung_api)):
    if an.angemeldet(request, s) is None:
        return _zur(request, "anmelden")
    p, _ = _person(request, s)
    k = _eigene_klasse(s, p, klasse)
    andere = len({kl.gruppe_id for kl in rollen.klassen(
        s, p.id, "eltern", "schueler", "moderator") + lehrkraft.klassen(s, p.id)}
        - {k.gruppe_id})
    return _seite(request, "konto_frage.html", titel="Klasse verlassen",
                  absaetze=[anrede.text(p, "Möchtest du", "Möchten Sie")
                            + f" die {klassenname(k)} verlassen?",
                            anrede.text(p, "Du kannst", "Sie können") + " danach nichts mehr "
                            "in der Klasse lesen oder hochladen; zurück geht es nur mit einer "
                            "neuen Einladung. "
                            + (anrede.text(p, "Dein Konto bleibt für deine anderen Klassen.",
                                           "Ihr Konto bleibt für Ihre anderen Klassen.")
                               if andere else
                               anrede.text(p, "Da du in keiner anderen Klasse bist, wird dein "
                                              "Konto gelöscht.",
                                           "Da Sie in keiner anderen Klasse sind, wird Ihr "
                                           "Konto gelöscht.")),
                            _hinweis_scans(k, p)],
                  ziel="/konto/austreten", knopf="Ja, Klasse verlassen",
                  felder={"klasse": k.ordner}, zurueck="/konto/",
                  angemeldet_als=p.anzeigename)


@router.post("/austreten")
async def austreten(request: Request, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    p, _ = _person(request, s)
    k = _eigene_klasse(s, p, str(formular.get("klasse", "")))
    if formular.get("bestaetigt") != "ja":
        return _zur(request, "")
    sie = anrede.sie(p)                          # read before the account goes
    try:
        konto_weg = mitglieder.austreten(s, p, k)
    except mitglieder.MitgliedFehler as f:
        s.rollback()
        return _seite(request, "konto_hinweis.html", 400, titel="Klasse verlassen",
                      meldung=str(f))
    s.commit()
    if not konto_weg:
        return _zur(request, "")
    antwort = _seite(request, "konto_hinweis.html", titel="Klasse verlassen", sie=sie,
                     meldung=anrede.text(sie, "Du bist", "Sie sind") + " nicht mehr in der "
                             f"{klassenname(k)}. " + anrede.text(sie, "Dein", "Ihr")
                             + " Konto ist gelöscht – mit allen Anmeldungen und "
                               "Einstellungen.")
    an.cookie_loeschen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG)
    return antwort


# ------------------------------------------------------------- accepting

def _einladung(s: Session, token: str) -> Einladung:
    e = mitglieder.finden(s, token)
    if e is None:
        raise HTTPException(404, "Diese Einladung ist abgelaufen, schon angenommen oder "
                                 "zurückgezogen. Bitte die Moderatoren der Klasse um eine neue.")
    return e


def _einladung_zeigen(request: Request, s: Session, e: Einladung, token: str,
                      meldungen=None, status: int = 200):
    k = mitglieder.klasse_von(s, e)
    von = s.get(Person, e.eingeladen_von) if e.eingeladen_von else None
    return _seite(request, "konto_einladung.html", status, e=e, klasse=k, token=token,
                  von=von.anzeigename if von else "ein Moderator",
                  rolle=mitglieder.ROLLEN[e.rolle], impressum=konfiguration().impressum(),
                  datenschutz=konfiguration().datenschutz(), meldungen=meldungen,
                  faecher=lehrkraft.faecher_text(s, e.faecher), sie=anrede.sie(e))


@router.get("/einladung/{token}")
def einladung_seite(request: Request, token: str, s: Session = Depends(sitzung_api)):
    return _einladung_zeigen(request, s, _einladung(s, token), token)


@router.post("/einladung/{token}")
async def einladung_annehmen(request: Request, token: str, s: Session = Depends(sitzung_api)):
    formular = await _gepruefter(request)
    e = _einladung(s, token)
    # parents take part for themselves and as legal guardians of the child,
    # pupils from 16 for themselves (Datenschutz-Paket, Eltern-Policy)
    if formular.get("zusage") != "ja":
        return _einladung_zeigen(request, s, e, token, [(
            "fehler", "Bitte vor dem Beitreten bestätigen: " + anrede.text(
                e,
                "du bist mindestens 16 Jahre alt." if e.rolle == "schueler" else
                "du nimmst privat teil und hältst dich an die Bedingungen."
                if e.rolle == "lehrkraft" else
                "du nimmst für dich und dein Kind teil und bist sorgeberechtigt.",
                "Sie sind mindestens 16 Jahre alt." if e.rolle == "schueler" else
                "Sie nehmen privat teil und halten sich an die Bedingungen."
                if e.rolle == "lehrkraft" else
                "Sie nehmen für sich und Ihr Kind teil und sind sorgeberechtigt."))], 400)
    p, _ = mitglieder.annehmen(s, e, zusage=True)
    jetzt_angemeldet = an.angemeldet(request, s)
    antwort = _zur(request, "")
    if jetzt_angemeldet is None or jetzt_angemeldet[0].id != p.id:
        # the link came by mail to this address. Parents and pupils from 16
        # are fully signed in, so the first upload works at once (review of
        # the interface, 27.11.2026) – they have no moderator functions;
        # moderators and teachers stay limited like a sign-in link opened in
        # another browser and confirm the browser first
        browser = an.browser_kurz(request.headers.get("user-agent"))
        stufe = "voll" if e.rolle in ("eltern", "schueler") else "eltern"
        sitzung = an.sitzung_starten(s, p.id, browser, stufe)
        an.cookie_setzen(antwort, oeffentlicher_pfad(request), an.COOKIE_SITZUNG, sitzung,
                         an.SITZUNG_TAGE * 86400)
    s.commit()
    return antwort
