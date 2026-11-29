import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from heftpilot_server import anmeldung, api, konten, mail
from heftpilot_server.db import sitzung_api
from heftpilot_server.importer import importieren
from heftpilot_server.models import Anmeldelink, BrowserSitzung, Medium, Person

from test_lesen import ANDERE, EINTRAG_5A, KLASSE_5A, JPG

KLASSE = "gap-2026-27-5c"
MAIL = "elternteil@example.org"
# Heftpilot in the root of the host: cookies and links under /konto
WURZEL = {"X-Heftpilot-Pfad": "/"}


@pytest.fixture
def post(monkeypatch):
    """Mails go into a list instead of SMTP."""
    gesendet = []
    monkeypatch.setattr(mail, "senden",
                        lambda betreff, text, an=None: gesendet.append((betreff, text, an)) or True)
    return gesendet


@pytest.fixture
def app_mit_konto(s, inhalte, monkeypatch, tmp_path):
    k = inhalte / "2026-27" / "5" / "5a"
    (k / "geographie" / "medien").mkdir(parents=True)
    (k / "klasse.md").write_text(KLASSE_5A, encoding="utf-8")
    (k / "geographie" / "2026-10-01-geheim.md").write_text(EINTRAG_5A, encoding="utf-8")
    (k / "geographie" / "medien" / "fuenf-a.jpg").write_bytes(JPG + b"5a")
    importieren(s, inhalte)
    konten.anlegen(s, MAIL, "Elternteil", KLASSE)
    monkeypatch.setenv("HEFTPILOT_NGINX_KOPF", "true")
    monkeypatch.setenv("HEFTPILOT_INHALTE", str(inhalte))
    monkeypatch.setenv("HEFTPILOT_WWW", str(tmp_path / "www"))
    api.app.dependency_overrides[sitzung_api] = lambda: s
    yield s
    api.app.dependency_overrides.clear()


def neuer_browser():
    return TestClient(api.app, base_url="https://testserver", headers=WURZEL)


