"""Running an instance (BETRIEB.md): create a class without a class repo,
the nightly jobs in one command, and a check of the setup.

- `klasse_neu`: a class with source database (no Markdown repo needed),
  optionally with its first moderator;
- `nachtlauf`: retention, calendar subscriptions, Heftcrew reminders – each
  step on its own, a failed one does not stop the others; noted in the log
  (`pruefen` warns when the last run is older than 26 hours);
- `pruefen`: what an operator has to set up, as lines OK / FEHLT / HINWEIS;
- `aktiv`: is anybody using the instance right now (before a deploy)? Only
  numbers, no names; nginx keeps no access log, so it reads the audit log
  and the coarse last-use times.
"""
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from heftpilot_server import konten, rollen
from heftpilot_server.config import einstellungen
from heftpilot_server.models import Ereignis, Klasse, Schule

SCHULJAHR = re.compile(r"^(\d{4})/(\d{2})$")
NAME = re.compile(r"^[0-9]{1,2}[a-z0-9]{0,4}$")
KUERZEL = re.compile(r"^[a-z0-9]{2,10}$")


class BetriebFehler(Exception):
    """Shown as it is."""


def klasse_neu(s: Session, schule: str, schuljahr: str, jahrgang: int, name: str,
               moderator: tuple[str, str] | None = None) -> Klasse:
    """A class with source db: school code (gap), school year (2026/27),
    grade (5), name (5c) – folder gap-2026-27-5c; [moderator] (mail, name)
    gets an account and the moderator role (commits)."""
    schule, name = schule.strip().lower(), name.strip().lower()
    m = SCHULJAHR.match(schuljahr.strip())
    if not KUERZEL.match(schule):
        raise BetriebFehler("Schulkürzel: 2 bis 10 Kleinbuchstaben oder Ziffern, z. B. gap")
    if not m or int(m.group(2)) != (int(m.group(1)) + 1) % 100:
        raise BetriebFehler("Schuljahr wie 2026/27")
    if not 1 <= jahrgang <= 13 or not NAME.match(name):
        raise BetriebFehler("Jahrgang 1–13 und Klasse wie 5c")
    ordner = f"{schule}-{m.group(1)}-{m.group(2)}-{name}"
    if s.scalar(select(Klasse).where(Klasse.ordner == ordner)) is not None:
        raise BetriebFehler(f"Die Klasse {ordner} gibt es schon.")
    sch = s.scalar(select(Schule).where(Schule.kuerzel == schule)) or Schule(kuerzel=schule)
    k = Klasse(ordner=ordner, schuljahr=schuljahr.strip(), jahrgang=jahrgang, name=name,
               schule=sch, zugang="familie", quelle="db",
               rumpf_markdown=f"# Klasse {name}\n")
    s.add(k)
    s.flush()
    s.add(Ereignis(aktion="klasse_angelegt", objekt="klasse", objekt_id=k.id,
                   daten={"ordner": ordner, "von": "klasse-neu"}))
    s.commit()
    if moderator:
        konten.anlegen(s, moderator[0], moderator[1], ordner)
        konten.moderator(s, moderator[0], ordner)
        s.commit()
    return k


# ------------------------------------------------------------- night

def _medien_aufraeumen(s: Session) -> str:
    """Media never used in an approved entry go after 30 days (medien.py)."""
    from heftpilot_server import medien
    n = medien.aufraeumen(s)
    s.commit()
    return f"{n} vorgemerkte(s) Medium/Medien ohne Freigabe gelöscht"


