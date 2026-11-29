"""Mail to the other moderators when drafts wait for approval (28.10.2026).

Until now a draft only showed as the tile „n Entwürfe freigeben“ to whoever
signed in – four eyes need the others to know. A saved draft waits
`freigabe_mail_warten` seconds (a moderator saving several in a row makes
one mail), then every other moderator of the class gets one mail with the
open drafts of others and the links to approve them. At most one such mail
per person and class within `ABSTAND`; what is left goes with the next save
or the night run. Not for the author, not in the demo class, switched off on
the account page („Mails“). Which drafts were mailed to whom is in the audit
log (Ereignis „entwuerfe_gemeldet“), so none is mailed twice.
"""
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import anrede, entwuerfe, mail, rollen, scans
from heftpilot_server.config import einstellungen
from heftpilot_server.models import Benachrichtigung, Entwurf, Ereignis, Klasse, Person

log = logging.getLogger(__name__)

ABSTAND = timedelta(hours=20)       # about once a day, a little earlier is fine
AKTION = "entwuerfe_gemeldet"


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)      # SQLite without zone


def _will(s: Session, p: Person) -> bool:
    b = s.get(Benachrichtigung, p.id)
    return bool(p.email) and (b is None or b.entwuerfe)


def _gemeldet(s: Session, p: Person, k: Klasse) -> tuple[set[str], datetime | None]:
    """(drafts already mailed to [p] in [k], when the last mail went)."""
    ids, zuletzt = set(), None
    for e in s.scalars(select(Ereignis).where(Ereignis.person_id == p.id,
                                              Ereignis.aktion == AKTION,
                                              Ereignis.objekt_id == k.id)):
        ids |= set((e.daten or {}).get("entwuerfe", []))
        zuletzt = max(zuletzt, _utc(e.zeit)) if zuletzt else _utc(e.zeit)
    return ids, zuletzt


def text(s: Session, k: Klasse, p: Person, liste: list[Entwurf]) -> str:
    basis = einstellungen().basis_url.rstrip("/")
    t = lambda du, sie: anrede.text(p, du, sie)  # noqa: E731
    n = len(liste)
    zeilen = [t(f"Hallo {p.anzeigename},", f"Guten Tag {p.anzeigename},"), "",
              f"in der Klasse {k.name} {'warten' if n > 1 else 'wartet'} {n} "
              f"Entw{'ürfe' if n > 1 else 'urf'} auf die Freigabe – bitte mit den Fotos "
              "vergleichen und freigeben (vier Augen):", ""]
    for e in liste:
        kopf = fmt.kopf_lesen(e.markdown)[0] or {}
        titel = str(kopf.get("titel") or e.pfad)
        zeilen += [f"  - {titel} ({e.pfad.split('/', 1)[0]})",
                   f"    {basis}/konto/app-oeffnen?weiter=entwuerfe/{e.id}"]
    # via the small page (28.11.2026): mail programs block heftpilot:// links;
    # it offers the app and the browser
    zeilen += ["", "Alle offenen Entwürfe:", f"{basis}/konto/app-oeffnen?weiter=entwuerfe/", "",
               "Diese Mails abschalten (unter „Mails“):", f"{basis}/konto/", ""]
    return "\n".join(zeilen)


def faellige_senden(s: Session, warten: int | None = None,
                    jetzt: datetime | None = None) -> int:
    """Send the due mails (commits; never raises for a single mail); returns
    how many went."""
    warten = einstellungen().freigabe_mail_warten if warten is None else warten
    jetzt = jetzt or datetime.now(timezone.utc)
    offen = s.scalars(select(Entwurf).where(Entwurf.status == "offen",
                                            Entwurf.geloescht.is_(None))
                      .order_by(Entwurf.geaendert)).all()
    je_klasse: dict[uuid.UUID, list[Entwurf]] = {}
    for e in offen:
        je_klasse.setdefault(e.klasse_id, []).append(e)
    gesendet = 0
    for klasse_id, liste in je_klasse.items():
        k = s.get(Klasse, klasse_id)
        if k is None or scans.ist_demo(k):
            continue
        if max(_utc(e.geaendert or e.erstellt) for e in liste) > jetzt - timedelta(seconds=warten):
            continue                      # still saving: a later run sends it
        for p in rollen.personen(s, k, "moderator"):
            if not _will(s, p):
                continue
            fremde = [e for e in liste if p.id not in entwuerfe.autoren(e)]
            schon, zuletzt = _gemeldet(s, p, k)
            if not [e for e in fremde if str(e.id) not in schon]:
                continue
            if zuletzt and zuletzt > jetzt - ABSTAND:
                continue                  # one a day: the rest goes with the next one
            n = len(fremde)
            try:
                if not mail.senden(f"Heftpilot: {n} Entw{'ürfe' if n > 1 else 'urf'} zur "
                                   f"Freigabe in Klasse {k.name}", text(s, k, p, fremde),
                                   p.email):
                    continue              # no SMTP set up
            except mail.MailFehler:
                log.warning("Mail zur Freigabe an %s nicht gesendet", p.id)
                continue
            s.add(Ereignis(person_id=p.id, aktion=AKTION, objekt="klasse", objekt_id=k.id,
                           zeit=jetzt, daten={"entwuerfe": [str(e.id) for e in fremde]}))
            s.commit()
            gesendet += 1
    return gesendet


_sperre = threading.Lock()
_geplant = threading.Event()         # one waiting timer at a time, not one per draft


def _ausfuehren():
    from heftpilot_server import db
    _geplant.clear()                  # a save from now on plans the next look
    with _sperre:
        s = None
        try:
            s = db.sitzung()
            n = faellige_senden(s)
            if n:
                log.info("Mail „zur Freigabe“: %s gesendet", n)
            # saved again while waiting: look once more after that
            warten = timedelta(seconds=einstellungen().freigabe_mail_warten)
            zuletzt = s.scalar(select(func.max(Entwurf.geaendert)).where(
                Entwurf.status == "offen", Entwurf.geloescht.is_(None)))
            if zuletzt and _utc(zuletzt) > datetime.now(timezone.utc) - warten:
                spaeter_senden()
        except Exception:                 # a thread: never let it die silently
            log.exception("Mail „zur Freigabe“ nicht gesendet")
        finally:
            if s is not None:
                s.close()


def spaeter_senden(sekunden: float | None = None) -> None:
    """Look for due mails in [sekunden] (default: `freigabe_mail_warten` + 2)
    – after a draft is saved and when the server starts. A timer already
    waiting covers it (it looks at all classes; one still saving is sent by
    the next save or the night run); 0 seconds: off."""
    warten = einstellungen().freigabe_mail_warten + 2 if sekunden is None else sekunden
    if warten <= 0 or _geplant.is_set():
        return
    _geplant.set()
    t = threading.Timer(warten, _ausfuehren)
    t.daemon = True
    t.start()
