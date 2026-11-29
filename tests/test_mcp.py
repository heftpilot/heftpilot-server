import base64
import hashlib
import re
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from heftpilot_server import db, konten, mcp_dienst
from heftpilot_server.models import OAuthClient, Person, Verbindung

from test_konto import KLASSE, MAIL, anmelden, app_mit_konto, link_holen, neuer_browser, post  # noqa: F401

RUECK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "ein-langer-zufaelliger-pkce-verifier-mit-genug-zeichen-1234567890"
CHALLENGE = base64.urlsafe_b64encode(
    hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
EINTRAG = """---
fach: geographie
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-09
titel: Himmelsrichtungen
---

# Himmelsrichtungen

Norden, Osten, Süden, Westen.

## Karten

- F: Wo geht die Sonne auf?
  A: Im Osten.
"""


@pytest.fixture
def dienst(app_mit_konto, monkeypatch, inhalte):
    """MCP service on the test database; the signed-in parent moderates 5c."""
    s = app_mit_konto
    monkeypatch.setattr(db, "sitzung", sessionmaker(s.get_bind(), expire_on_commit=False))
    monkeypatch.setenv("HEFTPILOT_BASIS_URL", "https://www.heftpilot.de")
    (inhalte / "MITMACHEN.md").write_text("# Mitmachen\n\nRegeln.\n", encoding="utf-8")
    konten.moderator(s, MAIL, KLASSE)
    with TestClient(mcp_dienst.app_bauen(), base_url="https://www.heftpilot.de") as c:
        yield c


def person_id(s):
    return s.scalar(select(Person).where(Person.email == MAIL)).id


def test_mcp_adresse_im_browser(dienst, app_mit_konto, post):
    """The MCP address opened in a browser leads to the page on connecting –
    AI programs (JSON) and /authorize stay as they were."""
    r = dienst.get("/mcp", headers={"Accept": "text/html,application/xhtml+xml"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/konto/ki-verbinden"
    r = dienst.get("/mcp", headers={"Accept": "application/json, text/event-stream"},
                   follow_redirects=False)
    assert r.status_code == 401
    r = dienst.get("/authorize", headers={"Accept": "text/html"}, follow_redirects=False)
    assert r.headers.get("location") != "/konto/ki-verbinden"
    # the page: readable without signing in, the address and the steps
    seite = neuer_browser().get("/konto/ki-verbinden").text
    assert "https://www.heftpilot.de/mcp" in seite and "Benutzerdefinierten Connector" in seite
    assert "<b>Code aus der" in seite and " du " not in seite
    # and linked from Mein Konto → KI-Programme
    c = neuer_browser()
    anmelden(c, post)
    assert "/konto/ki-verbinden" in c.get("/konto/").text


def registrieren(c, **extra):
    r = c.post("/register", json={"redirect_uris": [RUECK], "client_name": "Claude",
                                  "token_endpoint_auth_method": "none",
                                  "grant_types": ["authorization_code", "refresh_token"],
                                  "response_types": ["code"], **extra})
    return r


def anfrage_starten(c, client_id, state="zustand-1"):
    r = c.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": RUECK,
        "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": state,
        "scope": "inhalte", "resource": "https://www.heftpilot.de/mcp"},
        follow_redirects=False)
    assert r.status_code == 302, r.text
    ort = r.headers["location"]
    assert ort.startswith("https://www.heftpilot.de/konto/mcp/")
    return ort.rsplit("/", 1)[1]


def zustimmen(browser, token, entscheidung="erlauben"):
    r = browser.get(f"/konto/mcp/{token}")
    assert r.status_code == 200 and "Erlauben" in r.text and "Klasse 5c" in r.text
    assert "form-action 'self' https://claude.ai" in r.headers["content-security-policy"]
    r = browser.post("/konto/mcp", data={"anfrage": token, "entscheidung": entscheidung,
                                         "csrf": browser.cookies["hp_csrf"]},
                     follow_redirects=False)
    assert r.status_code == 303
    return parse_qs(urlparse(r.headers["location"]).query), r.headers["location"]


def verbinden(c, browser, post):
    anmelden(browser, post)
    client_id = registrieren(c).json()["client_id"]
    werte, ort = zustimmen(browser, anfrage_starten(c, client_id))
    assert ort.startswith(RUECK + "?") and werte["state"] == ["zustand-1"]
    r = c.post("/token", data={"grant_type": "authorization_code", "code": werte["code"][0],
                               "redirect_uri": RUECK, "client_id": client_id,
                               "code_verifier": VERIFIER})
    assert r.status_code == 200, r.text
    return client_id, r.json()


def rpc(c, token, methode, params=None):
    return c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": methode,
                                "params": params or {}},
                  headers={"Authorization": f"Bearer {token}",
                           "Accept": "application/json, text/event-stream"})


