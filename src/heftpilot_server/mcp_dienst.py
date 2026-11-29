"""Heftpilot as an MCP server for moderators (plan step 19c).

A moderator connects their own AI client (claude.ai connector, Claude
Desktop, Claude Code) to https://www.heftpilot.de/mcp and works on the
content of their classes with it – the AI is theirs, Heftpilot keeps no
foreign keys and sees no prompts (entwurf-klassenverwaltung.md).

Heftpilot is its own OAuth authorization server (MCP authorization spec,
endpoints from the SDK): dynamic client registration, PKCE, consent on an
account page (/konto/mcp/<token>, konto.py) after the normal sign-in by
magic link. Codes and tokens are stored as SHA-256 only; access tokens live
1 hour, refresh tokens 30 days and are rotated. Each connection is listed
and revocable on the account page.

Part 1 reads and checks: classes, entries, the rules of the format, a
check of Markdown against heftpilot_format. Part 2 (M2b) adds the scan
archive of the class: list scans, look at a page (as an image for the AI),
put a page at its spot in the notebook, ask whether a spot is there
already, and where scanning continues. Locked scans never go out. Nothing
is published over MCP; drafts come with M3.

Runs as its own service (compose: mcp, 127.0.0.1:8097, `--factory
heftpilot_server.mcp_dienst:app_bauen`); nginx passes /mcp, the OAuth
endpoints and their metadata under /.well-known.
"""
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams,
                                      RefreshToken, RegistrationError, TokenError)
from mcp.server.auth.settings import (AuthSettings, ClientRegistrationOptions,
                                      RevocationOptions)
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server import (bedingungen, db, entwuerfe, heftkalender, medien, quellen, scans,
                              seiten, videos)
from heftpilot_server.konten import moderierte_klassen
from heftpilot_server.anmeldung import jetzt, streuwert, utc, zufall
from heftpilot_server.config import einstellungen
from heftpilot_server.models import (Dokument, DokumentVersion, Entwurf, Fach, Heft, Heftstelle,
                                     Klasse, OAuthAnfrage, OAuthClient, OAuthCode, Original,
                                     Person, ScanSeite, Verbindung, Vokabel)
from heftpilot_server.models import OAuthToken as TokenZeile
from heftpilot_server.zeit import ortszeit, zeit_text

SCOPE = "inhalte"
ANFRAGE_MINUTEN = 20      # time to sign in by magic link in between
CODE_MINUTEN = 5
ZUGRIFF_STUNDEN = 1
ERNEUERN_TAGE = 30
CLIENTS_PRO_STUNDE = 20

ANWEISUNGEN = """Heftpilot: Abschriften aus Schulheften für die Lern-App einer Klasse.
Du arbeitest für einen Moderator der Klasse. Vor dem ersten Schreiben
`anleitung` lesen (Format und Regeln). Nur neutraler Lerninhalt – keine
Namen, Noten oder Besonderheiten einzelner Kinder. Jede Abschrift mit
`pruefen` gegen das Format prüfen, bis keine Fehler mehr kommen.
Fertige, fehlerfreie Abschriften mit `entwurf_speichern` ablegen;
freigegeben werden sie von einem Moderator im Browser (Link in der Antwort).

Scans der Klasse abschreiben: `weiter_scannen` bzw. `scans` (mit
ohne_stelle=true die noch nicht zugeordneten) → `scan_ansehen` → die
Seitenzahl (Vokabelheft) bzw. das Datum (Hefter) auf der Seite lesen und
mit `scan_zuordnen` eintragen → mit `heftstelle` nachsehen, ob es die
Stelle schon gibt (mit Abschrift) → nur Neues abschreiben, `pruefen`.
Im Kopf der Abschrift `heft:` = `heft_nr` des Hefts (bei 1 weglassen).
Thema: steht über dem Eintrag eine nummerierte Überschrift (I.5 …, Unit 1),
`themanummer:` und `thema:` in den Kopf – ein Thema aus `heftstelle`
(„themen“) genau so übernehmen, sonst entsteht es bei der Freigabe neu.
Geht ein Eintrag über mehrere Fotos (gleiches Datum, nächstes Blatt), sind
das Teile (teil 1, 2 …): alle Teile aus `heftstelle` zusammen als einen
Eintrag abschreiben und alle scan_ids beim Speichern mitgeben. Seiten aus
dem Schulbuch oder Verlagsblätter nicht abschreiben – dem Moderator sagen,
dass er sie auf der Seite des Scans löscht. Seiten mit „nicht_abschreiben“
(Stundenablauf, Übung, schon abgeschrieben) überspringen; selbst solche
Seiten erkannt: mit `nicht_abschreiben` markieren. `scans` mit
nur_offen=true zeigt, was noch zu tun ist (stand je Seite). Mehrere Fotos
eines Eintrags ohne gemeinsame Stelle: nach Rückfrage `zusammenfassen`.
Meldet `pruefen`, dass die Stelle schon einen Eintrag hat, diesen ergänzen
statt einen zweiten anzulegen. `dopplungen` sucht Doppeltes (nur
Vorschläge für den Moderator). `heft_pruefen` prüft ein Heft auf Lücken und
Überschneidungen (Fotos aus den Heften verschiedener Kinder) – vor dem
Abschreiben eines größeren Stapels. Hat ein Scan ein „zeitfenster“, liegt ein
Eintrag ohne Datum im Heft in diesen Stunden; „heft_unklar“: Heft am Inhalt
vorschlagen, nach Rückfrage `scan_zuordnen` mit heft_nr.

Fotos oder PDFs direkt im Chat: Abschreiben geht genauso, aber die Datei
kommt so NICHT auf den Server und nicht ins Scan-Archiv der Klasse. Den
Entwurf dann ohne scan_ids speichern und dem Moderator immer sagen: „Bitte
auf der Freigabeseite (Link) dieselben Fotos hochladen“ – dort werden sie
mit dem Entwurf verknüpft; ohne Scan geht die Freigabe nur mit
ausdrücklicher Bestätigung. In Claude Code stattdessen mit `upload_link`
und curl selbst hochladen und mit scan_ids speichern. Das Archiv braucht es
für die Vier-Augen-Prüfung, „Weiter scannen“ und das Erkennen doppelter
Seiten.

Jede Freigabe legt eine neue Version an; ist etwas kaputtgegangen, mit
`versionen` die alte Fassung holen und als Entwurf speichern."""


# ----------------------------------------------------------------- OAuth

def _redirect_erlaubt(uri: str) -> bool:
    """https anywhere, http only back to the own machine (Claude Code)."""
    u = urlparse(uri)
    return (u.scheme == "https" and bool(u.hostname)) or (
        u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"))


def tokens_ausgeben(s: Session, v: Verbindung, resource: str | None) -> OAuthToken:
    zugriff, erneuern = zufall(), zufall()
    s.add(TokenZeile(token_sha256=streuwert(zugriff), verbindung_id=v.id, art="zugriff",
                     resource=resource,
                     gueltig_bis=jetzt() + timedelta(hours=ZUGRIFF_STUNDEN)))
    s.add(TokenZeile(token_sha256=streuwert(erneuern), verbindung_id=v.id, art="erneuern",
                     resource=resource, gueltig_bis=jetzt() + timedelta(days=ERNEUERN_TAGE)))
    s.commit()
    return OAuthToken(access_token=zugriff, token_type="Bearer",
                      expires_in=ZUGRIFF_STUNDEN * 3600, refresh_token=erneuern,
                      scope=v.scopes)


def _token(s: Session, token: str, art: str) -> tuple[TokenZeile, Verbindung] | None:
    z = s.get(TokenZeile, streuwert(token))
    if z is None or z.art != art or utc(z.gueltig_bis) < jetzt():
        return None
    v = s.get(Verbindung, z.verbindung_id)
    # connections of people no longer allowed (HEFTPILOT_MCP_NUR) stop working
    p = s.get(Person, v.person_id) if v is not None else None
    if p is None or not einstellungen().mcp_erlaubt(p.email):
        return None
    return z, v


def _sekunden(t: datetime) -> int:
    return int(utc(t).timestamp())


class Anbieter:
    """OAuthAuthorizationServerProvider of the SDK, stored in PostgreSQL.
    The SDK checks PKCE, redirect URIs, client secrets and expiry; this
    class only stores and looks up."""

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with db.sitzung() as s:
            c = s.get(OAuthClient, client_id)
            return OAuthClientInformationFull.model_validate(c.daten) if c else None

    async def register_client(self, info: OAuthClientInformationFull) -> None:
        if not all(_redirect_erlaubt(str(u)) for u in info.redirect_uris or []):
            raise RegistrationError("invalid_redirect_uri",
                                    "nur https oder http://localhost als Rückleitung")
        with db.sitzung() as s:
            # registrations nobody connected with go after a day
            s.execute(OAuthClient.__table__.delete().where(
                OAuthClient.erstellt < jetzt() - timedelta(days=1),
                ~exists().where(Verbindung.client_id == OAuthClient.client_id)))
            n = s.scalar(select(func.count()).select_from(OAuthClient).where(
                OAuthClient.erstellt >= jetzt() - timedelta(hours=1)))
            if n >= CLIENTS_PRO_STUNDE:
                s.commit()
                raise RegistrationError("invalid_client_metadata",
                                        "zu viele Anmeldungen – bitte später noch einmal")
            s.add(OAuthClient(client_id=info.client_id, daten=info.model_dump(mode="json"),
                              erstellt=jetzt()))
            s.commit()

    async def authorize(self, client: OAuthClientInformationFull,
                        params: AuthorizationParams) -> str:
        """To the consent page of the account (konto.py), where the
        moderator signs in if needed and allows the connection."""
        token = zufall()
        with db.sitzung() as s:
            s.add(OAuthAnfrage(token_sha256=streuwert(token), client_id=client.client_id,
                               daten=params.model_dump(mode="json"),
                               gueltig_bis=jetzt() + timedelta(minutes=ANFRAGE_MINUTEN)))
            s.commit()
        return f"{einstellungen().basis_url.rstrip('/')}/konto/mcp/{token}"

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      code: str) -> AuthorizationCode | None:
        with db.sitzung() as s:
            c = s.get(OAuthCode, streuwert(code))
            v = c and s.get(Verbindung, c.verbindung_id)
            if v is None or v.client_id != client.client_id or utc(c.gueltig_bis) < jetzt():
                return None
            return AuthorizationCode(code=code, scopes=v.scopes.split(),
                                     expires_at=utc(c.gueltig_bis).timestamp(),
                                     client_id=v.client_id, subject=str(v.person_id), **c.daten)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          code: AuthorizationCode) -> OAuthToken:
        with db.sitzung() as s:
            c = s.get(OAuthCode, streuwert(code.code))
            if c is None:
                raise TokenError("invalid_grant", "Code schon benutzt")
            v = s.get(Verbindung, c.verbindung_id)
            s.delete(c)
            return tokens_ausgeben(s, v, code.resource)

    async def load_refresh_token(self, client: OAuthClientInformationFull,
                                 token: str) -> RefreshToken | None:
        with db.sitzung() as s:
            treffer = _token(s, token, "erneuern")
            if treffer is None or treffer[1].client_id != client.client_id:
                return None
            z, v = treffer
            return RefreshToken(token=token, client_id=v.client_id, scopes=v.scopes.split(),
                                expires_at=_sekunden(z.gueltig_bis), resource=z.resource,
                                subject=str(v.person_id))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull,
                                     token: RefreshToken, scopes: list[str]) -> OAuthToken:
        """Rotation: the old refresh token is used up."""
        with db.sitzung() as s:
            treffer = _token(s, token.token, "erneuern")
            if treffer is None:
                raise TokenError("invalid_grant", "Token schon benutzt")
            z, v = treffer
            s.delete(z)
            return tokens_ausgeben(s, v, z.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        with db.sitzung() as s:
            treffer = _token(s, token, "zugriff")
            if treffer is None:
                return None
            z, v = treffer
            if utc(v.zuletzt_genutzt) < jetzt() - timedelta(hours=1):   # not on every call
                v.zuletzt_genutzt = jetzt()
                s.commit()
            return AccessToken(token=token, client_id=v.client_id, scopes=v.scopes.split(),
                               expires_at=_sekunden(z.gueltig_bis), resource=z.resource,
                               subject=str(v.person_id))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """Revoking one token ends all tokens of its connection (the
        connection itself stays until it is removed on the account page)."""
        with db.sitzung() as s:
            z = s.get(TokenZeile, streuwert(token.token))
            if z is not None:
                s.execute(TokenZeile.__table__.delete().where(
                    TokenZeile.verbindung_id == z.verbindung_id))
                s.commit()


# ------------------------------------------------------------------ tools

def _klasse(s: Session, person_id: uuid.UUID, ordner: str) -> Klasse:
    for k in moderierte_klassen(s, person_id):
        if k.ordner == ordner:
            return k
    raise ToolError(f"Klasse {ordner} gibt es nicht oder du moderierst sie nicht "
                    "(siehe Werkzeug „klassen“).")


def klassen_pfad(k: Klasse) -> Path:
    """gap-2026-27-5c -> 2026-27/5/5c (folder in the class repo)."""
    return Path(k.schuljahr.replace("/", "-"), str(k.jahrgang), k.name)


def klassen_liste(s: Session, person_id: uuid.UUID) -> list[dict]:
    from heftpilot_server import heftdienst
    namen = dict(heftdienst.alle_faecher(s))
    ergebnis = []
    for k in moderierte_klassen(s, person_id):
        # subjects of the class even without entries yet: with a notebook,
        # with the Heftcrew or in the timetable
        zahl: dict[str, int] = {f: 0 for f in heftdienst.vorschlag(s, k)}
        zahl.update({f: 0 for f in k.heftdienst_faecher or []})
        zahl.update({f: 0 for faecher in heftdienst.stunden(s, k).values() for f in faecher})
        for fach in s.scalars(select(Dokument.fach_id).where(Dokument.klasse_id == k.id)):
            zahl[fach] = zahl.get(fach, 0) + 1
        kanaele = videos.alle_kanaele(s, k)
        ergebnis.append({"klasse": k.ordner, "name": k.name, "schuljahr": k.schuljahr,
                         "ordner_im_repo": str(klassen_pfad(k)).replace("\\", "/"),
                         "faecher": [{"fach": f, "name": namen.get(f) or s.get(Fach, f).name,
                                      "eintraege": n,
                                      **({"videokanaele": kanaele[f]} if f in kanaele else {})}
                                     for f, n in sorted(zahl.items())]})
    return ergebnis


def videos_text(s: Session, person_id: uuid.UUID, klasse: str, fach: str,
                suche: str | None = None) -> dict:
    """Channels of the subject and the videos of the class that fit."""
    k = _klasse(s, person_id, klasse)
    gefunden = videos.liste(s, k, fach, suche)
    return {"fach": fach, "kanaele": videos.kanaele(s, k, fach),
            "videos": [{"youtube_id": v.youtube_id, "titel": v.titel, "kanal": v.kanal,
                        "thema": v.thema, "jahrgang": v.jahrgang,
                        "zeile": f'V: youtube:{v.youtube_id} "Quelle: YouTube, {v.kanal}, '
                                 f'{v.titel}"'} for v in gefunden[:30]],
            "weitere": max(0, len(gefunden) - 30),
            "regel": "Passt ein Video aus der Liste, genau diese Zeile nehmen. Sonst ein Video "
                     "vom ersten Kanal, der das Thema hat (Titel genau wie auf YouTube, ID "
                     "aus einem echten Link); hat keiner der Kanäle das Thema, kein Video. "
                     "Ohne festgelegte Kanäle: den Nutzer fragen."}


def videokanaele_setzen_text(s: Session, person_id: uuid.UUID, klasse: str, fach: str,
                             kanaele: list[str], trockenlauf: bool = False) -> dict:
    k = _klasse(s, person_id, klasse)
    vorher = videos.kanaele(s, k, fach)
    try:
        neu = videos.kanaele_setzen(s, k, fach, kanaele)
    except videos.VideoFehler as f:
        raise ToolError(str(f)) from None
    if trockenlauf:
        s.rollback()
    else:
        s.commit()
    return {"fach": fach, "vorher": vorher, "kanaele": neu, "gespeichert": not trockenlauf}


def _medium_dict(m) -> dict:
    return {"name": m.name, "art": m.art, "stand": m.stand, "quelle": m.quelle,
            **({"commons": m.commons} if m.commons else {}),
            **({"fehler": m.fehler} if m.fehler else {}), "zeile": medien.zeile(m)}


def medien_text(s: Session, person_id: uuid.UUID, klasse: str, fach: str,
                suche: str | None = None) -> dict:
    k = _klasse(s, person_id, klasse)
    gefunden = medien.liste(s, k, fach, suche)
    return {"fach": fach, "medien": [_medium_dict(m) for m in gefunden[:40]],
            "weitere": max(0, len(gefunden) - 40),
            "regel": "Passt ein Medium der Klasse, genau diese Zeile nehmen. Sonst mit "
                     "medien_suchen auf Wikimedia Commons suchen und mit medium_holen holen. "
                     "Nur wo es wirklich hilft (Karten, Tiere, Pflanzen, Aussprache), "
                     "höchstens zwei bis drei je Eintrag; lieber keins als ein unpassendes."}


def medien_suchen_text(begriff: str, art: str = "bild") -> list[dict]:
    try:
        return medien.commons_suchen(begriff, art)
    except medien.MedienFehler as f:
        raise ToolError(str(f)) from None


def medium_holen_text(s: Session, person_id: uuid.UUID, klasse: str, fach: str,
                      commons: str, name: str | None = None) -> dict:
    k = _klasse(s, person_id, klasse)
    try:
        m = medien.aus_commons(s, k, fach, commons, person_id, name)
    except medien.MedienFehler as f:
        s.rollback()
        raise ToolError(str(f)) from None
    s.commit()
    ergebnis = _medium_dict(m)
    ergebnis["hinweis"] = ("Die Zeile an die passende Karte setzen (vor A: Vorderseite, nach A: "
                           "eingerückt Rückseite). Neu bis zur Freigabe des Eintrags."
                           + (" Das Video wird noch umgewandelt – mit pruefen später noch "
                              "einmal prüfen." if m.stand == "umwandeln" else ""))
    return ergebnis


def eintraege_liste(s: Session, person_id: uuid.UUID, klasse: str,
                    fach: str | None = None) -> list[dict]:
    k = _klasse(s, person_id, klasse)
    abfrage = select(Dokument).where(Dokument.klasse_id == k.id)
    if fach:
        abfrage = abfrage.where(Dokument.fach_id == fach)
    return [{"pfad": f"{d.schluessel}.md", "fach": d.fach_id, "art": d.art, "titel": d.titel,
             "datum": d.datum.isoformat() if d.datum else None, "heft": d.heft,
             "heftseite": d.heftseite,
             **({"themanummer": d.thema.nummer, "thema": d.thema.name} if d.thema else {}),
             **({"position": d.position} if d.position is not None else {}),
             "fotos": len(seiten.seiten_des_eintrags(s, d)),
             "status": d.status, "version": d.version}
            for d in s.scalars(abfrage.order_by(Dokument.fach_id, Dokument.schluessel))]


def eintrag_text(s: Session, person_id: uuid.UUID, klasse: str, pfad: str) -> str:
    k = _klasse(s, person_id, klasse)
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.schluessel == pfad.removesuffix(".md")))
    if d is None:
        raise ToolError(f"{pfad} gibt es in {klasse} nicht (siehe Werkzeug „eintraege“).")
    v = s.get(DokumentVersion, (d.id, d.version))
    return (entwuerfe.mit_thema(d, v.markdown_komplett) if v
            else fmt.datei_schreiben({}, d.rumpf_markdown))


