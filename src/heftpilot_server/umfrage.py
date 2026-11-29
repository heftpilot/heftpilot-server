"""Survey before the crowdfunding (para-notizen, konzept-umfrage.md,
decided 16.11.2026): open to everyone under /konto/umfrage, no account.

- Anonymous: an answer is stored with the day only – no person, no IP, no
  time of day. A cookie in this browser only says „already taken part“.
- The questions depend on the role chosen first (parents, teachers, parents'
  council, supporters); the step is a plain link, no JavaScript.
- The waiting list (pilot class, start of the crowdfunding) is a table of its
  own, never linked to an answer; the address only counts after the link in
  the confirmation mail (double opt-in), unconfirmed ones go after 7 days
  (fristen.py). The same link signs off again.
- Results: `heftpilot umfrage auswerten` (counts, CSV); addresses only with
  `heftpilot umfrage warteliste --mails`.
Wording „freiwilliger Beitrag“, not „Spende“ (konzept-plattform 17.7).
"""
import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server import mail
from heftpilot_server.db import sitzung_api
from heftpilot_server.lesen import oeffentlicher_pfad
from heftpilot_server.models import UmfrageAntwort, Warteliste

UMFRAGE = "2026-start"
COOKIE = "hp_umfrage"
UNBESTAETIGT_TAGE = 7
TEXT_MAX = 1000
MAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")

router = APIRouter(prefix="/konto/umfrage")

ROLLEN = {
    "eltern": "Mutter oder Vater",
    "lehrkraft": "Lehrkraft",
    "beirat": "im Elternbeirat oder Förderverein",
    "unterstuetzer": "interessiert oder Unterstützer (ohne Kind in der Schule)",
}
SCHULE = {"eltern", "lehrkraft", "beirat"}
ELTERN = {"eltern", "beirat"}
LEHRKRAFT = {"lehrkraft"}
ALLE = set(ROLLEN)


@dataclass
class Frage:
    schluessel: str
    text: str
    art: str                    # einfach | mehrfach | skala | text
    optionen: list[tuple[str, str]] = field(default_factory=list)
    fuer: set[str] = field(default_factory=lambda: ALLE)
    block: str = ""
    hinweis: str = ""
    # asked since this day: older answers never saw the question and do not
    # count as „asked, not answered“ in the results
    seit: date | None = None
    # text: one line instead of a box (a short addition to the question before)
    zeile: bool = False


def _o(*paare: str) -> list[tuple[str, str]]:
    """'wert=Text' pairs."""
    return [tuple(p.split("=", 1)) for p in paare]


