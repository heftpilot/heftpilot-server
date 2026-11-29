"""Deletion list: what was deleted since the last dump is deleted again
after a database backup is played back (loeschliste.py)."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from heftpilot_server import app_zugang, cli, konten, loeschliste, mitglieder
from heftpilot_server.models import AppZugang, Klasse, Person, Rollenzuweisung

from test_konto import KLASSE, MAIL, app_mit_konto, post  # noqa: F401


@pytest.fixture
def liste(monkeypatch, tmp_path):
    datei = tmp_path / "loeschliste.txt"
    monkeypatch.setenv("HEFTPILOT_LOESCHLISTE", str(datei))
    return datei


def _zeilen(datei):
    return [json.loads(z) for z in datei.read_text().splitlines()] if datei.exists() else []


def test_geschrieben_erst_nach_commit(app_mit_konto, liste):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    konten.anlegen(s, "zweite@example.org", "Zweite", KLASSE)
    andere = s.scalar(select(Person).where(Person.email == "zweite@example.org"))
    s.commit()
    mitglieder.rollen_nehmen(s, andere, k)
    s.rollback()                                   # not deleted: nothing noted
    assert _zeilen(liste) == []
    mitglieder.rollen_nehmen(s, andere, k)
    s.commit()
    arten = [(z["art"], z["id"]) for z in _zeilen(liste)]
    # the class was the only one: the account goes as well
    assert ("mitglied", str(andere.id)) in arten and ("person", str(andere.id)) in arten
    assert _zeilen(liste)[0]["gruppe"] == str(k.gruppe_id)
    assert "zweite@example.org" not in liste.read_text()      # only ids


def test_anwenden_nach_einspielen(app_mit_konto, liste, monkeypatch, capsys):
    """Simulated restore: the rows are back (as from the dump), the list
    deletes them again – only what was deleted after the dump."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    ich = s.scalar(select(Person).where(Person.email == MAIL))
    z, _ = app_zugang.erzeugen(s, ich.id, k, "falke-37")
    s.commit()
    zid = z.id
    dump = datetime.now(timezone.utc) - timedelta(minutes=5)
    alt = {"zeit": (dump - timedelta(days=1)).isoformat(), "art": "person", "id": str(ich.id)}
    neu = {"zeit": (dump + timedelta(minutes=1)).isoformat(), "art": "app_zugang",
           "id": str(zid)}
    liste.write_text(json.dumps(alt) + "\n" + json.dumps(neu) + "\nkaputt\n")
    from contextlib import nullcontext
    monkeypatch.setattr(cli, "sitzung", lambda: nullcontext(s))
    cli.main(["loeschliste", "anwenden", "--seit", dump.isoformat()])
    aus = capsys.readouterr().out
    assert "1 Löschung(en)" in aus and "app_zugang" in aus
    assert s.get(AppZugang, zid) is None
    # the entry from before the dump is not replayed: the account stays
    assert s.get(Person, ich.id) is not None
    # replaying writes nothing new; a second run finds nothing
    assert len(liste.read_text().splitlines()) == 3
    cli.main(["loeschliste", "anwenden", "--seit", dump.isoformat()])
    assert "nichts nachzuholen" in capsys.readouterr().out


def test_aufraeumen_nach_40_tagen(liste):
    jetzt = datetime.now(timezone.utc)
    alt = {"zeit": (jetzt - timedelta(days=41)).isoformat(), "art": "person", "id": "x"}
    frisch = {"zeit": (jetzt - timedelta(days=2)).isoformat(), "art": "person", "id": "y"}
    liste.write_text(json.dumps(alt) + "\n" + json.dumps(frisch) + "\n")
    assert loeschliste.aufraeumen(jetzt) == 1
    assert [z["id"] for z in _zeilen(liste)] == ["y"]
    assert loeschliste.aufraeumen(jetzt) == 0


def test_ohne_einstellung_nichts_gemerkt(app_mit_konto, monkeypatch):
    monkeypatch.delenv("HEFTPILOT_LOESCHLISTE", raising=False)
    s = app_mit_konto
    p = s.scalar(select(Person).where(Person.email == MAIL))
    konten.konto_entfernen(s, p)
    assert "loeschliste" not in s.info
    s.commit()
    assert s.scalar(select(Rollenzuweisung).where(Rollenzuweisung.person_id == p.id)) is None