# ------------------------------------------------------------- OAuth flow

def test_metadaten_und_ohne_token_401(dienst):
    r = dienst.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 200
    assert r.json()["authorization_servers"] == ["https://www.heftpilot.de"]
    r = dienst.get("/.well-known/oauth-authorization-server")
    assert r.json()["authorization_endpoint"] == "https://www.heftpilot.de/authorize"
    r = rpc(dienst, "falsch", "tools/list")
    assert r.status_code == 401
    assert "resource_metadata" in r.headers["www-authenticate"]


def test_verbinden_werkzeuge_erneuern_trennen(dienst, app_mit_konto, post):
    browser = neuer_browser()
    client_id, tok = verbinden(dienst, browser, post)
    assert tok["token_type"].lower() == "bearer" and tok["expires_in"] == 3600

    r = rpc(dienst, tok["access_token"], "tools/list")
    assert r.status_code == 200, r.text
    namen = {t["name"] for t in r.json()["result"]["tools"]}
    assert namen == {"klassen", "eintraege", "eintrag_lesen", "anleitung", "pruefen",
                     "scans", "scan_ansehen", "scan_zuordnen", "heftstelle", "weiter_scannen",
                     "upload_link", "entwurf_speichern", "entwuerfe", "versionen",
                     "nicht_abschreiben", "zusammenfassen", "dopplungen", "heft_pruefen",
                     "stundenplan",
                     "stundenplan_setzen", "stunde_hinzufuegen", "stunde_aendern",
                     "stunde_entfernen", "aenderungen", "aenderung_setzen",
                     "aenderung_entfernen", "einladen", "abgleich", "videos",
                     "videokanaele_setzen", "medien", "medien_suchen", "medium_holen",
                     "hervorhebungen", "hervorhebung_setzen", "hervorhebung_ziele_entfernen",
                     "hervorhebung_entfernen"}
    r = rpc(dienst, tok["access_token"], "tools/call", {"name": "klassen", "arguments": {}})
    assert KLASSE in r.text

    # refresh token rotates: the old one works once
    r = dienst.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                    "refresh_token": tok["refresh_token"]})
    assert r.status_code == 200, r.text
    neu = r.json()
    r = dienst.post("/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                    "refresh_token": tok["refresh_token"]})
    assert r.status_code == 400

    # the account page lists the connection; removing it ends every token
    r = browser.get("/konto/")
    assert "https://www.heftpilot.de/mcp" in r.text and "Claude" in r.text
    v = app_mit_konto.scalar(select(Verbindung))
    r = browser.post("/konto/mcp/trennen", data={"verbindung": str(v.id),
                                                "csrf": browser.cookies["hp_csrf"]},
                     follow_redirects=False)
    assert r.status_code == 303
    assert rpc(dienst, neu["access_token"], "tools/list").status_code == 401


def test_anmelden_fuehrt_zur_zustimmung_zurueck(dienst, post):
    browser = neuer_browser()
    token = anfrage_starten(dienst, registrieren(dienst).json()["client_id"])
    r = browser.get(f"/konto/mcp/{token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/konto/anmelden"
    link = link_holen(browser, post)
    # the mails say that this sign-in is for connecting an AI program
    assert "Du verbindest gerade ein KI-Programm mit Heftpilot" in post[-1][1]
    browser.get(f"/konto/link/{link}")
    r = browser.post("/konto/link", data={"token": link, "csrf": browser.cookies["hp_csrf"]},
                     follow_redirects=False)
    assert r.headers["location"] == f"/konto/mcp/{token}"
    assert "im Zuge der Verbindung eines KI-Programms" in post[-1][1]
    werte, _ = zustimmen(browser, token)
    assert "code" in werte
    betreff, text, _ = post[-1]
    assert betreff == "Heftpilot: KI-Programm verbunden"
    assert "„Claude“ ist jetzt mit deinem Heftpilot-Konto verbunden" in text
    assert "Rückleitung an claude.ai" in text and "trennen" in text


def test_ablehnen_und_nicht_moderator(dienst, app_mit_konto, post):
    browser = neuer_browser()
    anmelden(browser, post)
    client_id = registrieren(dienst).json()["client_id"]
    werte, _ = zustimmen(browser, anfrage_starten(dienst, client_id), "ablehnen")
    assert werte["error"] == ["access_denied"] and "code" not in werte

    konten.moderator(app_mit_konto, MAIL, KLASSE, ja=False)
    r = browser.get(f"/konto/mcp/{anfrage_starten(dienst, client_id)}")
    assert r.status_code == 403 and "Nur für Moderatoren" in r.text


def test_mcp_nur_fuer_erlaubte(dienst, app_mit_konto, post, monkeypatch):
    # test phase: only the operator connects an AI program (HEFTPILOT_MCP_NUR)
    browser = neuer_browser()
    client_id, tok = verbinden(dienst, browser, post)
    assert rpc(dienst, tok["access_token"], "tools/list").status_code == 200
    monkeypatch.setenv("HEFTPILOT_MCP_NUR", "betreiber@example.org")
    # an existing connection stops working, a new one cannot be made
    assert rpc(dienst, tok["access_token"], "tools/list").status_code == 401
    r = browser.get(f"/konto/mcp/{anfrage_starten(dienst, client_id)}")
    assert r.status_code == 403 and "nur der Betreiber" in r.text
    assert "https://www.heftpilot.de/mcp" not in browser.get("/konto/").text
    # the operator's own address (any case) is allowed
    monkeypatch.setenv("HEFTPILOT_MCP_NUR", f"betreiber@example.org, {MAIL.upper()}")
    assert rpc(dienst, tok["access_token"], "tools/list").status_code == 200


def test_registrierung_nur_https_oder_localhost(dienst, app_mit_konto):
    r = registrieren(dienst, redirect_uris=["http://angreifer.example/rueck"])
    assert r.status_code == 400
    assert registrieren(dienst, redirect_uris=["http://localhost:33418/callback"]).status_code \
        == 201
    assert app_mit_konto.scalar(select(OAuthClient)) is not None


# ----------------------------------------------------------------- tools

def test_klassen_und_eintraege(dienst, app_mit_konto):
    s, pid = app_mit_konto, person_id(app_mit_konto)
    (k,) = mcp_dienst.klassen_liste(s, pid)
    assert k["klasse"] == KLASSE and k["ordner_im_repo"] == "2026-27/5/5c"
    # mathe only in the timetable of klasse.md: listed without entries
    assert {f["fach"]: f["eintraege"] > 0 for f in k["faecher"]} == {
        "englisch": True, "geographie": True, "mathe": False}
    liste = mcp_dienst.eintraege_liste(s, pid, KLASSE, "geographie")
    assert [e["pfad"] for e in liste] == ["geographie/2026-10-02-luftbilder.md"]
    text = mcp_dienst.eintrag_text(s, pid, KLASSE, "geographie/2026-10-02-luftbilder.md")
    assert text.startswith("---\nfach: geographie") and "## Karten" in text
    with pytest.raises(ToolError):
        mcp_dienst.eintraege_liste(s, pid, "gap-2026-27-5a")     # reads it, no moderator
    with pytest.raises(ToolError):
        mcp_dienst.eintrag_text(s, pid, KLASSE, "geographie/gibt-es-nicht.md")


def test_pruefen(dienst, app_mit_konto, inhalte):
    s, pid = app_mit_konto, person_id(app_mit_konto)
    e = mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "geographie/2026-10-09-himmel.md",
                                EINTRAG)
    assert e["ok"] and e["neu"] and e["karten"] == 1 and e["fehler"] == []
    assert "id:" in e["text_mit_ids"]                          # bauen.py would add it
    assert any("ohne id:" in h and "text_mit_ids enthält sie" in h for h in e["hinweise"])
    zweimal = EINTRAG.replace("## Karten\n", "## Karten\n\n- F: Wo geht die Sonne auf?\n"
                              "  A: Im Osten.\n", 1)
    e = mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "geographie/2026-10-09-himmel.md",
                                zweimal)
    assert not e["ok"] and any("Frage doppelt" in f for f in e["fehler"])
    assert "id: wo-geht-die-sonne-auf-2" in e["text_mit_ids"]
    kaputt = EINTRAG.replace("titel: Himmelsrichtungen\n", "").replace("A: Im Osten.", "")
    e = mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "geographie/2026-10-09-himmel.md",
                                kaputt)
    assert not e["ok"] and any("titel" in f for f in e["fehler"])
    e = mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "englisch/2026-10-09-himmel.md",
                                EINTRAG)
    assert any("Ordner englisch" in f for f in e["fehler"])
    with pytest.raises(ToolError):
        mcp_dienst.pruefen_text(s, pid, inhalte, KLASSE, "../klasse.md", EINTRAG)
    assert not list((inhalte / "2026-27" / "5" / "5c" / "geographie").glob("*himmel*"))