FRAGEN = [
    # added 23.11.2026, before the survey goes beyond the test class: keeps the
    # answers of the 5c apart from those of other classes
    Frage("herkunft", "Woher kennen Sie Heftpilot?", "einfach",
          _o("testklasse=aus der Klasse meines Kindes, die Heftpilot testet",
             "lehrkraft=von einer Lehrkraft", "bekannte=von Bekannten oder Kollegen",
             "verein=aus einem Verein oder Netzwerk",
             # 25.11.2026: posts on LinkedIn and Instagram, kept apart from the rest
             "social=über Social Media (LinkedIn, Instagram …)",
             "internet=sonst aus dem Internet",
             "anders=anders"), ALLE, "Zu Beginn", seit=date(2026, 11, 23)),
    Frage("stufen", "Um welche Klassenstufen geht es?", "mehrfach",
          _o("1-4=1–4", "5-6=5–6", "7-10=7–10", "oberstufe=Oberstufe"), SCHULE, "Schule"),
    Frage("schulart", "Welche Schulart?", "einfach",
          # Gesamtschule, Förder- und Wirtschaftsschule added 25.11.2026: parents
          # of these school types had to choose „andere“ before
          _o("grundschule=Grundschule", "mittelschule=Mittelschule", "realschule=Realschule",
             "gymnasium=Gymnasium", "gesamtschule=Gesamtschule",
             "foerderschule=Förderschule", "wirtschaftsschule=Wirtschaftsschule",
             "andere=andere"), SCHULE, "Schule"),
    Frage("land", "Wo?", "einfach",
          _o("bayern=Bayern", "deutschland=anderes Bundesland", "oesterreich=Österreich",
             "anderes=anderes Land"), SCHULE, "Schule"),

    Frage("heute", "Wie lösen Sie es heute, wenn Hefteinträge fehlen (z. B. nach "
          "Krankheit)?", "mehrfach",
          _o("whatsapp=WhatsApp-Gruppe", "eltern=andere Eltern fragen",
             "lehrkraft=Lehrkraft fragen", "gar_nicht=gar nicht", "anderes=anderes"),
          ELTERN, "Eltern"),
    Frage("heute_gut", "Wie gut klappt das?", "skala", fuer=ELTERN, block="Eltern",
          hinweis="1 = gar nicht, 5 = sehr gut"),
    Frage("app_ueben", "Würden Sie Ihr Kind Hefteinträge und Vokabeln mit einer App üben "
          "lassen?", "einfach", _o("ja=ja", "vielleicht=vielleicht", "nein=nein"),
          ELTERN, "Eltern"),
    Frage("faecher", "Welche Fächer wären am wichtigsten?", "mehrfach",
          _o("englisch=Englisch", "mathe=Mathe", "deutsch=Deutsch",
             "sachfaecher=Sachfächer (Bio, Geo …)", "sprache=weitere Sprache"),
          ELTERN, "Eltern"),
    Frage("geraet", "Welches Gerät nutzt Ihr Kind?", "mehrfach",
          _o("ios=iPhone oder iPad", "android=Android", "browser=nur Browser",
             "kein=kein eigenes Gerät (nutzt das der Eltern)"),
          ELTERN, "Eltern"),
    # added 22.11.2026: what makes a child of about 10 practise at all – the
    # app competes with games and videos, not with the notebook
    Frage("lern_apps", "Mit welchen Apps übt Ihr Kind schon?", "mehrfach",
          _o("anton=ANTON", "simpleclub=simpleclub", "quizlet=Quizlet", "duolingo=Duolingo",
             "schulbuch=App zum Schulbuch", "andere=andere", "keine=keine"),
          ELTERN, "Eltern", seit=date(2026, 11, 22)),
    # added 25.11.2026: five of the first six ticked „andere“ – which apps
    # Heftpilot is compared with
    Frage("lern_apps_andere", "Welche anderen Lern-Apps?", "text", fuer=ELTERN, block="Eltern",
          hinweis="Freiwillig, z. B. wenn Sie oben „andere“ angekreuzt haben.",
          seit=date(2026, 11, 25), zeile=True),
    Frage("motivation", "Was motiviert Ihr Kind beim Üben am ehesten?", "mehrfach",
          _o("kurz=kurze Runden von wenigen Minuten", "sammeln=Punkte, Sterne oder etwas sammeln",
             "wettkampf=gegen die eigene Bestzeit oder gegen andere",
             "figur=eine eigene Figur oder Welt", "eltern=gemeinsam mit den Eltern",
             "nichts=eigentlich nichts – Üben ist Pflicht"),
          ELTERN, "Eltern", hinweis="Hilft dabei, die App für Kinder einfach und spannend zu machen.",
          seit=date(2026, 11, 22)),
    Frage("mitmachen", "Wie würden Sie mitmachen?", "einfach",
          _o("nutzen=nur nutzen", "ab_und_zu=ab und zu eine Heftseite fotografieren",
             "pro_woche=eine Seite pro Woche übernehmen",
             "moderieren=moderieren (prüfen und freigeben) oder mit KI abschreiben"),
          ELTERN, "Eltern",
          hinweis="Eine Klasse braucht ein bis zwei Eltern, die die Abschriften prüfen."),
    # added 26.11.2026: „Schön wäre, wenn man es auch ohne die ganze Klasse
    # nutzen könnte“ – demand for Heftpilot for one family (plan step 25)
    Frage("familie", "Würden Sie Heftpilot auch nur für Ihr eigenes Kind nutzen – mit den "
          "eigenen Heften, ohne die Klasse?", "einfach",
          _o("ja=ja", "vielleicht=vielleicht", "nein=nein, nur mit der Klasse"),
          ELTERN, "Eltern", hinweis="Sie fotografieren dann selbst und geben selbst frei.",
          seit=date(2026, 11, 26)),
    Frage("ki", "Nutzen Sie ein KI-Programm?", "mehrfach",
          _o("chatgpt=ChatGPT", "claude=Claude", "gemini=Gemini", "le_chat=Le Chat",
             "anderes=anderes", "keins=keins"), ELTERN, "Eltern"),

    Frage("abschriften", "Dürften Eltern Abschriften Ihrer Hefteinträge und Tafelbilder in "
          "der Klasse teilen?", "einfach",
          _o("ja=ja", "ruecksprache=nach Rücksprache", "nein=nein"), LEHRKRAFT, "Lehrkräfte",
          hinweis="Verlagsblätter und Schulbuchseiten bleiben immer draußen."),
    Frage("selbst", "Würden Sie selbst Inhalte freigeben oder einstellen?", "einfach",
          _o("gerne=ja, gerne", "gelegentlich=gelegentlich",
             "eltern=nein, Eltern sollen das machen"), LEHRKRAFT, "Lehrkräfte"),
    Frage("schule_braucht", "Was bräuchte Ihre Schule vorher?", "mehrfach",
          _o("schulleitung=Info an die Schulleitung",
             "datenschutz=Datenschutzunterlagen (AVV, DSFA)",
             "kollegium=Vorstellung im Kollegium", "nichts=nichts"), LEHRKRAFT, "Lehrkräfte"),

    Frage("unterstuetzen", "Würden Sie das Crowdfunding unterstützen?", "einfach",
          _o("ja=ja", "vielleicht=vielleicht", "eher_nicht=eher nicht"), ALLE, "Unterstützung"),
    Frage("betrag", "Wenn ja oder vielleicht: in welcher Höhe etwa?", "einfach",
          _o("5=5 €", "10-20=10–20 €", "25-50=25–50 €", "mehr=mehr", "offen=weiß noch nicht"),
          ALLE, "Unterstützung"),
    Frage("als_klasse", "Als Klasse oder Förderverein?", "mehrfach",
          _o("anregen=Das könnte ich in der Klasse oder im Förderverein anregen"),
          ALLE, "Unterstützung"),
    Frage("dankeschoen", "Welches Dankeschön fänden Sie gut?", "mehrfach",
          _o("pilot=Pilotklasse im ersten Jahr kostenlos",
             "name=Name auf der Unterstützerseite",
             "frueh=früher Zugang zu neuen Funktionen",
             "einrichtung=Einrichtung der Klasse mit Einführung für die Moderatoren (online)",
             "keins=keins nötig"), ALLE, "Unterstützung"),
    Frage("freitext", "Was würde Sie überzeugen oder abhalten?", "text", block="Unterstützung"),
]