def versionen_text(s: Session, person_id: uuid.UUID, klasse: str, pfad: str,
                   version: int | None = None) -> dict:
    """Approved versions of an entry (newest first), or the Markdown of one
    [version] – to compare or to restore it as a draft."""
    k = _klasse(s, person_id, klasse)
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.schluessel == pfad.removesuffix(".md")))
    if d is None:
        raise ToolError(f"{pfad} gibt es in {klasse} nicht (siehe Werkzeug „eintraege“).")
    if version is not None:
        try:
            return {"pfad": pfad, "version": version, "aktuell": d.version,
                    "markdown": entwuerfe.text_von(s, d, version),
                    "hinweis": "Zum Wiederherstellen diesen Text mit `pruefen` prüfen und mit "
                               "`entwurf_speichern` ablegen – er geht durch die Freigabe."}
        except entwuerfe.EntwurfFehler as f:
            raise ToolError(str(f)) from None
    namen = {}
    liste = []
    for v in entwuerfe.versionen(s, d):
        if v.geaendert_von and v.geaendert_von not in namen:
            namen[v.geaendert_von] = scans.name_von(s, v.geaendert_von)
        liste.append({"version": v.version, "geaendert": _zeit(v.geaendert_am),
                      "von": namen.get(v.geaendert_von, "Import")})
    return {"pfad": pfad, "aktuell": d.version, "versionen": liste}


def anleitung_text(inhalte: Path) -> str:
    """Rules of the class repo for whoever writes: CLAUDE.md, MITMACHEN.md,
    the templates – read from the repo, so they are never out of date."""
    teile = []
    for name in ("CLAUDE.md", "MITMACHEN.md"):
        datei = inhalte / name
        if datei.exists():
            teile.append(f"===== {name} =====\n\n{datei.read_text(encoding='utf-8')}")
    vorlagen = inhalte / "vorlagen"
    if vorlagen.is_dir():
        for datei in sorted(vorlagen.glob("*.md")):
            teile.append(f"===== vorlagen/{datei.name} =====\n\n"
                         f"{datei.read_text(encoding='utf-8')}")
    teile.append("===== Über MCP =====\n\n"
                 "Statt `python tools/bauen.py` prüft hier das Werkzeug `pruefen` (gleiche "
                 "Regeln, aus heftpilot_format). Statt eines Commits oder Pull Requests: die "
                 "fehlerfreie Abschrift mit `entwurf_speichern` ablegen (mit den scan_ids, aus "
                 "denen sie stammt) und dem Moderator den Link zur Freigabe im Browser geben. "
                 "Selbst committen oder ins Klassen-Repo schreiben gibt es hier nicht.")
    return "\n\n".join(teile)


def pruefen_text(s: Session, person_id: uuid.UUID, inhalte: Path, klasse: str, pfad: str,
                 markdown: str) -> dict:
    """Check [markdown] as <class folder>/<pfad> against heftpilot_format, in
    a copy of the class folder (so media next to the text and words in other
    files count, as with bauen.py; entwuerfe.pruefen). Saves nothing; says
    whether the spot of the transcription has a scan in the archive."""
    k = _klasse(s, person_id, klasse)
    try:
        ergebnis = entwuerfe.pruefen(s, k, inhalte, pfad, markdown)
    except entwuerfe.EntwurfFehler as f:
        raise ToolError(str(f)) from None
    kopf = ergebnis.pop("kopf", None)
    _archiv_hinweis(s, k, kopf, ergebnis)
    _eintrag_hinweis(s, k, kopf, pfad, ergebnis["hinweise"])
    return ergebnis


def _eintrag_hinweis(s: Session, k: Klasse, kopf: dict | None, pfad: str, hinweise: list):
    """The spot of a new transcription has an entry already: extend that one
    rather than writing a second (a duplicate in the app)."""
    if not kopf or entwuerfe.dokument_zu(s, k, pfad) is not None:
        return
    try:
        nummer = int(kopf["heftseite"]) if kopf.get("heftseite") else None
        datum = date.fromisoformat(str(kopf["datum"])) if kopf.get("datum") else None
    except ValueError:
        return
    h = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == kopf.get("fach"),
                                    Heft.nummer == fmt.heft_nr(kopf)))
    if h is None:
        return
    try:
        st = seiten.stelle_holen(s, h, nummer if h.ordnung == "seite" else None,
                                 None if h.ordnung == "seite" else datum)
    except seiten.SeitenFehler:
        return
    d = seiten.abschrift(s, h, st) if st else None
    if d is not None:
        hinweise.append(f"HINWEIS Zu dieser Stelle ({seiten.stelle_text(st)}) gibt es schon den "
                        f"Eintrag {d.schluessel}.md („{d.titel}“). Gehört der Text dazu, "
                        "diesen ergänzen (`eintrag_lesen`, gleicher pfad) – sonst steht es "
                        "doppelt in der App. Nur wenn es wirklich ein zweiter Eintrag ist (z. B. "
                        "zwei Daten auf einer Seite), so lassen.")


def _archiv_hinweis(s: Session, k: Klasse, kopf: dict | None, ergebnis: dict):
    """scans_im_archiv and the hint "kein Scan im Archiv" for the spot of a
    transcription (page or date from its header)."""
    if not kopf:
        return
    if kopf.get("quelle") == "arbeitsblatt":
        ergebnis["hinweise"].append("HINWEIS " + ARBEITSBLATT_OHNE_SCAN)
        return
    try:
        nummer = int(kopf["heftseite"]) if kopf.get("heftseite") else None
        datum = date.fromisoformat(str(kopf["datum"])) if kopf.get("datum") else None
    except ValueError:
        nummer = datum = None
    if kopf.get("fach") and (nummer or datum):
        ids_ = _scans_der_stelle(s, k, kopf["fach"], nummer if nummer else None,
                                 None if nummer else datum, fmt.heft_nr(kopf))
        ergebnis["scans_im_archiv"] = ids_ or []
        if not ids_:
            ergebnis["hinweise"].append("HINWEIS " + KEIN_SCAN)


# ------------------------------------------------------------------ scans

def _datum(wert: str | None) -> date | None:
    if not wert:
        return None
    try:
        return date.fromisoformat(wert)
    except ValueError:
        raise ToolError("datum als JJJJ-MM-TT") from None


def _heft(s: Session, k: Klasse, fach: str, nummer: int | None = None) -> Heft:
    """Notebook [nummer] of [fach]; without a number the open one (the
    newest if there are several)."""
    abfrage = select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach)
    if nummer is not None:
        h = s.scalar(abfrage.where(Heft.nummer == nummer))
    else:
        h = (s.scalar(abfrage.where(Heft.abgeschlossen.is_(False)).order_by(Heft.nummer.desc()))
             or s.scalar(abfrage.order_by(Heft.nummer.desc())))
    if h is None:
        raise ToolError(f"Kein Heft {nummer or ''} in {fach} – siehe Werkzeug „scans“.")
    return h


def _scan(s: Session, k: Klasse, scan_id: str) -> Original:
    try:
        o = s.get(Original, uuid.UUID(scan_id))
    except ValueError:
        o = None
    if o is None or o.klasse_id != k.id or o.ablage != "server" or o.gesperrt:
        raise ToolError("Diesen Scan gibt es nicht (siehe Werkzeug „scans“).")
    return o


def _seiten_von(s: Session, o: Original) -> list[ScanSeite]:
    return s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)
                     .order_by(ScanSeite.nr)).all()


def _heft_name(h: Heft | None) -> str | None:
    """„Englisch – Schulheft 1“; the number for `heft:` comes separately
    (`_heft_nr`)."""
    if h is None:
        return None
    return f"{h.fach.name} – {h.name}"


def _heft_nr(h: Heft | None) -> dict:
    """For the header of a transcription: `heft:` is this number (left out
    for 1)."""
    return {"heft_nr": h.nummer} if h is not None else {}


OFFEN = ("zuordnen", "abschreiben", "vergleichen")


def scans_liste(s: Session, person_id: uuid.UUID, klasse: str, fach: str | None = None,
                ohne_stelle: bool = False, nur_offen: bool = False) -> list[dict]:
    k = _klasse(s, person_id, klasse)
    # the state of every page, as on the notebook page in the browser
    stand = {y.id: a.stand for a in entwuerfe.arbeitsliste(s, k) for y in a.teile}
    ergebnis = []
    for o in scans.liste(s, person_id, k):
        if o.gesperrt or (fach and o.fach_id != fach):
            continue
        seiten_ = [{"seite": x.nr, "im_heft": seiten.stelle_teil_text(x),
                    "stand": stand.get(x.id, "alter_stand"),
                    **({"nicht_abschreiben": seiten.OHNE_ABSCHRIFT.get(x.ohne_abschrift,
                                                                      x.ohne_abschrift)}
                       if x.ohne_abschrift else {})}
                   for x in _seiten_von(s, o)]
        if ohne_stelle and all(x["im_heft"] != "noch nicht zugeordnet"
                               or "nicht_abschreiben" in x for x in seiten_):
            continue
        if nur_offen and not any(x["stand"] in OFFEN for x in seiten_):
            continue
        ergebnis.append({"scan_id": str(o.id), "fach": o.fach_id, "heft": _heft_name(o.heft),
                         **_heft_nr(o.heft), **_fenster_und_heft(s, k, o),
                         "hochgeladen": _zeit(o.hochgeladen),
                         "datei": o.dateiname, "seiten": seiten_})
    return ergebnis


HEFT_UNKLAR = ("Hochgeladen als „Heft weiß ich nicht“: am Inhalt das Heft vorschlagen "
               "(Merktext/Hefteintrag → meist Schulheft, Aufgaben → Übungsheft), den Moderator "
               "fragen und beim Zuordnen `heft_nr` mitgeben (verschiebt bzw. bestätigt).")


def _fenster_und_heft(s: Session, k: Klasse, o: Original) -> dict:
    """Time window of the upload (step K2) and the hint for „Heft weiß ich
    nicht“ – only what there is."""
    erg = {}
    if text := heftkalender.fenster_text(s, k, o):
        erg["zeitfenster"] = text
    if o.datum_vorschlag:
        erg["datum_laut_upload"] = o.datum_vorschlag.isoformat()
    if o.seite_vorschlag:
        erg["seite_laut_upload"] = o.seite_vorschlag
    if o.heft_unklar:
        hefte = [h for h in scans.hefte(s, k, offen=True) if h.fach_id == o.fach_id]
        erg["heft_unklar"] = HEFT_UNKLAR
        erg["hefte_des_fachs"] = [{"heft_nr": h.nummer, "name": h.name} for h in hefte]
    return erg


def scan_seite(s: Session, person_id: uuid.UUID, wurzel: Path, klasse: str, scan_id: str,
               seite: int = 1) -> tuple[str, bytes]:
    k = _klasse(s, person_id, klasse)
    o = _scan(s, k, scan_id)
    liste = _seiten_von(s, o)
    treffer = next((x for x in liste if x.nr == seite), None)
    if treffer is None:
        raise ToolError(f"Der Scan hat {len(liste)} Seite(n).")
    text = (f"{_heft_name(o.heft)}, Scan vom "
            f"{zeit_text(o.hochgeladen, '%d.%m.%Y', '?')}, Seite {seite} von "
            f"{len(liste)}, im Heft: {seiten.stelle_teil_text(treffer)}")
    extra = _fenster_und_heft(s, k, o)
    if "zeitfenster" in extra:
        text += (f". {extra['zeitfenster']} – ein Datum ohne Angabe im Heft liegt in diesem "
                 "Fenster")
    if o.datum_vorschlag:
        text += (f". Beim Hochladen angegeben: aus der Stunde am "
                 f"{o.datum_vorschlag:%d.%m.%Y}")
    if o.heft_unklar:
        text += ". " + HEFT_UNKLAR + " Hefte: " + ", ".join(
            f"{h['heft_nr']} {h['name']}" for h in extra["hefte_des_fachs"])
    try:
        return text, seiten.bild_fuer_ki(wurzel, treffer)
    except OSError:
        raise ToolError("Die Datei fehlt auf dem Server.") from None