def nachtlauf(sitzung, mails: bool = True) -> tuple[list[str], bool]:
    """The nightly jobs, each in its own session; returns the lines for the
    log and whether all went well. [sitzung] makes a session (context)."""
    from heftpilot_server import freigabe_mail, fristen, heftdienst, webuntis
    zeilen, ok = [], True
    schritte = [
        ("Fristen", lambda s: fristen.ausfuehren(s, einstellungen().scans, mails=mails).text()),
        ("Kalender", lambda s: "\n".join(webuntis.alle_lesen(s)) or "kein Kalender-Abo"),
        ("Heftcrew", lambda s: (lambda b: f"{b.familien} Erinnerung(en) an Familien, "
                                f"{b.moderatoren} an Moderatoren, {b.fehler} fehlgeschlagen")(
                                    heftdienst.erinnern(s) if mails else
                                    heftdienst.Erinnerungen())),
        ("Medien", _medien_aufraeumen),
        # drafts the day's limit held back (one mail a day per moderator)
        ("Freigabe", lambda s: f"{freigabe_mail.faellige_senden(s) if mails else 0} Mail(s) "
                               "zu offenen Entwürfen"),
    ]
    for name, schritt in schritte:
        try:
            with sitzung() as s:
                zeilen.append(f"{name}: {schritt(s)}")
        except Exception as f:                       # noqa: BLE001 – the others go on
            ok = False
            zeilen.append(f"{name}: FEHLER {type(f).__name__}: {f}")
    with sitzung() as s:
        s.add(Ereignis(aktion="nachtlauf", objekt="server", daten={"ok": ok}))
        s.commit()
    return zeilen, ok


# ------------------------------------------------------------- check

def _schreibbar(pfad: Path) -> bool:
    return pfad.is_dir() and os.access(pfad, os.W_OK)


def pruefen(s: Session, jetzt: datetime | None = None) -> list[tuple[str, str]]:
    """(OK | FEHLT | HINWEIS, text) for everything an operator sets up."""
    from heftpilot_server import mail, quellen
    e = einstellungen()
    jetzt = jetzt or datetime.now(timezone.utc)
    erg: list[tuple[str, str]] = []

    def melden(gut: bool, ja: str, nein: str, schwer: bool = True):
        erg.append(("OK", ja) if gut else ("FEHLT" if schwer else "HINWEIS", nein))

    # database and schema
    try:
        stand = s.execute(text("select version_num from alembic_version")).scalar()
    except Exception:                                 # noqa: BLE001
        stand = None
        s.rollback()
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrationen"))
    neueste = ScriptDirectory.from_config(cfg).get_current_head()
    melden(stand == neueste, f"Datenbank auf Version {stand}",
           f"Datenbank auf Version {stand or '–'}, neueste {neueste}: "
           "`heftpilot datenbank` laufen lassen")
    # who runs it, where it is
    melden(e.basis_url.startswith("https://"), f"Adresse {e.basis_url}",
           f"HEFTPILOT_BASIS_URL ohne https: {e.basis_url}")
    melden(bool(e.betreiber), f"Betreiber: {e.betreiber}",
           "HEFTPILOT_BETREIBER fehlt (Fußzeile, Zustimmung für KI-Programme)")
    erg.append(("HINWEIS", f"Impressum {e.impressum()} und Datenschutz {e.datenschutz()} "
                           "müssen erreichbar sein und zum Betreiber passen"))
    # mail
    melden(mail.eingerichtet(e), f"Mail über {e.smtp_host}",
           "Mail nicht eingerichtet (mail.env): keine Anmelde-Links, keine Erinnerungen")
    melden(bool(e.mail_betrieb), f"Meldungen an {e.mail_betrieb}",
           "HEFTPILOT_MAIL_BETRIEB fehlt: Fehler und Alarme gehen an niemanden", False)
    # folders
    melden(_schreibbar(Path(e.scans)), f"Scan-Archiv {e.scans} beschreibbar",
           f"Scan-Archiv {e.scans} fehlt oder ist nicht beschreibbar")
    melden(_schreibbar(Path(e.medien)), f"Medienablage {e.medien} beschreibbar",
           f"Medienablage {e.medien} fehlt oder ist nicht beschreibbar (Bilder, Ton, Videos "
           "für Karten)")
    import shutil
    melden(shutil.which("ffmpeg") is not None, "ffmpeg vorhanden (Ton und Video umwandeln)",
           "ffmpeg fehlt – Ton und Video lassen sich nicht umwandeln", schwer=False)
    melden(_schreibbar(Path(e.www)), f"Klassenordner {e.www} beschreibbar",
           f"{e.www} fehlt oder ist nicht beschreibbar (App-Pakete)")
    melden(e.loeschliste is not None and _schreibbar(Path(e.loeschliste).parent),
           f"Löschliste {e.loeschliste}",
           "Löschliste nicht eingestellt oder Ordner nicht beschreibbar "
           "(HEFTPILOT_LOESCHLISTE)", False)
    melden(quellen.regeln() is not None, f"Regeln (MITMACHEN.md) unter {quellen.regeln()}",
           "Repo heftpilot-inhalte mit MITMACHEN.md fehlt unter HEFTPILOT_INHALTE "
           "(Format und Anleitung für die KI)")
    melden(e.app_zugang, "App-Zugang je Gerät an",
           "HEFTPILOT_APP_ZUGANG=true fehlt: Familien können keine App verbinden")
    # classes
    klassen = s.scalars(select(Klasse).order_by(Klasse.ordner)).all()
    melden(bool(klassen), f"{len(klassen)} Klasse(n)",
           "keine Klasse – `heftpilot klasse-neu` anlegen", False)
    for k in klassen:
        melden(rollen.anzahl(s, k, "moderator") > 0, f"{k.ordner}: Moderator da",
               f"{k.ordner}: kein Moderator – `heftpilot moderator ernennen`")
    # night run
    zuletzt = s.scalar(select(func.max(Ereignis.zeit)).where(Ereignis.aktion == "nachtlauf"))
    if zuletzt is not None and zuletzt.tzinfo is None:
        zuletzt = zuletzt.replace(tzinfo=timezone.utc)
    melden(zuletzt is not None and jetzt - zuletzt < timedelta(hours=26),
           f"Nachtlauf zuletzt {zuletzt:%d.%m.%Y %H:%M}" if zuletzt else "",
           "Nachtlauf lief nie" if zuletzt is None else
           f"Nachtlauf zuletzt {zuletzt:%d.%m.%Y %H:%M} – läuft `heftpilot nachtlauf` jede "
           "Nacht (cron)?")
    if e.mcp_nur:
        erg.append(("HINWEIS", f"KI-Programme nur für: {e.mcp_nur}"))
    return erg


