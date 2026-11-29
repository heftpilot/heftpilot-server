"""Mails from the server – Phase 0: operational messages to the operator only.

SMTP of the own domain (STRATO: smtp.strato.de, 465 SSL or 587 STARTTLS),
settings HEFTPILOT_SMTP_* / HEFTPILOT_MAIL_* (on the Pi in mail.env, only
for the `werkzeug` service). Without settings nothing is sent – locally and
in the tests everything runs without mail.

Phase 0 stores no addresses: the only recipient is HEFTPILOT_MAIL_BETRIEB
(or an address given on the command line). No passwords by mail. The SMTP
password never appears in output or error messages.
"""
import smtplib
import ssl
import uuid
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from heftpilot_server.config import Einstellungen, einstellungen

ABSENDER_NAME = "Heftpilot"


class MailFehler(Exception):
    """Sending failed; the message never contains the password."""


def eingerichtet(e: Einstellungen | None = None) -> bool:
    e = e or einstellungen()
    return bool(e.smtp_host and e.smtp_benutzer and e.smtp_passwort)


def nachricht(betreff: str, text: str, an: str, e: Einstellungen) -> EmailMessage:
    m = EmailMessage()
    m["From"] = formataddr((ABSENDER_NAME, e.mail_absender))
    m["To"] = an
    if e.mail_antwort_an:
        m["Reply-To"] = e.mail_antwort_an
    m["Subject"] = betreff
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = f"<{uuid.uuid4()}@{e.mail_absender.rpartition('@')[2]}>"
    # UTF-8, but quoted-printable on the wire: only ASCII bytes, so no relay
    # or viewer can break umlauts and German quotes
    m.set_content(text, charset="utf-8", cte="quoted-printable")
    return m


def senden(betreff: str, text: str, an: str | None = None) -> bool:
    """Send a plain-text mail. Returns False (and sends nothing) if SMTP is
    not set up or there is no recipient; raises MailFehler if sending fails."""
    e = einstellungen()
    an = an or e.mail_betrieb
    if not eingerichtet(e) or not an:
        return False
    m = nachricht(betreff, text, an, e)
    kontext = ssl.create_default_context()   # always check the certificate
    try:
        if e.smtp_port == 465:
            verbindung = smtplib.SMTP_SSL(e.smtp_host, e.smtp_port, context=kontext, timeout=30)
        else:
            verbindung = smtplib.SMTP(e.smtp_host, e.smtp_port, timeout=30)
        with verbindung as s:
            if e.smtp_port != 465:
                s.starttls(context=kontext)
            s.login(e.smtp_benutzer, e.smtp_passwort.get_secret_value())
            s.send_message(m)
    except smtplib.SMTPAuthenticationError as f:
        raise MailFehler(f"Anmeldung bei {e.smtp_host} als {e.smtp_benutzer} abgelehnt "
                         f"({f.smtp_code})") from None
    except (smtplib.SMTPException, OSError) as f:
        raise MailFehler(f"Versand über {e.smtp_host}:{e.smtp_port} fehlgeschlagen: "
                         f"{type(f).__name__}") from None
    return True


def betrieb_melden(betreff: str, text: str) -> None:
    """Message to the operator for the CLI: never raises, says what happened."""
    try:
        if senden(f"Heftpilot: {betreff}", text):
            print(f"Meldung an {einstellungen().mail_betrieb} geschickt.")
        else:
            print("Keine Meldung geschickt (Mail nicht eingerichtet).")
    except MailFehler as f:
        print(f"Meldung nicht geschickt: {f}")