def scan_zuordnen_text(s: Session, person_id: uuid.UUID, klasse: str, scan_id: str, seite: int,
                       heftseite: int | None = None, datum: str | None = None,
                       teil: int | None = None, neuer_stand: bool = False,
                       heft_nr: int | None = None, datum_herkunft: str = "heft",
                       anschluss: str | None = None, anschluss_notiz: str | None = None
                       ) -> dict:
    k = _klasse(s, person_id, klasse)
    o = _scan(s, k, scan_id)
    if datum_herkunft not in ("heft", "geschaetzt"):
        raise ToolError("datum_herkunft: heft (steht auf der Seite) oder geschaetzt")
    if anschluss is not None and anschluss not in seiten.ANSCHLUSS:
        raise ToolError("anschluss: " + ", ".join(seiten.ANSCHLUSS))
    if heft_nr is not None and (o.heft is None or heft_nr != o.heft.nummer):
        # „Heft weiß ich nicht“ (or the wrong one): move the whole scan first
        ziel = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == o.fach_id,
                                           Heft.nummer == heft_nr))
        if ziel is None:
            raise ToolError(f"{o.fach_id} hat kein Heft {heft_nr}.")
        try:
            scans.heft_wechseln(s, person_id, o, ziel)
        except scans.ScanFehler as e:
            raise ToolError(str(e)) from None
    elif heft_nr is not None:
        try:
            scans.heft_bestaetigen(s, person_id, o)
        except scans.ScanFehler as e:
            raise ToolError(str(e)) from None
    elif o.heft_unklar:
        raise ToolError(HEFT_UNKLAR + " Hefte: " + ", ".join(
            f"{h.nummer} {h.name}" for h in scans.hefte(s, k, offen=True)
            if h.fach_id == o.fach_id))
    x = next((x for x in _seiten_von(s, o) if x.nr == seite), None)
    if x is None:
        raise ToolError("Diese Seite hat der Scan nicht.")
    try:
        st = seiten.zuordnen(s, person_id, x, heftseite, _datum(datum), teil, neuer_stand,
                             herkunft=datum_herkunft)
        if anschluss is not None:
            seiten.anschluss_setzen(s, person_id, st, anschluss, anschluss_notiz)
    except seiten.SeitenFehler as e:
        raise ToolError(str(e)) from None
    s.commit()
    ergebnis = {"scan_id": scan_id, "seite": seite, "im_heft": seiten.stelle_text(st),
                "teil": x.teil, "heft": _heft_name(o.heft), **_heft_nr(o.heft)}
    if st.geschaetzt:
        ergebnis["datum"] = ("geschätzt – ein Moderator bestätigt es auf der Seite des Scans "
                             "(„Datum stimmt“)")
    if st.anschluss:
        ergebnis["anschluss"] = seiten.ANSCHLUSS[st.anschluss]
    aktuell = seiten.teile(s, st)
    frueher = [y for y in seiten.staende(s, st) if y.id != x.id and y.teil == x.teil]
    if len(aktuell) > 1:
        ergebnis["teile"] = [{"teil": y.teil, "scan_id": str(y.original_id), "seite": y.nr}
                             for y in aktuell]
        ergebnis["hinweis"] = (
            f"{seiten.stelle_text(st)} hat {len(aktuell)} Teile (Fotos eines Eintrags, in "
            f"dieser Reihenfolge); dieses Foto ist Teil {x.teil}. Stimmt das nicht (dieselbe "
            "Seite noch einmal fotografiert), mit `teil` neu zuordnen. Alle Teile zusammen "
            "als einen Eintrag abschreiben und alle scan_ids mitgeben.")
    elif frueher:
        ergebnis["hinweis"] = (
            f"{seiten.stelle_text(st)} hat schon {len(frueher)} Scan(s), zuletzt vom "
            f"{frueher[0].original.hochgeladen:%d.%m.%Y} – dieser ist der neueste Stand. "
            "Mit `heftstelle` die Abschrift ansehen und nur Neues bzw. Abweichungen "
            "abschreiben. Ist es eine Fortsetzung auf einem neuen Blatt: mit teil=2 neu "
            "zuordnen.")
    return ergebnis


def _fotos(s: Session, k: Klasse, fotos: list[dict]) -> list[ScanSeite]:
    """Pages from [{"scan_id": …, "seite": n}, …], in the given order."""
    liste = []
    for f in fotos or []:
        o = _scan(s, k, str(f.get("scan_id", "")))
        x = next((y for y in _seiten_von(s, o) if y.nr == int(f.get("seite") or 1)), None)
        if x is None:
            raise ToolError(f"Scan {o.id} hat keine Seite {f.get('seite')}.")
        if x not in liste:
            liste.append(x)
    return liste


def nicht_abschreiben_text(s: Session, person_id: uuid.UUID, klasse: str, fotos: list[dict],
                           grund: str | None) -> dict:
    k = _klasse(s, person_id, klasse)
    liste = _fotos(s, k, fotos)
    try:
        seiten.ohne_abschrift_setzen(s, person_id, liste, grund or None)
    except seiten.SeitenFehler as e:
        raise ToolError(f"{e} – grund: {', '.join(seiten.OHNE_ABSCHRIFT)} (leer: Markierung "
                        "zurücknehmen)") from None
    s.commit()
    return {"seiten": [{"scan_id": str(x.original_id), "seite": x.nr} for x in liste],
            "nicht_abschreiben": seiten.OHNE_ABSCHRIFT.get(grund) if grund else None,
            "hinweis": "Diese Seiten zählen jetzt als erledigt (nichts abzuschreiben)." if grund
                       else "Markierung zurückgenommen – die Seiten sind wieder offen."}


def zusammenfassen_text(s: Session, person_id: uuid.UUID, klasse: str,
                        fotos: list[dict]) -> dict:
    k = _klasse(s, person_id, klasse)
    liste = _fotos(s, k, fotos)
    try:
        st, betroffen = seiten.zusammenfassen(s, person_id, liste)
    except seiten.SeitenFehler as e:
        raise ToolError(str(e)) from None
    s.commit()
    ergebnis = {"im_heft": seiten.stelle_text(st),
                "teile": [{"teil": y.teil, "scan_id": str(y.original_id), "seite": y.nr}
                          for y in seiten.teile(s, st)],
                "hinweis": "Die Fotos sind jetzt Teile eines Eintrags – zusammen abschreiben "
                           "und alle scan_ids beim Speichern mitgeben."}
    if betroffen:
        ergebnis["einzelne_eintraege"] = [f"{d.schluessel}.md" for d in betroffen]
        ergebnis["hinweis"] += (" Zu einzelnen Seiten gab es schon Einträge: ihren Inhalt in "
                                "den gemeinsamen übernehmen; die einzelnen legt der "
                                "Moderator danach im Browser in den Papierkorb.")
    return ergebnis


FOLGE = 8          # spots of a notebook shown by heft_pruefen (the newest)

HEFT_PRUEFEN_ABLAUF = (
    "1. „stand“ und „fehlende_stunden“ nennen: Lücken, die jemand fotografieren sollte. "
    "2. Jeden offenen Scan mit scan_ansehen ansehen und mit der „folge“ vergleichen (Anfang "
    "und Ende jeder Abschrift; ganzer Text mit eintrag_lesen): gleich = derselbe Eintrag, "
    "nur ein anderes Foto (aus einem anderen Kinderheft, anderer Seitenumbruch) → mit "
    "scan_zuordnen derselben Stelle als neuer_stand zuordnen bzw. nicht_abschreiben "
    "(abgeschrieben), nichts neu abschreiben; teilweise = beginnt mitten in schon "
    "Abgeschriebenem → nur den neuen Teil abschreiben; ergänzt = dasselbe mit mehr Notizen "
    "(Merksatz, Beispiel) → den vorhandenen Eintrag als Entwurf ergänzen, nicht doppelt; "
    "neu = schließt an → normal abschreiben. Seitenzahlen verschiedener Kinderhefte passen "
    "nicht zusammen, es zählt der Text. 3. Anschluss: Passt der Anfang des ersten neuen "
    "Scans zum Ende der letzten Abschrift (letzte_zeilen)? Sonst fehlt vermutlich etwas "
    "dazwischen – beim Zuordnen mit anschluss (schliesst_an / luecke / unklar) und kurzem "
    "Beleg festhalten, der Kalender zeigt ⚠. Ohne Datum im Heft: im zeitfenster schätzen, "
    "datum_herkunft=geschaetzt. 4. Alles nur als Vorschlag mit Beleg (Textstelle) dem Moderator nennen und "
    "erst nach seiner Zustimmung zuordnen oder speichern.")


def _zeilen(s: Session, d: Dokument) -> dict:
    """Start and end of a transcription, to compare with a photo."""
    if d.art == "vokabeln":
        woerter = s.scalars(select(Vokabel).where(Vokabel.dokument_id == d.id)
                            .order_by(Vokabel.pos)).all()
        anfang = [f"{v.fremd} = {v.deutsch}" for v in woerter[:3]]
    else:
        text = d.rumpf_markdown.split("\n## Karten", 1)[0]
        anfang = [z.strip() for z in text.splitlines()
                  if z.strip() and not z.startswith("#")][:3]
    return {"anfang": anfang, "letzte_zeilen": seiten.letzte_zeilen(s, d)}


def heft_pruefen_info(s: Session, person_id: uuid.UUID, klasse: str, fach: str,
                      heft_nr: int | None = None) -> dict:
    k = _klasse(s, person_id, klasse)
    hefte = [h for h in scans.hefte(s, k, offen=heft_nr is None)
             if h.fach_id == fach and (heft_nr is None or h.nummer == heft_nr)]
    if not hefte:
        raise ToolError(f"Kein {'offenes ' if heft_nr is None else ''}Heft in {fach}"
                        f"{f' mit der Nummer {heft_nr}' if heft_nr else ''}.")
    stand = {y.id: a.stand for a in entwuerfe.arbeitsliste(s, k) for y in a.teile}
    ergebnis = []
    for h in hefte:
        st = heftkalender.heft_stand(s, k, h)
        fehlend = [t.isoformat() for _, felder in reversed(st.wochen) for f in felder
                   if f.zustand == "fehlt" for t in [f.tag]]
        ordnung = Heftstelle.seite.desc() if h.ordnung == "seite" else Heftstelle.datum.desc()
        folge = []
        for stelle in s.scalars(select(Heftstelle).where(Heftstelle.heft_id == h.id)
                                .order_by(ordnung.nulls_last())):
            teile = seiten.teile(s, stelle)
            if not teile:
                continue
            eintrag = {"stelle": seiten.stelle_text(stelle), "teile": len(teile),
                       "scans": sorted({str(y.original_id) for y in teile}),
                       "stand": stand.get(teile[0].id, "alter_stand")}
            if stelle.anschluss:
                eintrag["anschluss"] = seiten.ANSCHLUSS[stelle.anschluss] + (
                    f": {stelle.anschluss_notiz}" if stelle.anschluss_notiz else "")
            d = seiten.abschrift(s, h, stelle)
            if d is not None:
                eintrag.update(abschrift=f"{d.schluessel}.md", titel=d.titel,
                               **_zeilen(s, d))
            folge.append(eintrag)
            if len(folge) >= FOLGE:
                break
        offen = []
        for o in scans.liste(s, person_id, k, h.id):
            if o.gesperrt:
                continue
            liste = [{"seite": x.nr, "im_heft": seiten.stelle_teil_text(x),
                      "stand": stand.get(x.id, "alter_stand")} for x in _seiten_von(s, o)
                     if not x.ohne_abschrift and stand.get(x.id) in OFFEN]
            if liste:
                offen.append({"scan_id": str(o.id), "hochgeladen": _zeit(o.hochgeladen),
                              **_fenster_und_heft(s, k, o), "seiten": liste})
        ergebnis.append({"heft": _heft_name(h), **_heft_nr(h),
                         "ordnung": "nach Seite" if h.ordnung == "seite" else "nach Datum",
                         "stand": st.satz, "fehlende_stunden": fehlend,
                         "folge": list(reversed(folge)), "offene_scans": offen})
    return {"hefte": ergebnis, "ablauf": HEFT_PRUEFEN_ABLAUF}


def dopplungen_liste(s: Session, person_id: uuid.UUID, klasse: str,
                     fach: str | None = None) -> dict:
    from heftpilot_server import dopplungen
    k = _klasse(s, person_id, klasse)
    liste = [x.als_dict() for x in dopplungen.finden(s, k, fach)]
    return {"dopplungen": liste,
            "seite": f"{einstellungen().basis_url.rstrip('/')}/konto/scans/dopplungen"
                     f"?klasse={k.ordner}",
            "hinweis": "Nur Vorschläge – mit dem Moderator besprechen. Korrekturen als Entwurf "
                       "(`entwurf_speichern`); Scans oder Einträge löscht der Moderator im "
                       "Browser (Papierkorb)." if liste else "Keine Dopplungen gefunden."}


def heftstelle_info(s: Session, person_id: uuid.UUID, klasse: str, fach: str,
                    heftseite: int | None = None, datum: str | None = None,
                    heft: int | None = None) -> dict:
    k = _klasse(s, person_id, klasse)
    h, st, auch = _heft_fuer_stelle(s, k, fach, heft, heftseite, _datum(datum))
    ergebnis = {"heft": _heft_name(h), **_heft_nr(h), "stelle": (f"S. {heftseite}" if h.ordnung == "seite"
                                                  else datum), "gibt_es": st is not None,
                "staende": [], "abschrift": None}
    if auch:
        ergebnis["auch_in"] = [{"heft": _heft_name(x), **_heft_nr(x)} for x in auch]
        ergebnis["hinweis_heft"] = ("Diese Stelle gibt es in mehreren Heften – mit heft "
                                    "(Nummer) nachfragen, wenn ein anderes gemeint ist.")
    from heftpilot_server import themen
    ergebnis["themen"] = [{"themanummer": t.nummer, "thema": t.name}
                          for t in themen.themen(s, h)]
    if st is None:
        ergebnis["hinweis"] = KEIN_SCAN
        return ergebnis
    ergebnis["staende"] = [
        {"scan_id": str(x.original_id), "seite": x.nr, "teil": x.teil,
         "hochgeladen": _zeit(x.original.hochgeladen)}
        for x in seiten.staende(s, st)]
    # what to transcribe: per part the newest stand, in order
    ergebnis["teile"] = [{"teil": x.teil, "scan_id": str(x.original_id), "seite": x.nr}
                         for x in seiten.teile(s, st)]

    if not ergebnis["staende"]:
        ergebnis["hinweis"] = KEIN_SCAN
    d = seiten.abschrift(s, h, st)
    if d:
        ergebnis["abschrift"] = {"pfad": f"{d.schluessel}.md", "titel": d.titel,
                                 "letzte_zeilen": seiten.letzte_zeilen(s, d)}
        # a notebook page may hold two entries (two dates): name all of them
        alle = seiten.verbundene(s, s.scalars(select(ScanSeite).where(
            ScanSeite.heftstelle_id == st.id)).all())
        if len(alle) > 1:
            ergebnis["abschriften"] = [{"pfad": f"{x.schluessel}.md", "titel": x.titel}
                                       for x in alle]
    return ergebnis


