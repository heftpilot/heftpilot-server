"""Media store per lasting class (plan-medien, decided 22.10.2026).

Pictures, sounds and short videos for cards come from Wikimedia Commons
(the server fetches the file and reads author and licence itself – only
free licences) or from a moderator (own photo or voice memo, no children,
no faces, no names). The server makes them small: pictures to WebP of at
most 1200 px and 300 KB without metadata, sounds to M4A, videos to MP4
without sound (ffmpeg); a video above 5 MB goes on the server (server:)
instead of into the package. The result is the finished card line,
`B: medien/<name> "Quelle: …"`.

A new medium is 'vorgemerkt' until an entry using it is approved (four
eyes); unused ones go after 30 days. Cards keep naming files as before:
whenever the server checks, approves or builds packages it lays the media
of the class into the temporary class folder (`einbringen`), so format,
check, import and packages work unchanged. Files lie in the store by their
checksum; the database knows name, source and licence.
"""
import hashlib
import io
import json
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.orm import Session

import heftpilot_format as fmt
from heftpilot_server.config import einstellungen
from heftpilot_server.models import Ablagemedium, Fach, Klasse

log = logging.getLogger(__name__)

BUCHSTABE = {"bild": "B", "ton": "T", "video": "V"}
BILD_PX, BILD_MAX = 1200, fmt.BILD_MAX
TON_MAX = 2 * 1024 * 1024
# larger: on the server (server:), played from there – every family downloads
# what is in the package, watched or not (decided 22.10.2026: 5 MB)
VIDEO_PAKET = fmt.MEDIEN_ARTEN["V"][2]
LADEN_MAX = 300 * 1024 * 1024           # what the server fetches at most
VERFALL = timedelta(days=30)
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
AGENT = "Heftpilot/1.0 (Lern-App einer Schulklasse; https://www.heftpilot.de)"
# free licences only (decided 22.10.2026): CC0, public domain, CC BY, CC BY-SA
FREI = re.compile(r"^(cc0|cc[- ]zero|public domain|pd\b.*|gemeinfrei|cc[- ]by(-sa)?([- ]\d\.\d)?"
                  r"([- ][a-z-]+)?)$", re.I)
IM_HINTERGRUND = True                   # videos converted in a thread (tests: False)


class MedienFehler(Exception):
    """Shown as it is."""


def _jetzt() -> datetime:
    return datetime.now(timezone.utc)


def _aware(t: datetime) -> datetime:
    """SQLite gives times without zone (UTC)."""
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def wurzel() -> Path:
    return Path(einstellungen().medien)


def datei(sha256: str | None) -> Path | None:
    """The file of a checksum in the store, if there."""
    if not sha256:
        return None
    for p in (wurzel() / sha256[:2]).glob(f"{sha256}.*"):
        return p
    return None


def _ablegen(daten: bytes, endung: str) -> str:
    sha = hashlib.sha256(daten).hexdigest()
    ziel = wurzel() / sha[:2] / f"{sha}{endung}"
    if not ziel.exists():
        ziel.parent.mkdir(parents=True, exist_ok=True)
        tmp = ziel.with_suffix(ziel.suffix + ".tmp")
        tmp.write_bytes(daten)
        tmp.replace(ziel)
    return sha


def _fach(s: Session, fach: str) -> None:
    if s.get(Fach, fach) is None:
        if fach not in fmt.FAECHER:
            raise MedienFehler(f"Fach „{fach}“ gibt es nicht.")
        s.add(Fach(id=fach, name=fmt.fachname(fach)))
        s.flush()


def _name(s: Session, k: Klasse, fach: str, wunsch: str, endung: str) -> str:
    """A file name of the store: lower case, a–z 0–9 and hyphens, unique in
    the subject of the class ('kompass.webp', 'kompass-2.webp')."""
    text = unicodedata.normalize("NFKD", wunsch.replace("ß", "ss")).encode("ascii", "ignore")
    stamm = re.sub(r"[^a-z0-9]+", "-", Path(text.decode().lower()).stem).strip("-")[:50]
    stamm = stamm or "medium"
    vergeben = set(s.scalars(select(Ablagemedium.name).where(
        Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.fach_id == fach)))
    name, n = f"{stamm}{endung}", 2
    while name in vergeben:
        name, n = f"{stamm}-{n}{endung}", n + 1
    return name


