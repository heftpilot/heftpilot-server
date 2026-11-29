"""App access per family (19a M4b): user and password from the overview
(/konto/), stored as Argon2 in the database and checked by the server for
every request nginx passes on (auth_request → /intern/zugang)."""
import base64
import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from heftpilot_server import app_zugang, konten, mitglieder
from heftpilot_server.models import (AppZugang, Klasse, Person, Rollenzuweisung,
                                     Verbindungscode)

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als


@pytest.fixture
def zugang(monkeypatch, app_mit_konto):
    """App access on; two accesses by hand without a person (as the shared
    ones before M4c), with known passwords."""
    monkeypatch.setenv("HEFTPILOT_APP_ZUGANG", "true")
    app_zugang._fehlversuche.clear()
    g = app_zugang.gruppe_von(app_mit_konto, KLASSE)
    for benutzer, geheim in (("lehrkraft", "lehrer-pw"), ("klasse-alt", "klassen-pw")):
        app_mit_konto.add(AppZugang(gruppe_id=g.id, benutzer=benutzer, bezeichnung="Lehrkraft",
                                    passwort_hash=app_zugang.hash_von(geheim),
                                    erstellt=datetime.now(timezone.utc)))
    app_mit_konto.commit()
    return app_mit_konto


def _pruefen(c, benutzer, geheim, adresse="203.0.113.5", klasse=KLASSE):
    kopf = base64.b64encode(f"{benutzer}:{geheim}".encode()).decode()
    return c.get("/intern/zugang", headers={"Authorization": f"Basic {kopf}",
                                            "X-Original-URI": f"/{klasse}/katalog.json",
                                            "X-Real-IP": adresse})


def test_passwort_und_hash():
    # only Argon2 since M4c: the hashes of the old password files no longer count
    h = app_zugang.hash_von("Hello world!")
    assert h.startswith("$argon2id$") and app_zugang.stimmt("Hello world!", h)
    assert not app_zugang.stimmt("hello world!", h)
    assert not app_zugang.stimmt("Hello world!", "$apr1$abcdefgh$Unf1zc.jsgCbBQDCL104q.")
    pw = app_zugang.passwort()
    assert re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", pw)
    assert not set(pw) & set("ilo01")


def test_zugang_anlegen_neu_und_umbenennen(zugang, post):
    s = zugang
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert "<b>App verbinden</b>" in c.get("/konto/").text
    seite = c.get(f"/konto/app/?klasse={KLASSE}").text
    vorschlag = re.search(r'name="benutzer" value="([a-z]+-\d\d)"', seite).group(1)
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE}
    # rules for the user name; the old access by hand is taken
    for falsch in ("ab", "falke_37", "-falke", "lehrkraft"):
        assert c.post("/konto/app/erzeugen", data={**daten, "benutzer": falsch}
                      ).status_code == 400
    r = c.post("/konto/app/erzeugen", data={**daten, "benutzer": vorschlag})
    pw = re.search(r'class="geheim">([a-z2-9-]{14})<', r.text).group(1)
    assert "nur dieses eine Mal" in r.text and vorschlag in r.text
    z = s.scalar(select(AppZugang).where(AppZugang.benutzer == vorschlag))
    assert z.passwort_hash.startswith("$argon2id$") and pw not in z.passwort_hash
    assert z.geraet == "Handy 1"
    # nginx asks: the access fits the class, a wrong password or class does not
    assert _pruefen(c, vorschlag, pw).status_code == 200
    falsch = _pruefen(c, vorschlag, "falsch-falsch")
    assert falsch.status_code == 401 and falsch.headers["www-authenticate"].startswith("Basic")
    assert _pruefen(c, vorschlag, pw, klasse="gap-2026-27-5a").status_code == 401
    # shown once: the page itself never has it
    assert pw not in c.get(f"/konto/app/?klasse={KLASSE}").text
    # a new password for this device replaces its old one
    r = c.post("/konto/app/erzeugen", data={**daten, "zugang": str(z.id)})
    neu = re.search(r'class="geheim">([a-z2-9-]{14})<', r.text).group(1)
    assert _pruefen(c, vorschlag, pw).status_code == 401
    assert _pruefen(c, vorschlag, neu).status_code == 200
    r = c.post("/konto/app/benutzer", data={**daten, "zugang": str(z.id), "benutzer": "otter-12"})
    assert "heißt jetzt „otter-12“" in r.text
    assert _pruefen(c, "otter-12", neu).status_code == 200
    # a second device by hand, with a name; the first one stays
    r = c.post("/konto/app/erzeugen", data={**daten, "benutzer": "otter-13", "geraet": " Tablet "})
    zweit = re.search(r'class="geheim">([a-z2-9-]{14})<', r.text).group(1)
    assert _pruefen(c, "otter-13", zweit).status_code == 200
    assert _pruefen(c, "otter-12", neu).status_code == 200
    assert "2 Geräte verbunden" in c.get("/konto/").text
    seite = c.get(f"/konto/app/?klasse={KLASSE}").text
    assert "<b>Tablet</b>" in seite and "<b>Handy 1</b>" in seite
    # sign off one device: only with the tick (27.11.2026), then only it is gone
    r = c.post("/konto/app/abmelden", data={**daten, "zugang": str(z.id)})
    assert r.status_code == 400 and "Häkchen" in r.text
    assert _pruefen(c, "otter-12", neu).status_code == 200
    r = c.post("/konto/app/abmelden", data={**daten, "zugang": str(z.id), "bestaetigt": "ja"})
    assert "„Handy 1“ ist abgemeldet" in r.text
    assert _pruefen(c, "otter-12", neu).status_code == 401
    assert _pruefen(c, "otter-13", zweit).status_code == 200
    # nobody touches another's device
    assert c.post("/konto/app/abmelden", data={**daten, "zugang": str(z.id),
                                               "bestaetigt": "ja"}).status_code == 400