def _heft_fuer_stelle(s: Session, k: Klasse, fach: str, nummer: int | None,
                      heftseite: int | None, datum: date | None
                      ) -> tuple[Heft, Heftstelle | None, list[Heft]]:
    """(notebook, spot, other notebooks with that spot) for `heftstelle`.
    Without a number: a page number asks the notebooks by page, a date
    those by date – the one that has the spot (newest scan first), else the
    open one of that kind. It took the open notebook before, so S. 6 of the
    vocabulary book was looked up in the workbook (28.10.2026)."""
    def holen(h: Heft) -> Heftstelle | None:
        try:
            return seiten.stelle_holen(s, h, heftseite, datum)
        except seiten.SeitenFehler as e:
            raise ToolError(str(e)) from None
    if nummer is not None:
        h = _heft(s, k, fach, nummer)
        return h, holen(h), []
    ordnung = "seite" if heftseite is not None else "datum"
    hefte = s.scalars(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach,
                                         Heft.ordnung == ordnung)
                      .order_by(Heft.abgeschlossen, Heft.nummer.desc())).all()
    if not hefte:
        h = _heft(s, k, fach)
        return h, holen(h), []
    gefunden = [(h, st) for h in hefte if (st := holen(h)) is not None and seiten.teile(s, st)]
    if not gefunden:
        return hefte[0], holen(hefte[0]), []
    gefunden.sort(key=lambda x: max(y.original.hochgeladen for y in seiten.teile(s, x[1])),
                  reverse=True)
    return gefunden[0][0], gefunden[0][1], [h for h, _ in gefunden[1:]]


KEIN_SCAN = ("Zu dieser Stelle liegt kein Scan im Archiv der Klasse. Wenn du von einem Foto "
             "im Chat abschreibst: Entwurf speichern und dem Moderator sagen, dass er "
             "dieselben Fotos auf der Freigabeseite hochlädt (in Claude Code: `upload_link` "
             "und curl), damit sie ins Archiv kommen (Vier-Augen-Prüfung, Weiter scannen).")
OHNE_SCAN = ("Mit diesem Entwurf ist kein Scan verknüpft. Stammt der Text von Fotos oder "
             "PDFs aus dem Chat: dem Moderator sagen, dass er dieselben Dateien auf der "
             "Freigabeseite hochlädt (Link unter „freigabe“) – sie kommen ins Scan-Archiv und "
             "gehören dann zu diesem Entwurf. Stammt er von einem Scan im Archiv "
             "(scans_im_archiv): mit scan_ids neu speichern.")
# a worksheet (quelle: arbeitsblatt): a publisher's sheet never goes into the
# archive – only the teacher's own with her consent (13.11.2026)
ARBEITSBLATT_OHNE_SCAN = (
    "Arbeitsblatt ohne Scan: Blätter aus Schulbuch, Arbeitsheft oder Kopiervorlage "
    "(Verlag) NICHT hochladen – dem Moderator sagen, dass er „ohne Scan“ freigibt. Nur ein "
    "eigenes Blatt der Lehrkraft, mit ihrer Zustimmung, darf auf der Freigabeseite "
    "hochgeladen werden (ohne Namen von Kindern).")


def _scans_der_stelle(s: Session, k: Klasse, fach: str, heftseite: int | None,
                      datum: date | None, nummer: int = 1) -> list[str] | None:
    """Scan ids of a spot (newest first), [] if there is none, None if the
    class has no notebook [nummer] for [fach] yet."""
    h = s.scalar(select(Heft).where(Heft.klasse_id == k.id, Heft.fach_id == fach,
                                    Heft.nummer == nummer))
    if h is None:
        return None
    try:
        st = seiten.stelle_holen(s, h, heftseite, datum)
    except seiten.SeitenFehler:
        return []
    return [str(x.original_id) for x in seiten.staende(s, st)] if st else []


def _zeit(t) -> str | None:
    """Times for the AI in local time with offset (2026-10-13T10:41+02:00),
    so it tells the moderator the time on their clock."""
    return ortszeit(t).isoformat(timespec="minutes") if t else None


def upload_link_text(s: Session, person_id: uuid.UUID, klasse: str, fach: str | None = None,
                     heft: int | None = None) -> dict:
    k = _klasse(s, person_id, klasse)
    h = _heft(s, k, fach, heft) if fach and heft is not None else None
    try:
        token, bis = scans.link_erzeugen(s, person_id, k, h, fach)
    except scans.ScanFehler as e:
        raise ToolError(str(e)) from None
    s.commit()
    link = f"{einstellungen().basis_url.rstrip('/')}/konto/hochladen/{token}"
    ergebnis = {"link": link, "gueltig_bis": _zeit(bis),
            # with the key: the AI repeats it, so a link for the wrong class
            # (e.g. the demo class) shows up before anybody uploads
            "fuer": f"Klasse {k.name} ({k.ordner})" + (f", {fach}" if fach else ""),
            "hinweis": "Den Link dem Moderator geben: am Handy öffnen, Fotos wählen, Häkchen "
                       "setzen, hochladen. Danach mit `scans` (ohne_stelle=true) weitermachen. "
                       "Den Link nicht in Abschriften oder Dateien schreiben.",
            "curl": f"curl -sS -H 'Accept: application/json' -F zustimmung=ja "
                    f"-F dateien=@seite1.jpg -F dateien=@seite2.jpg {link}",
            "zustimmung": "Mit zustimmung=ja bestätigt der Moderator: " + scans.ZUSTIMMUNG}
    p = s.get(Person, person_id)
    if not bedingungen.bestaetigt(p):
        # a person confirms the conditions, not the AI: once in the browser
        ergebnis["bedingungen"] = (
            "Der Moderator hat die Beitragsbedingungen noch nicht bestätigt. Er bestätigt sie "
            "einmal selbst im Browser (oder mit dem Häkchen auf der Seite des Links): "
            f"{einstellungen().basis_url.rstrip('/')}/konto/bedingungen – bitte nicht "
            "stellvertretend mit curl bestätigen.")
    if scans.ist_demo(k):
        ergebnis["achtung"] = ("Das ist die Demo-Klasse zum Ausprobieren – echte Heftseiten "
                               "gehören in die Klasse des Kindes. Mit `klassen` die richtige "
                               "Klasse wählen, wenn das nicht gewollt ist.")
    return ergebnis


def mit_ki(markdown: str, programm: str | None) -> str:
    """A draft from an AI program says so in its header (ki: <program>), so
    approval and pages can show „KI-Vorschlag“; an existing ki: stays."""
    kopf, _ = fmt.kopf_lesen(markdown)
    name = " ".join((programm or "").split())[:60] or "KI-Programm"
    if kopf is None or "ki" in kopf:
        return markdown
    ende = markdown.find("\n---", 4)
    return f"{markdown[:ende]}\nki: {name}{markdown[ende:]}"


def entwurf_speichern_text(s: Session, person_id: uuid.UUID, inhalte: Path, klasse: str,
                           pfad: str, markdown: str, scan_ids: list[str] | None = None,
                           programm: str | None = None) -> dict:
    k = _klasse(s, person_id, klasse)
    markdown = mit_ki(markdown, programm)
    try:
        e, pruefung = entwuerfe.speichern(s, person_id, k, inhalte, pfad, markdown, scan_ids)
    except entwuerfe.EntwurfFehler as f:
        raise ToolError(str(f)) from None
    s.commit()
    vier = entwuerfe.moderatoren(s, k) > 1
    archiv = {"hinweise": list(pruefung["hinweise"])}
    _eintrag_hinweis(s, k, pruefung.get("kopf"), e.pfad, archiv["hinweise"])
    naechster = ("Ein anderer Moderator der Klasse gibt den Entwurf im Browser frei "
                 "(Vier-Augen-Prinzip)." if vier else
                 "Den Link öffnen, prüfen und im Browser freigeben.")
    blatt = (pruefung.get("kopf") or {}).get("quelle") == "arbeitsblatt"
    if not e.scans and blatt:
        archiv["hinweise"] = [h for h in archiv["hinweise"]
                              if KEIN_SCAN not in h and ARBEITSBLATT_OHNE_SCAN not in h]
        archiv["hinweise"].append("HINWEIS " + ARBEITSBLATT_OHNE_SCAN)
        archiv.pop("scans_im_archiv", None)        # the notebook's photos are not the sheet
        naechster = ("Ein Verlagsblatt bleibt ohne Scan – beim Freigeben „ohne Scan“ "
                     "bestätigen. " + naechster)
    elif not e.scans:
        _archiv_hinweis(s, k, pruefung.get("kopf"), archiv)
        archiv["hinweise"] = [h for h in archiv["hinweise"] if KEIN_SCAN not in h]
        archiv["hinweise"].append("HINWEIS " + OHNE_SCAN)
        naechster = ("Zuerst auf der Freigabeseite (Link) die Fotos der Heftseite hochladen "
                     "– sie sind nicht auf dem Server. " + naechster)
    antwort = {"entwurf_id": str(e.id), "pfad": e.pfad,
               "art": "Änderung" if e.basis_version else "neu",
               "freigabe": f"{einstellungen().basis_url.rstrip('/')}/konto/entwuerfe/{e.id}",
               "hinweise": archiv["hinweise"],
               "naechster_schritt": naechster,
               "quelle": ("Freigabe schreibt in die Datenbank" if k.quelle == "db" else
                          "nach der Freigabe die Datei herunterladen und ins Klassen-Repo "
                          "übernehmen")}
    if not e.scans and "scans_im_archiv" in archiv:
        antwort["scans_im_archiv"] = archiv["scans_im_archiv"]
    # several drafts waiting: one page to approve them all (12.11.2026)
    offen = s.scalar(select(func.count()).select_from(Entwurf).where(
        Entwurf.klasse_id == k.id, Entwurf.status == "offen", Entwurf.geloescht.is_(None)))
    if offen > 1:
        antwort["alle_freigeben"] = (f"{einstellungen().basis_url.rstrip('/')}/konto/entwuerfe/"
                                     f"alle?klasse={k.ordner}")
        antwort["naechster_schritt"] += (f" Es warten {offen} Entwürfe – alle auf einer Seite: "
                                         "„alle_freigeben“ (dem Moderator diesen einen Link "
                                         "geben).")
    return antwort


def stundenplan_lesen(s: Session, person_id: uuid.UUID, klasse: str) -> dict:
    """The timetable of a class as lessons (tag, stunde, fach, lernstoff):
    one entry per group, so a lesson can come more than once."""
    from heftpilot_server import heftdienst
    k = _klasse(s, person_id, klasse)
    stunden = [{"tag": heftdienst.TAGE[t], "stunde": nr, "fach": text,
                "lernstoff": fach is not None}
               for nr, tage in sorted(heftdienst.raster(s, k).items())
               for t, liste in sorted(tage.items()) for fach, text in liste]
    return {"klasse": k.ordner, "stunden": stunden,
            "faecher": [name for _, name in heftdienst.alle_faecher(s)],
            "kalender_abo": bool(k.webuntis_ical),
            "hinweis": "lernstoff=false: Stunde ohne Heft (Sport, Lernzeit …), die Heftcrew "
                       "fragt dort nie nach einem Foto. Kleine Änderungen mit "
                       "stunde_hinzufuegen, stunde_aendern, stunde_entfernen; "
                       "stundenplan_setzen ersetzt den ganzen Plan. Alle mit trockenlauf=true "
                       "zuerst prüfen."}


def _plan(s: Session, k: Klasse) -> dict[tuple[int, int], list[tuple[str | None, str]]]:
    from heftpilot_server import heftdienst
    return {(nr, t): liste for nr, tage in heftdienst.raster(s, k).items()
            for t, liste in tage.items()}


def _eingabe(s: Session, stunden: list[dict], ohne_lernstoff: bool, fach_noetig: bool = True
             ) -> tuple[list[tuple[tuple[int, int], list[tuple[str | None, str]]]], list[str]]:
    """Checks every entry {tag, stunde, fach}: ((lesson, weekday), parts) in
    the given order, plus all errors at once (unknown subjects with similar
    ones). fach may hold several groups split by "/"."""
    from heftpilot_server import heftdienst
    erg, fehler = [], []
    for i, x in enumerate(stunden or [], 1):
        x = x if isinstance(x, dict) else {}
        tag = str(x.get("tag", "")).strip()[:2].capitalize()
        try:
            nr = int(str(x.get("stunde", "")).strip().rstrip("."))
        except ValueError:
            nr = 0
        liste = heftdienst.teile(s, str(x.get("fach") or ""))
        if tag not in heftdienst.TAGE or not 1 <= nr <= heftdienst.STUNDEN:
            fehler.append(f"Eintrag {i}: tag Mo|Di|Mi|Do|Fr und stunde 1–"
                          f"{heftdienst.STUNDEN} nötig (bekommen: {x.get('tag')!r}, "
                          f"{x.get('stunde')!r})")
            continue
        if fach_noetig and not liste:
            fehler.append(f"Eintrag {i} ({tag} {nr}.): fach fehlt")
            continue
        if not ohne_lernstoff:
            for fach, text in liste:
                if fach is None:
                    vorschlag = heftdienst.aehnliche(s, text)
                    fehler.append(f"Eintrag {i} ({tag} {nr}.): „{text}“ ist kein Fach mit Heft"
                                  + (f" – gemeint: {' oder '.join(vorschlag)}?" if vorschlag
                                     else ""))
        erg.append(((nr, heftdienst.TAGE.index(tag)), liste))
    return erg, fehler


def _fehler(fehler: list[str], s: Session) -> ToolError:
    from heftpilot_server import heftdienst
    return ToolError(
        "Stundenplan nicht gespeichert (nichts geändert):\n" + "\n".join(fehler) +
        "\nFächer mit Heft: " + ", ".join(n for _, n in heftdienst.alle_faecher(s)) +
        "\nStunden ohne Heft (Sport, Religion, Lernzeit …) mit ohne_lernstoff=true "
        "übernehmen – sie stehen dann als Text im Plan, ohne Foto-Erinnerung.")


