"""„Meine Daten“ (Art. 15 and 20 GDPR, Datenschutz-Paket section 13): what
the server stores about one person, as a ZIP – a readable JSON file and the
photos the person uploaded. Only the person's own data: no secrets (password
hashes, tokens), no mail addresses of others (e.g. of people invited).
"""
import json
import tempfile
import zipfile
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import scans
from heftpilot_server.models import (Ablagemedium, AppZugang, Ausfall, Benachrichtigung, BrowserSitzung, Dienst,
                                     Entwurf, Ereignis, Fachpate, Klasse, Klassenleitung,
                                     Lehrauftrag, Original, Person, Rollenzuweisung, Verbindung,
                                     Video)

ERKLAERUNG = """Deine Daten bei Heftpilot (Auskunft nach Art. 15 DSGVO)

daten.json   – Konto, Rollen, App-Zugang (ohne Passwort), Mails, Anmeldungen,
               KI-Verbindungen, Heftdienst, deine Entwürfe und was du im
               Protokoll getan hast
fotos/       – die Fotos von Heftseiten, die du hochgeladen hast (ohne
               Zusatzdaten der Kamera, so wie sie auf dem Server liegen)

Über deine Kinder speichert Heftpilot nichts; Lernstände bleiben auf dem
Handy. Fragen: {kontakt}
"""
ERKLAERUNG_SIE = """Ihre Daten bei Heftpilot (Auskunft nach Art. 15 DSGVO)

daten.json   – Konto, Rollen, App-Zugang (ohne Passwort), Mails, Anmeldungen,
               KI-Verbindungen, Heftdienst, Ihre Entwürfe und was Sie im
               Protokoll getan haben
fotos/       – die Fotos von Heftseiten, die Sie hochgeladen haben (ohne
               Zusatzdaten der Kamera, so wie sie auf dem Server liegen)

Über Ihre Kinder speichert Heftpilot nichts; Lernstände bleiben auf dem
Handy. Fragen: {kontakt}
"""


def _wert(x):
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    return str(x) if x is not None and not isinstance(x, (int, float, bool, str, list,
                                                            dict)) else x


def _klasse(s: Session, kid) -> str | None:
    k = s.get(Klasse, kid) if kid else None
    return k.ordner if k else None


def _gruppe(s: Session, gid) -> str | None:
    k = s.scalar(select(Klasse).where(Klasse.gruppe_id == gid)) if gid else None
    return k.ordner if k else None