def test_anleitung_aus_dem_repo(inhalte):
    (inhalte / "MITMACHEN.md").write_text("# Mitmachen\n\nRegeln.\n", encoding="utf-8")
    text = mcp_dienst.anleitung_text(inhalte)
    assert "===== MITMACHEN.md =====" in text and "pruefen" in text


def test_konto_loeschen_nimmt_verbindungen_mit(dienst, app_mit_konto, post):
    browser = neuer_browser()
    _, tok = verbinden(dienst, browser, post)
    konten.loeschen(app_mit_konto, MAIL)
    assert app_mit_konto.scalar(select(Verbindung)) is None
    assert rpc(dienst, tok["access_token"], "tools/list").status_code == 401


def test_moderator_nur_fuer_leser(app_mit_konto):
    with pytest.raises(konten.KontoFehler, match="liest"):
        konten.moderator(app_mit_konto, MAIL, "gap-2026-27-5a")
    assert re.search("Moderator", konten.ROLLENNAMEN["moderator"])


def test_betreiber_sichtbar(dienst, post, monkeypatch):
    """Whoever connects sees who runs the installation – consent page, page
    footer and the MCP server itself."""
    monkeypatch.setenv("HEFTPILOT_BETREIBER", "Beispiel GmbH, Erika Muster")
    browser = neuer_browser()
    anmelden(browser, post)
    token = anfrage_starten(dienst, registrieren(dienst).json()["client_id"])
    r = browser.get(f"/konto/mcp/{token}")
    assert "betreibt\n    Beispiel GmbH, Erika Muster" in r.text
    assert 'href="https://www.heftpilot.de/impressum.html"' in r.text
    assert "Betrieben von Beispiel GmbH, Erika Muster." in browser.get("/konto/").text
    m = mcp_dienst.server_bauen()
    assert m.title == "Heftpilot (Beispiel GmbH, Erika Muster)"
    assert "betreibt Beispiel GmbH, Erika Muster" in m.instructions
    monkeypatch.delenv("HEFTPILOT_BETREIBER")
    r = browser.get(f"/konto/mcp/{token}")
    assert "der Betreiber laut Impressum" in r.text