def _anwenden(s: Session, person_id: uuid.UUID, k: Klasse,
              neu: dict[tuple[int, int], list[tuple[str | None, str]]],
              trockenlauf: bool) -> dict:
    """Differences to the saved plan; saves [neu] unless [trockenlauf]."""
    from heftpilot_server import heftdienst
    alt = _plan(s, k)
    ort = lambda nr_tag: {"tag": heftdienst.TAGE[nr_tag[1]], "stunde": nr_tag[0]}  # noqa: E731
    unterschiede = {"neu": [], "geaendert": [], "entfernt": []}
    for nr_tag in sorted(set(alt) | set(neu)):
        a, n = (heftdienst.zelle_text(x.get(nr_tag, [])) for x in (alt, neu))
        if a == n:
            continue
        if not a:
            unterschiede["neu"].append({**ort(nr_tag), "fach": n})
        elif not n:
            unterschiede["entfernt"].append({**ort(nr_tag), "fach": a})
        else:
            unterschiede["geaendert"].append({**ort(nr_tag), "vorher": a, "nachher": n})
    ohne = sorted({t for liste in neu.values() for f, t in liste if f is None})
    try:
        heftdienst.stundenplan_pruefen(s, person_id, k)
    except heftdienst.DienstFehler as f:
        raise ToolError(str(f)) from None
    zahl = sum(len(x) for x in unterschiede.values())
    if trockenlauf:
        return {"klasse": k.ordner, "trockenlauf": True, "gespeichert": False,
                "unterschiede": unterschiede, "ohne_lernstoff": ohne,
                "hinweis": ("Nichts gespeichert. " + (
                    "Keine Änderung." if not zahl else
                    "Dem Nutzer die Unterschiede zeigen; zum Speichern denselben Aufruf "
                    "mit trockenlauf=false."))}
    if zahl:
        try:
            heftdienst.stundenplan_setzen(s, person_id, k,
                                          {x: heftdienst.zelle_text(liste)
                                           for x, liste in neu.items() if liste})
        except heftdienst.DienstFehler as f:
            s.rollback()
            raise ToolError(str(f)) from None
        s.commit()
    seite = f"{einstellungen().basis_url.rstrip('/')}/konto/heftdienst/?klasse={k.ordner}"
    return {**stundenplan_lesen(s, person_id, k.ordner), "gespeichert": bool(zahl),
            "unterschiede": unterschiede, "ohne_lernstoff": ohne,
            "pruefen": f"{seite}#stundenplan",
            "hinweis": "Bitte den Plan im Browser prüfen (Link) – dort lässt er sich "
                       "auch korrigieren." if zahl else "Keine Änderung."}


def stundenplan_setzen_text(s: Session, person_id: uuid.UUID, klasse: str,
                            stunden: list[dict], ohne_lernstoff: bool = False,
                            trockenlauf: bool = False) -> dict:
    """Replace the whole timetable by [stunden] ({tag, stunde, fach}; several
    entries of one lesson are its groups); like the grid in the browser."""
    k = _klasse(s, person_id, klasse)
    eingabe, fehler = _eingabe(s, stunden, ohne_lernstoff)
    if fehler:
        raise _fehler(fehler, s)
    neu: dict = {}
    for nr_tag, liste in eingabe:
        neu.setdefault(nr_tag, []).extend(x for x in liste if x not in neu[nr_tag])
    return _anwenden(s, person_id, k, neu, trockenlauf)


def stunde_hinzufuegen_text(s: Session, person_id: uuid.UUID, klasse: str,
                            stunden: list[dict], ohne_lernstoff: bool = False,
                            trockenlauf: bool = False) -> dict:
    """Add groups to lessons; what a lesson has already stays."""
    k = _klasse(s, person_id, klasse)
    eingabe, fehler = _eingabe(s, stunden, ohne_lernstoff)
    if fehler:
        raise _fehler(fehler, s)
    neu = _plan(s, k)
    for nr_tag, liste in eingabe:
        neu.setdefault(nr_tag, []).extend(x for x in liste if x not in neu[nr_tag])
    return _anwenden(s, person_id, k, neu, trockenlauf)


def stunde_aendern_text(s: Session, person_id: uuid.UUID, klasse: str,
                        stunden: list[dict], ohne_lernstoff: bool = False,
                        trockenlauf: bool = False) -> dict:
    """Replace what the given lessons hold (entries of one lesson together);
    other lessons stay."""
    k = _klasse(s, person_id, klasse)
    eingabe, fehler = _eingabe(s, stunden, ohne_lernstoff)
    if fehler:
        raise _fehler(fehler, s)
    neu, ersetzt = _plan(s, k), set()
    for nr_tag, liste in eingabe:
        if nr_tag not in ersetzt:
            neu[nr_tag], ersetzt = [], ersetzt | {nr_tag}
        neu[nr_tag].extend(x for x in liste if x not in neu[nr_tag])
    return _anwenden(s, person_id, k, neu, trockenlauf)


def stunde_entfernen_text(s: Session, person_id: uuid.UUID, klasse: str,
                          stunden: list[dict], trockenlauf: bool = False) -> dict:
    """Empty lessons, or with fach only that group of the lesson."""
    from heftpilot_server import heftdienst
    k = _klasse(s, person_id, klasse)
    eingabe, fehler = _eingabe(s, stunden, True, fach_noetig=False)
    neu = _plan(s, k)
    for i, (nr_tag, liste) in enumerate(eingabe, 1):
        da = neu.get(nr_tag, [])
        wo = f"{heftdienst.TAGE[nr_tag[1]]} {nr_tag[0]}."
        if not liste:
            if not da:
                fehler.append(f"{wo}: steht nichts im Plan")
            neu[nr_tag] = []
            continue
        for teil in liste:
            if teil in da:
                da = [x for x in da if x != teil]
            else:
                fehler.append(f"{wo}: „{teil[1]}“ steht dort nicht (dort: "
                              f"{heftdienst.zelle_text(da) or 'nichts'})")
        neu[nr_tag] = da
    if fehler:
        raise ToolError("Stundenplan nicht gespeichert (nichts geändert):\n" + "\n".join(fehler))
    return _anwenden(s, person_id, k, neu, trockenlauf)


WIRKUNG = {"ausfall": "kein Foto nötig", "nichts": "kein Foto nötig",
           "vertretung": "Foto weiter nötig, Hinweis „Vertretung“ für die Heftcrew"}


def _aenderung_dict(m, namen: dict) -> dict:
    from heftpilot_server import heftdienst
    return {"datum": m.tag.isoformat(), "tag": heftdienst.TAGE[m.tag.weekday()],
            "stunde": m.stunde, "fach": namen.get(m.fach_id) if m.fach_id else None,
            "art": m.art, "quelle": "gemeldet"}


def aenderungen_liste(s: Session, person_id: uuid.UUID, klasse: str, von: str | None = None,
                      bis: str | None = None) -> dict:
    """One-off changes of a class from [von] to [bis] (both included;
    default today and the next 13 days): reported ones and cancellations
    from the calendar subscription."""
    from heftpilot_server import heftdienst, webuntis
    k = _klasse(s, person_id, klasse)
    anfang = _datum(von) or heftdienst.heute()
    ende = _datum(bis) or anfang + timedelta(days=13)
    if ende < anfang:
        raise ToolError("bis liegt vor von.")
    namen = dict(heftdienst.alle_faecher(s))
    liste = [_aenderung_dict(m, namen) for m in heftdienst.meldungen(s, k, anfang, ende)]
    liste += [{"datum": st.tag.isoformat(), "tag": heftdienst.TAGE[st.tag.weekday()],
               "beginn": st.beginn, "fach": namen.get(st.fach_id, st.fach_id), "art": "ausfall",
               "quelle": "kalender"} for st in webuntis.entfallen(s, k, anfang, ende)]
    liste.sort(key=lambda x: (x["datum"], x.get("stunde") or 0, x.get("beginn") or ""))
    return {"klasse": k.ordner, "von": anfang.isoformat(), "bis": ende.isoformat(),
            "aenderungen": liste, "kalender_abo": bool(k.webuntis_ical),
            "hinweis": "Änderungen gelten nur für ihr Datum, der Wochenplan bleibt. "
                       "ausfall/nichts: kein Foto nötig; vertretung: Foto weiter nötig, mit "
                       "Hinweis. stunde leer: alle Stunden des Fachs an dem Tag; fach leer: "
                       "ganzer Tag. quelle kalender: aus dem Kalender-Abo, ändert sich dort."}


def _speichern(s: Session, k: Klasse, trockenlauf: bool, erg: list, fehler: list[str],
               titel: str) -> bool:
    if fehler:
        s.rollback()
        raise ToolError(f"{titel}:\n" + "\n".join(fehler))
    if trockenlauf or not erg:
        s.rollback()
        return False
    s.commit()
    return True


def aenderung_setzen_text(s: Session, person_id: uuid.UUID, klasse: str,
                          aenderungen_: list[dict], trockenlauf: bool = False) -> dict:
    """Enter or overwrite one-off changes ({datum, stunde|stunden, fach,
    art}), e.g. from a screenshot of the school portal: all or nothing; the
    weekly timetable stays. Lessons without notebook and subjects without
    Heftcrew are skipped (no photo is asked for there)."""
    from heftpilot_server import heftdienst
    k = _klasse(s, person_id, klasse)
    mit_dienst = set(k.heftdienst_faecher or [])
    namen = dict(heftdienst.alle_faecher(s))
    plan = heftdienst.raster(s, k)
    gueltig, uebersprungen, hinweise, fehler = [], [], [], []
    for i, x in enumerate(aenderungen_ or [], 1):
        x = x if isinstance(x, dict) else {}
        try:
            tag = _datum(str(x.get("datum") or "").strip())
        except ToolError:
            tag = None
        art = str(x.get("art") or "ausfall").strip().lower()
        roh = str(x.get("fach") or "").strip()
        fach = heftdienst._fach_zu(s, roh) if roh else None
        roh_stunden = x.get("stunden") if x.get("stunden") is not None else x.get("stunde")
        roh_stunden = roh_stunden if isinstance(roh_stunden, list) else (
            [] if roh_stunden in (None, "") else [roh_stunden])
        try:
            stunden_ = sorted({int(str(n).strip().rstrip(".")) for n in roh_stunden})
        except ValueError:
            stunden_ = [0]
        wo = f"Änderung {i}"
        if tag is None:
            fehler.append(f"{wo}: datum als JJJJ-MM-TT nötig (bekommen: {x.get('datum')!r})")
        elif art not in heftdienst.ARTEN:
            fehler.append(f"{wo}: art ausfall|vertretung|nichts (bekommen: {art!r})")
        elif tag.weekday() > 4:
            fehler.append(f"{wo}: {tag:%d.%m.%Y} ist kein Schultag")
        elif any(not 1 <= n <= heftdienst.STUNDEN for n in stunden_):
            fehler.append(f"{wo}: stunde 1–{heftdienst.STUNDEN} (bekommen: {roh_stunden!r})")
        elif not roh and (art != "ausfall" or stunden_):
            fehler.append(f"{wo}: fach nötig (ohne fach nur art ausfall für den ganzen Tag)")
        elif roh and fach is None:
            uebersprungen.append(f"{tag:%d.%m.} {roh}: kein Fach mit Heft – nichts nötig")
        elif fach and fach not in mit_dienst:
            uebersprungen.append(f"{tag:%d.%m.} {namen[fach]}: nicht in der Heftcrew – "
                                 "nichts nötig")
        else:
            for n in stunden_ or [None]:
                if n and fach and not k.webuntis_ical and fach not in {
                        f for f, _ in plan.get(n, {}).get(tag.weekday(), [])}:
                    dort = heftdienst.zelle_text(plan.get(n, {}).get(tag.weekday(), []))
                    hinweise.append(f"{tag:%d.%m.} {n}. Std.: laut Wochenplan "
                                    f"{dort or 'nichts'}, nicht {namen[fach]} – Screenshot "
                                    "oder Plan prüfen")
                gueltig.append((tag, fach, n, art))
    erg = []
    for tag, fach, n, art in gueltig:
        if fach and s.get(Fach, fach) is None:        # known, but no row yet
            s.add(Fach(id=fach, name=namen[fach]))
            s.flush()
        try:
            heftdienst.ausfall_setzen(s, person_id, k, tag, fach, art, n)
        except heftdienst.DienstFehler as f:
            fehler.append(f"{tag:%d.%m.} {namen.get(fach, 'ganzer Tag')}: {f}")
            continue
        erg.append({"datum": tag.isoformat(), "tag": heftdienst.TAGE[tag.weekday()],
                    "stunde": n, "fach": namen[fach] if fach else None, "art": art,
                    "wirkung": WIRKUNG[art]})
    gespeichert = _speichern(s, k, trockenlauf, erg, fehler, "Nichts eingetragen")
    return {"klasse": k.ordner, "gespeichert": gespeichert, "trockenlauf": trockenlauf,
            "aenderungen": erg, "uebersprungen": uebersprungen, "hinweise": hinweise,
            "hinweis": ("Nichts gespeichert – dem Nutzer die erkannten Änderungen zeigen, nach "
                        "Bestätigung denselben Aufruf mit trockenlauf=false." if trockenlauf
                        else "Eingetragen; der Wochenplan bleibt unverändert." if gespeichert
                        else "Nichts zu tun.") +
                       (" Die Klasse hat ein Kalender-Abo: Ausfälle daraus kommen jede Nacht "
                        "von selbst." if k.webuntis_ical else "")}


def aenderung_entfernen_text(s: Session, person_id: uuid.UUID, klasse: str, datum: str,
                             stunde: int | None = None, fach: str | None = None,
                             trockenlauf: bool = False) -> dict:
    """Remove the reported changes of a day – all, or only those of
    [stunde] and/or [fach]."""
    from heftpilot_server import heftdienst
    k = _klasse(s, person_id, klasse)
    tag = _datum(str(datum or "").strip())
    if tag is None:
        raise ToolError("datum als JJJJ-MM-TT nötig")
    namen = dict(heftdienst.alle_faecher(s))
    fach_id = heftdienst._fach_zu(s, fach) if fach else None
    if fach and fach_id is None:
        raise ToolError(f"„{fach}“ ist kein Fach mit Heft – dafür gibt es keine Änderungen.")
    alle = heftdienst.meldungen(s, k, tag, tag)
    treffer = [m for m in alle if (stunde is None or m.stunde == stunde)
               and (fach_id is None or m.fach_id == fach_id)]
    if not treffer:
        da = "; ".join(f"{x['stunde'] or 'alle'}. Std. {x['fach'] or 'ganzer Tag'} {x['art']}"
                       .replace("alle. Std.", "alle Std.")
                       for x in (_aenderung_dict(m, namen) for m in alle))
        raise ToolError(f"Am {tag:%d.%m.%Y} gibt es keine passende Änderung (dort: "
                        f"{da or 'keine'}).")
    erg = [_aenderung_dict(m, namen) for m in treffer]
    for m in treffer:
        heftdienst.ausfall_setzen(s, person_id, k, m.tag, m.fach_id, None, m.stunde)
    gespeichert = _speichern(s, k, trockenlauf, erg, [], "")
    return {"klasse": k.ordner, "gespeichert": gespeichert, "trockenlauf": trockenlauf,
            "entfernt": erg,
            "hinweis": "Nichts gespeichert – zum Entfernen denselben Aufruf mit "
                       "trockenlauf=false." if trockenlauf else "Entfernt."}


EINLADEN_MAX = 60


def abgleich_liste(s: Session, person_id: uuid.UUID, klasse: str, mails: list[str]) -> dict:
    """Compare the contact list of the class (mail addresses) with members
    and open invitations – read only: sends and stores nothing."""
    from heftpilot_server import konten, mitglieder
    k = _klasse(s, person_id, klasse)
    if len(mails or []) > 200:
        raise ToolError("Höchstens 200 Adressen auf einmal.")
    leute = {m.person.email: m for m in mitglieder.mitglieder(s, k)}
    offen = {e.email: e for e in mitglieder.offene(s, k)}
    erg = {"mitglied": [], "eingeladen": [], "fehlt": [], "ungueltig": []}
    gesehen = set()
    for roh in mails or []:
        try:
            m = konten.mail_normal(str(roh))
        except konten.KontoFehler:
            erg["ungueltig"].append(str(roh))
            continue
        gesehen.add(m)
        if m in leute:
            erg["mitglied"].append({"mail": m, "rollen": sorted(
                mitglieder.ROLLEN.get(r, r) for r in leute[m].rollen if r in mitglieder.ROLLEN)})
        elif m in offen:
            erg["eingeladen"].append({"mail": m, "bis": f"{offen[m].gueltig_bis:%d.%m.%Y}"})
        else:
            erg["fehlt"].append(m)
    # families in the class that are not on the list (teachers are not on it)
    erg["nicht_auf_liste"] = [{"name": x.person.anzeigename, "mail": mail_}
                              for mail_, x in sorted(leute.items())
                              if mail_ not in gesehen and x.rollen & {"eltern", "schueler"}]
    erg["hinweis"] = ("Nur gelesen, nichts verschickt. Fehlende mit „einladen“ einladen – "
                      "nur wer einverstanden ist; wer nicht mehr in der Klasse ist, entfernt "
                      "ein Moderator im Browser unter Mitglieder.")
    return erg