# --------------------------------------------------------------- convert

def bild_umwandeln(daten: bytes) -> bytes:
    """WebP of at most 1200 px and 300 KB, upright, without metadata."""
    from PIL import Image, ImageOps
    try:
        bild = Image.open(io.BytesIO(daten))
        bild = ImageOps.exif_transpose(bild)
    except Exception:            # noqa: BLE001 – Pillow raises many kinds
        raise MedienFehler("Das ist kein Bild, das sich öffnen lässt.") from None
    bild = bild.convert("RGBA" if bild.mode in ("RGBA", "LA", "P") else "RGB")
    groesse = BILD_PX
    while True:
        b = bild.copy()
        b.thumbnail((groesse, groesse))
        for q in (82, 70, 58, 45):
            raus = io.BytesIO()
            b.save(raus, "WEBP", quality=q, method=6)
            if raus.tell() <= BILD_MAX:
                return raus.getvalue()
        if groesse < 400:
            raise MedienFehler("Das Bild lässt sich nicht klein genug machen.")
        groesse = int(groesse * 0.75)


def _ffmpeg(*argumente: str, zeit: int = 600) -> None:
    if shutil.which("ffmpeg") is None:
        raise MedienFehler("ffmpeg fehlt auf dem Server – Ton und Video gehen erst nach "
                           "dem nächsten Ausrollen.")
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *argumente],
                       check=True, capture_output=True, timeout=zeit)
    except subprocess.TimeoutExpired:
        raise MedienFehler("Umwandeln dauert zu lange – bitte eine kürzere Datei.") from None
    except subprocess.CalledProcessError as f:
        log.warning("ffmpeg: %s", f.stderr.decode("utf-8", "replace")[-500:])
        raise MedienFehler("Die Datei lässt sich nicht umwandeln.") from None


def ton_umwandeln(daten: bytes, endung: str) -> bytes:
    """M4A (AAC, mono) of at most 2 MB; an M4A/MP3 that fits stays."""
    if endung in (".m4a", ".mp3") and len(daten) <= TON_MAX:
        return daten
    with tempfile.TemporaryDirectory(prefix="heftpilot-ton-") as tmp:
        ein, aus = Path(tmp) / f"ein{endung}", Path(tmp) / "aus.m4a"
        ein.write_bytes(daten)
        _ffmpeg("-i", str(ein), "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "64k",
                "-map_metadata", "-1", str(aus), zeit=180)
        ergebnis = aus.read_bytes()
    if len(ergebnis) > TON_MAX:
        raise MedienFehler("Die Aufnahme ist zu lang (höchstens etwa 4 Minuten).")
    return ergebnis


def video_umwandeln(daten: bytes, endung: str) -> bytes:
    """MP4 (H.264, at most 1280 px wide, without sound, quick start)."""
    with tempfile.TemporaryDirectory(prefix="heftpilot-video-") as tmp:
        ein, aus = Path(tmp) / f"ein{endung}", Path(tmp) / "aus.mp4"
        ein.write_bytes(daten)
        _ffmpeg("-i", str(ein), "-an", "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", "-map_metadata", "-1", str(aus))
        return aus.read_bytes()


ENDUNGEN = {"bild": {".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff"},
            "ton": {".m4a", ".mp3", ".ogg", ".oga", ".opus", ".wav", ".flac", ".aac"},
            "video": {".mp4", ".webm", ".ogv", ".mov", ".m4v"}}


def art_von(dateiname: str) -> str:
    endung = Path(dateiname).suffix.lower()
    for art, endungen in ENDUNGEN.items():
        if endung in endungen:
            return art
    raise MedienFehler(f"Dateiart {endung or '(ohne Endung)'} geht nicht – Bilder (JPG, PNG, "
                       "WebP), Töne (M4A, MP3, OGG, WAV) oder Videos (MP4, WebM).")


# ----------------------------------------------------------------- store

