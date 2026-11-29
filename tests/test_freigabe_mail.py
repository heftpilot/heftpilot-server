"""Drafts waiting for approval: one mail to the other moderators (not to the
author), bundled, at most one a day, switched off on the account page."""
from datetime import datetime, timedelta, timezone

from heftpilot_server import entwuerfe, freigabe_mail, konten
from heftpilot_server.models import Benachrichtigung

from test_entwuerfe import NEU, k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als

DRITTE = "drittes-elternteil@example.org"


def test_mail_an_die_anderen_moderatoren(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    konten.anlegen(s, ANDERE_MAIL, "Zweite Moderatorin", KLASSE)
    konten.moderator(s, ANDERE_MAIL, KLASSE)
    konten.anlegen(s, DRITTE, "Drittes Elternteil", KLASSE)          # reads only
    s.commit()
    e1, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s03.md",
                                NEU.replace("heftseite: 2", "heftseite: 3")
                                .replace("titel: Schule", "titel: Pause"))
    s.commit()
    vorher = len(post)
    jetzt = datetime.now(timezone.utc)
    assert freigabe_mail.faellige_senden(s, 600, jetzt) == 0           # still saving
    assert freigabe_mail.faellige_senden(s, 600, jetzt + timedelta(seconds=601)) == 1
    betreff, text, an = post[-1]
    assert len(post) == vorher + 1 and an == ANDERE_MAIL                # not the author
    assert betreff == "Heftpilot: 2 Entwürfe zur Freigabe in Klasse 5c"
    assert "Hallo Zweite Moderatorin," in text and "  - Schule (englisch)" in text
    # via the small page that offers app and browser (28.11.2026)
    assert f"/konto/app-oeffnen?weiter=entwuerfe/{e1.id}" in text
    assert f"/konto/app-oeffnen?weiter=entwuerfe/{e2.id}" in text
    # mailed once
    assert freigabe_mail.faellige_senden(s, 600, jetzt + timedelta(minutes=20)) == 0
    # a new draft the same day waits for the next day, then all open ones together
    e3, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s04.md",
                                NEU.replace("heftseite: 2", "heftseite: 4")
                                .replace("titel: Schule", "titel: Sport"))
    s.commit()
    assert freigabe_mail.faellige_senden(s, 600, jetzt + timedelta(hours=2)) == 0
    assert freigabe_mail.faellige_senden(s, 600, jetzt + timedelta(hours=21)) == 1
    assert "3 Entwürfe" in post[-1][0] and f"weiter=entwuerfe/{e3.id}" in post[-1][1]
    # switched off on the account page: nothing more
    c = neuer_browser()
    anmelden_als(c, post, ANDERE_MAIL)
    seite = c.get("/konto/").text
    assert "Keine Mails zu Entwürfen" in seite
    c.post("/konto/einstellungen", data={"csrf": c.cookies["hp_csrf"], "entwuerfe": "nein"})
    s.expire_all()
    assert s.get(Benachrichtigung, pid(s, ANDERE_MAIL)).entwuerfe is False
    entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s05.md",
                        NEU.replace("heftseite: 2", "heftseite: 5")
                        .replace("titel: Schule", "titel: Essen"))
    s.commit()
    vorher = len(post)
    assert freigabe_mail.faellige_senden(s, 600, jetzt + timedelta(days=2)) == 0
    assert len(post) == vorher
    # parents who only read see no such setting
    andere = neuer_browser()
    anmelden_als(andere, post, DRITTE)
    assert "Mails zu Entwürfen" not in andere.get("/konto/").text


def test_ein_wartender_timer_fuer_viele_entwuerfe(app_mit_konto, k, inhalte, monkeypatch):
    """Saving many drafts plans one look, not one thread per draft (the
    tests started hundreds and slowed the Pi down, 28.10.2026)."""
    from types import SimpleNamespace
    s = app_mit_konto
    geplant = []

    class Uhr:
        def __init__(self, warten, ziel):
            geplant.append(warten)
            self.daemon = False

        def start(self):
            pass

    monkeypatch.setattr(freigabe_mail, "threading", SimpleNamespace(Timer=Uhr))
    freigabe_mail._geplant.clear()
    for nr in (2, 3, 4):
        entwuerfe.speichern(s, pid(s), k, inhalte, f"englisch/vokabeln-s0{nr}.md",
                            NEU.replace("heftseite: 2", f"heftseite: {nr}")
                            .replace("titel: Schule", f"titel: Seite {nr}"))
        s.commit()
    assert geplant == [602]
    freigabe_mail._geplant.clear()