UNTERSTUETZUNG_TEXT = ("Heftpilot soll für Familien kostenlos und ohne Werbung bleiben. Für "
                       "den Schritt aus der Testphase – eigener Server, rechtliche Prüfung, "
                       "App Stores, Marke – ist ein Crowdfunding mit freiwilligen Beiträgen "
                       "geplant.")


def fragen_fuer(rolle: str) -> list[Frage]:
    return [f for f in FRAGEN if rolle in f.fuer]


def bloecke(rolle: str) -> list[tuple[str, list[Frage]]]:
    """The questions of [rolle] in their blocks, in order."""
    aus: list[tuple[str, list[Frage]]] = []
    for f in fragen_fuer(rolle):
        if not aus or aus[-1][0] != f.block:
            aus.append((f.block, []))
        aus[-1][1].append(f)
    return aus


def auslesen(rolle: str, formular: dict[str, list[str]]) -> dict:
    """Only known questions and options of [rolle]; nothing is required."""
    antworten: dict = {}
    for f in fragen_fuer(rolle):
        werte = [w for w in formular.get(f.schluessel, []) if w]
        if f.art == "text":
            text = (werte[0] if werte else "").strip()[:TEXT_MAX]
            if text:
                antworten[f.schluessel] = text
        elif f.art == "skala":
            if werte and werte[0] in {"1", "2", "3", "4", "5"}:
                antworten[f.schluessel] = int(werte[0])
        else:
            erlaubt = {w for w, _ in f.optionen}
            gewaehlt = [w for w in dict.fromkeys(werte) if w in erlaubt]
            if f.art == "einfach" and gewaehlt:
                antworten[f.schluessel] = gewaehlt[0]
            elif f.art == "mehrfach" and gewaehlt:
                antworten[f.schluessel] = gewaehlt
    return antworten


