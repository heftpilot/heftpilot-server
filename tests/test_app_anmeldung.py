"""The app's web view signs in with the app access (app_anmeldung.py,
27.11.2026): only from the app with a valid access of a person; parents
fully, moderators limited until the device is confirmed once; a day only."""
import base64
import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from heftpilot_server import anmeldung as an
from heftpilot_server import app_zugang, konten
from heftpilot_server.models import AppZugang, BrowserSitzung, Klasse, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import ANDERE_MAIL, archiv  # noqa: F401

APP = "Mozilla/5.0 (Linux; Android 14) HeftpilotApp/26.11.5"


@pytest.fixture
def zugang_an(monkeypatch, app_mit_konto):
    monkeypatch.setenv("HEFTPILOT_APP_ZUGANG", "true")
    app_zugang._fehlversuche.clear()
    return app_mit_konto


def _zugang(s, mail):
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    p = s.scalar(select(Person).where(Person.email == mail))
    z, geheim = app_zugang.erzeugen(s, p.id, k)
    s.commit()
    return k.gruppe.kennung, z, geheim


def _app_anmelden(c, kennung, benutzer, geheim, ua=APP):
    basic = base64.b64encode(f"{benutzer}:{geheim}".encode()).decode()
    return c.get(f"/konto/app-anmelden?klasse={kennung}", follow_redirects=False,
                 headers={"user-agent": ua, "authorization": f"Basic {basic}"})


def test_seite_aus_der_mail_oeffnet_app_oder_browser(app_mit_konto):
    """/konto/app-oeffnen (28.11.2026): without sign-in, both links only from
    the checked path; anything else goes to the overview."""
    c = neuer_browser()
    eid = "01a21c00-b2ea-7096-9f94-2ae40aca3aa5"
    r = c.get(f"/konto/app-oeffnen?weiter=entwuerfe/{eid}", follow_redirects=False)
    assert r.status_code == 200
    assert f'href="heftpilot://konto?weiter=entwuerfe%2F{eid}"' in r.text
    assert f'/konto/entwuerfe/{eid}"' in r.text
    assert "heftpilot://konto?weiter=entwuerfe%2F\"" in \
        c.get("/konto/app-oeffnen?weiter=entwuerfe/").text
    for falsch in ("https://boese.example", "//boese.example", "entwuerfe/../konto",
                   "entwuerfe/x", "mitglieder", "", "entwuerfe/" + eid + "/verwerfen"):
        r = c.get("/konto/app-oeffnen", params={"weiter": falsch}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("/konto/"), falsch
    # in the app's web view itself: straight to the page
    r = c.get(f"/konto/app-oeffnen?weiter=entwuerfe/{eid}", headers={"User-Agent": APP},
              follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(f"/konto/entwuerfe/{eid}")


def test_eltern_voll_einen_tag(zugang_an, post, archiv):
    s = zugang_an
    konten.anlegen(s, ANDERE_MAIL, "Eltern", KLASSE)
    kennung, z, geheim = _zugang(s, ANDERE_MAIL)
    c = neuer_browser()
    r = _app_anmelden(c, kennung, z.benutzer, geheim)
    assert r.status_code == 303 and r.headers["location"] == "/konto/"
    assert "hp_sitzung" in c.cookies and not post                 # no mail every day
    sitz = s.scalar(select(BrowserSitzung))
    assert sitz.stufe == "voll" and sitz.app_zugang_id == z.id
    assert an.utc(sitz.gueltig_bis) - an.jetzt() <= timedelta(days=1)
    assert c.get(f"/konto/scans/?klasse={KLASSE}", headers={"user-agent": APP}).status_code == 200
    # straight to a page below /konto (back from trying out a draft), nothing else
    basic = base64.b64encode(f"{z.benutzer}:{geheim}".encode()).decode()
    for weiter, ziel in (("entwuerfe/abc-123", "/konto/entwuerfe/abc-123"),
                         ("//boese.example", "/konto/"), ("../lesen", "/konto/")):
        r = neuer_browser().get(f"/konto/app-anmelden?klasse={kennung}&weiter={weiter}",
                                follow_redirects=False,
                                headers={"user-agent": APP, "authorization": f"Basic {basic}"})
        assert r.headers["location"] == ziel
    # using it does not stretch it to 30 days
    sitz.zuletzt_genutzt = an.jetzt() - timedelta(hours=2)
    bis = sitz.gueltig_bis
    s.commit()
    c.get("/konto/", headers={"user-agent": APP})
    s.refresh(sitz)
    assert sitz.gueltig_bis == bis
    # signing the device off ends the session as well
    s.delete(s.get(AppZugang, z.id))
    s.commit()
    assert s.scalar(select(BrowserSitzung)) is None


def test_nie_ohne_app_oder_mit_falschem_zugang(zugang_an, post):
    s = zugang_an
    kennung, z, geheim = _zugang(s, MAIL)
    for c, r in ((neuer_browser(), None),):
        r = _app_anmelden(c, kennung, z.benutzer, geheim, ua="Mozilla/5.0 Firefox/140")
        assert r.headers["location"].endswith("/konto/anmelden")       # a browser: never
        r = _app_anmelden(c, kennung, z.benutzer, "falsch")
        assert r.headers["location"].endswith("/konto/anmelden")
        r = _app_anmelden(c, "", z.benutzer, geheim)
        assert r.headers["location"].endswith("/konto/anmelden")
        r = c.get(f"/konto/app-anmelden?klasse={kennung}", follow_redirects=False,
                  headers={"user-agent": APP})
        assert r.status_code == 303 and r.headers["location"].endswith("/konto/anmelden")
        assert "hp_sitzung" not in c.cookies
    assert s.scalar(select(BrowserSitzung)) is None


def test_moderator_bestaetigt_das_geraet_einmal(zugang_an, post, archiv):
    s = zugang_an
    konten.moderator(s, MAIL, KLASSE)
    kennung, z, geheim = _zugang(s, MAIL)
    c = neuer_browser()
    _app_anmelden(c, kennung, z.benutzer, geheim)
    assert s.scalar(select(BrowserSitzung)).stufe == "eltern"
    r = c.get("/konto/entwuerfe/", follow_redirects=False, headers={"user-agent": APP})
    assert r.status_code == 303 and r.headers["location"] == "/konto/bestaetigen"
    seite = c.get("/konto/bestaetigen", headers={"user-agent": APP}).text
    assert "Die App hat dich angemeldet" in seite
    c.post("/konto/bestaetigen", data={"csrf": c.cookies["hp_csrf"]},
           headers={"user-agent": APP})
    code = "".join(re.search(r"Code ein: (\d{3}) (\d{3})", post[-1][1]).groups())
    r = c.post("/konto/code", data={"code": code, "csrf": c.cookies["hp_csrf"]},
               follow_redirects=False, headers={"user-agent": APP})
    assert r.status_code == 303
    sitz = s.scalar(select(BrowserSitzung))
    s.refresh(sitz)
    assert sitz.stufe == "voll" and sitz.app_zugang_id == z.id      # still the day session
    assert s.get(AppZugang, z.id).bestaetigt is not None
    assert c.get("/konto/entwuerfe/", headers={"user-agent": APP}).status_code == 200
    # the next day the app signs in again: the device is confirmed already
    neu = neuer_browser()
    _app_anmelden(neu, kennung, z.benutzer, geheim)
    stufen = sorted(x.stufe for x in s.scalars(select(BrowserSitzung)))
    assert stufen == ["voll", "voll"]