def speichern(s: Session, k: Klasse, fach: str, dateiname: str, daten: bytes, quelle: str,
              herkunft: str, person_id=None, commons: str | None = None,
              name: str | None = None) -> Ablagemedium:
    """Put a file into the store of the class (vorgemerkt). Pictures and
    sounds at once; a video is converted in the background (stand
    'umwandeln') – the line is right away, the file comes a bit later.
    The same file again in the same subject: the medium already there."""
    _fach(s, fach)
    art = art_von(dateiname)
    endung = Path(dateiname).suffix.lower()
    if art == "bild":
        daten, ziel_endung = bild_umwandeln(daten), ".webp"
        quelle = _verkleinert(quelle, herkunft)
    elif art == "ton":
        vorher = daten
        daten = ton_umwandeln(daten, endung)
        ziel_endung = endung if endung in (".m4a", ".mp3") and len(daten) <= TON_MAX else ".m4a"
        if daten is not vorher:
            quelle = _umgewandelt(quelle, herkunft)
    else:
        ziel_endung = ".mp4"
        quelle = _umgewandelt(quelle, herkunft)
    roh = hashlib.sha256(daten).hexdigest()
    gleich = s.scalar(select(Ablagemedium).where(
        Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.fach_id == fach,
        Ablagemedium.commons == commons if commons else Ablagemedium.sha256 == roh))
    if gleich is not None and gleich.stand != "fehler":
        return gleich
    m = Ablagemedium(gruppe_id=k.gruppe_id, fach_id=fach, art=art, ablage="paket",
                     name=_name(s, k, fach, name or Path(dateiname).stem, ziel_endung),
                     quelle=quelle, herkunft=herkunft, commons=commons,
                     vorgemerkt_von=person_id, vorgemerkt_am=_jetzt())
    s.add(m)
    if art == "video":
        m.stand = "umwandeln"
        s.flush()
        if IM_HINTERGRUND:
            # only after the commit: before it the thread's own session does
            # not see the row yet and would give up (23.10.2026, videos stuck
            # in 'umwandeln'); a rollback starts nothing
            mid = m.id
            event.listen(s, "after_commit", lambda _s: threading.Thread(
                target=_video_im_hintergrund, args=(mid, daten, endung),
                daemon=True).start(), once=True)
        else:
            _video_fertig(s, m, daten, endung)
    else:
        m.sha256, m.groesse, m.stand = _ablegen(daten, ziel_endung), len(daten), "vorgemerkt"
    s.flush()
    return m


def _verkleinert(quelle: str, herkunft: str) -> str:
    return quelle if herkunft != "commons" or "verkleinert" in quelle else f"{quelle}, verkleinert"


def _umgewandelt(quelle: str, herkunft: str) -> str:
    """Free licences (CC BY-SA) ask to name changes: a converted sound or
    video of Commons says so, as pictures say „verkleinert“."""
    return quelle if herkunft != "commons" or "umgewandelt" in quelle else f"{quelle}, umgewandelt"


def _video_fertig(s: Session, m: Ablagemedium, daten: bytes, endung: str) -> None:
    try:
        mp4 = video_umwandeln(daten, endung)
    except MedienFehler as f:
        m.stand, m.fehler = "fehler", str(f)
        return
    m.sha256, m.groesse, m.stand = _ablegen(mp4, ".mp4"), len(mp4), "vorgemerkt"
    if len(mp4) > VIDEO_PAKET:
        m.ablage = "server"


def _video_im_hintergrund(mid, daten: bytes, endung: str) -> None:
    from heftpilot_server import db
    with db.sitzung() as s:
        m = s.get(Ablagemedium, mid)
        if m is None:
            log.warning("Video %s zum Umwandeln nicht gefunden", mid)
            return
        try:
            _video_fertig(s, m, daten, endung)
        except Exception:                   # never stays 'umwandeln' without a thread
            log.exception("Video %s: Umwandeln fehlgeschlagen", mid)
            s.rollback()
            m = s.get(Ablagemedium, mid)
            if m is None:
                return
            m.stand, m.fehler = "fehler", ABGEBROCHEN
        s.commit()


