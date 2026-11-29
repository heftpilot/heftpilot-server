import json
import zipfile
from datetime import date

import pytest
from sqlalchemy import select

import heftpilot_format as fmt
from heftpilot_server import cli, konten
from heftpilot_server.models import Arbeitsblatt, Klasse, Medium
from heftpilot_server.pakete import bauen

from test_konto import KLASSE, anmelden, app_mit_konto, neuer_browser, post  # noqa: F401
from test_lesen import BASIS, KOPF, client  # noqa: F401

SCHUELER = "schueler@example.org"


@pytest.mark.parametrize("recht,zugang,erlaubt", [
    ("selbst", "klasse", True), ("frei", "klasse", True), ("lehrkraft", "klasse", True),
    ("privat", "familie", True), ("privat", "klasse", False), ("verlag", "familie", False),
])
def test_arbeitsblatt_erlaubt(recht, zugang, erlaubt):
    assert fmt.arbeitsblatt_erlaubt(recht, zugang) is erlaubt


def _privat_in_klassenzugang(s):
    """The worksheet of the fixture as 'privat' in a class without family
    access – the format would refuse that, the server must hide it anyway."""
    a = s.scalar(select(Arbeitsblatt))
    a.recht = "privat"
    s.scalar(select(Klasse).where(Klasse.ordner == KLASSE)).zugang = "klasse"
    s.commit()
    return a


def test_leseseite_zeigt_recht_und_herunterladen(client):
    r = client.get(f"{BASIS}/geographie/2026-10-02-luftbilder", headers=KOPF)
    assert "selbst erstellt · Quelle: selbst erstellt" in r.text
    assert "?herunterladen=1" in r.text and "Herunterladen" in r.text


def test_gesperrtes_blatt_nicht_auf_der_leseseite_und_nicht_direkt(client, s):
    a = _privat_in_klassenzugang(s)
    r = client.get(f"{BASIS}/geographie/2026-10-02-luftbilder", headers=KOPF)
    assert "Arbeitsblätter" not in r.text and str(a.medium_id) not in r.text
    assert client.get(f"{BASIS}/datei/{a.medium_id}", headers=KOPF,
                      follow_redirects=False).status_code == 404


def test_privat_in_familienklasse_bleibt_sichtbar(client, s):
    a = s.scalar(select(Arbeitsblatt))
    a.recht = "privat"
    s.commit()                                   # fixture class: zugang familie
    r = client.get(f"{BASIS}/geographie/2026-10-02-luftbilder", headers=KOPF)
    assert "nur für die eigene Familie" in r.text


def test_gesperrtes_blatt_nicht_im_app_paket(client, s, inhalte, tmp_path):
    ordner = bauen(s, KLASSE, inhalte, tmp_path / "vorher", date(2026, 10, 10))
    def blaetter(o):
        with zipfile.ZipFile(o / "pakete" / "geographie.zip") as z:
            return [b for n in z.namelist() if n.endswith(".json")
                    for b in json.loads(z.read(n)).get("arbeitsblaetter", [])]
    assert blaetter(ordner) and "5/geographie/blatt.pdf" in (ordner / "arbeitsblaetter.tsv").read_text()
    _privat_in_klassenzugang(s)
    ordner = bauen(s, KLASSE, inhalte, tmp_path / "nachher", date(2026, 10, 10))
    assert blaetter(ordner) == []
    assert (ordner / "arbeitsblaetter.tsv").read_text() == ""


def test_herunterladen_als_anhang(app_mit_konto, post, tmp_path):  # noqa: F811
    datei = tmp_path / "www" / KLASSE / "medien" / "5" / "geographie" / "blatt.pdf"
    datei.parent.mkdir(parents=True)
    datei.write_bytes(b"%PDF-1.4 blatt")
    blatt = app_mit_konto.scalar(select(Medium).where(Medium.ablage == "server"))
    c = neuer_browser()
    anmelden(c, post)
    offen = c.get(f"/konto/lesen/{KLASSE}/datei/{blatt.id}")
    assert "attachment" not in offen.headers.get("content-disposition", "")
    r = c.get(f"/konto/lesen/{KLASSE}/datei/{blatt.id}?herunterladen=1")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 blatt"
    assert 'attachment; filename="blatt.pdf"' in r.headers["content-disposition"]


# --------------------------------------------------------- pupils from 16

def test_schueler_ab_16_wie_eltern(app_mit_konto, post):  # noqa: F811
    s = app_mit_konto
    konten.anlegen(s, SCHUELER, "Schülerin", KLASSE, rolle="schueler")
    (e,) = [e for e in konten.liste(s) if e.mail == SCHUELER]
    assert e.klassen == [f"{KLASSE} (Schüler ab 16)"]
    c = neuer_browser()
    c.get("/konto/anmelden")
    c.post("/konto/anmelden", data={"mail": SCHUELER, "csrf": c.cookies["hp_csrf"]})
    token = post[-1][1].split("/konto/link/")[1].split()[0]
    c.get(f"/konto/link/{token}")
    c.post("/konto/link", data={"token": token, "csrf": c.cookies["hp_csrf"]})
    r = c.get(f"/konto/lesen/{KLASSE}/")
    assert r.status_code == 200 and "Schülerin" in r.text


def test_rolle_pro_klasse_eindeutig_und_nur_leser(app_mit_konto):  # noqa: F811
    s = app_mit_konto
    with pytest.raises(konten.KontoFehler, match="schon als Eltern"):
        konten.anlegen(s, "elternteil@example.org", "X", KLASSE, rolle="schueler")
    with pytest.raises(konten.KontoFehler, match="geht hier nicht"):
        konten.anlegen(s, SCHUELER, "X", KLASSE, rolle="moderator")


def test_cli_schueler_ab_16(app_mit_konto, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(cli, "sitzung", lambda: app_mit_konto)
    cli.main(["eltern", "anlegen", "--mail", SCHUELER, "--name", "Schülerin",
              "--klasse", KLASSE, "--schueler-ab-16"])
    assert f"Klasse {KLASSE} (Schüler ab 16)" in capsys.readouterr().out
    cli.main(["eltern", "liste"])
    assert "(Schüler ab 16)" in capsys.readouterr().out