def test_stundenplan_ueber_mcp(app_mit_konto):
    """The AI enters the timetable (e.g. from a photo) like the grid."""
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    from sqlalchemy import select

    from heftpilot_server.models import Klasse, Person
    pid = s.scalar(select(Person.id).where(Person.email == MAIL))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"
    s.commit()
    erg = mcp_dienst.stundenplan_setzen_text(s, pid, KLASSE, [
        {"tag": "Mo", "stunde": 1, "fach": "Englisch"},
        {"tag": "montag", "stunde": "2", "fach": "M"},
        {"tag": "Fr", "stunde": 6, "fach": "Erdkunde"}])
    assert erg["gespeichert"] is True and erg["pruefen"].endswith("#stundenplan")
    assert {(x["tag"], x["stunde"], x["fach"]) for x in erg["stunden"]} == {
        ("Mo", 1, "Englisch"), ("Mo", 2, "Mathe"), ("Fr", 6, "Geographie")}
    # Mo 1 Englisch was in klasse.md already, Di 1 Mathe is gone now
    assert erg["unterschiede"]["neu"][0] == {"tag": "Mo", "stunde": 2, "fach": "Mathe"}
    assert erg["unterschiede"]["entfernt"] == [{"tag": "Di", "stunde": 1, "fach": "Mathe"}]
    assert mcp_dienst.stundenplan_lesen(s, pid, KLASSE)["stunden"] == erg["stunden"]
    from mcp.server.mcpserver.exceptions import ToolError
    for falsch in ([{"tag": "Sa", "stunde": 1, "fach": "Englisch"}],
                   [{"tag": "Mo", "stunde": 1, "fach": "Zauberei"}]):
        with pytest.raises(ToolError, match="nicht gespeichert"):
            mcp_dienst.stundenplan_setzen_text(s, pid, KLASSE, falsch)
    assert len(mcp_dienst.stundenplan_lesen(s, pid, KLASSE)["stunden"]) == 3


