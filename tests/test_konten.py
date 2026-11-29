import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from heftpilot_server import cli, konten
from heftpilot_server.importer import importieren
from heftpilot_server.models import (Anmeldelink, Benachrichtigung, BrowserSitzung, Ereignis,
                                     Klasse, Person, Rollenzuweisung)

KLASSE = "gap-2026-27-5c"
MAIL = "elternteil@example.org"


@pytest.fixture
def s_mit_klasse(s, inhalte):
    importieren(s, inhalte)
    return s


def _anzahl(s, tabelle):
    return s.scalar(select(func.count()).select_from(tabelle))


def test_anlegen_mit_klasse_und_einstellung(s_mit_klasse):
    s = s_mit_klasse
    p, neu = konten.anlegen(s, "  Elternteil@Example.ORG ", "Elternteil", KLASSE)
    assert neu and p.email == MAIL                  # normalised
    assert s.get(Benachrichtigung, p.id).neue_inhalte is True
    (r,) = s.scalars(select(Rollenzuweisung).where(Rollenzuweisung.person_id == p.id))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert r.rolle == "eltern" and r.gruppe_id == k.gruppe_id and k.gruppe.kennung == KLASSE


def test_zweimal_anlegen_ist_unschaedlich(s_mit_klasse):
    s = s_mit_klasse
    konten.anlegen(s, MAIL, "Elternteil", KLASSE)
    p, neu = konten.anlegen(s, MAIL, "Elternteil", KLASSE)
    assert not neu
    assert _anzahl(s, Person) == 1 and _anzahl(s, Rollenzuweisung) == 1


def test_fehler_bei_adresse_und_klasse(s_mit_klasse):
    with pytest.raises(konten.KontoFehler, match="keine gültige Mailadresse"):
        konten.anlegen(s_mit_klasse, "keine-adresse", "X", KLASSE)
    with pytest.raises(konten.KontoFehler, match="nicht in der Datenbank"):
        konten.anlegen(s_mit_klasse, MAIL, "X", "xyz-2026-27-9z")
    with pytest.raises(konten.KontoFehler, match="Name fehlt"):
        konten.anlegen(s_mit_klasse, MAIL, "  ", KLASSE)


def test_loeschen_entfernt_alles_und_audit_ohne_adresse(s_mit_klasse):
    s = s_mit_klasse
    p, _ = konten.anlegen(s, MAIL, "Elternteil", KLASSE)
    morgen = datetime.now(timezone.utc) + timedelta(days=1)
    s.add(BrowserSitzung(person_id=p.id, token_sha256="a" * 64, gueltig_bis=morgen))
    s.add(Anmeldelink(person_id=p.id, token_sha256="b" * 64, bindung_sha256="c" * 64,
                      gueltig_bis=morgen))
    s.commit()
    # entries about the person by others: named moderator, as actor
    s.add(Ereignis(person_id=uuid.uuid4(), aktion="moderator_ernannt", objekt="klassengruppe",
                   daten={"person": str(p.id)}))
    s.add(Ereignis(person_id=p.id, aktion="entwurf_gespeichert", objekt="entwurf"))
    s.commit()
    pid = konten.loeschen(s, MAIL)
    for tabelle in (Person, Rollenzuweisung, BrowserSitzung, Anmeldelink, Benachrichtigung):
        assert _anzahl(s, tabelle) == 0, tabelle.__name__
    ereignisse = s.scalars(select(Ereignis).order_by(Ereignis.id)).all()
    assert ereignisse[-1].aktion == "konto_geloescht" and ereignisse[-1].objekt_id is None
    # what happened stays, who did it is gone (Löschkonzept)
    assert {"konto_angelegt", "moderator_ernannt", "entwurf_gespeichert"} <= \
        {e.aktion for e in ereignisse}
    assert all(str(pid) not in f"{e.person_id} {e.objekt_id} {e.daten}" for e in ereignisse)
    assert all(MAIL not in str(e.daten) for e in ereignisse)
    with pytest.raises(konten.KontoFehler, match="kein Konto"):
        konten.loeschen(s, MAIL)


def test_cli_anlegen_liste_loeschen(s_mit_klasse, monkeypatch, capsys):
    monkeypatch.setattr(cli, "sitzung", lambda: s_mit_klasse)
    cli.main(["eltern", "anlegen", "--mail", MAIL, "--name", "Elternteil",
              "--klasse", KLASSE])
    assert "Angelegt: Elternteil <elternteil@example.org>" in capsys.readouterr().out
    cli.main(["eltern", "liste"])
    out = capsys.readouterr().out
    assert KLASSE in out and "zuletzt angemeldet: nie" in out
    cli.main(["eltern", "loeschen", "--mail", MAIL])          # without --ja: only shows
    assert "Würde löschen" in capsys.readouterr().out
    assert _anzahl(s_mit_klasse, Person) == 1
    cli.main(["eltern", "loeschen", "--mail", MAIL, "--ja"])
    assert "Gelöscht" in capsys.readouterr().out
    assert _anzahl(s_mit_klasse, Person) == 0