def test_verbinden_per_qr_code(zugang, post):
    s = zugang
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE}
    r = c.post("/konto/app/qr", data={**daten, "geraet": "Tablet im Kinderzimmer"})
    assert r.status_code == 200 and "<svg" in r.text and "In der App öffnen" in r.text
    # in the app's parents' area: the app itself is the device – a button first,
    # the QR code only folded for another phone (26.11.2026)
    in_app = c.post("/konto/app/qr", data={**daten, "geraet": "Dieses Handy"},
                    headers={"user-agent": "Mozilla/5.0 HeftpilotApp/26.11.4"}).text
    assert "Diese App jetzt verbinden" in in_app and "Lieber ein anderes Handy" in in_app
    assert "In der App öffnen" not in in_app
    r = c.post("/konto/app/qr", data={**daten, "geraet": "Tablet im Kinderzimmer"})
    code = re.search(r"heftpilot://verbinden\?server=https://[^&]+&amp;code=([A-Za-z0-9_-]+)",
                     r.text).group(1)
    # only the hash is stored
    assert code not in str([v.code_sha256 for v in s.scalars(select(Verbindungscode))])
    # a camera app opens the address: a hint, the code stays valid
    hinweis = neuer_browser().get(f"/konto/verbinden/{code}")
    assert hinweis.status_code == 200 and "in der Heftpilot-App scannen" in hinweis.text
    # the app trades it once, without sign-in
    app = neuer_browser()
    r = app.post("/konto/verbinden", json={"code": code})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    d = r.json()
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert d["server"].startswith("https://") and d["server"].endswith(f"/{k.gruppe.kennung}/")
    assert d["geraet"] == "Tablet im Kinderzimmer"
    assert _pruefen(app, d["benutzer"], d["passwort"]).status_code == 200
    # the app shows the error as it is: for parents, with the next step (27.11.2026)
    nochmal = app.post("/konto/verbinden", json={"code": code})
    assert nochmal.status_code == 410 and "„App verbinden“ einen neuen" in nochmal.json()["fehler"]
    falsch = app.post("/konto/verbinden", json={"code": "x"})
    assert falsch.status_code == 400 and "einen neuen erzeugen" in falsch.json()["fehler"]
    assert app.post("/konto/verbinden", json={"code": "a" * 22}).status_code == 410
    # a new QR code replaces one shown before and not used; it runs out
    c.post("/konto/app/qr", data=daten)
    r = c.post("/konto/app/qr", data=daten)
    zweiter = re.search(r"&amp;code=([A-Za-z0-9_-]+)", r.text).group(1)
    assert len(list(s.scalars(select(Verbindungscode).where(
        Verbindungscode.benutzt_am.is_(None))))) == 1
    v = s.scalar(select(Verbindungscode).where(Verbindungscode.benutzt_am.is_(None)))
    v.gueltig_bis = datetime.now(timezone.utc) - timedelta(seconds=1)
    s.commit()
    assert app.post("/konto/verbinden", json={"code": zweiter}).status_code == 410
    # without a name: Handy 1, 2 …
    r = c.post("/konto/app/qr", data=daten)
    dritter = re.search(r"&amp;code=([A-Za-z0-9_-]+)", r.text).group(1)
    assert app.post("/konto/verbinden", json={"code": dritter}).json()["geraet"] == "Handy 1"
    # who left the class: the code is worth nothing
    r = c.post("/konto/app/qr", data=daten)
    vierter = re.search(r"&amp;code=([A-Za-z0-9_-]+)", r.text).group(1)
    p = s.scalar(select(Person).where(Person.email == MAIL))
    for rz in s.scalars(select(Rollenzuweisung).where(Rollenzuweisung.person_id == p.id)):
        s.delete(rz)
    s.commit()
    r = app.post("/konto/verbinden", json={"code": vierter})
    assert r.status_code == 410 and "nur für Mitglieder" in r.json()["fehler"]