def speichern(s: Session, rolle: str, antworten: dict, heute: date | None = None) -> None:
    s.add(UmfrageAntwort(umfrage=UMFRAGE, tag=heute or date.today(), rolle=rolle,
                         antworten=antworten))
    s.commit()


# ---------------------------------------------------------- waiting list

def eintragen(s: Session, adresse: str, pilotklasse: bool,
              crowdfunding: bool) -> str | None:
    """New or changed entry, not confirmed yet; the token for the mail (None:
    no valid address or nothing ticked). An address already on the list gets
    a new link – the same answer either way."""
    adresse = adresse.strip().lower()
    if not MAIL.match(adresse) or not (pilotklasse or crowdfunding):
        return None
    token = an.zufall()
    w = s.scalar(select(Warteliste).where(Warteliste.email == adresse))
    if w is None:
        w = Warteliste(email=adresse)
        s.add(w)
    w.pilotklasse = w.pilotklasse or pilotklasse if w.bestaetigt else pilotklasse
    w.crowdfunding = w.crowdfunding or crowdfunding if w.bestaetigt else crowdfunding
    w.token_sha256 = an.streuwert(token)
    s.commit()
    return token


def finden(s: Session, token: str) -> Warteliste | None:
    if not token or len(token) > 100:
        return None
    return s.scalar(select(Warteliste).where(Warteliste.token_sha256 == an.streuwert(token)))


def aufraeumen(s: Session, jetzt: datetime) -> int:
    """Unconfirmed addresses after UNBESTAETIGT_TAGE (no commit)."""
    grenze = jetzt - timedelta(days=UNBESTAETIGT_TAGE)
    n = 0
    for w in s.scalars(select(Warteliste).where(Warteliste.bestaetigt.is_(None))):
        erstellt = w.erstellt if w.erstellt.tzinfo else w.erstellt.replace(tzinfo=timezone.utc)
        if erstellt < grenze:
            s.delete(w)
            n += 1
    return n


def _bestaetigungs_mail(request: Request, adresse: str, token: str,
                        pilotklasse: bool, crowdfunding: bool) -> None:
    url = an.adresse(request, f"{oeffentlicher_pfad(request)}/konto/umfrage/warteliste/{token}")
    wofuer = " und ".join(x for x, ja in (("für eine Pilotklasse", pilotklasse),
                                          ("beim Start des Crowdfundings", crowdfunding)) if ja)
    try:
        mail.senden(
            "Heftpilot: Warteliste bestätigen",
            "Guten Tag,\n\n"
            f"Sie möchten bei Heftpilot Bescheid bekommen – {wofuer}. Bitte bestätigen Sie "
            "das mit diesem Link:\n\n"
            f"{url}\n\n"
            f"Ohne Bestätigung wird die Adresse nach {UNBESTAETIGT_TAGE} Tagen gelöscht. "
            "Über denselben Link können Sie sich später auch wieder austragen.\n\n"
            "Haben Sie sich nicht eingetragen, können Sie diese Mail ignorieren.\n", adresse)
    except mail.MailFehler:
        pass    # the same answer as always; the operator sees it in the log


# ------------------------------------------------------------- pages

def _seite(request: Request, vorlage: str, status: int = 200, **daten):
    from heftpilot_server.konto import _seite as konto_seite
    return konto_seite(request, vorlage, status, wege=None, **daten)


def _formular_liste(roh: bytes) -> dict[str, list[str]]:
    from urllib.parse import parse_qs
    return parse_qs(roh[:200_000].decode("utf-8", "replace"))


def _csrf_ok(request: Request, formular: dict[str, list[str]]) -> bool:
    return an.csrf_ok(request, {k: v[0] for k, v in formular.items() if v})


def _zur(request: Request, weg: str) -> RedirectResponse:
    return RedirectResponse(f"{oeffentlicher_pfad(request)}/konto/umfrage{weg}",
                            status_code=303)