# a video longer than this in 'umwandeln' has no thread any more (failed,
# or the server was restarted meanwhile)
HAENGT = timedelta(minutes=30)
ABGEBROCHEN = "Umwandeln abgebrochen – bitte die Datei noch einmal hochladen"


def haengt(m: Ablagemedium, jetzt: datetime | None = None) -> bool:
    """[m] is stuck in 'umwandeln' – marked as failed (no commit)."""
    if m.stand != "umwandeln" or m.vorgemerkt_am is None:
        return False
    if _aware(m.vorgemerkt_am) > (jetzt or _jetzt()) - HAENGT:
        return False
    m.stand, m.fehler = "fehler", ABGEBROCHEN
    return True


def zeile(m: Ablagemedium) -> str:
    """The card line; a video still converting says medien/ – if it turns out
    above 5 MB, check, save and approval change it to server: (angleichen)."""
    ziel = f"server:{m.name}" if m.ablage == "server" else f"medien/{m.name}"
    return f'{BUCHSTABE[m.art]}: {ziel} "Quelle: {m.quelle}"'


def liste(s: Session, k: Klasse, fach: str | None = None, suche: str | None = None,
          nur_frei: bool = False) -> list[Ablagemedium]:
    abfrage = select(Ablagemedium).where(Ablagemedium.gruppe_id == k.gruppe_id)
    if fach:
        abfrage = abfrage.where(Ablagemedium.fach_id == fach)
    if nur_frei:
        abfrage = abfrage.where(Ablagemedium.stand == "frei")
    alle = s.scalars(abfrage.order_by(Ablagemedium.fach_id, Ablagemedium.name)).all()
    for m in alle:
        haengt(m)
    woerter = (suche or "").casefold().split()
    return [m for m in alle if all(w in f"{m.name} {m.quelle} {m.commons or ''}".casefold()
                                   for w in woerter)]


def in_gebrauch(s: Session, k: Klasse, m: Ablagemedium) -> list[str]:
    """Titles of the entries of the class (all school years) that use [m] –
    by checksum, and by subject and file name: a large video imported before
    the store has only a stand-in checksum of its server path (importer)."""
    from sqlalchemy import or_
    from heftpilot_server.models import Dokument, Karte, KarteMedium, Medium
    jahre = s.scalars(select(Klasse.id).where(Klasse.gruppe_id == k.gruppe_id)).all()
    gleich = [(Dokument.fach_id == m.fach_id) & or_(
        Medium.pfad_alt == f"medien/{m.name}", Medium.pfad_alt.like(f"%/{m.fach_id}/{m.name}"))]
    if m.sha256:
        gleich.append(Medium.sha256 == m.sha256)
    return sorted(set(s.scalars(
        select(Dokument.titel).join(Karte, Karte.dokument_id == Dokument.id)
        .join(KarteMedium, KarteMedium.karte_id == Karte.id)
        .join(Medium, Medium.id == KarteMedium.medium_id)
        .where(Dokument.klasse_id.in_(jahre), or_(*gleich)))))


def entfernen(s: Session, k: Klasse, mid) -> Ablagemedium:
    m = s.get(Ablagemedium, mid) if mid else None
    if m is None or m.gruppe_id != k.gruppe_id:
        raise MedienFehler("Dieses Medium gibt es in der Klasse nicht.")
    if benutzt := in_gebrauch(s, k, m):
        raise MedienFehler(f"{m.name} steht noch in „{'“, „'.join(benutzt)}“ – erst dort "
                           "herausnehmen (Entwurf), dann entfernen.")
    from heftpilot_server import loeschliste
    loeschliste.merken(s, "medium", m.id)
    sha = m.sha256
    s.delete(m)
    s.flush()
    _datei_weg_wenn_frei(s, sha)
    return m


def _datei_weg_wenn_frei(s: Session, sha: str | None) -> None:
    if sha and not s.scalar(select(Ablagemedium.id).where(Ablagemedium.sha256 == sha)):
        if (p := datei(sha)) is not None:
            p.unlink(missing_ok=True)


