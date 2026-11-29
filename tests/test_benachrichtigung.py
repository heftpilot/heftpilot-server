import pytest
from sqlalchemy import select

from heftpilot_server import cli, konten, mail
from heftpilot_server.benachrichtigung import benachrichtigen
from heftpilot_server.importer import importieren
from heftpilot_server.models import Benachrichtigung, Person

KLASSE = "gap-2026-27-5c"


@pytest.fixture
def post(monkeypatch):
    gesendet = []
    monkeypatch.setattr(mail, "senden",
                        lambda betreff, text, an=None: gesendet.append((betreff, text, an)) or True)
    return gesendet


@pytest.fixture
def familie(s, inhalte, monkeypatch):
    monkeypatch.setenv("HEFTPILOT_BASIS_URL", "https://heftpilot.example/heftpilot/")
    importieren(s, inhalte)
    konten.anlegen(s, "eltern@example.org", "Elternteil", KLASSE)
    konten.anlegen(s, "schueler@example.org", "Schülerin", KLASSE, rolle="schueler")
    konten.anlegen(s, "still@example.org", "Ohne Mails", KLASSE)
    p = s.scalar(select(Person).where(Person.email == "still@example.org"))
    s.get(Benachrichtigung, p.id).neue_inhalte = False
    s.commit()
    return s


def _neues_wort(inhalte):
    datei = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    datei.write_text(datei.read_text(encoding="utf-8") + "| yes | ja |  |\n", encoding="utf-8")


def test_mail_an_eltern_und_schueler_mit_einstellung(familie, inhalte, post):
    _neues_wort(inhalte)
    e = importieren(familie, inhalte)
    assert e.aenderungen == [(KLASSE, "englisch/vokabeln-s01", "geaendert")]
    b = benachrichtigen(familie, e)
    assert b.gesendet == 2 and b.fehler == 0
    assert sorted(an for _, _, an in post) == ["eltern@example.org", "schueler@example.org"]
    betreff, text, _ = post[0]
    assert betreff == "Heftpilot: Neues in Klasse 5c"
    assert "Englisch:" in text and "Begrüßung (geändert)" in text
    assert f"https://heftpilot.example/heftpilot/konto/lesen/{KLASSE}/englisch/vokabeln-s01" in text
    assert "https://heftpilot.example/heftpilot/konto/" in text     # switch off


def test_ohne_aenderung_keine_mail(familie, inhalte, post):
    e = importieren(familie, inhalte)
    assert e.aenderungen == []
    assert benachrichtigen(familie, e).gesendet == 0 and post == []


def test_fehler_beim_versand_bricht_nicht_ab(familie, inhalte, monkeypatch):
    def kaputt(betreff, text, an=None):
        raise mail.MailFehler("Versand fehlgeschlagen")
    monkeypatch.setattr(mail, "senden", kaputt)
    _neues_wort(inhalte)
    b = benachrichtigen(familie, importieren(familie, inhalte))
    assert b.gesendet == 0 and b.fehler == 2


def test_cli_import_benachrichtigen(familie, inhalte, post, monkeypatch, capsys):
    monkeypatch.setattr(cli, "sitzung", lambda: familie)
    _neues_wort(inhalte)
    cli.main(["import", "--inhalte", str(inhalte)])            # without the switch
    assert post == []
    datei = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    datei.write_text(datei.read_text(encoding="utf-8") + "| no | nein |  |\n", encoding="utf-8")
    cli.main(["import", "--inhalte", str(inhalte), "--benachrichtigen"])
    assert "Mail „neue Inhalte“: 2 geschickt" in capsys.readouterr().out
    assert len(post) == 2