def test_stundenplan_ohne_lernstoff_und_gruppen(app_mit_konto):
    """Untis plans: lessons without a notebook and parallel groups – all
    errors at once with suggestions, then taken over as text on request."""
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    from sqlalchemy import select

    from heftpilot_server import heftdienst
    from heftpilot_server.models import Klasse, Person
    pid = s.scalar(select(Person.id).where(Person.email == MAIL))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle, k.stundenplan = "db", None
    s.commit()
    from mcp.server.mcpserver.exceptions import ToolError
    plan = [{"tag": "Mo", "stunde": 1, "fach": "Englich"},
            {"tag": "Mo", "stunde": 2, "fach": "K"}, {"tag": "Mo", "stunde": 2, "fach": "Ev"},
            {"tag": "Mo", "stunde": 2, "fach": "Eth"}, {"tag": "Di", "stunde": 1, "fach": "Sm/Sw"},
            {"tag": "Di", "stunde": 2, "fach": "M"}]
    with pytest.raises(ToolError) as f:
        mcp_dienst.stundenplan_setzen_text(s, pid, KLASSE, plan)
    text = str(f.value)
    assert "„Englich“ ist kein Fach mit Heft – gemeint: Englisch?" in text
    assert all(f"„{x}“ ist kein Fach" in text for x in ("K", "Ev", "Eth", "Sm", "Sw"))
    assert "ohne_lernstoff=true" in text and _k_leer(s)
    # dry run: the differences, nothing saved
    plan[0]["fach"] = "Englisch"
    erg = mcp_dienst.stundenplan_setzen_text(s, pid, KLASSE, plan, ohne_lernstoff=True,
                                             trockenlauf=True)
    assert erg["gespeichert"] is False and erg["ohne_lernstoff"] == ["Eth", "Ev", "K", "Sm", "Sw"]
    assert {(x["tag"], x["stunde"], x["fach"]) for x in erg["unterschiede"]["neu"]} == {
        ("Mo", 1, "Englisch"), ("Mo", 2, "K / Ev / Eth"), ("Di", 1, "Sm / Sw"),
        ("Di", 2, "Mathe")}
    assert _k_leer(s)
    erg = mcp_dienst.stundenplan_setzen_text(s, pid, KLASSE, plan, ohne_lernstoff=True)
    assert erg["gespeichert"] is True
    mo2 = [(x["fach"], x["lernstoff"]) for x in erg["stunden"] if (x["tag"], x["stunde"]) ==
           ("Mo", 2)]
    assert mo2 == [("K", False), ("Ev", False), ("Eth", False)]
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert heftdienst.stunden(s, k) == {0: {"englisch"}, 1: {"mathe"}}

    # single lessons: add a group, change one lesson, remove
    erg = mcp_dienst.stunde_hinzufuegen_text(s, pid, KLASSE, [
        {"tag": "Mo", "stunde": 1, "fach": "Lernzeit"}], ohne_lernstoff=True)
    assert erg["unterschiede"]["geaendert"] == [
        {"tag": "Mo", "stunde": 1, "vorher": "Englisch", "nachher": "Englisch / Lernzeit"}]
    erg = mcp_dienst.stunde_aendern_text(s, pid, KLASSE, [
        {"tag": "Di", "stunde": 2, "fach": "Geo"}, {"tag": "Mi", "stunde": 3, "fach": "D"}])
    assert erg["unterschiede"] == {
        "neu": [{"tag": "Mi", "stunde": 3, "fach": "Deutsch"}],
        "geaendert": [{"tag": "Di", "stunde": 2, "vorher": "Mathe", "nachher": "Geographie"}],
        "entfernt": []}
    # removing something that is not there changes nothing
    with pytest.raises(ToolError, match="„Mathe“ steht dort nicht"):
        mcp_dienst.stunde_entfernen_text(s, pid, KLASSE, [
            {"tag": "Mo", "stunde": 2}, {"tag": "Di", "stunde": 2, "fach": "Mathe"}])
    assert len(mcp_dienst.stundenplan_lesen(s, pid, KLASSE)["stunden"]) == 9
    erg = mcp_dienst.stunde_entfernen_text(s, pid, KLASSE, [
        {"tag": "Mo", "stunde": 2}, {"tag": "Mo", "stunde": 1, "fach": "Lernzeit"}])
    assert erg["unterschiede"]["entfernt"] == [{"tag": "Mo", "stunde": 2,
                                                "fach": "K / Ev / Eth"}]
    assert [x["fach"] for x in erg["stunden"] if x["tag"] == "Mo"] == ["Englisch"]
    # nothing to change: nothing saved, said so
    erg = mcp_dienst.stunde_aendern_text(s, pid, KLASSE, [{"tag": "Mo", "stunde": 1,
                                                           "fach": "Englisch"}])
    assert erg["gespeichert"] is False and erg["hinweis"] == "Keine Änderung."
    # klassen: subjects of the timetable even without entries
    faecher = {f["fach"]: f["eintraege"] for f in mcp_dienst.klassen_liste(s, pid)[0]["faecher"]}
    assert faecher["deutsch"] == 0 and "mathe" not in faecher


