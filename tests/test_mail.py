import smtplib

import pytest

from heftpilot_server import cli, mail

PASSWORT = "geheim-123-nie-ausgeben"


class FalscherServer:
    """Stands in for smtplib.SMTP / SMTP_SSL and records what happened."""
    alle: list["FalscherServer"] = []
    login_fehler = False

    def __init__(self, host, port, context=None, timeout=None):
        self.host, self.port, self.context = host, port, context
        self.starttls_mit, self.login_mit, self.nachrichten = None, None, []
        FalscherServer.alle.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def starttls(self, context=None):
        self.starttls_mit = context

    def login(self, benutzer, passwort):
        if FalscherServer.login_fehler:
            raise smtplib.SMTPAuthenticationError(535, b"auth failed " + passwort.encode())
        self.login_mit = (benutzer, passwort)

    def send_message(self, m):
        self.nachrichten.append(m)


@pytest.fixture
def smtp(monkeypatch):
    FalscherServer.alle, FalscherServer.login_fehler = [], False
    monkeypatch.setattr(smtplib, "SMTP_SSL", FalscherServer)
    monkeypatch.setattr(smtplib, "SMTP", FalscherServer)
    return FalscherServer


@pytest.fixture
def eingerichtet(monkeypatch):
    for k, v in {"SMTP_HOST": "smtp.strato.de", "SMTP_PORT": "465",
                 "SMTP_BENUTZER": "webmaster@heftpilot.de", "SMTP_PASSWORT": PASSWORT,
                 "MAIL_BETRIEB": "betrieb@example.org"}.items():
        monkeypatch.setenv(f"HEFTPILOT_{k}", v)


def test_ohne_einstellungen_wird_nichts_gesendet(smtp, monkeypatch):
    monkeypatch.delenv("HEFTPILOT_SMTP_HOST", raising=False)
    assert mail.senden("Betreff", "Text", "a@example.org") is False
    assert smtp.alle == []


def test_ssl_auf_465_mit_kopf(smtp, eingerichtet):
    assert mail.senden("Betreff", "Hallo") is True
    (s,) = smtp.alle
    assert (s.host, s.port) == ("smtp.strato.de", 465) and s.context is not None
    assert s.starttls_mit is None
    assert s.login_mit == ("webmaster@heftpilot.de", PASSWORT)
    (m,) = s.nachrichten
    assert m["From"] == "Heftpilot <noreply@heftpilot.de>"
    assert m["Reply-To"] == "info@heftpilot.de"
    assert m["To"] == "betrieb@example.org"
    assert m["Message-ID"].endswith("@heftpilot.de>")
    assert m.get_content().strip() == "Hallo"


def test_utf8_als_quoted_printable(smtp, eingerichtet):
    text = "Prüfung „bestanden“ – Größe ß"
    mail.senden("Betreff", text)
    (m,) = smtp.alle[0].nachrichten
    assert m["Content-Transfer-Encoding"] == "quoted-printable"
    assert m.get_content_charset() == "utf-8"
    roh = m.as_bytes()
    assert roh.isascii()                       # nothing 8-bit on the wire
    assert m.get_content().strip() == text     # and it decodes back exactly


def test_starttls_auf_587(smtp, eingerichtet, monkeypatch):
    monkeypatch.setenv("HEFTPILOT_SMTP_PORT", "587")
    mail.senden("Betreff", "Text")
    (s,) = smtp.alle
    assert s.port == 587 and s.starttls_mit is not None


def test_passwort_nie_in_fehlermeldung(smtp, eingerichtet):
    smtp.login_fehler = True
    with pytest.raises(mail.MailFehler) as f:
        mail.senden("Betreff", "Text")
    assert PASSWORT not in str(f.value) and "abgelehnt" in str(f.value)
    assert f.value.__cause__ is None and f.value.__suppress_context__


def test_einstellungen_zeigen_kein_passwort(eingerichtet):
    e = mail.einstellungen()
    assert PASSWORT not in repr(e) and PASSWORT not in str(e.model_dump())


def test_mail_test_befehl(smtp, eingerichtet, capsys):
    cli.main(["mail-test", "--an", "ich@example.org"])
    assert "Testmail an ich@example.org geschickt" in capsys.readouterr().out
    assert smtp.alle[0].nachrichten[0]["To"] == "ich@example.org"


def test_mail_test_ohne_einstellungen(smtp, monkeypatch):
    monkeypatch.delenv("HEFTPILOT_SMTP_HOST", raising=False)
    with pytest.raises(SystemExit) as f:
        cli.main(["mail-test"])
    assert "nicht eingerichtet" in str(f.value)


def test_melden_befehl(smtp, eingerichtet, monkeypatch, capsys):
    """The backup alarm of the Pi: subject as argument, text from stdin."""
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO("FEHLER 2026-10-18 07:12: backup_x.sh\n"))
    cli.main(["melden", "Sicherung fehlgeschlagen"])
    assert "Meldung an betrieb@example.org geschickt" in capsys.readouterr().out
    (m,) = smtp.alle[0].nachrichten
    assert m["Subject"] == "Heftpilot: Sicherung fehlgeschlagen"
    assert "backup_x.sh" in m.get_content()
    monkeypatch.delenv("HEFTPILOT_SMTP_HOST")
    with pytest.raises(SystemExit, match="Keine Meldung"):
        cli.main(["melden", "x"])


def _kaputt_machen(inhalte):
    datei = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    datei.write_text(datei.read_text(encoding="utf-8").replace("titel: Begrüßung\n", ""),
                     encoding="utf-8")


def test_import_fehler_wird_gemeldet(smtp, eingerichtet, inhalte, s, monkeypatch, capsys):
    _kaputt_machen(inhalte)
    monkeypatch.setattr(cli, "sitzung", lambda: s)
    with pytest.raises(SystemExit):
        cli.main(["import", "--inhalte", str(inhalte), "--melden"])
    (m,) = smtp.alle[0].nachrichten
    assert m["Subject"].startswith("Heftpilot: Import abgebrochen")
    assert "Angabe fehlt im Kopf: titel" in m.get_content()
    assert "Meldung an betrieb@example.org geschickt" in capsys.readouterr().out


def test_import_fehler_ohne_melden_keine_mail(smtp, eingerichtet, inhalte, s, monkeypatch):
    _kaputt_machen(inhalte)
    monkeypatch.setattr(cli, "sitzung", lambda: s)
    with pytest.raises(SystemExit):
        cli.main(["import", "--inhalte", str(inhalte)])
    assert smtp.alle == []