def daten(s: Session, p: Person) -> dict:
    b = s.get(Benachrichtigung, p.id)
    eigene = select(Original).where(Original.hochgeladen_von == p.id,
                                    Original.ablage == "server")
    return {
        "konto": {"name": p.anzeigename, "mail": p.email, "angelegt": _wert(p.erstellt),
                  "zuletzt_angemeldet": _wert(p.zuletzt_angemeldet),
                  "beitragsbedingungen_bestaetigt": _wert(p.bedingungen),
                  "fassung": p.bedingungen_fassung,
                  "erinnert_wegen_nichtnutzung": _wert(p.erinnert),
                  "favoriten_uebersicht": p.favoriten, "anrede": p.anrede},
        "mails": {"neue_inhalte": bool(b is None or b.neue_inhalte),
                  "heftdienst": bool(b is None or b.heftdienst)},
        "rollen": [{"klasse": _gruppe(s, r.gruppe_id), "rolle": r.rolle}
                   for r in s.scalars(select(Rollenzuweisung).where(
                       Rollenzuweisung.person_id == p.id))],
        "lehrauftraege": [{"klasse": _klasse(s, x.klasse_id), "fach": x.fach_id,
                           "seit": _wert(x.seit)}
                          for x in s.scalars(select(Lehrauftrag).where(
                              Lehrauftrag.person_id == p.id))],
        "klassenleitung": [_klasse(s, x.klasse_id) for x in s.scalars(select(Klassenleitung)
                           .where(Klassenleitung.person_id == p.id))],
        "app_zugang": [{"klasse": _gruppe(s, z.gruppe_id), "benutzer": z.benutzer,
                        "geraet": z.geraet, "angelegt": _wert(z.erstellt),
                        "zuletzt_genutzt": _wert(z.zuletzt_genutzt)}
                       for z in s.scalars(select(AppZugang).where(AppZugang.person_id == p.id))],
        "anmeldungen": [{"browser": x.browser, "seit": _wert(x.erstellt),
                         "zuletzt": _wert(x.zuletzt_genutzt), "bis": _wert(x.gueltig_bis)}
                        for x in s.scalars(select(BrowserSitzung).where(
                            BrowserSitzung.person_id == p.id))],
        "ki_verbindungen": [{"programm": v.name, "seit": _wert(v.erstellt),
                             "zuletzt": _wert(v.zuletzt_genutzt)}
                            for v in s.scalars(select(Verbindung).where(
                                Verbindung.person_id == p.id))],
        "heftdienst": {
            "faecher": [{"klasse": _klasse(s, x.klasse_id), "fach": x.fach_id,
                         "seit": _wert(x.seit)}
                        for x in s.scalars(select(Fachpate).where(Fachpate.person_id == p.id))],
            "wochen": [{"klasse": _klasse(s, x.klasse_id), "fach": x.fach_id,
                        "jahr": x.jahr, "woche": x.woche}
                       for x in s.scalars(select(Dienst).where(Dienst.person_id == p.id))],
            "ausfaelle_gemeldet": [{"klasse": _klasse(s, x.klasse_id), "tag": _wert(x.tag),
                                    "fach": x.fach_id or "ganzer Tag", "art": x.art}
                                   for x in s.scalars(select(Ausfall).where(
                                       Ausfall.gemeldet_von == p.id))]},
        "entwuerfe": [{"klasse": _klasse(s, e.klasse_id), "pfad": e.pfad, "status": e.status,
                       "geaendert": _wert(e.geaendert), "markdown": e.markdown}
                      for e in s.scalars(select(Entwurf).where(Entwurf.erstellt_von == p.id))],
        # videos that came into a class list with an approval by this person
        "videos_geprueft": [{"youtube_id": v.youtube_id, "titel": v.titel, "fach": v.fach_id,
                             "am": _wert(v.geprueft_am)}
                            for v in s.scalars(select(Video).where(Video.geprueft_von == p.id))],
        # pictures, sounds and videos for cards this person added
        "medien": [{"name": m.name, "fach": m.fach_id, "quelle": m.quelle, "stand": m.stand,
                    "herkunft": m.herkunft, "am": _wert(m.vorgemerkt_am)}
                   for m in s.scalars(select(Ablagemedium).where(
                       Ablagemedium.vorgemerkt_von == p.id))],
        "fotos": [{"datei": f"fotos/{o.id}{Path(o.pfad).suffix}",
                   "klasse": _klasse(s, o.klasse_id),
                   "fach": scans.fach_des_scans(o), "hochgeladen": _wert(o.hochgeladen),
                   "fuer_lehrkraft_sichtbar": o.fuer_lehrkraft, "gesperrt": o.gesperrt,
                   "datei_geloescht": _wert(o.datei_geloescht)}
                  for o in s.scalars(eigene)],
        "protokoll": [{"zeit": _wert(e.zeit), "aktion": e.aktion, "objekt": e.objekt,
                       "daten": e.daten}
                      for e in s.scalars(select(Ereignis).where(Ereignis.person_id == p.id)
                                         .order_by(Ereignis.id))],
    }


def zip_datei(s: Session, p: Person, wurzel: Path) -> Path:
    """The ZIP in a temporary file (the caller removes it)."""
    inhalt = daten(s, p)
    tmp = tempfile.NamedTemporaryFile(prefix="heftpilot-meine-daten-", suffix=".zip",
                                      delete=False)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as z:
        # the operator's contact from the settings, not written into the code
        from heftpilot_server.config import einstellungen
        e = einstellungen()
        z.writestr("LIESMICH.txt", (ERKLAERUNG_SIE if p.anrede == "sie" else ERKLAERUNG).format(
            kontakt=e.kontakt_adresse() or e.impressum()))
        z.writestr("daten.json", json.dumps(inhalt, ensure_ascii=False, indent=2,
                                            default=str))
        for o in s.scalars(select(Original).where(Original.hochgeladen_von == p.id,
                                                  Original.ablage == "server")):
            if o.datei_geloescht:
                continue
            try:
                datei = scans.datei(wurzel, o)
            except scans.ScanFehler:
                continue
            if datei.is_file():
                z.write(datei, f"fotos/{o.id}{Path(o.pfad).suffix}")
    return Path(tmp.name)