def einladen_liste(s: Session, person_id: uuid.UUID, klasse: str,
                   personen: list[dict]) -> dict:
    """Invite a list of people to a class like the members page: each with
    mail, name, rolle (eltern, schueler with ab16, moderator, lehrkraft with
    faecher/klassenleitung); every invitation on its own – one that fails
    does not stop the others. Sends the mails."""
    from heftpilot_server import heftdienst, mitglieder
    from heftpilot_server.models import Person
    k = _klasse(s, person_id, klasse)
    if not personen or len(personen) > EINLADEN_MAX:
        raise ToolError(f"Bitte 1 bis {EINLADEN_MAX} Personen auf einmal.")
    von = s.get(Person, person_id).anzeigename
    basis = einstellungen().basis_url.rstrip("/")
    ergebnis = []
    for x in personen:
        mail_ = str(x.get("mail", "")).strip()
        faecher = [heftdienst._fach_zu(s, str(f)) or str(f) for f in x.get("faecher") or []]
        try:
            e, token = mitglieder.einladen(
                s, person_id, k, mail_, str(x.get("name", "")),
                str(x.get("rolle", "eltern")), bool(x.get("ab16")), faecher,
                bool(x.get("klassenleitung")),
                str(x.get("anrede") or "").strip().lower() or None)
        except mitglieder.MitgliedFehler as f:
            s.rollback()
            ergebnis.append({"mail": mail_, "ok": False, "fehler": str(f)})
            continue
        gesendet = mitglieder.einladung_schicken(s, e, k, von,
                                                 f"{basis}/konto/einladung/{token}")
        s.commit()
        ergebnis.append({"mail": e.email, "ok": True, "rolle": mitglieder.ROLLEN[e.rolle],
                         "anrede": e.anrede,
                         **({} if gesendet else {"hinweis": "Mail ging nicht raus"})})
    return {"klasse": k.ordner, "eingeladen": sum(1 for x in ergebnis if x["ok"]),
            "ergebnis": ergebnis,
            "hinweis": f"Einladungen gelten {mitglieder.GUELTIG_TAGE} Tage; offene stehen "
                       f"im Browser unter Mitglieder: {basis}/konto/mitglieder/?klasse={k.ordner}"}


def entwuerfe_liste(s: Session, person_id: uuid.UUID, klasse: str) -> list[dict]:
    k = _klasse(s, person_id, klasse)
    return [{"entwurf_id": str(e.id), "pfad": e.pfad, "status": e.status,
             "art": "Änderung" if e.basis_version else "neu",
             "geaendert": _zeit(e.geaendert),
             "kommentar": e.kommentar}
            for e in entwuerfe.liste(s, person_id) if e.klasse_id == k.id]


def weiter_liste(s: Session, person_id: uuid.UUID, klasse: str) -> list[dict]:
    k = _klasse(s, person_id, klasse)
    return [{"heft": _heft_name(w.heft), **_heft_nr(w.heft), "vorschlag": w.vorschlag,
             "zuletzt": seiten.stelle_text(w.stelle) if w.stelle else None,
             "letzter_scan": str(w.seite.original_id) if w.seite else None,
             "unten_leer": w.unten_leer, "letzte_zeilen": w.zeilen,
             "abschrift": f"{w.abschrift.schluessel}.md" if w.abschrift else None,
             "seiten_ohne_stelle": w.ohne_stelle}
            for w in seiten.weiter_scannen(s, scans.hefte(s, k, offen=True))]


def _hervorhebung_dict(h) -> dict:
    ziele = []
    for z in h.ziele:
        if z.thema is not None:
            ziele.append({"art": "thema", "fach": z.thema.heft.fach_id,
                          "heft": z.thema.heft.nummer, "themanummer": z.thema.nummer,
                          "thema": z.thema.name})
        elif z.dokument is not None:
            ziele.append({"art": "eintrag", "pfad": f"{z.dokument.schluessel}.md",
                          "titel": z.dokument.titel})
    return {"id": str(h.id), "anlass": h.anlass, "bis": h.bis.isoformat(),
            "art": "wochenplan" if h.plan else "anlass", "vorbei": h.bis < date.today(),
            "ziele": ziele}


def hervorhebungen_liste(s: Session, person_id: uuid.UUID, klasse: str,
                         vergangene: bool = True) -> list[dict]:
    """Running ones (next end date first), then the past ones as the history."""
    from heftpilot_server import hervorheben
    k = _klasse(s, person_id, klasse)
    return [_hervorhebung_dict(h) for h in hervorheben.alle(s, k)
            if vergangene or h.bis >= date.today()]


def _ziele_suchen(s: Session, k: Klasse, themen: list[dict], eintraege: list[str]):
    from heftpilot_server.models import Thema
    ts, ds, fehler = [], [], []
    for x in themen or []:
        t = s.scalar(select(Thema).join(Heft, Thema.heft_id == Heft.id).where(
            Heft.klasse_id == k.id, Heft.fach_id == str(x.get("fach", "")),
            Heft.nummer == int(x.get("heft") or 1),
            Thema.nummer == str(x.get("themanummer", ""))))
        if t is None:
            fehler.append(f"Thema nicht gefunden: {x} (fach, heft, themanummer wie bei "
                          "„heftstelle“)")
        else:
            ts.append(t)
    for pfad in eintraege or []:
        d = entwuerfe.dokument_zu(s, k, pfad)
        if d is None or d.status != "freigegeben":
            fehler.append(f"Eintrag {pfad} gibt es nicht oder er ist nicht freigegeben "
                          "(siehe „eintraege“).")
        else:
            ds.append(d)
    return ts, ds, fehler


def vorschlag_grundlage(s: Session, k: Klasse) -> dict:
    """What a proposal for highlights must look at: the timetable (lessons
    per week and subject, with a lesson count the plan can weigh) and the dates
    of the tests (running occasions, nearest first)."""
    from heftpilot_server import hervorheben
    stunden = hervorheben.stunden_je_fach(s, k)
    heute = date.today()
    termine = [{"anlass": h.anlass, "bis": h.bis.isoformat(), "in_tagen": (h.bis - heute).days,
                "themen": len([z for z in h.ziele if z.thema_id]),
                "eintraege": len([z for z in h.ziele if z.dokument_id])}
               for h in hervorheben.alle(s, k) if h.bis >= heute and not h.plan]
    # the same proposal as on the page „Wochenplan“: for this week if no plan
    # runs, else for the next one (23.11.2026)
    woche = hervorheben.montag(heute)
    if hervorheben.plan_laeuft(s, k, heute):
        woche += timedelta(weeks=1)
    vorschlag = [{"pfad": f"{d.schluessel}.md", "titel": d.titel, "fach": d.fach_id,
                  "grund": grund} for d, grund in hervorheben.vorschlag(s, k, woche)]
    return {"stunden_pro_woche": dict(sorted(stunden.items(), key=lambda x: -x[1])),
            "schulaufgaben_und_termine": termine,
            "vorschlag_wochenplan": {"woche_ab": woche.isoformat(),
                                     "kw": woche.isocalendar()[1], "eintraege": vorschlag},
            "hinweis": "Für einen Wochenplan „vorschlag_wochenplan“ nehmen (wie auf der "
                       "Seite „Wochenplan“: Termine der nächsten zwei Wochen zuerst, dann "
                       "Neues aus dem Unterricht, dann Wiederholung, je Fach nach den "
                       "Stunden; jeder Eintrag mit Grund) und dem Nutzer mit den Gründen "
                       "zeigen. Ändert er etwas: Fächer ohne Stunde weglassen, mehr "
                       "Stunden = mehr Gewicht."}


def _app_aktualisieren(s: Session, k) -> dict:
    """After a change of the occasions: build the packages again, so the app
    shows it (as the page „Hervorheben“ does). A class from a repo, or a
    failure: only a hint, the change stays (22.11.2026: before, the app saw
    an occasion set by MCP only after the next approval)."""
    if k.quelle != "db":
        return {}
    from heftpilot_server import ausgabe
    try:
        ausgabe.veroeffentlichen(s, k, einstellungen().www, einstellungen().inhalte)
    except (ausgabe.AusgabeFehler, LookupError, OSError) as f:
        return {"hinweis_app": f"Gespeichert – die App sieht es erst nach dem nächsten "
                               f"Bauen der Pakete: {f}"}
    return {"app": "Pakete neu gebaut – die App zeigt es nach „Neue Inhalte“."}


def hervorhebung_setzen_text(s: Session, person_id: uuid.UUID, klasse: str, anlass: str,
                             bis: str, wochenplan: bool = False, themen: list[dict] = (),
                             eintraege: list[str] = (), id: str | None = None) -> dict:
    """New occasion or weekly plan, or (with [id]) change anlass and date of an
    existing one and add the targets; targets come in the order given."""
    from heftpilot_server import hervorheben
    from heftpilot_server.models import Hervorhebung
    k = _klasse(s, person_id, klasse)
    ts, ds, fehler = _ziele_suchen(s, k, list(themen), list(eintraege))
    if fehler:
        raise ToolError("Nichts gespeichert:\n" + "\n".join(fehler))
    try:
        if id:
            try:
                h = s.get(Hervorhebung, uuid.UUID(id))
            except ValueError:
                h = None
            if h is None or h.klasse_id != k.id:
                raise ToolError(f"Die Hervorhebung {id} gibt es nicht (siehe „hervorhebungen“).")
            hervorheben.aendern(s, person_id, h, anlass, bis)
        else:
            h = hervorheben.anlegen(s, person_id, k, anlass, bis, plan=wochenplan)
        neu = hervorheben.hinzufuegen(s, person_id, h, ts, ds)
    except hervorheben.HervorhebenFehler as e:
        s.rollback()
        raise ToolError(str(e)) from None
    s.commit()
    warnungen = hervorheben.plan_hinweise(h)
    return {**_hervorhebung_dict(h), "neue_ziele": neu,
            **({"hinweise": warnungen} if warnungen else {}), **_app_aktualisieren(s, k)}


def hervorhebung_ziele_entfernen_text(s: Session, person_id: uuid.UUID, klasse: str, id: str,
                                      themen: list[dict] = (), eintraege: list[str] = (),
                                      faecher: list[str] = ()) -> dict:
    """Take single topics or entries (or all of some subjects) out of an
    occasion or plan; it keeps its id – the app keeps what was practised in
    the plan (23.11.2026: deleting and creating it again lost that)."""
    from heftpilot_server import hervorheben
    from heftpilot_server.models import Hervorhebung
    k = _klasse(s, person_id, klasse)
    try:
        h = s.get(Hervorhebung, uuid.UUID(id))
    except ValueError:
        h = None
    if h is None or h.klasse_id != k.id:
        raise ToolError(f"Die Hervorhebung {id} gibt es nicht (siehe „hervorhebungen“).")
    faecher = {str(f).strip().lower() for f in faecher or []}
    pfade = {str(p).removesuffix(".md") for p in eintraege or []}
    themen_s = {(str(x.get("fach", "")), int(x.get("heft") or 1), str(x.get("themanummer", "")))
                for x in themen or []}
    weg, getroffen = [], set()
    for z in list(h.ziele):
        if z.thema is not None:
            schluessel = (z.thema.heft.fach_id, z.thema.heft.nummer, z.thema.nummer)
            if schluessel in themen_s or z.thema.heft.fach_id in faecher:
                getroffen.add(schluessel)
                weg.append((z, f"Thema {z.thema.nummer} {z.thema.name}"))
        elif z.dokument is not None:
            if z.dokument.schluessel in pfade or z.dokument.fach_id in faecher:
                getroffen.add(z.dokument.schluessel)
                weg.append((z, f"{z.dokument.schluessel}.md"))
    fehlt = [f"{p}.md" for p in pfade if p not in getroffen] + \
            [str(t) for t in themen_s if t not in getroffen]
    if not weg:
        raise ToolError("Nichts davon steht in „" + h.anlass + "“ – nichts geändert."
                        + (f" Nicht gefunden: {', '.join(fehlt)}" if fehlt else ""))
    try:
        for z, _ in weg:
            hervorheben.ziel_entfernen(s, person_id, h, z.id)
    except hervorheben.HervorhebenFehler as e:
        s.rollback()
        raise ToolError(str(e)) from None
    s.commit()
    return {**_hervorhebung_dict(h), "entfernt": [text for _, text in weg],
            **({"nicht_gefunden": fehlt} if fehlt else {}), **_app_aktualisieren(s, k)}


def hervorhebung_entfernen_text(s: Session, person_id: uuid.UUID, klasse: str,
                                id: str) -> dict:
    from heftpilot_server import hervorheben
    from heftpilot_server.models import Hervorhebung
    k = _klasse(s, person_id, klasse)
    try:
        h = s.get(Hervorhebung, uuid.UUID(id))
    except ValueError:
        h = None
    if h is None or h.klasse_id != k.id:
        raise ToolError(f"Die Hervorhebung {id} gibt es nicht (siehe „hervorhebungen“).")
    try:
        hervorheben.loeschen(s, person_id, h)
    except hervorheben.HervorhebenFehler as e:
        raise ToolError(str(e)) from None
    name = h.anlass
    s.commit()
    return {"entfernt": name, **_app_aktualisieren(s, k)}


def _person_id() -> uuid.UUID:
    t = get_access_token()
    if t is None or not t.subject:
        raise ToolError("nicht angemeldet")
    return uuid.UUID(t.subject)


def _programm(s: Session) -> str | None:
    """Name of the connected AI program (client_name, e.g. „Claude“)."""
    t = get_access_token()
    if t is None or not t.subject:
        return None
    v = s.scalar(select(Verbindung).where(Verbindung.client_id == t.client_id,
                                          Verbindung.person_id == uuid.UUID(t.subject)))
    return v.name if v else None


