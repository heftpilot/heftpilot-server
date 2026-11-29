"""WebUntis timetable (S1): only https addresses below webuntis.com, kept
are day, start, subject and cancelled; cancelled lessons are no gaps; the
address is never shown; errors are kept for the page."""
from datetime import date

import pytest
from sqlalchemy import select

from heftpilot_server import heftdienst, konten, webuntis
from heftpilot_server.models import Klasse, Person, Stunde

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als

HEUTE = date(2026, 10, 14)
GEHEIM = "https://nessa.webuntis.com/WebUntis/Ical.do?school=x&id=1&token=GEHEIM123"

ICAL = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261012T080000
SUMMARY:E
LOCATION:R 101
DESCRIPTION:Frau Lehrerin
END:VEVENT
BEGIN:VEVENT
DTSTART:20261013T060000Z
SUMMARY:M
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261014T094
 500
SUMMARY:Geo
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261014T110000
SUMMARY:Sport
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture(autouse=True)
def heute(monkeypatch):
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)


def _k(s):
    return s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))


def test_lange_namen(app_mit_konto):
    s = app_mit_konto
    for name, fach in (("Mathematik", "mathe"), ("Erdkunde", "geographie"), ("M", "mathe"),
                       ("Englisch", "englisch"), ("Natur und Technik", "natur-und-technik")):
        assert heftdienst._fach_zu(s, name) == fach, name


def test_adressen(monkeypatch):
    """Any https calendar on the internet (S3), never one in the home network."""
    assert webuntis.adresse_pruefen("webcal://x.webuntis.com/a").startswith("https://")
    assert webuntis.adresse_pruefen("https://calendar.google.com/x/basic.ics")
    for falsch in ("http://x.webuntis.com/a", "file:///etc/passwd", "https://localhost/a",
                   "https://192.168.178.1/kalender.ics", "https://127.0.0.1/a",
                   "https://fritz.box.fritz.box/a", "https://[::1]/a", "https:///ohne-host"):
        with pytest.raises(webuntis.WebuntisFehler):
            webuntis.adresse_pruefen(falsch)
    # a public-looking name that resolves into the home network is refused
    # before the request (and so is every redirect)
    import socket
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(None, None, None, "", ("192.168.178.20", 443))])
    with pytest.raises(webuntis.WebuntisFehler, match="nicht im Internet"):
        webuntis._holen("https://kalender.example.org/a.ics")
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(None, None, None, "", ("93.184.215.14", 443))])
    webuntis._oeffentlich("kalender.example.org")          # public: fine


def test_ausfall_im_titel():
    text = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20261019T060000Z\nSUMMARY:Mathe entfällt\n"
            "END:VEVENT\nBEGIN:VEVENT\nDTSTART:20261019T070000Z\nSUMMARY:Englisch\n"
            "END:VEVENT\nEND:VCALENDAR\n")
    assert [e["entfaellt"] for e in webuntis.ereignisse(text)] == [True, False]


def test_lesen_und_luecken(app_mit_konto):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    k = _k(s)
    mod = s.scalar(select(Person).where(Person.email == MAIL))
    heftdienst.faecher_setzen(s, mod.id, k, ["englisch", "mathe", "geographie"])
    webuntis.setzen(s, mod.id, k, GEHEIM)
    s.commit()
    n = webuntis.lesen(s, k, HEUTE, holen=lambda url: ICAL)
    assert n == 3                                       # Sport is unknown: left out
    st = s.scalars(select(Stunde).order_by(Stunde.tag)).all()
    assert [(x.tag.day, x.beginn, x.fach_id, x.entfaellt) for x in st] == [
        (12, "08:00", "englisch", False), (13, "08:00", "mathe", True),
        (14, "09:45", "geographie", False)]
    # cancelled Mathe is no gap; WebUntis replaces the klasse.md timetable
    w = heftdienst.woche_von(HEUTE)
    assert [(x.fach, x.tag.day) for x in heftdienst.luecken(s, k, w)] == [
        ("englisch", 12), ("geographie", 14)]
    assert k.webuntis_stand is not None and k.webuntis_fehler is None


def test_fehler_bleibt_fuer_die_seite(app_mit_konto):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    k = _k(s)
    mod = s.scalar(select(Person).where(Person.email == MAIL))
    webuntis.setzen(s, mod.id, k, GEHEIM)
    s.commit()
    with pytest.raises(webuntis.WebuntisFehler, match="kein Kalender"):
        webuntis.lesen(s, k, HEUTE, holen=lambda url: "<html>Anmelden</html>")
    assert "kein Kalender" in _k(s).webuntis_fehler

    def kaputt(url):
        raise OSError("Netz weg")
    with pytest.raises(webuntis.WebuntisFehler, match="fehlgeschlagen"):
        webuntis.lesen(s, k, HEUTE, holen=kaputt)


def test_seite_zeigt_adresse_nie(app_mit_konto, post, monkeypatch):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    monkeypatch.setattr(webuntis, "_holen", lambda url: ICAL)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.post("/konto/heftdienst/webuntis",
               data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "adresse": GEHEIM})
    assert r.status_code == 200 and "Kalender gelesen" in r.text, \
        " ".join(r.text.split())[-1500:]
    assert "GEHEIM123" not in r.text
    seite = c.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert "GEHEIM123" not in seite and "Zuletzt gelesen" in seite
    assert "Englisch" in seite                           # recognised subjects
    # a family does not enter one
    konten.anlegen(s, "familie@example.org", "Familie", KLASSE)
    with pytest.raises(webuntis.WebuntisFehler, match="Moderatoren"):
        webuntis.setzen(s, s.scalar(select(Person).where(
            Person.email == "familie@example.org")).id, _k(s), GEHEIM)
    # removing deletes the lessons
    r = c.post("/konto/heftdienst/webuntis",
               data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "aktion": "entfernen"})
    assert r.status_code == 200 and not s.scalars(select(Stunde)).all()
    assert _k(s).webuntis_ical is None