AKTIV_MINUTEN = 15


def aktiv(s: Session, jetzt: datetime | None = None) -> tuple[list[str], bool]:
    """What happened lately, as lines (counts only), and whether it is quiet:
    nothing done by a person and no upload in the last AKTIV_MINUTEN minutes.
    Sign-ins and AI connections count by the hour (their last use is only
    stored that coarsely), app accesses by the day."""
    from heftpilot_server.models import AppZugang, BrowserSitzung, Original, Verbindung
    jetzt = jetzt or datetime.now(timezone.utc)
    kurz, stunde = jetzt - timedelta(minutes=AKTIV_MINUTEN), jetzt - timedelta(hours=1)
    aktionen = s.execute(select(Ereignis.aktion, func.count()).where(
        Ereignis.zeit >= kurz, Ereignis.person_id.is_not(None))
        .group_by(Ereignis.aktion).order_by(Ereignis.aktion)).all()
    uploads = s.scalar(select(func.count()).select_from(Original).where(
        Original.hochgeladen >= kurz))
    browser = s.scalar(select(func.count()).select_from(BrowserSitzung).where(
        BrowserSitzung.zuletzt_genutzt >= stunde))
    ki = s.scalar(select(func.count()).select_from(Verbindung).where(
        Verbindung.zuletzt_genutzt >= stunde))
    apps = s.scalar(select(func.count()).select_from(AppZugang).where(
        AppZugang.zuletzt_genutzt == jetzt.date()))
    zahl = sum(n for _, n in aktionen)
    zeilen = [f"Letzte {AKTIV_MINUTEN} Minuten: {zahl} Aktion(en) von Personen"
              + (" – " + ", ".join(f"{a} {n}" for a, n in aktionen) if aktionen else ""),
              f"Letzte {AKTIV_MINUTEN} Minuten: {uploads} Foto(s) hochgeladen",
              f"Letzte Stunde: {browser} Browser angemeldet, {ki} KI-Verbindung(en) genutzt",
              f"Heute: {apps} App-Zugang/-Zugänge genutzt"]
    ruhig = zahl == 0 and uploads == 0
    zeilen.append("Ruhig – ausrollen geht." if ruhig else
                  "Gerade aktiv – lieber ein paar Minuten warten und noch einmal prüfen.")
    return zeilen, ruhig