def server_bauen() -> MCPServer:
    e = einstellungen()
    basis = e.basis_url.rstrip("/")
    # who runs it, so the AI can tell the user whom they trust
    betrieb = (f"\n\nDiesen Heftpilot-Server betreibt {e.betreiber}; Impressum und "
               f"Datenschutz: {e.impressum()}" if e.betreiber
               else f"\n\nImpressum und Datenschutz: {e.impressum()}")
    mcp = MCPServer(
        name="Heftpilot", title=f"Heftpilot ({e.betreiber})" if e.betreiber else "Heftpilot",
        description="Abschriften aus Schulheften für die Lern-App einer Klasse – lesen, "
                    "nach Regeln abschreiben, prüfen.",
        instructions=ANWEISUNGEN + betrieb, website_url=e.startseite(),
        auth_server_provider=Anbieter(),
        auth=AuthSettings(
            issuer_url=basis, resource_server_url=f"{basis}/mcp",
            service_documentation_url=basis,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=[SCOPE], validate_token_resource=False))

    @mcp.tool(description="Klassen, die du moderierst, mit ihren Fächern und der Zahl der "
                          "Einträge – auch Fächer mit 0 Einträgen (mit Heft, in der Heftcrew "
                          "oder im Stundenplan) – und den festgelegten Videokanälen je Fach.")
    def klassen() -> list[dict]:
        with db.sitzung() as s:
            return klassen_liste(s, _person_id())

    @mcp.tool(name="videos",
              description="Erklärvideos (YouTube) eines Fachs der Klasse: die festgelegten "
                          "Kanäle in Rangfolge und die Videos, die in der Klasse schon geprüft "
                          "sind (kommen mit jeder Freigabe dazu), mit fertiger V:-Zeile. Vor "
                          "jedem Video in einem Eintrag fragen; suche: Wörter aus Thema oder "
                          "Titel (z. B. „runden“).")
    def videoliste(klasse: str, fach: str, suche: str | None = None) -> dict:
        with db.sitzung() as s:
            return videos_text(s, _person_id(), klasse, fach, suche)

    @mcp.tool(description="Videokanäle eines Fachs festlegen, in Rangfolge: der erste ist der "
                          "Hauptkanal, die weiteren nur für Themen, die der vorige nicht hat "
                          "(z. B. [\"Lehrerschmidt\", \"Lehrerschmidt - Grundschule\"]); "
                          "Namen genau wie auf YouTube. Ersetzt die bisherigen; leere Liste: "
                          "keine. Erst mit trockenlauf=true zeigen, dann speichern.")
    def videokanaele_setzen(klasse: str, fach: str, kanaele: list[str],
                            trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return videokanaele_setzen_text(s, _person_id(), klasse, fach, kanaele,
                                            trockenlauf)

    @mcp.tool(name="medien",
              description="Bilder, Töne und kurze Videos, die die Klasse für ein Fach schon "
                          "hat (Medienablage), mit fertiger B:/T:/V:-Zeile und stand "
                          "(vorgemerkt = neu, frei = mit einem Eintrag freigegeben). Vor jedem "
                          "neuen Medium fragen; suche: Wörter aus Name oder Quelle.")
    def medienliste(klasse: str, fach: str, suche: str | None = None) -> dict:
        with db.sitzung() as s:
            return medien_text(s, _person_id(), klasse, fach, suche)

    @mcp.tool(description="Auf Wikimedia Commons nach Bildern, Tönen oder Videos suchen – "
                          "nur Treffer mit freier Lizenz (CC0, gemeinfrei, CC BY, CC BY-SA), "
                          "mit Vorschaubild, Beschreibung und Lizenz. art: bild, ton (z. B. "
                          "Aussprache „En-us-house-noun.ogg“, suchen mit „en-us house“) oder "
                          "video. Begriffe am besten "
                          "englisch. Danach das passende mit medium_holen holen.")
    def medien_suchen(begriff: str, art: str = "bild") -> list[dict]:
        return medien_suchen_text(begriff, art)

    @mcp.tool(description="Eine Datei von Wikimedia Commons in die Medienablage der Klasse "
                          "holen (commons: Link oder „Datei:Name.jpg“): der Server lädt sie, "
                          "prüft die Lizenz, verkleinert bzw. wandelt sie um und gibt die "
                          "fertige Zeile mit Quelle zurück. name: kurzer Dateiname ohne "
                          "Endung (optional). Neu bis zur Freigabe des Eintrags.")
    def medium_holen(klasse: str, fach: str, commons: str, name: str | None = None) -> dict:
        with db.sitzung() as s:
            return medium_holen_text(s, _person_id(), klasse, fach, commons, name)

    @mcp.tool(description="Einträge einer Klasse (Pfad, Titel, Datum bzw. Heftseite), "
                          "optional nur ein Fach.")
    def eintraege(klasse: str, fach: str | None = None) -> list[dict]:
        with db.sitzung() as s:
            return eintraege_liste(s, _person_id(), klasse, fach)

    @mcp.tool(description="Markdown eines Eintrags, wie er im Klassen-Repo steht "
                          "(pfad aus „eintraege“).")
    def eintrag_lesen(klasse: str, pfad: str) -> str:
        with db.sitzung() as s:
            return eintrag_text(s, _person_id(), klasse, pfad)

    @mcp.tool(description="Freigegebene Versionen eines Eintrags (neueste zuerst); mit "
                          "version: das Markdown dieser Version, z. B. um eine kaputte "
                          "Änderung über einen Entwurf rückgängig zu machen.")
    def versionen(klasse: str, pfad: str, version: int | None = None) -> dict:
        with db.sitzung() as s:
            return versionen_text(s, _person_id(), klasse, pfad, version)

    @mcp.tool(description="Format und Regeln für Abschriften (Ordner, Dateinamen, Kopf, "
                          "Vokabeltabellen, Karten, Medien, Arbeitsblätter). Vor dem ersten "
                          "Schreiben lesen.")
    def anleitung() -> str:
        _person_id()
        regeln = quellen.regeln()
        if regeln is None:
            raise ToolError("Regeln (heftpilot-inhalte) liegen nicht auf dem Server")
        return anleitung_text(regeln)

    @mcp.tool(description="Markdown gegen das Heftpilot-Format prüfen, ohne zu speichern. "
                          "pfad im Klassenordner, z. B. „geographie/2026-10-09-thema.md“. "
                          "Gibt Fehler und Hinweise zurück; bei fehlenden Karten-IDs den "
                          "Text mit IDs.")
    def pruefen(klasse: str, pfad: str, markdown: str) -> dict:
        with db.sitzung() as s:
            return pruefen_text(s, _person_id(), einstellungen().inhalte, klasse, pfad,
                                markdown)

    @mcp.tool(description="Scans der Klasse (Heftseiten, die Eltern hochgeladen haben) mit "
                          "scan_id, Heft, wo jede Seite im Heft steht und ihrem stand: "
                          "zuordnen (Seitenzahl/Datum fehlt), abschreiben, vergleichen (neues "
                          "Foto zu einer Abschrift), freigeben (Entwurf wartet), erledigt, "
                          "ausgelassen (nicht abzuschreiben), alter_stand (durch ein neueres "
                          "Foto ersetzt). ohne_stelle=true: nur Scans mit Seiten ohne "
                          "Seitenzahl/Datum; nur_offen=true: nur Scans, an denen noch etwas "
                          "zu tun ist.")
    def scans(klasse: str, fach: str | None = None, ohne_stelle: bool = False,
              nur_offen: bool = False) -> list[dict]:
        with db.sitzung() as s:
            return scans_liste(s, _person_id(), klasse, fach, ohne_stelle, nur_offen)

    @mcp.tool(description="Seiten als „nicht abschreiben“ markieren – grund: kein_lernstoff "
                          "(Stundenablauf, Hausaufgaben), abgeschrieben (steht schon in "
                          "einem anderen Eintrag), uebung (Übung oder Lösungen ohne neuen "
                          "Stoff); ohne grund wird die Markierung zurückgenommen. fotos: "
                          "[{scan_id, seite}, …].")
    def nicht_abschreiben(klasse: str, fotos: list[dict], grund: str | None = None) -> dict:
        with db.sitzung() as s:
            return nicht_abschreiben_text(s, _person_id(), klasse, fotos, grund)

    @mcp.tool(description="Mehrere Fotos sind EIN Eintrag (z. B. ein Arbeitsblatt über drei "
                          "Seiten): fotos [{scan_id, seite}, …] in ihrer Reihenfolge werden "
                          "Teile der Stelle des ersten (es braucht eine Stelle). Nur nach "
                          "Rückfrage beim Moderator.")
    def zusammenfassen(klasse: str, fotos: list[dict]) -> dict:
        with db.sitzung() as s:
            return zusammenfassen_text(s, _person_id(), klasse, fotos)

    @mcp.tool(description="Dopplungen in der Klasse suchen (optional ein Fach): gleiche Fotos "
                          "(auch über Hefte hinweg), gleiche Vokabeln auf mehreren Seiten, "
                          "gleiche Fragen in mehreren Einträgen, fast gleiche Einträge – je "
                          "mit Begründung und Vorschlag. Nur Vorschläge: Korrekturen als "
                          "Entwurf, gelöscht wird im Browser.")
    def dopplungen(klasse: str, fach: str | None = None) -> dict:
        with db.sitzung() as s:
            return dopplungen_liste(s, _person_id(), klasse, fach)

    @mcp.tool(description="Ein Heft auf Vollständigkeit und Überschneidungen prüfen (z. B. "
                          "„Prüfe das Heft Mathe der 5c“): Stand und fehlende Stunden laut "
                          "Stundenplan, die letzten Stellen mit Anfang und Ende ihrer "
                          "Abschrift, die offenen Scans mit Zeitfenster – und ein Ablauf, wie "
                          "Fotos aus den Heften verschiedener Kinder am Text verglichen werden "
                          "(gleich / teilweise / ergänzt / neu). Ohne heft_nr alle offenen "
                          "Hefte des Fachs. Nur Vorschläge für den Moderator.")
    def heft_pruefen(klasse: str, fach: str, heft_nr: int | None = None) -> dict:
        with db.sitzung() as s:
            return heft_pruefen_info(s, _person_id(), klasse, fach, heft_nr)

    @mcp.tool(description="Eine Seite eines Scans als Bild ansehen (zum Abschreiben). "
                          "seite: 1 für die erste Seite (PDFs haben mehrere).")
    def scan_ansehen(klasse: str, scan_id: str, seite: int = 1) -> list:
        with db.sitzung() as s:
            text, bild = scan_seite(s, _person_id(), einstellungen().scans, klasse, scan_id,
                                    seite)
        return [text, Image(data=bild, format="jpeg")]

    @mcp.tool(description="Eine Scan-Seite ihrer Stelle im Heft zuordnen: heftseite "
                          "(Vokabelheft, nach Seiten) oder datum JJJJ-MM-TT (Hefter, nach "
                          "Datum) – so wie auf der Seite zu lesen. teil: geht ein Eintrag "
                          "über mehrere Fotos, ihre Reihenfolge (1, 2 …; die anderen rücken "
                          "nach). neuer_stand=true: dieselbe Seite noch einmal fotografiert, "
                          "ersetzt Teil `teil`. Ohne teil wählt der Server (ähnliches Foto → "
                          "derselbe Teil, im Hefter sonst der nächste). heft_nr: das Heft "
                          "des Fachs (Pflicht bei „heft_unklar“, nach Rückfrage beim "
                          "Moderator; ein anderes als das jetzige verschiebt den ganzen "
                          "Scan). Steht kein Datum im Heft: im „zeitfenster“ des Scans "
                          "schätzen (Themenwechsel, Überschriften, „datum_laut_upload“) und "
                          "datum_herkunft=geschaetzt – die App zeigt dann „ca.“, ein "
                          "Moderator bestätigt; steht es auf der Seite: heft (Vorgabe). "
                          "anschluss (nach dem Vergleich mit den letzten Zeilen der "
                          "vorigen Abschrift, `heft_pruefen`): schliesst_an, luecke "
                          "(dazwischen fehlt etwas) oder unklar; anschluss_notiz: der "
                          "Beleg, kurz.")
    def scan_zuordnen(klasse: str, scan_id: str, seite: int, heftseite: int | None = None,
                      datum: str | None = None, teil: int | None = None,
                      neuer_stand: bool = False, heft_nr: int | None = None,
                      datum_herkunft: str = "heft", anschluss: str | None = None,
                      anschluss_notiz: str | None = None) -> dict:
        with db.sitzung() as s:
            return scan_zuordnen_text(s, _person_id(), klasse, scan_id, seite, heftseite,
                                      datum, teil, neuer_stand, heft_nr, datum_herkunft,
                                      anschluss, anschluss_notiz)

    @mcp.tool(description="Gibt es diese Stelle im Heft schon? fach plus heftseite oder datum "
                          "(JJJJ-MM-TT), optional heft (Nummer; ohne: das Heft, in dem die "
                          "Stelle gescannt ist, sonst auch_in). Liefert die Scans (Stände, "
                          "neuester zuerst), die Teile (Fotos eines Eintrags in ihrer "
                          "Reihenfolge – alle abschreiben) und die Abschrift mit ihren "
                          "letzten Zeilen.")
    def heftstelle(klasse: str, fach: str, heftseite: int | None = None,
                   datum: str | None = None, heft: int | None = None) -> dict:
        with db.sitzung() as s:
            return heftstelle_info(s, _person_id(), klasse, fach, heftseite, datum, heft)

    @mcp.tool(description="Link zum Hochladen von Heftseiten ins Scan-Archiv der Klasse, "
                          "30 Minuten gültig, ohne Anmeldung (am Handy öffnen oder mit curl). "
                          "Für Fotos, die nur im Chat liegen. Optional fach und heft (Nummer).")
    def upload_link(klasse: str, fach: str | None = None, heft: int | None = None) -> dict:
        with db.sitzung() as s:
            return upload_link_text(s, _person_id(), klasse, fach, heft)

    @mcp.tool(description="Eine geprüfte Abschrift als Entwurf speichern (nur ohne Fehler "
                          "von `pruefen`). pfad wie bei `pruefen`; scan_ids: die Scans, aus "
                          "denen sie stammt. Ein Moderator gibt sie im Browser frei (Link in "
                          "der Antwort). Ein offener eigener Entwurf derselben Datei wird "
                          "ersetzt.")
    def entwurf_speichern(klasse: str, pfad: str, markdown: str,
                          scan_ids: list[str] | None = None) -> dict:
        with db.sitzung() as s:
            return entwurf_speichern_text(s, _person_id(), einstellungen().inhalte, klasse,
                                          pfad, markdown, scan_ids, _programm(s))

    @mcp.tool(description="Stundenplan einer Klasse lesen: stunden = Liste von {tag, stunde, "
                          "fach, lernstoff}; mehrere Einträge mit demselben tag und derselben "
                          "stunde sind parallele Gruppen. lernstoff=false heißt Stunde ohne "
                          "Heft (Sport, Lernzeit …): steht im Plan, die Heftcrew fragt dort nie "
                          "nach einem Foto. faecher = alle Fächer mit Heft, auch ohne "
                          "Einträge. Vor jeder Änderung aufrufen.")
    def stundenplan(klasse: str) -> dict:
        with db.sitzung() as s:
            return stundenplan_lesen(s, _person_id(), klasse)

    _STUNDEN = ("stunden = Liste von {tag: Mo|Di|Mi|Do|Fr, stunde: 1–10, fach}. fach: Name "
                "aus „stundenplan“.faecher; Kürzel wie M, E, D, Geo, Bio, Mu, Ku gehen auch. "
                "Parallele Gruppen (K/Ev/Eth, Sm/Sw): je Gruppe ein Eintrag mit gleichem tag "
                "und gleicher stunde, oder fach mit „/“ getrennt. Keine Lehrer, Räume oder "
                "Zeiten angeben. ohne_lernstoff=false (Vorgabe): ein fach, das kein Fach mit "
                "Heft ist, bricht ab und nennt alle solchen Einträge mit Vorschlägen – nichts "
                "wird gespeichert. ohne_lernstoff=true: solche Stunden (Sport, Religion, "
                "Ethik, Lernzeit, Klassenrat …) kommen als Text in den Plan, ohne "
                "Foto-Erinnerung; nur setzen, wenn der Nutzer bestätigt hat, dass sie kein Heft "
                "haben (ein Tippfehler würde sonst still zur Stunde ohne Heft). "
                "trockenlauf=true: speichert nichts und liefert nur unterschiede {neu, "
                "geaendert, entfernt} zum gespeicherten Plan – erst so aufrufen, dem Nutzer "
                "die Unterschiede zeigen, nach Bestätigung derselbe Aufruf mit "
                "trockenlauf=false. Nur Moderatoren, nur Klassen mit Quelle Datenbank.")
    _UNTIS = ("Screenshot einer Wochenansicht (Untis/WebUntis, App oder Browser) lesen: "
              "Spalten = Tage mit Datum, links die Anfangszeiten. Je Kachel oben das "
              "Lehrerkürzel, darunter das Fachkürzel, darunter Raum und Gruppen – nur das Fach "
              "übernehmen, nie Lehrer, Räume, Gruppen oder den Namen oben im Bild. Stunde: die "
              "Anfangszeiten von oben durchzählen, auch Zeiten ohne Kachel (z. B. 07:55=1, "
              "08:40=2, 09:45=3, 10:30=4, 11:30=5, 12:15=6, 13:00=7, 13:45=8, 14:30=9, "
              "15:15=10); eine Kachel über zwei Zeiten ist eine Doppelstunde = zwei Einträge. "
              "Kacheln nebeneinander in einer Stunde = parallele Gruppen; eine schmale Spalte "
              "mit Zahl = so viele weitere Gruppen, die im Bild nicht lesbar sind (Nutzer "
              "fragen oder weglassen). Rot umrandet und Fach durchgestrichen = Ausfall; grün "
              "mit durchgestrichenem Lehrer (anderer Lehrer) = Vertretung, findet statt; nur "
              "der Raum geändert = nichts eintragen.")

    @mcp.tool(description="Einmalige Änderungen einer Klasse (Ausfälle, Vertretungen) in einem "
                          "Zeitraum: von, bis als JJJJ-MM-TT (Vorgabe: heute und die nächsten "
                          "13 Tage). Liefert gemeldete Änderungen (quelle gemeldet) und "
                          "entfallene Stunden aus dem Kalender-Abo (quelle kalender, mit "
                          "beginn statt stunde). Vor aenderung_setzen aufrufen, um Doppeltes zu "
                          "sehen.")
    def aenderungen(klasse: str, von: str | None = None, bis: str | None = None) -> dict:
        with db.sitzung() as s:
            return aenderungen_liste(s, _person_id(), klasse, von, bis)

    @mcp.tool(description="Einmalige Änderungen eintragen oder überschreiben, z. B. von einem "
                          "Screenshot des Schulportals; der Wochenplan bleibt unverändert und "
                          "jede Änderung gilt nur für ihr Datum. aenderungen = Liste von "
                          "{datum: JJJJ-MM-TT, stunde: 1–10 oder stunden: [9, 10] (Doppelstunde; "
                          "weglassen = alle Stunden des Fachs an dem Tag), fach (Name oder "
                          "Kürzel wie in „stundenplan“; weglassen nur bei art ausfall = ganzer "
                          "Tag fällt aus, z. B. Ausflug), art: ausfall (Vorgabe; kein Foto "
                          "nötig) | vertretung (Foto weiter nötig, die Heftcrew bekommt den "
                          "Hinweis „Vertretung“) | nichts (Stunde war, aber nichts Neues im "
                          "Heft; erst am Tag selbst)}. Keine Lehrer, Räume oder Namen angeben. "
                          "Dieselbe Stunde mit demselben Fach wird überschrieben. Stunden ohne "
                          "Heft und Fächer ohne Heftcrew werden übersprungen und in "
                          "uebersprungen genannt – sie mitzuschicken schadet nicht. hinweise "
                          "nennt Stunden, in denen laut Wochenplan ein anderes Fach steht "
                          "(Screenshot falsch gelesen?) – dem Nutzer zeigen. Höchstens zwei "
                          "Wochen im Voraus. Alles oder nichts: ein Fehler, dann wird nichts "
                          "eingetragen. Ablauf: erst trockenlauf=true, dem Nutzer die erkannten "
                          "Änderungen zeigen und bestätigen lassen, dann derselbe Aufruf mit "
                          "trockenlauf=false. Das Jahr des Datums aus dem Kontext (Schuljahr "
                          "der Klasse). Nur Moderatoren. " + _UNTIS)
    def aenderung_setzen(klasse: str, aenderungen: list[dict], trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return aenderung_setzen_text(s, _person_id(), klasse, aenderungen, trockenlauf)

    @mcp.tool(description="Einmalige Änderungen eines Tages entfernen (z. B. falsch "
                          "eingetragen): datum JJJJ-MM-TT; stunde und/oder fach schränken ein, "
                          "ohne beide werden alle Änderungen des Tages entfernt. Gibt es keine "
                          "passende, nennt der Fehler, was an dem Tag eingetragen ist. Ausfälle "
                          "aus dem Kalender-Abo lassen sich nicht entfernen. trockenlauf=true "
                          "zeigt nur, was entfernt würde. Nur Moderatoren.")
    def aenderung_entfernen(klasse: str, datum: str, stunde: int | None = None,
                            fach: str | None = None, trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return aenderung_entfernen_text(s, _person_id(), klasse, datum, stunde, fach,
                                            trockenlauf)

    @mcp.tool(description="Ganzen Stundenplan einer Klasse ersetzen, z. B. von einem Foto oder "
                          "PDF des Plans: was nicht in stunden steht, ist danach leer. Für "
                          "einzelne Korrekturen stattdessen stunde_hinzufuegen, stunde_aendern "
                          "oder stunde_entfernen. " + _STUNDEN + " Aus einem Screenshot einer "
                          "einzelnen Woche: für den Plan das ursprüngliche Fach nehmen, auch "
                          "bei entfallenen Stunden; die Woche kann Abweichungen zeigen – "
                          "darum mit trockenlauf gegen den gespeicherten Plan abgleichen und "
                          "Unterschiede mit dem Nutzer klären, entfallene Stunden dieser Woche "
                          "mit aenderung_setzen. " + _UNTIS)
    def stundenplan_setzen(klasse: str, stunden: list[dict], ohne_lernstoff: bool = False,
                           trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return stundenplan_setzen_text(s, _person_id(), klasse, stunden, ohne_lernstoff,
                                           trockenlauf)

    @mcp.tool(description="Gruppen zu Stunden hinzufügen; was in der Stunde schon steht, "
                          "bleibt (z. B. Ethik neben Religion). Andere Stunden bleiben. "
                          + _STUNDEN)
    def stunde_hinzufuegen(klasse: str, stunden: list[dict], ohne_lernstoff: bool = False,
                           trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return stunde_hinzufuegen_text(s, _person_id(), klasse, stunden, ohne_lernstoff,
                                           trockenlauf)

    @mcp.tool(description="Inhalt einzelner Stunden ersetzen (z. B. Di 3. Englisch statt "
                          "Mathe): die genannten Stunden bekommen genau die Einträge aus "
                          "stunden, alle anderen Stunden bleiben. " + _STUNDEN)
    def stunde_aendern(klasse: str, stunden: list[dict], ohne_lernstoff: bool = False,
                       trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return stunde_aendern_text(s, _person_id(), klasse, stunden, ohne_lernstoff,
                                       trockenlauf)

    @mcp.tool(description="Stunden aus dem Stundenplan entfernen: stunden = Liste von {tag: "
                          "Mo|Di|Mi|Do|Fr, stunde: 1–10, fach (optional)}. Ohne fach wird die "
                          "ganze Stunde leer, mit fach nur diese Gruppe (Schreibweise wie in "
                          "„stundenplan“). Steht etwas nicht im Plan, wird nichts gespeichert "
                          "und der Fehler nennt, was dort steht. trockenlauf=true zeigt nur "
                          "die Unterschiede. Nur Moderatoren, nur Klassen mit Quelle "
                          "Datenbank.")
    def stunde_entfernen(klasse: str, stunden: list[dict], trockenlauf: bool = False) -> dict:
        with db.sitzung() as s:
            return stunde_entfernen_text(s, _person_id(), klasse, stunden, trockenlauf)

    @mcp.tool(name="hervorhebungen",
              description="Anlässe (z. B. Schulaufgabe Englisch, bis zum Datum ganz oben in der "
                          "App) und Wochenpläne der Klasse (art: wochenplan; „Los geht's“ in der "
                          "App geht ihre Themen und Einträge der Reihe nach durch). Erst die "
                          "laufenden, dann die vergangenen als Historie (vergangene=false lässt "
                          "sie weg). Ziele: Themen (fach, heft, themanummer) und Einträge (pfad). „hinweis“ "
                          "steht dabei, wenn kein Wochenplan läuft; „grundlage_fuer_vorschlaege“ "
                          "(Stundenplan, Schulaufgaben-Termine) gehört zu jedem Vorschlag; ein abgelaufener Plan wirkt "
                          "in der App noch 7 Tage weiter, solange kein neuer läuft.")
    def hervorhebungen(klasse: str, vergangene: bool = True) -> dict:
        from heftpilot_server import hervorheben
        with db.sitzung() as s:
            liste = hervorhebungen_liste(s, _person_id(), klasse, vergangene)
            k = _klasse(s, _person_id(), klasse)
            return {"hervorhebungen": liste,
                    "grundlage_fuer_vorschlaege": vorschlag_grundlage(s, k),
                    **({} if hervorheben.plan_laeuft(s, k)
                       else {"hinweis": hervorheben.KEIN_PLAN})}

    @mcp.tool(name="hervorhebung_setzen",
              description="Anlass oder Wochenplan anlegen (wochenplan=true: Reihenfolge der Ziele "
                          "ist die Reihenfolge der App) oder mit id Anlass und Datum ändern und "
                          "Ziele hinzufügen. bis = letzter Tag (ISO, nicht in der Vergangenheit). "
                          "themen = [{fach, heft, themanummer}], eintraege = [Pfad]; was schon "
                          "dabei ist, wird übergangen. Ein Wochenplan läuft vom Anlegen bis "
                          "bis, auch über mehrere Wochen; bis meist ein Freitag, nicht der "
                          "Montag danach. „hinweise“ in der Antwort dem Nutzer zeigen. Erst "
                          "vorschlagen und "
                          "bestätigen lassen. Nur Moderatoren.")
    def hervorhebung_setzen(klasse: str, anlass: str, bis: str, wochenplan: bool = False,
                            themen: list[dict] = (), eintraege: list[str] = (),
                            id: str | None = None) -> dict:
        with db.sitzung() as s:
            return hervorhebung_setzen_text(s, _person_id(), klasse, anlass, bis, wochenplan,
                                            themen, eintraege, id)

    @mcp.tool(name="hervorhebung_ziele_entfernen",
              description="Einzelne Themen oder Einträge aus einem Anlass oder Wochenplan "
                          "nehmen (id aus „hervorhebungen“): themen = [{fach, heft, "
                          "themanummer}], eintraege = [Pfad], faecher = [fach-id, z. B. "
                          "biologie] nimmt alle Ziele dieser Fächer heraus. Der Plan behält "
                          "seine id, die App behält, was darin schon geübt ist – dafür nie "
                          "löschen und neu anlegen. Erst vorschlagen und bestätigen lassen. "
                          "Nur Moderatoren.")
    def hervorhebung_ziele_entfernen(klasse: str, id: str, themen: list[dict] = (),
                                     eintraege: list[str] = (),
                                     faecher: list[str] = ()) -> dict:
        with db.sitzung() as s:
            return hervorhebung_ziele_entfernen_text(s, _person_id(), klasse, id, themen,
                                                     eintraege, faecher)

    @mcp.tool(name="hervorhebung_entfernen",
              description="Anlass oder Wochenplan ganz löschen (id aus „hervorhebungen“). Um "
                          "nur einzelne Ziele herauszunehmen „hervorhebung_ziele_entfernen“ "
                          "nehmen – Löschen verliert in der App, was im Plan geübt ist. Nur "
                          "nach ausdrücklicher Bestätigung; vergangene bleiben sonst als "
                          "Historie stehen.")
    def hervorhebung_entfernen(klasse: str, id: str) -> dict:
        with db.sitzung() as s:
            return hervorhebung_entfernen_text(s, _person_id(), klasse, id)

    @mcp.tool(description="Personen in eine Klasse einladen (z. B. aus einer Liste der "
                          "Elternvertretung): personen = Liste von {mail, name, rolle: eltern "
                          "(Vorgabe) | schueler (dann ab16: true, nur wenn bestätigt) | "
                          "moderator | lehrkraft (dann faecher: [Englisch, …] und/oder "
                          "klassenleitung: true), anrede: du | sie (optional; ohne: "
                          "Lehrkräfte sie, alle anderen du – gilt für Mail, Seiten und das "
                          "neue Konto)}. Jede Person bekommt sofort eine Mail mit "
                          "einem Link (gilt 7 Tage). Vorher dem Nutzer die Liste zeigen und "
                          "bestätigen lassen – nur Adressen, deren Inhaber einverstanden "
                          "sind. Höchstens 60 auf einmal.")
    def einladen(klasse: str, personen: list[dict]) -> dict:
        with db.sitzung() as s:
            return einladen_liste(s, _person_id(), klasse, personen)

    @mcp.tool(description="Kontaktliste der Klasse (Mailadressen, z. B. aus der Excel-Liste "
                          "der Elternsprecher) mit Heftpilot abgleichen: wer ist Mitglied, wer "
                          "eingeladen (bis wann), wer fehlt, welche Familien stehen nicht "
                          "mehr auf der Liste. Nur lesen – verschickt nichts.")
    def abgleich(klasse: str, mails: list[str]) -> dict:
        with db.sitzung() as s:
            return abgleich_liste(s, _person_id(), klasse, mails)

    @mcp.tool(description="Entwürfe einer Klasse (offen zuerst) mit Status und ggf. "
                          "Kommentar beim Verwerfen.")
    def entwuerfe(klasse: str) -> list[dict]:
        with db.sitzung() as s:
            return entwuerfe_liste(s, _person_id(), klasse)

    @mcp.tool(description="Wo geht es in jedem Heft der Klasse weiter? Letzte gescannte "
                          "Stelle, ob unten noch Platz ist, Vorschlag, letzte Zeilen der "
                          "Abschrift, Seiten ohne Zuordnung.")
    def weiter_scannen(klasse: str) -> list[dict]:
        with db.sitzung() as s:
            return weiter_liste(s, _person_id(), klasse)

    return mcp


KI_HILFE = "/konto/ki-verbinden"


def mit_hilfeseite(app):
    """The MCP address opened in a browser (GET, HTML wanted, no token)
    goes to the page that explains how to add it as a connector – instead of
    a bare „invalid_token“. AI programs ask for JSON or event streams and
    get the server as before."""
    async def asgi(scope, receive, send):
        # only the MCP address itself: /authorize is opened in the browser too
        if scope["type"] == "http" and scope["method"] == "GET" and \
                scope.get("path", "").rstrip("/") == "/mcp":
            kopf = {k.decode("latin-1").lower(): v.decode("latin-1")
                    for k, v in scope.get("headers", [])}
            if "authorization" not in kopf and "text/html" in kopf.get("accept", ""):
                await send({"type": "http.response.start", "status": 303,
                            "headers": [(b"location", KI_HILFE.encode()),
                                        (b"cache-control", b"no-store")]})
                await send({"type": "http.response.body", "body": b""})
                return
        await app(scope, receive, send)
    return asgi


def app_bauen():
    """ASGI app for uvicorn (--factory); the Host header must be one of
    HEFTPILOT_HOSTS (DNS rebinding protection of the SDK)."""
    hosts = [h.strip() for h in einstellungen().hosts.split(",") if h.strip()]
    return mit_hilfeseite(server_bauen().streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=hosts, allowed_origins=[f"https://{h}" for h in hosts])))