def test_zugang_von_hand_bis_zum_enddatum(zugang):
    s = zugang
    c = neuer_browser()
    z = s.scalar(select(AppZugang).where(AppZugang.benutzer == "lehrkraft"))
    assert z.person_id is None and z.bezeichnung == "Lehrkraft"
    assert _pruefen(c, "lehrkraft", "lehrer-pw").status_code == 200
    assert _pruefen(c, "klasse-alt", "klassen-pw").status_code == 200
    # a hash of the old password files no longer counts
    z.passwort_hash = "$apr1$abcdefgh$Unf1zc.jsgCbBQDCL104q."
    s.commit()
    assert _pruefen(c, "lehrkraft", "Hello world!").status_code == 401
    # until its end date
    z.passwort_hash = app_zugang.hash_von("lehrer-pw")
    z.gueltig_bis = datetime.now(timezone.utc) - timedelta(days=1)
    s.commit()
    assert _pruefen(c, "lehrkraft", "lehrer-pw").status_code == 401


def test_zugang_weg_mit_dem_mitglied(zugang):
    s = zugang
    c = neuer_browser()
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    konten.anlegen(s, "zweite@example.org", "Zweite Familie", KLASSE)
    konten.moderator(s, MAIL, KLASSE)
    ich = s.scalar(select(Person).where(Person.email == MAIL))
    andere = s.scalar(select(Person).where(Person.email == "zweite@example.org"))
    _, mein = app_zugang.erzeugen(s, ich.id, k, "falke-37")
    ihrer, ihr = app_zugang.erzeugen(s, andere.id, k, "otter-12")
    s.commit()
    assert _pruefen(c, "otter-12", ihr).status_code == 200
    with pytest.raises(app_zugang.ZugangFehler, match="gibt es in der Klasse schon"):
        app_zugang.umbenennen(s, andere.id, k, "falke-37", ihrer.id)
    with pytest.raises(app_zugang.ZugangFehler, match="gibt es nicht"):
        app_zugang.umbenennen(s, ich.id, k, "falke-38", ihrer.id)
    s.rollback()
    mitglieder.entfernen(s, ich.id, k, andere.id)
    s.commit()
    assert _pruefen(c, "otter-12", ihr).status_code == 401
    assert _pruefen(c, "falke-37", mein).status_code == 200
    konten.loeschen(s, MAIL)
    assert _pruefen(c, "falke-37", mein).status_code == 401
    assert sorted(z.benutzer for z in s.scalars(select(AppZugang))) == ["klasse-alt",
                                                                        "lehrkraft"]
    # nobody outside the class
    with pytest.raises(app_zugang.ZugangFehler, match="nur für Mitglieder"):
        fremd = Person(email="fremd@example.org", anzeigename="Fremd")
        s.add(fremd)
        s.flush()
        app_zugang.erzeugen(s, fremd.id, k, "fremd-1")


