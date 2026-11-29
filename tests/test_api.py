import pytest
from fastapi.testclient import TestClient

from heftpilot_server import api
from heftpilot_server.db import sitzung_api
from heftpilot_server.importer import importieren

KOPF = {"X-Heftpilot-Klasse": "gap-2026-27-5c"}
BASIS = "/v1/klassen/gap-2026-27-5c"


@pytest.fixture
def client(s, inhalte, monkeypatch):
    importieren(s, inhalte)
    monkeypatch.setenv("HEFTPILOT_NGINX_KOPF", "true")
    api.app.dependency_overrides[sitzung_api] = lambda: s
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def test_healthcheck_mit_datenbank(client):
    """The server answers and reaches its database (was /v1/gesund until
    11.11.2026, without the database)."""
    assert client.get("/v1/healthcheck").json() == {"ok": True, "datenbank": True}
    assert client.get("/v1/gesund").status_code == 404

    class Weg:
        def execute(self, *_):
            raise RuntimeError("Datenbank weg")
    api.app.dependency_overrides[sitzung_api] = lambda: Weg()
    r = client.get("/v1/healthcheck")
    assert r.status_code == 503 and r.json() == {"ok": False, "datenbank": False}


def test_ohne_nginx_kopf_kein_zugang(client):
    assert client.get(BASIS).status_code == 403
    assert client.get(BASIS, headers={"X-Heftpilot-Klasse": "andere"}).status_code == 403


def test_klasse_und_faecher(client):
    k = client.get(BASIS, headers=KOPF).json()
    assert k["schule"] == "gap" and k["name"] == "5c"
    f = client.get(f"{BASIS}/faecher", headers=KOPF).json()
    assert [x["id"] for x in f] == ["englisch", "geographie"]


def test_dokument_mit_karten(client):
    liste = client.get(f"{BASIS}/dokumente?fach=geographie", headers=KOPF).json()
    assert len(liste) == 1
    d = client.get(f"{BASIS}/dokumente/{liste[0]['id']}", headers=KOPF).json()
    assert d["titel"] == "Luftbilder" and len(d["karten"]) == 3
    assert d["karten"][1]["medien"][0]["quelle"] == "Wikimedia Commons, CC0"
    assert d["arbeitsblaetter"][0]["pfad"] == "5/geographie/blatt.pdf"


def test_unbekannte_klasse(client):
    r = client.get("/v1/klassen/xyz-2026-27-5a", headers={"X-Heftpilot-Klasse": "xyz-2026-27-5a"})
    assert r.status_code == 404
