"""Review account for the app stores (pruefzugang.py): off by default, only
the demo class, limited in time, locked after wrong tries, some areas never,
deleting works for real."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from heftpilot_server import konten, pruefzugang
from heftpilot_server.models import BrowserSitzung, Klasse, Person, Pruefzugang, Schule

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401

DEMO = "demo-2026-27-5x"


@pytest.fixture
def demo(app_mit_konto, monkeypatch):
    s = app_mit_konto
    s.add(Klasse(schuljahr="2026/27", jahrgang=5, name="5x", ordner=DEMO,
                 schule=Schule(kuerzel="demo")))
    s.commit()
    monkeypatch.setenv("HEFTPILOT_PRUEFZUGANG", "true")
    return s


def _anmelden(c, benutzer, wort):
    c.get("/konto/pruefung")
    return c.post("/konto/pruefung", data={"benutzer": benutzer, "passwort": wort,
                                           "csrf": c.cookies["hp_csrf"]},
                  follow_redirects=False)


def test_aus_ohne_schalter(demo, monkeypatch):
    benutzer, wort, _ = pruefzugang.neu(demo)
    monkeypatch.setenv("HEFTPILOT_PRUEFZUGANG", "false")
    c = neuer_browser()
    assert c.get("/konto/pruefung").status_code == 404
    # switched off later: an open session ends as well
    monkeypatch.setenv("HEFTPILOT_PRUEFZUGANG", "true")
    assert _anmelden(c, benutzer, wort).status_code == 303
    assert c.get("/konto/").status_code == 200
    monkeypatch.setenv("HEFTPILOT_PRUEFZUGANG", "false")
    assert c.get("/konto/", follow_redirects=False).headers["location"].endswith("/anmelden")


def test_link_auf_der_anmeldeseite_nur_mit_schalter(demo, monkeypatch):
    """The app's demo opens the normal sign-in page: the reviewer needs a way
    from there (28.11.2026)."""
    assert "/konto/pruefung" in neuer_browser().get("/konto/anmelden").text
    monkeypatch.setenv("HEFTPILOT_PRUEFZUGANG", "false")
    assert "/konto/pruefung" not in neuer_browser().get("/konto/anmelden").text


def test_anmelden_nur_demo_ohne_mail_nur_hash(demo, post):
    benutzer, wort, bis = pruefzugang.neu(demo, tage=30)
    z = demo.scalar(select(Pruefzugang))
    assert wort not in z.passwort_hash and z.passwort_hash.startswith("$argon2")
    p = demo.get(Person, z.person_id)
    assert p.email is None
    c = neuer_browser()
    r = _anmelden(c, benutzer, wort)
    assert r.status_code == 303 and r.headers["location"] == "/konto/" and not post
    seite = c.get("/konto/").text
    assert "5x" in seite and "Klasse 5c" not in seite
    # the real class stays closed
    assert c.get(f"/konto/lesen/{KLASSE}/").status_code in (403, 404)


def test_falsches_passwort_gleiche_antwort_und_sperre(demo):
    benutzer, wort, _ = pruefzugang.neu(demo)
    c = neuer_browser()
    falsch = _anmelden(c, benutzer, "falsch")
    unbekannt = _anmelden(c, "niemand", "falsch")
    assert falsch.status_code == unbekannt.status_code == 400
    assert falsch.text.count("wrong") == unbekannt.text.count("wrong") == 1
    for _ in range(pruefzugang.FEHLVERSUCHE - 1):
        _anmelden(c, benutzer, "falsch")
    # locked: even the right password does not help for now
    assert _anmelden(c, benutzer, wort).status_code == 400
    z = demo.scalar(select(Pruefzugang))
    z.gesperrt_bis = pruefzugang.jetzt() - timedelta(minutes=1)
    demo.commit()
    assert _anmelden(c, benutzer, wort).status_code == 303


def test_abgelaufen_und_rolle_ausserhalb_der_demo(demo):
    benutzer, wort, _ = pruefzugang.neu(demo)
    c = neuer_browser()
    assert _anmelden(c, benutzer, wort).status_code == 303
    z = demo.scalar(select(Pruefzugang))
    z.gueltig_bis = pruefzugang.jetzt() - timedelta(seconds=1)
    demo.commit()
    assert c.get("/konto/", follow_redirects=False).status_code == 303
    assert _anmelden(c, benutzer, wort).status_code == 400
    # a role in a real class by mistake: no sign-in at all
    benutzer, wort, _ = pruefzugang.neu(demo)
    z = demo.scalar(select(Pruefzugang))
    k = demo.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    from heftpilot_server.models import Rollenzuweisung
    demo.add(Rollenzuweisung(person_id=z.person_id, rolle="eltern", gruppe_id=k.gruppe_id))
    demo.commit()
    assert _anmelden(neuer_browser(), benutzer, wort).status_code == 400


def test_gesperrte_bereiche(demo):
    benutzer, wort, _ = pruefzugang.neu(demo)
    c = neuer_browser()
    _anmelden(c, benutzer, wort)
    assert c.get(f"/konto/mitglieder/?klasse={DEMO}").status_code == 403
    r = c.post("/konto/mitglieder/einladen", data={"klasse": DEMO, "csrf": c.cookies["hp_csrf"],
                                                   "mail": "fremd@example.org"})
    assert r.status_code == 403
    assert pruefzugang.pfad_gesperrt("/konto/mcp/abc") and pruefzugang.pfad_gesperrt("/konto/app/")
    assert not pruefzugang.pfad_gesperrt("/konto/scans/") \
        and not pruefzugang.pfad_gesperrt("/konto/apparat")


def test_konto_loeschen_echt_und_neu_anlegen(demo):
    benutzer, wort, _ = pruefzugang.neu(demo)
    c = neuer_browser()
    _anmelden(c, benutzer, wort)
    r = c.post("/konto/loeschen", data={"bestaetigt": "ja", "csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 200 and "Konto gelöscht" in r.text
    assert demo.scalar(select(Pruefzugang)) is None
    assert demo.scalar(select(BrowserSitzung)) is None
    # a parent deletes by the same way (by the person, not the mail)
    assert demo.scalar(select(Person).where(Person.email == MAIL)) is not None
    benutzer, wort, _ = pruefzugang.neu(demo)
    assert _anmelden(neuer_browser(), benutzer, wort).status_code == 303


def test_neu_ersetzt_altes_und_entfernen(demo):
    pruefzugang.neu(demo)
    pruefzugang.neu(demo)
    assert len(demo.scalars(select(Pruefzugang)).all()) == 1
    assert pruefzugang.liste(demo)[0]["benutzer"] == pruefzugang.BENUTZER
    assert pruefzugang.entfernen(demo) == 1
    assert demo.scalar(select(Person).where(Person.anzeigename == "App Review")) is None
    assert konten.liste(demo)                     # the parents are still there
