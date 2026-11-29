"""Several approvals in a row make one mail "neue Inhalte" (sent a minute
after the last one; waiting changes survive a restart in the database)."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from heftpilot_server import benachrichtigung, entwuerfe
from heftpilot_server.models import MailAusstehend

from test_entwuerfe import NEU, k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv  # noqa: F401


def test_zwei_freigaben_eine_mail(app_mit_konto, k, inhalte, post, tmp_path, monkeypatch):
    s = app_mit_konto
    monkeypatch.setenv("HEFTPILOT_WWW", str(tmp_path / "www"))
    k.quelle = "db"
    s.commit()
    e1, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s03.md",
                                NEU.replace("heftseite: 2", "heftseite: 3")
                                .replace("titel: Schule", "titel: Pause"))
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    vorher = len(post)
    for e in (e1, e2):
        r = c.post(f"/konto/entwuerfe/{e.id}/freigeben", data={"csrf": c.cookies["hp_csrf"],
                                                              "ohne_scan": "ja"})
        assert "geht in etwa 60 Sekunden raus" in r.text
    assert len(post) == vorher                      # nothing sent yet
    assert len(s.scalars(select(MailAusstehend)).all()) == 2
    # too early: still waiting
    jetzt = datetime.now(timezone.utc)
    assert benachrichtigung.faellige_senden(s, 60, jetzt).gesendet == 0
    # a minute later: one mail with both
    b = benachrichtigung.faellige_senden(s, 60, jetzt + timedelta(seconds=61))
    assert b.gesendet == 1 and len(post) == vorher + 1
    betreff, text, an = post[-1]
    assert an == MAIL and "Schule (neu)" in text and "Pause (neu)" in text
    assert s.scalars(select(MailAusstehend)).all() == []
    # nothing left: a second run sends nothing
    assert benachrichtigung.faellige_senden(s, 60, jetzt + timedelta(seconds=120)).gesendet == 0