def _k_leer(s):
    from sqlalchemy import select

    from heftpilot_server.models import Klasse
    return not s.scalar(select(Klasse).where(Klasse.ordner == KLASSE)).stundenplan


def test_einladen_ueber_mcp(app_mit_konto, post):
    """A list of invitations: each on its own, a bad one does not stop the
    others; the mails go out with a link."""
    from sqlalchemy import select

    from heftpilot_server.models import Einladung, Person
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    pid = s.scalar(select(Person.id).where(Person.email == MAIL))
    erg = mcp_dienst.einladen_liste(s, pid, KLASSE, [
        {"mail": "a@example.org", "name": "Familie A"},
        {"mail": "kaputt", "name": "Falsch"},
        {"mail": "s@example.org", "name": "Schüler", "rolle": "schueler"},
        {"mail": "s16@example.org", "name": "Schülerin", "rolle": "schueler", "ab16": True},
        {"mail": "l@example.org", "name": "Herr L", "rolle": "lehrkraft",
         "faecher": ["Englisch"], "klassenleitung": True}])
    assert erg["eingeladen"] == 3
    assert [x["ok"] for x in erg["ergebnis"]] == [True, False, False, True, True]
    assert "ab 16" in erg["ergebnis"][2]["fehler"]
    lk = s.scalar(select(Einladung).where(Einladung.email == "l@example.org"))
    assert lk.faecher == ["englisch"] and lk.klassenleitung
    an_a = [x for x in post if x[2] == "a@example.org"]
    assert an_a and "/konto/einladung/" in an_a[-1][1] and "Familie A" in an_a[-1][1]
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError):
        mcp_dienst.einladen_liste(s, pid, KLASSE, [])
    # the contact list compared: member, invited, missing, invalid, not on it
    konten.anlegen(s, "weg@example.org", "Weggezogen", KLASSE)
    s.commit()
    vorher = len(post)
    a = mcp_dienst.abgleich_liste(s, pid, KLASSE, [MAIL.upper(), "a@example.org",
                                                   "neu@example.org", "kein-mail"])
    assert [x["mail"] for x in a["mitglied"]] == [MAIL]
    assert [x["mail"] for x in a["eingeladen"]] == ["a@example.org"]
    assert a["fehlt"] == ["neu@example.org"] and a["ungueltig"] == ["kein-mail"]
    assert [x["mail"] for x in a["nicht_auf_liste"]] == ["weg@example.org"]
    assert len(post) == vorher                                  # nothing sent


def test_entwurf_ueber_mcp_sagt_ki():
    """A draft saved by an AI program carries ki: <program> in its header;
    one the AI marked itself stays as it is."""
    md = "---\nfach: biologie\nart: eintrag\ntitel: Zellen\n---\n\n# Zellen\n"
    neu = mcp_dienst.mit_ki(md, "Claude")
    assert neu.startswith("---\nfach: biologie\nart: eintrag\ntitel: Zellen\nki: Claude\n---\n")
    assert neu.endswith("\n\n# Zellen\n")
    assert mcp_dienst.mit_ki(neu, "Anderes") == neu
    assert "ki: KI-Programm\n" in mcp_dienst.mit_ki(md, None)
    assert mcp_dienst.mit_ki("ohne Kopf", "Claude") == "ohne Kopf"
