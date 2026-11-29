"""„Meine Daten“ (Art. 15/20): a ZIP with the person's own data and photos –
no password hash, no tokens, no mail addresses of others; only with a full
session."""
import io
import json
import zipfile

from heftpilot_server import konten

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, foto, hochladen  # noqa: F401

ANDERE = "eingeladen@example.org"


def test_meine_daten(app_mit_konto, post, archiv, monkeypatch):
    monkeypatch.setenv("HEFTPILOT_APP_ZUGANG", "true")
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert hochladen(c, [("a.jpg", foto())]).status_code == 200
    # an invitation: the address of the other person must not be in my data
    c.post("/konto/mitglieder/einladen", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                               "mail": ANDERE, "name": "Andere",
                                               "rolle": "eltern"})
    # an app access with password
    r = c.post("/konto/app/erzeugen", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                            "benutzer": "biber-46"})
    assert r.status_code == 200, " ".join(r.text.split())[-800:]
    assert "Meine Daten herunterladen" in c.get("/konto/").text
    r = c.get("/konto/meine-daten.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    namen = z.namelist()
    assert "LIESMICH.txt" in namen and "daten.json" in namen
    # the contact comes from the settings, never a fixed address in the code
    liesmich = z.read("LIESMICH.txt").decode()
    assert "Fragen: " in liesmich and "{kontakt}" not in liesmich
    assert any(n.startswith("fotos/") for n in namen)
    d = json.loads(z.read("daten.json"))
    assert d["konto"]["mail"] == MAIL and {"klasse": KLASSE, "rolle": "moderator"} in d["rollen"]
    assert len(d["fotos"]) == 1 and d["fotos"][0]["datei"] in namen
    assert d["app_zugang"] and d["app_zugang"][0]["benutzer"]      # user, no password
    roh = z.read("daten.json").decode()
    assert ANDERE not in roh                         # no addresses of others
    assert "argon2" not in roh and "token" not in roh.lower()
    assert any(e["aktion"] == "scan_hochgeladen" for e in d["protokoll"])


def test_nur_mit_voller_anmeldung(app_mit_konto):
    assert neuer_browser().get("/konto/meine-daten.zip",
                               follow_redirects=False).status_code in (303, 401, 403)
