"""Running an instance (BETRIEB.md): class without repo, night run, check."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from heftpilot_server import betrieb, cli, rollen
from heftpilot_server.models import Ereignis, Klasse, Person

from test_konto import app_mit_konto, post  # noqa: F401


def test_aktiv_vor_dem_ausrollen(app_mit_konto, monkeypatch, capsys):
    """Before a deploy: quiet unless a person did something (or uploaded) in
    the last 15 minutes; only numbers, never a name or address."""
    s = app_mit_konto
    monkeypatch.setattr(cli, "sitzung", lambda: nullcontext(s))
    jetzt = datetime.now(timezone.utc)
    p = s.scalar(select(Person))
    # an old action, and a fresh one without a person (night run): quiet
    s.add(Ereignis(person_id=p.id, aktion="entwurf_gespeichert", objekt="x",
                   zeit=jetzt - timedelta(minutes=40)))
    s.add(Ereignis(person_id=None, aktion="nachtlauf", objekt="x", zeit=jetzt))
    s.commit()
    zeilen, ruhig = betrieb.aktiv(s, jetzt)
    assert ruhig and zeilen[0] == "Letzte 15 Minuten: 0 Aktion(en) von Personen"
    cli.main(["aktiv"])
    assert "Ruhig – ausrollen geht." in capsys.readouterr().out
    # someone approves right now: not quiet, exit code 1
    s.add(Ereignis(person_id=p.id, aktion="entwurf_freigegeben", objekt="x", zeit=jetzt))
    s.commit()
    zeilen, ruhig = betrieb.aktiv(s, jetzt)
    assert not ruhig and "entwurf_freigegeben 1" in zeilen[0]
    with pytest.raises(SystemExit):
        cli.main(["aktiv"])
    aus = capsys.readouterr().out
    assert "Gerade aktiv" in aus and p.email not in aus and p.anzeigename not in aus


def test_klasse_neu_mit_moderator(app_mit_konto, monkeypatch, capsys):
    s = app_mit_konto
    monkeypatch.setattr(cli, "sitzung", lambda: nullcontext(s))
    cli.main(["klasse-neu", "--schule", "gym", "--schuljahr", "2026/27", "--jahrgang", "6",
              "--name", "6B", "--moderator", "mod@example.org", "--moderator-name", "Frau M"])
    assert "Klasse gym-2026-27-6b angelegt" in capsys.readouterr().out
    k = s.scalar(select(Klasse).where(Klasse.ordner == "gym-2026-27-6b"))
    assert k.quelle == "db" and k.schule.kuerzel == "gym" and k.gruppe is not None
    p = s.scalar(select(Person).where(Person.email == "mod@example.org"))
    assert p.anzeigename == "Frau M" and rollen.hat_rolle(s, p.id, k.id, "moderator")
    for falsch in (["--schuljahr", "2026/28"], ["--schule", "G Y"], ["--name", "x5"]):
        args = {"--schule": "gym", "--schuljahr": "2026/27", "--name": "7a"}
        args.update(dict(zip(falsch[::2], falsch[1::2])))
        with pytest.raises(SystemExit):
            cli.main(["klasse-neu", "--jahrgang", "7", *sum(args.items(), ())])
    with pytest.raises(SystemExit, match="gibt es schon"):
        cli.main(["klasse-neu", "--schule", "gym", "--schuljahr", "2026/27", "--jahrgang", "6",
                  "--name", "6b"])


def test_nachtlauf_und_pruefen(app_mit_konto, monkeypatch, tmp_path, capsys):
    s = app_mit_konto
    monkeypatch.setattr(cli, "sitzung", lambda: nullcontext(s))
    monkeypatch.setenv("HEFTPILOT_SCANS", str(tmp_path))
    zeilen, ok = betrieb.nachtlauf(lambda: nullcontext(s), mails=False)
    assert ok and [z.split(":")[0] for z in zeilen] == ["Fristen", "Kalender", "Heftcrew",
                                                        "Medien", "Freigabe"]
    assert s.scalar(select(Ereignis).where(Ereignis.aktion == "nachtlauf")).daten == {"ok": True}
    # a failing step does not stop the others and is reported
    from heftpilot_server import webuntis
    monkeypatch.setattr(webuntis, "alle_lesen", lambda s: 1 / 0)
    with pytest.raises(SystemExit):
        cli.main(["nachtlauf", "--ohne-mail"])
    aus = capsys.readouterr().out
    assert "Kalender: FEHLER ZeroDivisionError" in aus and "Heftcrew:" in aus
    # the check: night run is fresh, the class has no moderator, mail missing
    erg = dict((z, a) for a, z in betrieb.pruefen(s))
    assert any(z.startswith("Nachtlauf zuletzt") and a == "OK" for z, a in erg.items())
    assert any("kein Moderator" in z and a == "FEHLT" for z, a in erg.items())
    spaeter = datetime.now(timezone.utc) + timedelta(hours=30)
    assert any("läuft `heftpilot nachtlauf`" in z for _, z in betrieb.pruefen(s, spaeter))
    with pytest.raises(SystemExit):
        cli.main(["pruefen"])
    assert "Punkt(e) fehlen" in capsys.readouterr().out