def test_zugang_ohne_person_neu(zugang):
    """The open demo access: a new password, shown once, checked like any."""
    s = zugang
    geheim = app_zugang.neu_von_hand(s, KLASSE, "demo", "Demo öffentlich")
    s.commit()
    z = s.scalar(select(AppZugang).where(AppZugang.benutzer == "demo"))
    assert z.person_id is None and z.passwort_hash.startswith("$argon2id$")
    assert _pruefen(neuer_browser(), "demo", geheim).status_code == 200
    # again: a new password, the old one no longer counts
    neu = app_zugang.neu_von_hand(s, KLASSE, "demo", "Demo öffentlich")
    s.commit()
    assert _pruefen(neuer_browser(), "demo", geheim).status_code == 401
    assert _pruefen(neuer_browser(), "demo", neu).status_code == 200


def test_m4c_liste_und_entfernen(zugang, monkeypatch, capsys):
    """M4c: the shared accesses by hand go; the list shows when each was
    used last, so the operator sees everybody switched to own accesses."""
    from contextlib import nullcontext

    from heftpilot_server import cli
    s = zugang
    monkeypatch.setattr(cli, "sitzung", lambda: nullcontext(s))
    assert _pruefen(neuer_browser(), "lehrkraft", "lehrer-pw").status_code == 200
    cli.main(["app-zugang", "liste", KLASSE])
    aus = capsys.readouterr().out
    assert "lehrkraft  (Lehrkraft, zuletzt genutzt" in aus
    assert "klasse-alt  (Lehrkraft, noch nicht genutzt" in aus
    cli.main(["app-zugang", "entfernen", KLASSE, "--benutzer", "klasse-alt"])
    assert "klasse-alt entfernt" in capsys.readouterr().out
    assert _pruefen(neuer_browser(), "klasse-alt", "klassen-pw").status_code == 401
    assert _pruefen(neuer_browser(), "lehrkraft", "lehrer-pw").status_code == 200
    # a family's own access is not removed here
    p = s.scalar(select(Person).where(Person.email == MAIL))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    familie, _ = app_zugang.erzeugen(s, p.id, k, "familie-1")
    s.commit()
    with pytest.raises(SystemExit, match="Zugang einer Familie"):
        cli.main(["app-zugang", "entfernen", KLASSE, "--benutzer", "familie-1"])


def test_viele_fehlversuche_gesperrt(zugang):
    c = neuer_browser()
    for _ in range(app_zugang.SPERRE_VERSUCHE):
        assert _pruefen(c, "lehrkraft", "geraten").status_code == 401
    # from this address even the right password is refused for a while …
    assert _pruefen(c, "lehrkraft", "lehrer-pw").status_code == 401
    # … from another one not
    assert _pruefen(c, "lehrkraft", "lehrer-pw", adresse="198.51.100.7").status_code == 200
    # without sign-in data: 401 with the request to sign in
    r = c.get("/intern/zugang", headers={"X-Original-URI": f"/{KLASSE}/katalog.json"})
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]


def test_klasse_aus_dem_pfad():
    from heftpilot_server.zugang import KENNUNG
    for pfad in (f"/{KLASSE}/katalog.json", f"/lesen/{KLASSE}/", f"/api/v1/klassen/{KLASSE}/"):
        assert KENNUNG.match(pfad).group(1) == KLASSE
    assert KENNUNG.match("/konto/") is None


def test_ohne_einstellung_keine_kachel(app_mit_konto, post):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert "App-Zugang" not in c.get("/konto/").text
    assert c.get(f"/konto/app/?klasse={KLASSE}").status_code == 404
