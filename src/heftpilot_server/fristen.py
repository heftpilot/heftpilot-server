"""Retention (Datenschutz-Paket, Löschkonzept; decisions 17.10.2026): run
every night (`heftpilot fristen`, from backup_heftpilot_to_synology.sh).

- expired sign-in links, sessions, invitations, OAuth requests/codes/tokens
  and upload links go, and unconfirmed addresses of the survey's waiting
  list after 7 days;
- drafts in the wastebasket go for good after 30 days;
- scan photos go at the end of their school year (1 August after it); the
  row stays with checksum, confirmation and page hashes – proof of where a
  transcription came from and duplicate detection without the picture; the
  Heftdienst of that school year (who had which week) goes too;
- accounts without sign-in for 13 months get a reminder, a month later they
  are deleted (not the last moderator of a class – the operator decides).
"""
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server import anrede, loeschliste, mail, rollen
from heftpilot_server.config import einstellungen
from heftpilot_server.konten import konto_entfernen
from heftpilot_server.models import (AppZugang, Anmeldelink, Ausfall, BrowserSitzung, Dienst,
                                     Einladung,
                                     Entwurf, Ereignis, Fachpate,
                                     Klasse, OAuthAnfrage, OAuthCode, OAuthToken, Original,
                                     Person, Rollenzuweisung, ScanSeite, UploadLink,
                                     Verbindungscode)

log = logging.getLogger(__name__)

PAPIERKORB_TAGE = 30
ERINNERN_NACH = timedelta(days=395)          # about 13 months
LOESCHEN_NACH_ERINNERUNG = timedelta(days=30)
ABGELAUFEN = (Anmeldelink, BrowserSitzung, Einladung, OAuthAnfrage, OAuthCode, OAuthToken,
              UploadLink, Verbindungscode)


@dataclass
class Bericht:
    abgelaufen: int = 0
    entwuerfe: int = 0
    fotos: int = 0
    erinnert: int = 0
    geloescht: int = 0
    hinweise: list[str] = field(default_factory=list)

    def text(self) -> str:
        zeilen = [f"abgelaufene Links, Sitzungen, Einladungen: {self.abgelaufen}",
                  f"Entwürfe aus dem Papierkorb: {self.entwuerfe}",
                  f"Fotos zum Schuljahresende: {self.fotos}",
                  f"Konten erinnert: {self.erinnert}, gelöscht: {self.geloescht}"]
        return "\n".join(zeilen + self.hinweise)


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def schuljahresende(schuljahr: str) -> date:
    """'2026/27' -> 1 August 2027 (Bavaria: the summer holidays have begun)."""
    return date(int(schuljahr[:4]) + 1, 8, 1)


def _abgelaufene(s: Session, jetzt: datetime) -> int:
    n = 0
    for tabelle in ABGELAUFEN:
        for zeile in s.scalars(select(tabelle).where(tabelle.gueltig_bis < jetzt)):
            s.delete(zeile)
            n += 1
    return n


def _papierkorb(s: Session, jetzt: datetime) -> int:
    grenze = jetzt - timedelta(days=PAPIERKORB_TAGE)
    n = 0
    for e in s.scalars(select(Entwurf).where(Entwurf.geloescht.is_not(None))):
        if _utc(e.geloescht) < grenze:
            s.add(Ereignis(aktion="entwurf_frist_geloescht", objekt="entwurf", objekt_id=e.id,
                           daten={"pfad": e.pfad}))
            loeschliste.merken(s, "entwurf", e.id)
            s.delete(e)
            n += 1
    return n


def _fotos(s: Session, wurzel: Path, jetzt: datetime) -> int:
    n = 0
    heute = jetzt.date()
    for k in s.scalars(select(Klasse)):
        if heute < schuljahresende(k.schuljahr):
            continue
        for o in s.scalars(select(Original).where(Original.klasse_id == k.id,
                                                  Original.ablage == "server",
                                                  Original.datei_geloescht.is_(None))):
            for pfad in [o.pfad] + list(s.scalars(select(ScanSeite.pfad).where(
                    ScanSeite.original_id == o.id))):
                datei = (wurzel / pfad).resolve()
                if datei.is_relative_to(wurzel.resolve()):
                    datei.unlink(missing_ok=True)
            # locked as well: every list and the AI leave it out
            o.datei_geloescht, o.gesperrt = jetzt, True
            s.add(Ereignis(aktion="scan_frist_geloescht", objekt="original", objekt_id=o.id,
                           daten={"schuljahr": k.schuljahr}))
            n += 1
        # Heftdienst of the school year: who had which week goes as well
        s.execute(Dienst.__table__.delete().where(Dienst.klasse_id == k.id))
        s.execute(Fachpate.__table__.delete().where(Fachpate.klasse_id == k.id))
        s.execute(Ausfall.__table__.delete().where(Ausfall.klasse_id == k.id))
    return n


