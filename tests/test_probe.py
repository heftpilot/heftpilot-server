"""A draft tried out in the app before the approval (probe.py,
plan-entwurf-ausprobieren 27.11.2026): with the app access of a moderator,
the same package as the web preview; the state for tidying up; nothing for
parents, other classes or decided drafts; the button only in the app."""
import base64
import io
import zipfile

import pytest
from sqlalchemy import select

from heftpilot_server import app_zugang, entwuerfe, konten
from heftpilot_server.models import Person

from test_entwuerfe import k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als
from test_vorschau import _entwurf


@pytest.fixture
def zugang_an(monkeypatch, app_mit_konto):
    monkeypatch.setenv("HEFTPILOT_APP_ZUGANG", "true")
    app_zugang._fehlversuche.clear()
    return app_mit_konto


def _app(s, k, mail):
    """A client like the app: Basic Auth of the person's own app access and
    the class header nginx sets after checking it."""
    p = s.scalar(select(Person).where(Person.email == mail))
    z, geheim = app_zugang.erzeugen(s, p.id, k)
    s.commit()
    c = neuer_browser()
    c.headers.update({
        "Authorization": "Basic " + base64.b64encode(f"{z.benutzer}:{geheim}".encode()).decode(),
        "X-Heftpilot-Klasse": k.gruppe.kennung})
    return c


def test_moderator_laedt_entwurf_und_stand(zugang_an, k, inhalte):
    s = zugang_an
    e = _entwurf(s, k, inhalte)
    app = _app(s, k, MAIL)
    basis = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/"
    katalog = app.get(basis + "katalog.json").json()
    assert katalog["probe"]["entwurf"] == str(e.id) and katalog["probe"]["pfad"] == e.pfad
    # the cards as written, by their key – „Karte ändern“ starts from these
    roh = katalog["probe"]["karten"]
    assert any(x["antwort"] == "Neue Antwort aus dem Entwurf." for x in roh.values())
    p = katalog["pakete"][0]
    z = app.get(basis + p["datei"])
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(z.content)) as paket:
        texte = "".join(paket.read(n).decode() for n in paket.namelist() if n.endswith(".json"))
    assert "Neue Antwort aus dem Entwurf." in texte                  # the draft itself
    # the state for tidying up: open, then approved
    stand = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/stand?ids={e.id},kaputt"
    r = app.get(stand).json()
    assert r[str(e.id)]["stand"] == "offen" and r["kaputt"] == {"stand": "geloescht"}
    entwuerfe.freigeben(s, pid(s), e, inhalte, selbst_bestaetigt=True, ohne_scan_bestaetigt=True)
    s.commit()
    assert app.get(stand).json()[str(e.id)]["stand"] == "freigegeben"
    # a decided draft is no longer there to try out
    assert app.get(basis + "katalog.json").status_code == 404


def test_nur_moderatoren_und_richtige_klasse(zugang_an, k, inhalte):
    s = zugang_an
    e = _entwurf(s, k, inhalte)
    konten.anlegen(s, ANDERE_MAIL, "Eltern", KLASSE)
    eltern = _app(s, k, ANDERE_MAIL)
    basis = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/"
    assert eltern.get(basis + "katalog.json").status_code == 404
    r = eltern.get(f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/stand?ids={e.id}").json()
    assert r[str(e.id)] == {"stand": "geloescht"}                 # nothing given away
    # without the app access, or with another class in the header: nothing
    ohne = neuer_browser()
    ohne.headers["X-Heftpilot-Klasse"] = k.gruppe.kennung
    assert ohne.get(basis + "katalog.json").status_code == 401
    mod = _app(s, k, MAIL)
    mod.headers["X-Heftpilot-Klasse"] = "andere-2026-27-1a"
    assert mod.get(basis + "katalog.json").status_code == 403


def test_knopf_nur_in_der_app(zugang_an, k, inhalte, post):
    s = zugang_an
    e = _entwurf(s, k, inhalte)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert "In dieser App ausprobieren" not in c.get(f"/konto/entwuerfe/{e.id}").text
    seite = c.get(f"/konto/entwuerfe/{e.id}",
                  headers={"user-agent": "Mozilla/5.0 HeftpilotApp/26.11.4"}).text
    assert "In dieser App ausprobieren" in seite
    assert f"heftpilot://probe?basis=https%3A%2F%2F" in seite and f"entwurf={e.id}" in seite