def aufraeumen(s: Session, jetzt: datetime | None = None) -> int:
    """Night: media still 'vorgemerkt' (or failed) after 30 days go – no
    approved entry uses them."""
    grenze = (jetzt or _jetzt()) - VERFALL
    weg = s.scalars(select(Ablagemedium).where(
        Ablagemedium.stand.in_(("vorgemerkt", "fehler", "umwandeln")),
        Ablagemedium.vorgemerkt_am < grenze)).all()
    for m in weg:
        sha = m.sha256
        s.delete(m)
        s.flush()
        _datei_weg_wenn_frei(s, sha)
    return len(weg)


# ------------------------------------------------- check, approve, publish

_ZIEL = re.compile(r'^\s*([BTV]):\s*(medien/|server:)([^\s"]+)\s+"Quelle:', re.M)


def im_text(markdown: str) -> list[tuple[str, str, str]]:
    """(letter, 'medien/'|'server:', name) of the media lines of an entry."""
    return _ZIEL.findall(markdown)


def _benutzt(s: Session, k: Klasse, fach: str, markdown: str) -> list[Ablagemedium]:
    namen = {name for _, _, name in im_text(markdown)}
    if not namen:
        return []
    return list(s.scalars(select(Ablagemedium).where(
        Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.fach_id == fach,
        Ablagemedium.name.in_(namen))))


_ZEILE_VOLL = re.compile(r'^(\s*[BTV]:\s*)(medien/|server:)([^\s"]+)(\s+"Quelle:)', re.M)


def angleichen(s: Session, k: Klasse, markdown: str) -> str:
    """medien/ or server: as the store has the file: a video's place is only
    known after converting (above 5 MB: server), its line may say the other."""
    kopf, _ = fmt.kopf_lesen(markdown)
    fach = (kopf or {}).get("fach", "")
    if not fach or not _ZEILE_VOLL.search(markdown):
        return markdown
    ablagen = {m.name: m.ablage for m in s.scalars(select(Ablagemedium).where(
        Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.fach_id == fach,
        Ablagemedium.stand.in_(("vorgemerkt", "frei"))))}

    def ersetzen(m: re.Match) -> str:
        soll = ablagen.get(m.group(3))
        if soll is None:
            return m.group(0)
        return m.group(1) + ("server:" if soll == "server" else "medien/") + m.group(3) + \
            m.group(4)
    return _ZEILE_VOLL.sub(ersetzen, markdown)


def einbringen(s: Session, k: Klasse, root: Path, rel: Path) -> None:
    """Lay the media of the class (with a file) into the temporary class
    folder: medien/<name> next to the entries of the subject, large videos
    below server-medien/<class>/<year>/<subject>/ – where the format looks."""
    for m in s.scalars(select(Ablagemedium).where(Ablagemedium.gruppe_id == k.gruppe_id,
                                                  Ablagemedium.sha256.is_not(None))):
        quelle = datei(m.sha256)
        if quelle is None:
            continue
        if m.ablage == "server":
            if (root / "server-medien").is_symlink():
                continue                   # a git class's own server-medien: left alone
            kid = fmt.klassen_id(root, root / rel / m.fach_id / "x.md")
            ziel = root / "server-medien" / kid / str(k.jahrgang) / m.fach_id / m.name
        else:
            ziel = root / rel / m.fach_id / "medien" / m.name
        ziel.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(quelle, ziel)


def ohne_datei(s: Session, k: Klasse, markdown: str) -> dict[str, str]:
    """Media of a draft without a file yet: name → the error to show instead
    of the format's „Datei fehlt“ (being converted, or failed). They block
    the approval."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    fach = (kopf or {}).get("fach", "")
    ergebnis = {}
    for m in _benutzt(s, k, fach, rumpf or ""):
        haengt(m)
        if m.stand == "umwandeln":
            ergebnis[m.name] = (f"FEHLER {m.name} wird gerade umgewandelt – in ein, zwei "
                                "Minuten die Seite neu laden; freigeben geht erst danach.")
        elif m.stand == "fehler":
            ergebnis[m.name] = (f"FEHLER {m.name}: {m.fehler} – die Zeile entfernen oder ein "
                                "anderes Medium nehmen.")
    return ergebnis


def hinweise(s: Session, k: Klasse, markdown: str) -> list[str]:
    """New media of a draft, still to look at."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    fach = (kopf or {}).get("fach", "")
    ergebnis = []
    for m in _benutzt(s, k, fach, rumpf or ""):
        if m.stand == "vorgemerkt":
            ergebnis.append(f"HINWEIS {m.name} ist neu – vor der Freigabe ansehen (Quelle: "
                            f"{m.quelle}); mit der Freigabe kommt es in die Medien der Klasse.")
    return ergebnis