def _letzter_moderator(s: Session, p: Person) -> bool:
    for r in s.scalars(select(Rollenzuweisung).where(Rollenzuweisung.person_id == p.id,
                                                     Rollenzuweisung.rolle == "moderator")):
        klasse = s.scalar(select(Klasse).where(Klasse.gruppe_id == r.gruppe_id))
        if klasse is not None and rollen.anzahl(s, klasse, "moderator") <= 1:
            return True
    return False


def _konten(s: Session, jetzt: datetime, mails: bool, bericht: Bericht) -> None:
    basis = einstellungen().basis_url.rstrip("/")
    for p in s.scalars(select(Person).where(Person.email.is_not(None))).all():
        zuletzt = _utc(p.zuletzt_angemeldet) or _utc(p.erstellt)
        # used through the app counts as well
        app = s.scalar(select(func.max(AppZugang.zuletzt_genutzt)).where(
            AppZugang.person_id == p.id))
        if app is not None:
            app_zeit = datetime(app.year, app.month, app.day, tzinfo=timezone.utc)
            zuletzt = max(zuletzt, app_zeit) if zuletzt else app_zeit
        if zuletzt is None or zuletzt > jetzt - ERINNERN_NACH:
            continue
        erinnert = _utc(p.erinnert)
        if erinnert is None or erinnert < zuletzt:
            if not mails:
                continue
            try:
                t = lambda du, sie: anrede.text(p, du, sie)  # noqa: E731
                mail.senden(t("Heftpilot: Dein Konto wird bald gelöscht",
                              "Heftpilot: Ihr Konto wird bald gelöscht"),
                            t(f"Hallo {p.anzeigename},\n\ndu hast dich",
                              f"Guten Tag {p.anzeigename},\n\nSie haben sich")
                            + " seit über einem Jahr nicht mehr bei Heftpilot angemeldet. "
                            "Ungenutzte Konten löschen wir nach einem weiteren Monat, mit "
                            "allem, was dazugehört.\n\n"
                            + t("Möchtest du es behalten, melde dich einfach einmal an",
                                "Möchten Sie es behalten, melden Sie sich einfach einmal an")
                            + f":\n{basis}/konto/\n", p.email)
            except mail.MailFehler:
                bericht.hinweise.append(f"Erinnerung an Konto {p.id} nicht gesendet")
                continue
            p.erinnert = jetzt
            bericht.erinnert += 1
        elif erinnert < jetzt - LOESCHEN_NACH_ERINNERUNG:
            if _letzter_moderator(s, p):
                bericht.hinweise.append(f"Konto {p.id} ungenutzt, aber letzter Moderator einer "
                                        "Klasse – bitte selbst entscheiden")
                continue
            konto_entfernen(s, p)
            bericht.geloescht += 1


def ausfuehren(s: Session, wurzel: Path, jetzt: datetime | None = None,
               mails: bool = True) -> Bericht:
    """All of it, with one commit per step."""
    jetzt = jetzt or datetime.now(timezone.utc)
    b = Bericht()
    b.abgelaufen = _abgelaufene(s, jetzt)
    # waiting list of the survey: unconfirmed addresses
    from heftpilot_server import umfrage
    b.abgelaufen += umfrage.aufraeumen(s, jetzt)
    s.commit()
    b.entwuerfe = _papierkorb(s, jetzt)
    s.commit()
    b.fotos = _fotos(s, Path(wurzel), jetzt)
    s.commit()
    _konten(s, jetzt, mails, b)
    s.commit()
    # the deletion list only as long as the backups it is for
    loeschliste.aufraeumen(jetzt)
    return b