@router.get("")
@router.get("/")
def start(request: Request):
    pfad = oeffentlicher_pfad(request)
    return _seite(request, "umfrage_start.html", rollen=ROLLEN,
                  schon=request.cookies.get(COOKIE) == UMFRAGE,
                  seite_url=an.adresse(request, f"{pfad}/umfrage"),
                  vorschau_url=an.adresse(request, f"{pfad}/konto/umfrage/vorschau.jpg"))


VORSCHAU = Path(__file__).parent / "statisch" / "umfrage-vorschau.jpg"


@router.get("/vorschau.jpg")
def vorschau():
    """The picture of the link preview (og:image, 26.11.2026)."""
    return FileResponse(VORSCHAU, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@router.get("/fragen")
def fragen(request: Request, rolle: str = ""):
    if rolle not in ROLLEN:
        return _zur(request, "")
    return _seite(request, "umfrage_fragen.html", rolle=rolle, rolle_text=ROLLEN[rolle],
                  bloecke=bloecke(rolle), unterstuetzung_text=UNTERSTUETZUNG_TEXT)


@router.post("/fragen")
async def absenden(request: Request, s: Session = Depends(sitzung_api)):
    formular = _formular_liste(await request.body())
    if not _csrf_ok(request, formular):
        return _seite(request, "konto_hinweis.html", 403, titel="Formular abgelaufen",
                      meldung="Das Formular ist abgelaufen – bitte die Umfrage neu öffnen.")
    rolle = (formular.get("rolle") or [""])[0]
    if rolle not in ROLLEN:
        return _zur(request, "")
    # a second answer from the same browser does not count twice
    if request.cookies.get(COOKIE) != UMFRAGE:
        speichern(s, rolle, auslesen(rolle, formular))
    antwort = _zur(request, "/danke")
    an.cookie_setzen(antwort, oeffentlicher_pfad(request), COOKIE, UMFRAGE, 365 * 86400)
    return antwort


@router.get("/danke")
def danke(request: Request):
    return _seite(request, "umfrage_danke.html")


@router.post("/warteliste")
async def warteliste(request: Request, s: Session = Depends(sitzung_api)):
    formular = _formular_liste(await request.body())
    if not _csrf_ok(request, formular):
        return _seite(request, "konto_hinweis.html", 403, titel="Formular abgelaufen",
                      meldung="Das Formular ist abgelaufen – bitte die Seite neu laden.")
    eins = lambda k: (formular.get(k) or [""])[0]  # noqa: E731
    pilot, crowd = eins("pilotklasse") == "ja", eins("crowdfunding") == "ja"
    if eins("einwilligung") != "ja" or not (pilot or crowd) or not MAIL.match(
            eins("mail").strip()):
        return _seite(request, "umfrage_danke.html", 400, fehler=(
            "Bitte eine Mailadresse eintragen, mindestens einen Punkt ankreuzen und der "
            "Speicherung zustimmen."), mail_wert=eins("mail")[:200])
    token = eintragen(s, eins("mail"), pilot, crowd)
    if token:
        _bestaetigungs_mail(request, eins("mail").strip().lower(), token, pilot, crowd)
    return _seite(request, "konto_hinweis.html", titel="Mail ist unterwegs",
                  meldung="Danke! Bitte bestätigen Sie die Adresse mit dem Link in der Mail. "
                          f"Ohne Bestätigung wird sie nach {UNBESTAETIGT_TAGE} Tagen gelöscht.")


@router.get("/warteliste/{token}")
def warteliste_link(request: Request, token: str, s: Session = Depends(sitzung_api)):
    """Only buttons: mail scanners open links, that must not confirm."""
    w = finden(s, token)
    if w is None:
        return _seite(request, "konto_hinweis.html", 404, titel="Link nicht gültig",
                      meldung="Dieser Link gilt nicht mehr. Unbestätigte Adressen werden nach "
                              f"{UNBESTAETIGT_TAGE} Tagen gelöscht – einfach neu eintragen.")
    return _seite(request, "umfrage_warteliste.html", token=token, eintrag=w)


@router.post("/warteliste/link")
async def warteliste_entscheiden(request: Request, s: Session = Depends(sitzung_api)):
    formular = _formular_liste(await request.body())
    if not _csrf_ok(request, formular):
        return _seite(request, "konto_hinweis.html", 403, titel="Formular abgelaufen",
                      meldung="Das Formular ist abgelaufen – bitte den Link neu öffnen.")
    w = finden(s, (formular.get("token") or [""])[0])
    if w is None:
        return _seite(request, "konto_hinweis.html", 404, titel="Link nicht gültig",
                      meldung="Dieser Link gilt nicht mehr.")
    if (formular.get("aktion") or [""])[0] == "austragen":
        s.delete(w)
        s.commit()
        return _seite(request, "konto_hinweis.html", titel="Ausgetragen",
                      meldung="Die Adresse ist gelöscht. Sie bekommen keine Mails mehr.")
    w.bestaetigt = w.bestaetigt or datetime.now(timezone.utc)
    s.commit()
    return _seite(request, "konto_hinweis.html", titel="Bestätigt",
                  meldung="Danke! Sie bekommen Bescheid, sobald es losgeht. Über den Link in "
                          "der Mail können Sie sich jederzeit wieder austragen.")


# ------------------------------------------------------------ results

def auswerten(s: Session, umfrage: str = UMFRAGE) -> dict:
    """Counts per question and option (skala: average), free texts as a list."""
    alle = s.scalars(select(UmfrageAntwort).where(UmfrageAntwort.umfrage == umfrage)).all()
    ergebnis = {"antworten": len(alle),
                "rollen": {r: sum(a.rolle == r for a in alle) for r in ROLLEN},
                "fragen": []}
    for f in FRAGEN:
        betroffen = [a for a in alle if a.rolle in f.fuer and (f.seit is None or a.tag >= f.seit)]
        beantwortet = [a.antworten[f.schluessel] for a in betroffen if f.schluessel in a.antworten]
        eintrag = {"schluessel": f.schluessel, "text": f.text, "art": f.art,
                   "gefragt": len(betroffen), "beantwortet": len(beantwortet)}
        if f.art == "text":
            eintrag["texte"] = beantwortet
        elif f.art == "skala":
            eintrag["schnitt"] = (round(sum(beantwortet) / len(beantwortet), 1)
                                  if beantwortet else None)
            eintrag["zahlen"] = {str(i): beantwortet.count(i) for i in range(1, 6)}
        else:
            werte = [w for b in beantwortet for w in (b if isinstance(b, list) else [b])]
            eintrag["zahlen"] = {text: werte.count(w) for w, text in f.optionen}
        ergebnis["fragen"].append(eintrag)
    return ergebnis


def als_text(e: dict) -> str:
    zeilen = [f"Antworten: {e['antworten']}  ("
              + ", ".join(f"{ROLLEN[r].split(' (')[0]} {n}" for r, n in e["rollen"].items())
              + ")", ""]
    for f in e["fragen"]:
        zeilen.append(f"{f['text']}  [{f['beantwortet']} von {f['gefragt']}]")
        if f["art"] == "text":
            zeilen += [f"  – {t}" for t in f["texte"]]
        else:
            if f["art"] == "skala":
                zeilen.append(f"  Schnitt: {f['schnitt']}")
            zeilen += [f"  {n:4d}  {text}" for text, n in f["zahlen"].items()]
        zeilen.append("")
    return "\n".join(zeilen)


def als_csv(s: Session, umfrage: str = UMFRAGE) -> str:
    """One row per answer, one column per question (lists joined with |)."""
    aus = io.StringIO()
    w = csv.writer(aus, delimiter=";")
    w.writerow(["tag", "rolle"] + [f.schluessel for f in FRAGEN])
    for a in s.scalars(select(UmfrageAntwort).where(UmfrageAntwort.umfrage == umfrage)
                       .order_by(UmfrageAntwort.tag, UmfrageAntwort.id)):
        w.writerow([a.tag.isoformat(), a.rolle] + [
            "|".join(v) if isinstance(v := a.antworten.get(f.schluessel, ""), list) else v
            for f in FRAGEN])
    return aus.getvalue()
