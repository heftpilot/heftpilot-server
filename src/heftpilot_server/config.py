from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Einstellungen(BaseSettings):
    """Read from the environment or `.env` / `mail.env` (prefix HEFTPILOT_)."""

    model_config = SettingsConfigDict(env_prefix="HEFTPILOT_",
                                      env_file=(".env", "mail.env"), extra="ignore")

    datenbank: str = "postgresql+psycopg://heftpilot@127.0.0.1:5433/heftpilot"
    # one content repo, or a folder holding several (one per class plus
    # heftpilot-inhalte with rules and demo class), see quellen.py
    inhalte: Path = Path("../heftpilot-inhalte")
    # repo with the rules for whoever writes (default: the one with MITMACHEN.md)
    regeln: Path | None = None
    # behind nginx the class comes from a header nginx sets after login
    nginx_kopf: bool = True
    # public path of Heftpilot on the web server ('/heftpilot' on a shared
    # host, '' on an own domain): reading pages under <pfad>/lesen, class
    # folders (packages, server media) under <pfad>/<klasse>. nginx may send
    # it per host in X-Heftpilot-Pfad ('/' for the root of a domain).
    pfad: str = "/heftpilot"
    # hosts allowed in links of mails (first = default, also for mails that
    # do not come from a request); a Host header from the request is only
    # used if it is in this list. Further hosts of an installation via
    # HEFTPILOT_HOSTS in .env (comma-separated)
    hosts: str = "www.heftpilot.de"
    # public address (with path) for links in mails that do not come from a
    # page request, e.g. "neue Inhalte" after an import
    basis_url: str = "https://www.heftpilot.de"
    # static class folders (packages, large videos, worksheets); on the Pi
    # /var/www/heftpilot, written by api after an approval (db classes)
    www: Path = Path("/www")
    # scan archive of the classes (scans.py): outside the web folder, only
    # delivered by the service after checking the role; on the Pi
    # /srv/heftpilot/scans, writable for api, read-only for mcp
    scans: Path = Path("/scans")
    # media of the classes for cards (medien.py): pictures, sounds, short
    # videos from Wikimedia Commons or uploaded by moderators, by checksum;
    # on the Pi /srv/heftpilot/medien, writable for api and mcp, in the backup
    medien: Path = Path("/medien")
    # Flutter web build of the app for the preview (konto_vorschau.py),
    # installed with `heftpilot app-web <zip>`; default <www>/app-web
    app_web: Path | None = None
    # deletion list (loeschliste.py): what was deleted, so it stays deleted
    # after a database backup is played back; on the Pi
    # /srv/heftpilot/loeschliste (api and werkzeug). None: no list
    loeschliste: Path | None = None
    # writable clones of the class repos of db classes (spiegel.py), on the
    # Pi /srv/heftpilot/spiegel; author of the mirror commits, as all
    # commits: "Vorname Nachname <adresse>" (in .env, not in the code)
    # app access per family (app_zugang.py): nginx asks the server for every
    # request (auth_request → /intern/zugang). Off: the tile on the
    # overview is not shown, families cannot create an access
    app_zugang: bool = False
    # sign-in with user name and password for the app review (pruefzugang.py):
    # only while Apple or Google review an update; off, /konto/pruefung is 404
    # and an existing review account cannot sign in
    pruefzugang: bool = False
    spiegel: Path = Path("/spiegel")
    spiegel_autor: str | None = None
    # who runs this installation – shown in the page footer, on the consent
    # page for AI programs and by the MCP server, so everybody sees whom
    # they trust (e.g. "Firma, Vorname Nachname"; in .env, not in the code)
    betreiber: str | None = None
    # times on pages, in mails and for the AI: stored in UTC, shown here
    zeitzone: str = "Europe/Berlin"
    # source code of the running version (AGPL § 13: whoever runs a changed
    # server offers its source to the users) – shown as „Quelltext“ in the
    # footer of every page when set
    quelltext_url: str | None = None
    # imprint and privacy notice; default <basis_url>/impressum.html
    impressum_url: str | None = None
    # who may connect an AI program (MCP), comma-separated mail addresses;
    # empty: every moderator. Until it is clear who is responsible for photos
    # of children's handwriting at the AI provider, only the operator
    # (Datenschutz-Paket, Entscheidung 5) – in .env, not in the code
    mcp_nur: str = ""

    def mcp_erlaubt(self, mail: str | None) -> bool:
        erlaubt = {m.strip().lower() for m in self.mcp_nur.split(",") if m.strip()}
        return not erlaubt or (mail or "").lower() in erlaubt

    def impressum(self) -> str:
        return self.impressum_url or f"{self.basis_url.rstrip('/')}/impressum.html"

    def datenschutz(self) -> str:
        return f"{self.basis_url.rstrip('/')}/datenschutz.html"

    def startseite(self) -> str:
        return f"{self.basis_url.rstrip('/')}/"

    # Mail (mail.py): SMTP of the own domain; without host/user/password no
    # mail is sent. On the Pi in mail.env, only for the werkzeug service.
    smtp_host: str | None = None
    smtp_port: int = 465                  # 465 SSL, otherwise STARTTLS (587)
    smtp_benutzer: str | None = None
    smtp_passwort: SecretStr | None = None
    mail_absender: str = "noreply@heftpilot.de"
    mail_antwort_an: str | None = "info@heftpilot.de"
    # operator: the only recipient in Phase 0 (errors of import and build)
    mail_betrieb: str | None = None
    # public contact address (as in the imprint) for the app: katalog.json
    # field "kontakt" („Problem melden“ by mail); default: mail_antwort_an
    kontakt: str | None = None

    def kontakt_adresse(self) -> str | None:
        return self.kontakt or self.mail_antwort_an
    # mail "neue Inhalte" after approvals: wait this many seconds after the
    # last approval of a class, so several approvals make one mail; 0 = at once
    mail_warten: int = 60
    # mail to the other moderators about drafts waiting for approval: this
    # many seconds after the last save of a class (freigabe_mail.py)
    freigabe_mail_warten: int = 600


def einstellungen() -> Einstellungen:
    return Einstellungen()