def aus_freigabe(s: Session, k: Klasse, markdown: str, person_id) -> list[Ablagemedium]:
    """The approval of an entry is the check of its new media."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    fach = (kopf or {}).get("fach", "")
    frei = []
    for m in _benutzt(s, k, fach, rumpf or ""):
        if m.stand == "vorgemerkt":
            m.stand, m.geprueft_von, m.geprueft_am = "frei", person_id, _jetzt()
            frei.append(m)
    s.flush()
    return frei


def in_www(s: Session, k: Klasse, www: Path) -> list[str]:
    """Large videos of the class into its web folder, where the app fetches
    server: media (<class>/medien/<year>/<subject>/<name>)."""
    kopiert = []
    for m in s.scalars(select(Ablagemedium).where(
            Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.ablage == "server",
            Ablagemedium.stand == "frei")):
        quelle = datei(m.sha256)
        ziel = Path(www) / k.ordner / "medien" / str(k.jahrgang) / m.fach_id / m.name
        if quelle is None or (ziel.exists() and ziel.stat().st_size == m.groesse):
            continue
        ziel.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(quelle, ziel)
        kopiert.append(str(ziel.relative_to(www)))
    return kopiert


# --------------------------------------------------------------- Commons

def _api(parameter: dict) -> dict:
    url = COMMONS_API + "?" + urllib.parse.urlencode({**parameter, "format": "json",
                                                       "formatversion": "2"})
    anfrage = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(anfrage, timeout=15) as antwort:
            return json.loads(antwort.read(4 * 1024 * 1024).decode("utf-8"))
    except (OSError, ValueError) as f:
        log.warning("Commons-API: %s", f)
        raise MedienFehler("Wikimedia Commons ist gerade nicht erreichbar.") from None


def _laden(url: str) -> bytes:
    anfrage = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(anfrage, timeout=60) as antwort:
            daten = antwort.read(LADEN_MAX + 1)
    except OSError as f:
        log.warning("Commons-Datei %s: %s", url, f)
        raise MedienFehler("Die Datei ließ sich nicht von Commons laden.") from None
    if len(daten) > LADEN_MAX:
        raise MedienFehler("Die Datei ist zu groß (höchstens 300 MB).")
    return daten


def commons_titel(text: str) -> str:
    """'https://commons.wikimedia.org/wiki/File:Kompass.jpg', 'Datei:Kompass.jpg'
    or 'Kompass.jpg' -> 'File:Kompass.jpg'."""
    text = urllib.parse.unquote(text.strip().strip('"„“'))
    if "://" in text:
        teil = urllib.parse.urlparse(text)
        if not teil.netloc.endswith(("wikimedia.org", "wikipedia.org")):
            raise MedienFehler("Nur Dateien von Wikimedia Commons.")
        text = teil.path.rsplit("/", 1)[-1]
        if teil.fragment.startswith("/media/"):
            text = teil.fragment.rsplit("/", 1)[-1]
    text = re.sub(r"^(Datei|File|Bild|Image):", "", text.replace("_", " ").strip(), flags=re.I)
    if not text or "/" in text:
        raise MedienFehler("Das ist kein Dateiname auf Commons (z. B. „Datei:Kompass.jpg“).")
    return f"File:{text}"


def _rein(html: str | None) -> str:
    text = re.sub(r"<[^>]+>", "", html or "")
    return " ".join(text.replace("&amp;", "&").replace("&nbsp;", " ").split())[:120]


def commons_info(titel: str) -> dict:
    """Address, type, size, author and licence of a file on Commons; only
    free licences pass."""
    daten = _api({"action": "query", "titles": titel, "prop": "imageinfo",
                  "iiprop": "url|size|mime|extmetadata"})
    seiten = daten.get("query", {}).get("pages", [])
    if not seiten or seiten[0].get("missing") or not seiten[0].get("imageinfo"):
        raise MedienFehler(f"{titel} gibt es auf Commons nicht.")
    ii = seiten[0]["imageinfo"][0]
    meta = ii.get("extmetadata", {})
    lizenz = _rein(meta.get("LicenseShortName", {}).get("value"))
    if not FREI.match(lizenz) or re.search(r"\b(nc|nd)\b", lizenz, re.I):
        raise MedienFehler(f"{titel}: Lizenz „{lizenz or 'unbekannt'}“ – nur CC0, gemeinfrei, "
                           "CC BY oder CC BY-SA.")
    autor = _rein(meta.get("Artist", {}).get("value")) or "unbekannt"
    if FREI.match(lizenz) and lizenz.lower().startswith(("public domain", "pd", "gemeinfrei")):
        lizenz = "gemeinfrei"
    return {"titel": seiten[0]["title"], "url": ii["url"], "mime": ii.get("mime", ""),
            "groesse": ii.get("size", 0), "autor": autor, "lizenz": lizenz,
            "quelle": f"{autor}, Wikimedia Commons, {lizenz}"}


def aus_commons(s: Session, k: Klasse, fach: str, link: str, person_id=None,
                name: str | None = None) -> Ablagemedium:
    """Fetch a Commons file into the store of the class."""
    titel = commons_titel(link)
    vorhanden = s.scalar(select(Ablagemedium).where(
        Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.fach_id == fach,
        Ablagemedium.commons == titel, Ablagemedium.stand != "fehler"))
    if vorhanden is not None:
        return vorhanden
    info = commons_info(titel)
    if info["groesse"] and info["groesse"] > LADEN_MAX:
        raise MedienFehler("Die Datei ist zu groß (höchstens 300 MB).")
    art_von(info["titel"])
    daten = _laden(info["url"])
    return speichern(s, k, fach, info["titel"].split(":", 1)[1], daten, info["quelle"],
                     "commons", person_id, commons=info["titel"],
                     name=name or info["titel"].split(":", 1)[1])


SUCHFILTER = {"bild": "filetype:bitmap", "ton": "filetype:audio", "video": "filetype:video"}


def commons_suchen(begriff: str, art: str = "bild", anzahl: int = 8) -> list[dict]:
    """Files on Commons for [begriff] with a free licence, with preview."""
    if art not in SUCHFILTER:
        raise MedienFehler("art: bild, ton oder video")
    daten = _api({"action": "query", "generator": "search", "gsrnamespace": "6",
                  "gsrsearch": f"{begriff} {SUCHFILTER[art]}", "gsrlimit": str(anzahl * 3),
                  "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
                  "iiurlwidth": "320"})
    treffer = []
    for p in sorted(daten.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0)):
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        lizenz = _rein(meta.get("LicenseShortName", {}).get("value"))
        if not FREI.match(lizenz) or re.search(r"\b(nc|nd)\b", lizenz, re.I):
            continue
        treffer.append({"commons": p["title"], "lizenz": lizenz,
                        "autor": _rein(meta.get("Artist", {}).get("value")),
                        "beschreibung": _rein(meta.get("ImageDescription", {}).get("value")),
                        "vorschau": ii.get("thumburl") or ii.get("url"),
                        "groesse_kb": (ii.get("size") or 0) // 1024})
        if len(treffer) >= anzahl:
            break
    return treffer


def einfuegen(markdown: str, karte: int, zeile_: str) -> str:
    """[zeile_] onto the front of card number [karte] (0 = first under
    „## Karten“): after its question, id and media lines, before A:/R:."""
    zeilen = markdown.split("\n")
    in_karten, nr, ziel = False, -1, None
    for i, z in enumerate(zeilen):
        s = z.strip()
        if s.startswith("## "):
            in_karten = s[3:].strip().lower() == "karten"
            continue
        if not in_karten:
            continue
        if s.startswith("- F:"):
            nr += 1
            if nr == karte:
                ziel = i + 1
        elif nr == karte and ziel is not None and re.match(r"(id|[BTV]):", s):
            ziel = i + 1
        elif nr == karte and ziel is not None:
            break
    if ziel is None:
        raise MedienFehler("Diese Karte gibt es im Entwurf nicht.")
    zeilen.insert(ziel, "  " + zeile_)
    return "\n".join(zeilen)


# placeholders an AI program without MCP writes (prompt): the editor fetches
# the file and puts the finished line in their place
_PLATZHALTER = re.compile(
    r'^([ \t]*)([BTV]):[ \t]*(?:commons:[ \t]*"?([^"\n]+?)"?|'
    r'(https?://(?:commons|upload)\.wikimedia\.org/\S+))[ \t]*$', re.M)


def platzhalter_aufloesen(s: Session, k: Klasse, markdown: str, person_id
                          ) -> tuple[str, list[tuple[str, str]]]:
    """Replace `B: commons:"Datei:…"` (and Commons links) by the finished
    lines; returns the new text and messages for the page."""
    kopf, _ = fmt.kopf_lesen(markdown)
    fach = (kopf or {}).get("fach", "")
    meldungen: list[tuple[str, str]] = []
    if not fach or not _PLATZHALTER.search(markdown):
        return markdown, meldungen

    def ersetzen(m: re.Match) -> str:
        try:
            x = aus_commons(s, k, fach, m.group(3) or m.group(4), person_id)
        except MedienFehler as f:
            meldungen.append(("fehler", str(f)))
            return m.group(0)
        meldungen.append(("ok", f"{x.name} von Commons geholt ({x.quelle})"
                                + (" – wird noch umgewandelt" if x.stand == "umwandeln" else "")))
        return m.group(1) + zeile(x)
    return _PLATZHALTER.sub(ersetzen, markdown), meldungen


# ------------------------------------------------------------- take over

def uebernehmen(s: Session, k: Klasse, inhalte: Path | None, www: Path) -> list[Ablagemedium]:
    """Once: the media files of the class repo (medien/ next to the entries)
    and the large videos of its web folder into the store, as approved
    (they are in approved entries)."""
    from heftpilot_server import quellen
    from heftpilot_server.models import Dokument, KarteMedium, Karte, Medium
    neu = []
    repo = quellen.repo_fuer(k.ordner, inhalte) if inhalte else None
    jahre = s.scalars(select(Klasse.id).where(Klasse.gruppe_id == k.gruppe_id)).all()
    zeilen = s.execute(select(Dokument, Medium).join(Karte, Karte.dokument_id == Dokument.id)
                       .join(KarteMedium, KarteMedium.karte_id == Karte.id)
                       .join(Medium, Medium.id == KarteMedium.medium_id)
                       .where(Dokument.klasse_id.in_(jahre),
                              Medium.ablage.in_(("paket", "server")))).all()
    for d, med in zeilen:
        name = Path(med.pfad_alt or "").name
        if not name or s.scalar(select(Ablagemedium.id).where(
                Ablagemedium.gruppe_id == k.gruppe_id, Ablagemedium.fach_id == d.fach_id,
                Ablagemedium.name == name)):
            continue
        if med.ablage == "paket":
            quelle = repo / Path(d.git_pfad or "").parent / med.pfad_alt if repo else None
        else:
            quelle = Path(www) / k.ordner / "medien" / med.pfad_alt
        if quelle is None or not quelle.is_file():
            continue
        daten = quelle.read_bytes()
        m = Ablagemedium(gruppe_id=k.gruppe_id, fach_id=d.fach_id, name=name,
                         art={"bild": "bild", "ton": "ton"}.get(med.art, "video"),
                         ablage=med.ablage, sha256=_ablegen(daten, Path(name).suffix.lower()),
                         groesse=len(daten), quelle=med.quelle, herkunft="repo", stand="frei",
                         vorgemerkt_am=_jetzt(), geprueft_von=d.geprueft_von,
                         geprueft_am=d.geprueft_am or _jetzt())
        s.add(m)
        s.flush()
        neu.append(m)
    return neu