def link_holen(c, post, adresse=MAIL):
    c.get("/konto/anmelden")
    r = c.post("/konto/anmelden", data={"mail": adresse, "csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 200 and "Mail ist unterwegs" in r.text
    return re.search(r"/konto/link/([A-Za-z0-9_-]+)", post[-1][1]).group(1) if post else None


def anmelden(c, post):
    token = link_holen(c, post)
    r = c.get(f"/konto/link/{token}")
    assert r.status_code == 200 and "Anmelden" in r.text and 'name="token"' in r.text
    r = c.post("/konto/link", data={"token": token, "csrf": c.cookies["hp_csrf"]},
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/konto/"
    return token


def test_anmelden_per_link_und_konto_seite(app_mit_konto, post):
    c = neuer_browser()
    anmelden(c, post)
    betreff, text, an = post[0]
    assert betreff == "Heftpilot: Anmelde-Link" and an == MAIL
    assert "https://www.heftpilot.de/konto/link/" in text and "15 Minuten" in text
    assert post[1][0] == "Heftpilot: neue Anmeldung"
    r = c.get("/konto/")
    assert r.status_code == 200
    assert '<a href="/anleitung.html" rel="noopener noreferrer">Anleitung</a>' in r.text
    assert "Elternteil" in r.text and f'href="/konto/lesen/{KLASSE}/"' in r.text
    assert "(dieser)" in r.text
    assert "form-action 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    p = app_mit_konto.scalar(select(Person).where(Person.email == MAIL))
    assert p.zuletzt_angemeldet is not None


def test_leseseite_mit_anmeldung_ohne_klassen_passwort(app_mit_konto, post):
    c = neuer_browser()
    anmelden(c, post)
    r = c.get(f"/konto/lesen/{KLASSE}/")          # no X-Heftpilot-Klasse needed
    assert r.status_code == 200 and "Klasse 5c" in r.text
    assert f'href="/konto/lesen/{KLASSE}/englisch/"' in r.text
    assert "Elternteil" in r.text and "Übersicht" in r.text
    assert c.get(f"/konto/lesen/{KLASSE}/geographie/2026-10-02-luftbilder").status_code == 200
    # another class: not on this account
    assert c.get(f"/konto/lesen/{ANDERE}/").status_code == 403


def test_ohne_anmeldung_kein_zugang_auch_nicht_mit_kopf(app_mit_konto):
    c = neuer_browser()
    r = c.get(f"/konto/lesen/{KLASSE}/", headers={"X-Heftpilot-Klasse": KLASSE})
    assert r.status_code == 401 and "Bitte anmelden" in r.text
    assert 'href="/konto/anmelden"' in r.text
    r = c.get("/konto/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/konto/anmelden"
    c.cookies.set("hp_sitzung", "x" * 43, path="/konto")      # made-up session
    assert c.get(f"/konto/lesen/{KLASSE}/").status_code == 401


def test_link_nur_einmal_anderer_browser_eingeschraenkt(app_mit_konto, post):
    """Decision 3 (11.10.2026): in another browser the link signs in after a
    question, with the level 'eltern' – reading yes, moderator functions only
    after a confirmation."""
    c = neuer_browser()
    token = anmelden(c, post)
    r = c.post("/konto/link", data={"token": token, "csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 400 and "abgelaufen oder schon benutzt" in r.text
    c2 = neuer_browser()
    token2 = link_holen(c2, post)
    andere = neuer_browser()                       # e.g. the mail opened on the phone
    r = andere.get(f"/konto/link/{token2}")
    assert "anderen Browser" in r.text and 'name="anderer_browser"' in r.text
    # without answering the question: no session
    r = andere.post("/konto/link", data={"token": token2, "csrf": andere.cookies["hp_csrf"]})
    assert r.status_code == 400 and "hp_sitzung" not in andere.cookies
    r = andere.post("/konto/link", data={"token": token2, "csrf": andere.cookies["hp_csrf"],
                                         "anderer_browser": "ja"}, follow_redirects=False)
    assert r.status_code == 303 and "hp_sitzung" in andere.cookies
    assert ", eingeschränkt" in post[-1][1]                 # mail "neue Anmeldung"
    seite = andere.get("/konto/").text
    assert "Eingeschränkt angemeldet" in seite
    assert andere.get(f"/konto/lesen/{KLASSE}/").status_code == 200   # reading: yes
    konten.moderator(app_mit_konto, MAIL, KLASSE)
    for weg in ("/konto/scans/", "/konto/entwuerfe/"):
        r = andere.get(weg, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/konto/bestaetigen"

    # confirm: new mail, code entered in this browser -> full session
    r = andere.get("/konto/bestaetigen")
    assert "Bestätigungs-Mail an elternteil@example.org" in r.text
    r = andere.post("/konto/bestaetigen", data={"csrf": andere.cookies["hp_csrf"]})
    assert "Code" in r.text and post[-1][0] == "Heftpilot: Bestätigung"
    code = re.search(r"Code ein: (\d{3}) (\d{3})", post[-1][1])
    r = andere.post("/konto/code", data={"code": "".join(code.groups()),
                                         "csrf": andere.cookies["hp_csrf"]},
                    follow_redirects=False)
    assert r.status_code == 303
    assert andere.get("/konto/scans/").status_code == 200
    assert "Eingeschränkt" not in andere.get("/konto/").text
    sitzungen = app_mit_konto.scalars(select(BrowserSitzung)).all()
    assert sorted(x.stufe for x in sitzungen) == ["voll", "voll"]   # the limited one replaced


def test_code_im_selben_browser(app_mit_konto, post):
    c = neuer_browser()
    link_holen(c, post)
    code = "".join(re.search(r"Code ein: (\d{3}) (\d{3})", post[-1][1]).groups())
    falsch = f"{(int(code) + 1) % 1000000:06d}"
    r = c.post("/konto/code", data={"code": falsch, "csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 400 and "stimmt nicht" in r.text
    # in another browser the code is worth nothing
    andere = neuer_browser()
    andere.get("/konto/anmelden")
    r = andere.post("/konto/code", data={"code": code, "csrf": andere.cookies["hp_csrf"]})
    assert r.status_code == 400
    r = c.post("/konto/code", data={"code": code[:3] + " " + code[3:],
                                    "csrf": c.cookies["hp_csrf"]}, follow_redirects=False)
    assert r.status_code == 303 and "hp_sitzung" in c.cookies
    assert c.get("/konto/").status_code == 200


def test_code_hoechstens_fuenf_versuche(app_mit_konto, post):
    c = neuer_browser()
    link_holen(c, post)
    code = "".join(re.search(r"Code ein: (\d{3}) (\d{3})", post[-1][1]).groups())
    falsch = f"{(int(code) + 1) % 1000000:06d}"
    for _ in range(anmeldung.CODE_VERSUCHE):
        c.post("/konto/code", data={"code": falsch, "csrf": c.cookies["hp_csrf"]})
    r = c.post("/konto/code", data={"code": code, "csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 400 and "hp_sitzung" not in c.cookies


def test_abgelaufener_link(app_mit_konto, post):
    c = neuer_browser()
    token = link_holen(c, post)
    link = app_mit_konto.scalar(select(Anmeldelink))
    link.gueltig_bis = anmeldung.jetzt() - timedelta(minutes=1)
    app_mit_konto.commit()
    assert "abgelaufen" in c.get(f"/konto/link/{token}").text


def test_unbekannte_adresse_gleiche_antwort_ohne_mail(app_mit_konto, post):
    c = neuer_browser()
    assert link_holen(c, post, "fremd@example.org") is None
    assert post == []


def test_hoechstens_drei_links_pro_stunde(app_mit_konto, post):
    c = neuer_browser()
    for _ in range(4):
        link_holen(c, post)
    assert len(post) == anmeldung.LINKS_PRO_STUNDE


def test_formular_ohne_csrf_wird_abgelehnt(app_mit_konto, post):
    c = neuer_browser()
    c.get("/konto/anmelden")
    r = c.post("/konto/anmelden", data={"mail": MAIL, "csrf": "falsch"})
    assert r.status_code == 403 and post == []


def test_tokens_nur_als_streuwert(app_mit_konto, post):
    c = neuer_browser()
    token = anmelden(c, post)
    link = app_mit_konto.scalar(select(Anmeldelink))
    sitz = app_mit_konto.scalar(select(BrowserSitzung))
    assert link.token_sha256 == anmeldung.streuwert(token) and token not in link.token_sha256
    assert sitz.token_sha256 == anmeldung.streuwert(c.cookies["hp_sitzung"])


def test_cookies_sicher_gesetzt(app_mit_konto, post):
    c = neuer_browser()
    token = link_holen(c, post)
    c.get(f"/konto/link/{token}")
    r = c.post("/konto/link", data={"token": token, "csrf": c.cookies["hp_csrf"]},
               follow_redirects=False)
    kopf = [v for k, v in r.headers.multi_items() if k == "set-cookie" and "hp_sitzung=" in v][0]
    for teil in ("HttpOnly", "Secure", "SameSite=lax", "Path=/konto"):
        assert teil.lower() in kopf.lower(), teil


def test_abmelden_und_browser_beenden(app_mit_konto, post):
    c = neuer_browser()
    anmelden(c, post)
    r = c.post("/konto/abmelden", data={"csrf": c.cookies["hp_csrf"]}, follow_redirects=False)
    assert r.status_code == 303
    assert app_mit_konto.scalar(select(BrowserSitzung)) is None
    assert c.get("/konto/", follow_redirects=False).status_code == 303


def test_einstellung_neue_inhalte(app_mit_konto, post):
    c = neuer_browser()
    anmelden(c, post)
    c.post("/konto/einstellungen", data={"csrf": c.cookies["hp_csrf"], "neue_inhalte": "nein"})
    assert "keine Mail" in c.get("/konto/").text
    r = c.post("/konto/einstellungen", data={"csrf": c.cookies["hp_csrf"], "neue_inhalte": "ja"},
               follow_redirects=False)
    # back with a message, the section open (27.11.2026)
    assert r.headers["location"] == "/konto/?ok=gespeichert#mails"
    seite = c.get("/konto/?ok=gespeichert").text
    assert "Du bekommst eine Mail" in seite and "Gespeichert." in seite


def test_konto_loeschen(app_mit_konto, post):
    c = neuer_browser()
    anmelden(c, post)
    assert "wirklich gelöscht" in c.get("/konto/loeschen").text
    r = c.post("/konto/loeschen", data={"csrf": c.cookies["hp_csrf"], "bestaetigt": "ja"})
    assert "Konto gelöscht" in r.text
    assert app_mit_konto.scalar(select(Person).where(Person.email == MAIL)) is None
    assert c.get("/konto/", follow_redirects=False).status_code == 303


def test_link_in_mail_nur_mit_erlaubtem_host(app_mit_konto, post):
    c = TestClient(api.app, base_url="https://www.heftpilot.de", headers=WURZEL)
    link_holen(c, post)
    assert "https://www.heftpilot.de/konto/link/" in post[-1][1]
    c = TestClient(api.app, base_url="https://boese.example", headers=WURZEL)
    link_holen(c, post)
    assert "boese.example" not in post[-1][1]


def test_server_medien_aus_dem_webordner(app_mit_konto, post, tmp_path):
    datei = tmp_path / "www" / KLASSE / "medien" / "5" / "geographie" / "blatt.pdf"
    datei.parent.mkdir(parents=True)
    datei.write_bytes(b"%PDF-1.4 aus dem webordner")
    blatt = app_mit_konto.scalar(select(Medium).where(Medium.ablage == "server"))
    c = neuer_browser()
    anmelden(c, post)
    r = c.get(f"/konto/lesen/{KLASSE}/datei/{blatt.id}")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 aus dem webordner"
