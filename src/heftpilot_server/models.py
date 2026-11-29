"""Data model, Phase 0 (concept „konzept-plattform.md“, section 15.2).

Markdown in the class repo stays the source; these tables are derived from
it by the import and can be rebuilt at any time. `text + check` instead of
enum types keeps migrations simple. JSON becomes JSONB on PostgreSQL.
"""
import os
import time
import uuid
from datetime import date, datetime

from sqlalchemy import (JSON, BigInteger, Boolean, CheckConstraint, Date, Float,
                        DateTime, ForeignKey, Index, Integer, PrimaryKeyConstraint,
                        SmallInteger, String, Text, UniqueConstraint, Uuid, event, false, func, select)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

JSONTyp = JSON().with_variant(JSONB(), "postgresql")


def uuid7() -> uuid.UUID:
    """Time-ordered UUID (version 7): sorts by creation, good for indexes."""
    ms = int(time.time() * 1000)
    zufall = int.from_bytes(os.urandom(10), "big")
    wert = (ms & ((1 << 48) - 1)) << 80
    wert |= 0x7 << 76                       # version 7
    wert |= ((zufall >> 62) & 0xFFF) << 64  # 12 random bits
    wert |= 0b10 << 62                      # variant
    wert |= zufall & ((1 << 62) - 1)
    return uuid.UUID(int=wert)


def _id():
    return mapped_column(Uuid, primary_key=True, default=uuid7)


def _liste(*werte: str) -> str:
    return "(" + ",".join(f"'{w}'" for w in werte) + ")"


RECHTE = ("selbst", "frei", "lehrkraft", "privat")
# schueler: pupils from 16 (may consent themselves, Art. 8 GDPR) – the
# operator confirms the age when creating the account, no birth date stored
ROLLEN = ("instanz_admin", "schul_admin", "lehrkraft", "moderator", "eltern", "schueler")
# roles that read a class like parents (reading pages, worksheets, mails)
LESER = ("eltern", "schueler")


class Basis(DeclarativeBase):
    pass


# --------------------------------------------------------------- Struktur

class Schule(Basis):
    __tablename__ = "schule"
    id: Mapped[uuid.UUID] = _id()
    kuerzel: Mapped[str] = mapped_column(String(10), unique=True)   # 'gap'
    # full name and web page, shown to members of its classes (heftpilot
    # schule …); never in the class repos, which may become public
    name: Mapped[str | None] = mapped_column(Text)
    webseite: Mapped[str | None] = mapped_column(Text)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())


class Klassengruppe(Basis):
    """The lasting class over all school years (5c → 6c → 7c): members and
    roles hang here, the contents at the school year (`Klasse`). Its key is
    the folder of its first school year (`gap-2026-27-5c`), as login and the
    folder on the server. A class can end (archived, e.g. a primary school
    class after year 4): contents stay readable, new ones do not come."""
    __tablename__ = "klassengruppe"
    id: Mapped[uuid.UUID] = _id()
    schule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schule.id"))
    kennung: Mapped[str] = mapped_column(String(40), unique=True)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    archiviert_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    schule: Mapped[Schule | None] = relationship()
    jahre: Mapped[list["Klasse"]] = relationship(back_populates="gruppe")


class Klasse(Basis):
    """Tenant: one class in one school year (Klassenjahr); belongs to a
    lasting class (`Klassengruppe`)."""
    __tablename__ = "klasse"
    __table_args__ = (
        UniqueConstraint("schule_id", "schuljahr", "name"),
        CheckConstraint(f"zugang in {_liste('familie', 'klasse', 'schule')}",
                        name="klasse_zugang"),
    )
    id: Mapped[uuid.UUID] = _id()
    schule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schule.id"))
    schuljahr: Mapped[str] = mapped_column(String(7))          # '2026/27'
    jahrgang: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(20))              # '5c'
    ordner: Mapped[str] = mapped_column(String(40), unique=True)  # 'gap-2026-27-5c'
    zugang: Mapped[str] = mapped_column(String(10), default="klasse")
    stundenplan: Mapped[list | None] = mapped_column(JSONTyp)
    # Heftdienst (entwurf-heftdienst.md): subjects with duties, chosen by a
    # moderator; None or empty = no Heftdienst in this class
    heftdienst_faecher: Mapped[list | None] = mapped_column(JSONTyp)
    # WebUntis timetable as iCal subscription (webuntis.py): the address is
    # secret (a key in it) – stored here only, never shown or exported
    webuntis_ical: Mapped[str | None] = mapped_column(Text)
    webuntis_stand: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    webuntis_fehler: Mapped[str | None] = mapped_column(Text)
    # text of klasse.md below the header (for the export), migration 0003
    rumpf_markdown: Mapped[str | None] = mapped_column(Text)
    # the import refuses an older repo state than this one
    letzter_import_commit: Mapped[str | None] = mapped_column(String(40))
    # where the contents come from: 'git' (class repo, imported) or 'db'
    # (drafts approved in the browser; the import skips the class)
    quelle: Mapped[str] = mapped_column(String(3), default="git", server_default="git")
    # the lasting class; a new Klasse without one gets its own (see below)
    gruppe_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klassengruppe.id"), index=True)
    schule: Mapped[Schule | None] = relationship()
    gruppe: Mapped[Klassengruppe] = relationship(back_populates="jahre")


class Fach(Basis):
    __tablename__ = "fach"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # 'englisch'
    name: Mapped[str] = mapped_column(Text)
    farbe: Mapped[str | None] = mapped_column(String(9))


class Person(Basis):
    """Adults only (no child accounts, no data about children)."""
    __tablename__ = "person"
    __table_args__ = (CheckConstraint("anrede in ('du','sie')", name="person_anrede"),)
    id: Mapped[uuid.UUID] = _id()
    anzeigename: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text, unique=True)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    zuletzt_angemeldet: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # reminder mail before an unused account is deleted (fristen.py: 13
    # months without sign-in → mail, a month later deleted)
    erinnert: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # contribution conditions confirmed (before the first upload) and which
    # wording (bedingungen.FASSUNG)
    bedingungen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bedingungen_fassung: Mapped[str | None] = mapped_column(String(10))
    # tiles shown first on the overview, comma-separated keys (konto.KACHELN);
    # none: all tiles in their groups
    favoriten: Mapped[str | None] = mapped_column(Text)
    # form of address on pages and in mails: 'du' or 'sie' (anrede.py)
    anrede: Mapped[str] = mapped_column(String(3), default="du", server_default="du")


class Rollenzuweisung(Basis):
    """Role per scope (instance, school or class); combinable per person."""
    __tablename__ = "rollenzuweisung"
    __table_args__ = (
        PrimaryKeyConstraint("id"),
        UniqueConstraint("person_id", "rolle", "schule_id", "gruppe_id",
                         name="rollenzuweisung_eindeutig",
                         postgresql_nulls_not_distinct=True),
        CheckConstraint(
            "rolle in " + _liste(*ROLLEN), name="rolle_bekannt"),
        CheckConstraint(
            "(rolle = 'instanz_admin' and schule_id is null and gruppe_id is null)"
            " or (rolle = 'schul_admin' and schule_id is not null)"
            " or (rolle in ('moderator','eltern','schueler') and gruppe_id is not null)"
            " or rolle = 'lehrkraft'", name="rolle_bereich"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, default=uuid7)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"))
    rolle: Mapped[str] = mapped_column(String(20))
    schule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schule.id"))
    # members and moderators belong to the lasting class (all school years)
    gruppe_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("klassengruppe.id"))


class Stunde(Basis):
    """A lesson from the WebUntis subscription of a class (webuntis.py):
    only day, start, subject and whether it is cancelled – no teacher, room
    or names. Replaced on every read for the weeks read."""
    __tablename__ = "stunde"
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    tag: Mapped[date] = mapped_column(Date)
    beginn: Mapped[str] = mapped_column(String(5))         # '08:00'
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"))
    entfaellt: Mapped[bool] = mapped_column(Boolean, default=False)


class Fachpate(Basis):
    """Heftdienst by subject (17.10.2026): one family photographs the
    notebook of a subject for the whole school year – the pages stay in one
    hand. Single weeks can be given back or covered (`Dienst`)."""
    __tablename__ = "fachpate"
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 primary_key=True)
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"), primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 index=True)
    eingetragen_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    seit: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Dienst(Basis):
    """Heftdienst (entwurf-heftdienst.md): one family photographs the
    notebook of a subject for one week (ISO year and week). A row overrides
    the subject's Fachpate for that week: a person covers it, or none – the
    week is free (the Fachpate gave it back). Without a row the Fachpate has
    it, else it is free. Names only for moderators."""
    __tablename__ = "dienst"
    __table_args__ = (UniqueConstraint("klasse_id", "fach_id", "jahr", "woche",
                                       name="dienst_eindeutig"),)
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"))
    jahr: Mapped[int] = mapped_column(Integer)
    woche: Mapped[int] = mapped_column(Integer)
    # None: this week is free although the subject has a Fachpate
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="CASCADE"), index=True)
    eingetragen_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    eingetragen: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Ausfall(Basis):
    """A one-off change of a day (entwurf-stundenplan.md S2), reported by
    whoever had the duty or a moderator; the weekly timetable stays.
    art 'ausfall': it did not take place; 'nichts': it did, but there was no
    new sheet or entry – both no gap, no reminder; 'vertretung': a substitute
    teacher (who, not stored) – the gap stays, with a hint. Without a subject
    the whole day (trip, project day; moderators). With [stunde] only that
    lesson: no gap only once all lessons of the subject that day are
    reported. Counts for its day only; goes with the school year like the
    duties; who reported it only for moderators."""
    __tablename__ = "ausfall"
    __table_args__ = (UniqueConstraint("klasse_id", "tag", "fach_id", "stunde",
                                       name="ausfall_eindeutig"),
                      CheckConstraint("art in ('ausfall','nichts','vertretung')",
                                      name="ausfall_art"))
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    tag: Mapped[date] = mapped_column(Date)
    fach_id: Mapped[str | None] = mapped_column(ForeignKey("fach.id"))
    stunde: Mapped[int | None] = mapped_column(SmallInteger)
    art: Mapped[str] = mapped_column(String(10), default="ausfall", server_default="ausfall")
    gemeldet_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    gemeldet: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Fachkanal(Basis):
    """Explanation videos (plan-fachkanaele, decided 21.10.2026): per lasting
    class and subject the YouTube channels the AI takes videos from, in
    order – rang 1 the main channel, then fallbacks for topics the main one
    has not. Goes with the class into the next school year."""
    __tablename__ = "fachkanal"
    gruppe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("klassengruppe.id", ondelete="CASCADE"), primary_key=True)
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"), primary_key=True)
    rang: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    kanal: Mapped[str] = mapped_column(Text)


class Video(Basis):
    """A YouTube video of the lasting class, taken in when an entry with it
    was approved (the approval is the check); the AI suggests these first.
    Title and channel as YouTube names them (oEmbed)."""
    __tablename__ = "video"
    __table_args__ = (UniqueConstraint("gruppe_id", "youtube_id", name="video_eindeutig"),)
    id: Mapped[uuid.UUID] = _id()
    gruppe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("klassengruppe.id", ondelete="CASCADE"), index=True)
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"))
    youtube_id: Mapped[str] = mapped_column(String(11))
    titel: Mapped[str] = mapped_column(Text)
    kanal: Mapped[str] = mapped_column(Text)
    thema: Mapped[str] = mapped_column(Text)          # title of the entry it came with
    jahrgang: Mapped[int | None] = mapped_column(Integer)
    geprueft_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    geprueft_am: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Ablagemedium(Basis):
    """A picture, sound or short video in the media store of a lasting class
    (medien.py, plan-medien 22.10.2026): from Wikimedia Commons or made by a
    moderator. Cards name it as medien/<name> (small, into the package) or
    server:<name> (large video) in the folder of its subject. stand
    'umwandeln' while ffmpeg works, 'vorgemerkt' until an entry using it is
    approved (four eyes), then 'frei'. The file lies in the store by its
    checksum."""
    __tablename__ = "ablagemedium"
    __table_args__ = (
        UniqueConstraint("gruppe_id", "fach_id", "name", name="ablagemedium_name"),
        CheckConstraint("art in ('bild','ton','video')", name="ablagemedium_art"),
        CheckConstraint("ablage in ('paket','server')", name="ablagemedium_ablage"),
        CheckConstraint("herkunft in ('commons','selbst','repo')", name="ablagemedium_herkunft"),
        CheckConstraint("stand in ('umwandeln','vorgemerkt','frei','fehler')",
                        name="ablagemedium_stand"),
    )
    id: Mapped[uuid.UUID] = _id()
    gruppe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("klassengruppe.id", ondelete="CASCADE"), index=True)
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"))
    name: Mapped[str] = mapped_column(String(80))          # 'kompass.webp'
    art: Mapped[str] = mapped_column(String(5))
    ablage: Mapped[str] = mapped_column(String(6), default="paket")
    sha256: Mapped[str | None] = mapped_column(String(64))   # None while converting
    groesse: Mapped[int | None] = mapped_column(BigInteger)
    quelle: Mapped[str] = mapped_column(Text)              # as in the card line
    herkunft: Mapped[str] = mapped_column(String(7))
    commons: Mapped[str | None] = mapped_column(Text)      # 'File:Kompass.jpg'
    stand: Mapped[str] = mapped_column(String(10), default="vorgemerkt")
    fehler: Mapped[str | None] = mapped_column(Text)
    vorgemerkt_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    vorgemerkt_am: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    geprueft_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    geprueft_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class YoutubeInfo(Basis):
    """What YouTube says about a video id (oEmbed, no key, no cookies):
    stand 'ok' with title and channel, 'fehlt' (no such video), 'gesperrt'
    (embedding switched off). Kept, so a check asks once per video."""
    __tablename__ = "youtube_info"
    __table_args__ = (CheckConstraint("stand in ('ok','fehlt','gesperrt')",
                                      name="youtube_info_stand"),)
    youtube_id: Mapped[str] = mapped_column(String(11), primary_key=True)
    stand: Mapped[str] = mapped_column(String(8))
    titel: Mapped[str | None] = mapped_column(Text)
    kanal: Mapped[str | None] = mapped_column(Text)
    abgefragt: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Lehrauftrag(Basis):
    """Teacher × school year × subject (plan step 20, entwurf-lehrkraft.md):
    read, approve, edit and lock entries of this subject, see its scans (only
    to compare with the transcription). At the school year – teachers change
    with the year, families stay."""
    __tablename__ = "lehrauftrag"
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 primary_key=True)
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 primary_key=True)
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"), primary_key=True)
    seit: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Klassenleitung(Basis):
    """Class teacher of a school year: reads all subjects and sees what was
    entered and approved when; approves, locks and sees scans only where
    there is also a Lehrauftrag (entwurf-klassenverwaltung.md, 13.10.2026)."""
    __tablename__ = "klassenleitung"
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 primary_key=True)
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 primary_key=True)
    seit: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ----------------------------------------------------------------- Konten
# Parent accounts (plan step 18). Tokens are stored as SHA-256 only, so a
# database dump holds no valid link or session. Deleting a person removes
# all of this (ON DELETE CASCADE).

class Einladung(Basis):
    """Invitation to a class by a moderator (19a M4a): mail with a link, 7
    days, once. The account (and the role) only comes into being when the
    invited person accepts it on the page with the privacy notice; until
    then only the address is stored, for this purpose – deleted on accepting,
    withdrawing or expiry. Stored as SHA-256 only."""
    __tablename__ = "einladung"
    __table_args__ = (
        CheckConstraint("rolle in ('eltern','schueler','moderator','lehrkraft')",
                        name="einladung_rolle"),
        CheckConstraint("anrede in ('du','sie')", name="einladung_anrede"),
    )
    id: Mapped[uuid.UUID] = _id()
    gruppe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("klassengruppe.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(Text)
    anzeigename: Mapped[str] = mapped_column(Text)
    rolle: Mapped[str] = mapped_column(String(20))
    # teacher (rolle 'lehrkraft'): subjects of the current school year and
    # whether she is class teacher – become Lehrauftrag/Klassenleitung
    faecher: Mapped[list | None] = mapped_column(JSONTyp)
    klassenleitung: Mapped[bool] = mapped_column(Boolean, default=False,
                                                 server_default="false")
    # form of address for the mail, the page and a new account (anrede.py)
    anrede: Mapped[str] = mapped_column(String(3), default="du", server_default="du")
    eingeladen_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    gruppe: Mapped[Klassengruppe] = relationship()


class AppZugang(Basis):
    """App access to a lasting class (19a M4b): user and password for the
    content server, given by the family itself on "Mein Konto". The password
    is shown once and stored only as Argon2 hash; nginx asks the server for
    every request (`app_zugang.pruefen`, auth_request). One access per device
    (since entwurf-app-verbinden.md, connected by QR code or created by hand),
    so a device is signed off alone. Accesses without a person are made by
    hand – today only the open demo access; the shared class accesses went
    with M4c (18.10.2026)."""
    __tablename__ = "app_zugang"
    __table_args__ = (
        UniqueConstraint("gruppe_id", "benutzer", name="app_zugang_benutzer"),
    )
    id: Mapped[uuid.UUID] = _id()
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="CASCADE"), index=True)
    gruppe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("klassengruppe.id", ondelete="CASCADE"), index=True)
    benutzer: Mapped[str] = mapped_column(String(24))
    passwort_hash: Mapped[str] = mapped_column(Text)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # old accesses by hand: what it is („Klassenzugang“, „Lehrkraft“), until when
    bezeichnung: Mapped[str | None] = mapped_column(Text)
    gueltig_bis: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # day of the last use by the app (only the day, written once a day): an
    # account used only through the app is not "unused" (fristen.py)
    zuletzt_genutzt: Mapped[date | None] = mapped_column(Date)
    # name of the device, given by the family („Tablet“, „Handy 2“)
    geraet: Mapped[str | None] = mapped_column(String(40))
    # the app's web view signs in with this access (app_anmeldung.py,
    # 27.11.2026); moderator functions there only after the device was
    # confirmed once with the code from a mail
    bestaetigt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gruppe: Mapped[Klassengruppe] = relationship()


class Verbindungscode(Basis):
    """Code in the QR code on "Mein Konto" (entwurf-app-verbinden.md): the
    app trades it once, within 10 minutes, for a new device access of the
    person in the class (school year [klasse_id], the access is for its
    lasting class). Stored only as SHA-256."""
    __tablename__ = "verbindungscode"
    id: Mapped[uuid.UUID] = _id()
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 index=True)
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    code_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    geraet: Mapped[str | None] = mapped_column(String(40))
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    benutzt_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Anmeldelink(Basis):
    """Magic link: one use, short-lived, bound to the requesting browser."""
    __tablename__ = "anmeldelink"
    id: Mapped[uuid.UUID] = _id()
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 index=True)
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    bindung_sha256: Mapped[str] = mapped_column(String(64))
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    benutzt_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 6-digit code in the same mail, only for the requesting browser (SHA-256
    # with the link id, at most 5 tries)
    code_sha256: Mapped[str | None] = mapped_column(String(64))
    code_versuche: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Pruefzugang(Basis):
    """Sign-in with user name and password for the app review of Apple and
    Google (pruefzugang.py, 26.11.2026): one person without mail, only in the
    demo class, limited in time, off unless switched on in .env."""
    __tablename__ = "pruefzugang"
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 primary_key=True)
    benutzer: Mapped[str] = mapped_column(String(40), unique=True)
    passwort_hash: Mapped[str] = mapped_column(Text)
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fehlversuche: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    gesperrt_bis: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())


class BrowserSitzung(Basis):
    """A signed-in browser (cookie); listed and revocable per person."""
    __tablename__ = "sitzung"
    id: Mapped[uuid.UUID] = _id()
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 index=True)
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    browser: Mapped[str | None] = mapped_column(Text)   # rough, e.g. "Firefox, Android"
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    zuletzt_genutzt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                      server_default=func.now())
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # 'voll', or 'eltern' when the link was opened in another browser: read
    # and settings only; moderator functions need a confirmation first
    stufe: Mapped[str] = mapped_column(String(6), default="voll", server_default="voll")
    # signed in by the app with its access (app_anmeldung.py): one day only,
    # and confirming the browser confirms that device
    app_zugang_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_zugang.id", ondelete="CASCADE"))


class Benachrichtigung(Basis):
    """What a person gets by mail (one row per person)."""
    __tablename__ = "benachrichtigung"
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 primary_key=True)
    neue_inhalte: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # reminders of the own Heftdienst (Monday, Thursday)
    heftdienst: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # moderators: drafts of others waiting for approval (freigabe_mail.py)
    entwuerfe: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


# ------------------------------------------------------- MCP (OAuth 2.1)

class OAuthClient(Basis):
    """A program registered for MCP (dynamic client registration, RFC 7591);
    registrations without a connection go after a day."""
    __tablename__ = "oauth_client"
    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    daten: Mapped[dict] = mapped_column(JSONTyp)        # metadata as registered
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())


class OAuthAnfrage(Basis):
    """Authorization request waiting for the consent of a signed-in
    moderator on /konto/mcp/<token> (20 minutes)."""
    __tablename__ = "oauth_anfrage"
    id: Mapped[uuid.UUID] = _id()
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_client.client_id",
                                                      ondelete="CASCADE"))
    daten: Mapped[dict] = mapped_column(JSONTyp)        # AuthorizationParams
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Verbindung(Basis):
    """A program a person allowed to use Heftpilot over MCP; listed and
    revocable on the account page. Codes and tokens hang on it."""
    __tablename__ = "mcp_verbindung"
    id: Mapped[uuid.UUID] = _id()
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_client.client_id",
                                                      ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)              # client_name, e.g. "Claude"
    scopes: Mapped[str] = mapped_column(Text)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    zuletzt_genutzt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                      server_default=func.now())


class OAuthCode(Basis):
    """Authorization code: once, 5 minutes."""
    __tablename__ = "oauth_code"
    code_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    verbindung_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_verbindung.id", ondelete="CASCADE"))
    daten: Mapped[dict] = mapped_column(JSONTyp)        # challenge, redirect_uri, resource
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OAuthToken(Basis):
    """Access token (1 hour) or refresh token (30 days, rotated)."""
    __tablename__ = "oauth_token"
    __table_args__ = (CheckConstraint("art in ('zugriff','erneuern')", name="oauth_token_art"),)
    token_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    verbindung_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_verbindung.id", ondelete="CASCADE"), index=True)
    art: Mapped[str] = mapped_column(String(10))
    resource: Mapped[str | None] = mapped_column(Text)
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- Inhalte

class Dokument(Basis):
    """One Markdown file: a notebook entry or a vocabulary page."""
    __tablename__ = "dokument"
    __table_args__ = (
        UniqueConstraint("klasse_id", "schluessel"),
        CheckConstraint("art in ('eintrag','vokabeln')", name="dokument_art"),
        CheckConstraint("quelle_art is null or quelle_art in ('heft','tafel','arbeitsblatt')",
                        name="dokument_quelle"),
        CheckConstraint("herkunft in " + _liste("abschrift", "lehrkraft",
                        "arbeitsblatt-inhalt", "ki-entwurf", "frei"), name="dokument_herkunft"),
        CheckConstraint("status in ('entwurf','in_pruefung','freigegeben','gesperrt')",
                        name="dokument_status"),
        CheckConstraint("quelle_system in ('git','db')", name="dokument_quelle_system"),
    )
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id"))
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"))
    schluessel: Mapped[str] = mapped_column(Text)   # 'geographie/2026-10-02-luftbilder-karten'
    art: Mapped[str] = mapped_column(String(10))
    titel: Mapped[str] = mapped_column(Text)
    datum: Mapped[date | None] = mapped_column(Date)
    heftseite: Mapped[int | None] = mapped_column(Integer)
    # notebook number (`heft:`), page numbers count per notebook
    heft: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # topic of the notebook (Format 9 `thema:`/`themanummer:`)
    thema_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("thema.id", ondelete="SET NULL"), index=True)
    # place within its topic when sorted by hand (else by page or date)
    position: Mapped[int | None] = mapped_column(Integer)
    nummer: Mapped[int | None] = mapped_column(Integer)
    sprache: Mapped[str | None] = mapped_column(String(20))
    quelle_art: Mapped[str | None] = mapped_column(String(15))
    herkunft: Mapped[str] = mapped_column(String(25), default="abschrift")
    ki_unterstuetzt: Mapped[bool] = mapped_column(Boolean, default=False)
    ki_modell: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(15), default="freigegeben")
    erstellt_von: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("person.id"))
    geprueft_von: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("person.id"))
    geprueft_am: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rumpf_markdown: Mapped[str] = mapped_column(Text)
    quelle_system: Mapped[str] = mapped_column(String(3), default="git")
    git_pfad: Mapped[str | None] = mapped_column(Text)
    git_commit: Mapped[str | None] = mapped_column(String(40))
    inhalt_sha256: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)

    klasse: Mapped[Klasse] = relationship()
    fach: Mapped[Fach] = relationship()
    thema: Mapped["Thema | None"] = relationship()
    vokabeln: Mapped[list["Vokabel"]] = relationship(
        back_populates="dokument", cascade="all, delete-orphan", order_by="Vokabel.pos")
    karten: Mapped[list["Karte"]] = relationship(
        back_populates="dokument", cascade="all, delete-orphan", order_by="Karte.pos")
    arbeitsblaetter: Mapped[list["Arbeitsblatt"]] = relationship(
        back_populates="dokument", cascade="all, delete-orphan")


class DokumentVersion(Basis):
    __tablename__ = "dokument_version"
    dokument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dokument.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    markdown_komplett: Mapped[str] = mapped_column(Text)
    git_commit: Mapped[str | None] = mapped_column(String(40))
    geaendert_von: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("person.id"))
    geaendert_am: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                   server_default=func.now())


class Vokabel(Basis):
    __tablename__ = "vokabel"
    __table_args__ = (
        UniqueConstraint("dokument_id", "pos"),
        UniqueConstraint("dokument_id", "schluessel", name="vokabel_schluessel_eindeutig"),
    )
    id: Mapped[uuid.UUID] = _id()
    dokument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dokument.id", ondelete="CASCADE"))
    pos: Mapped[int] = mapped_column(Integer)
    fremd: Mapped[str] = mapped_column(Text)
    deutsch: Mapped[str] = mapped_column(Text)
    hinweis: Mapped[str | None] = mapped_column(Text)
    sprache: Mapped[str | None] = mapped_column(String(20))
    # 'colour=farbe' (both sides normalised); kept on re-import, for progress
    schluessel: Mapped[str] = mapped_column(Text)
    dokument: Mapped[Dokument] = relationship(back_populates="vokabeln")


class Karte(Basis):
    __tablename__ = "karte"
    __table_args__ = (
        UniqueConstraint("dokument_id", "pos"),
        UniqueConstraint("dokument_id", "schluessel", name="karte_schluessel_eindeutig"),
        CheckConstraint("typ in ('frage','auswahl','luecke','vokabel','schreiben','mehrfach')",
                        name="karte_typ"),
    )
    id: Mapped[uuid.UUID] = _id()
    dokument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dokument.id", ondelete="CASCADE"))
    pos: Mapped[int] = mapped_column(Integer)
    typ: Mapped[str] = mapped_column(String(10), default="frage")
    frage: Mapped[str] = mapped_column(Text)
    antwort: Mapped[str] = mapped_column(Text)
    extra: Mapped[dict | None] = mapped_column(JSONTyp)
    # `id:` from the Markdown, else SHA-256 of the normalised question
    schluessel: Mapped[str] = mapped_column(String(64))
    dokument: Mapped[Dokument] = relationship(back_populates="karten")
    medien: Mapped[list["KarteMedium"]] = relationship(
        cascade="all, delete-orphan",
        order_by=lambda: (KarteMedium.seite, KarteMedium.pos))


class Medium(Basis):
    """A file (or YouTube video), content-addressed by SHA-256."""
    __tablename__ = "medium"
    __table_args__ = (
        CheckConstraint("art in ('bild','ton','video','pdf','youtube')", name="medium_art"),
        CheckConstraint("ablage in ('paket','server','extern')", name="medium_ablage"),
        CheckConstraint("recht is null or recht in " + _liste(*RECHTE), name="medium_recht"),
    )
    id: Mapped[uuid.UUID] = _id()
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    art: Mapped[str] = mapped_column(String(10))
    mime: Mapped[str | None] = mapped_column(Text)
    groesse: Mapped[int | None] = mapped_column(BigInteger)
    youtube_id: Mapped[str | None] = mapped_column(String(11))
    ablage: Mapped[str] = mapped_column(String(10))
    pfad_alt: Mapped[str | None] = mapped_column(Text)   # 'medien/x.jpg' or 'geo/x.mp4'
    quelle: Mapped[str] = mapped_column(Text)            # mandatory, as today
    recht: Mapped[str | None] = mapped_column(String(10))
    erstellt_von: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("person.id"))


class KarteMedium(Basis):
    __tablename__ = "karte_medium"
    __table_args__ = (CheckConstraint("seite in ('vorne','hinten')", name="karte_medium_seite"),)
    karte_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("karte.id", ondelete="CASCADE"),
                                                primary_key=True)
    seite: Mapped[str] = mapped_column(String(6), primary_key=True)
    pos: Mapped[int] = mapped_column(Integer, primary_key=True)
    medium_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medium.id"))
    medium: Mapped[Medium] = relationship()


class Arbeitsblatt(Basis):
    __tablename__ = "arbeitsblatt"
    __table_args__ = (CheckConstraint("recht in " + _liste(*RECHTE), name="arbeitsblatt_recht"),)
    id: Mapped[uuid.UUID] = _id()
    dokument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dokument.id", ondelete="CASCADE"))
    medium_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("medium.id"))
    titel: Mapped[str] = mapped_column(Text)
    quelle: Mapped[str] = mapped_column(Text)
    recht: Mapped[str] = mapped_column(String(10))
    dokument: Mapped[Dokument] = relationship(back_populates="arbeitsblaetter")
    medium: Mapped[Medium] = relationship()


# ------------------------------------------------- Belege, Nachweise, Ausgabe

class Heft(Basis):
    """A notebook of a class and subject ("Vokabelheft 1", "Hefter"); scans
    belong to one. Vocabulary books are ordered by page, binders by date;
    a full notebook is closed and the next one gets nummer + 1."""
    __tablename__ = "heft"
    __table_args__ = (UniqueConstraint("klasse_id", "fach_id", "nummer"),
                      CheckConstraint("ordnung in ('seite','datum')", name="heft_ordnung"))
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"))
    fach_id: Mapped[str] = mapped_column(ForeignKey("fach.id"))
    nummer: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    ordnung: Mapped[str] = mapped_column(String(6), default="datum")
    abgeschlossen: Mapped[bool] = mapped_column(Boolean, default=False)
    angelegt_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    angelegt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    fach: Mapped[Fach] = relationship()


class Thema(Basis):
    """A topic of a notebook, numbered like a chapter in a book („I.5
    Römische Zahlzeichen“, „1 Unit 1“); entries belong to at most one. Order
    by number (natural), else by `position` (by hand), else by name."""
    __tablename__ = "thema"
    id: Mapped[uuid.UUID] = _id()
    heft_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("heft.id", ondelete="CASCADE"),
                                               index=True)
    nummer: Mapped[str | None] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(Text)
    position: Mapped[int | None] = mapped_column(Integer)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    heft: Mapped[Heft] = relationship()


class MailAusstehend(Basis):
    """An approved change waiting for the mail "neue Inhalte": approvals in a
    row make one mail (benachrichtigung.vormerken / faellige_senden)."""
    __tablename__ = "mail_ausstehend"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"),
                                    primary_key=True, autoincrement=True)
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    schluessel: Mapped[str] = mapped_column(Text)
    wie: Mapped[str] = mapped_column(String(10))           # neu | geaendert
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Hervorhebung(Basis):
    """Moderators put topics and entries at the top of the app for an
    occasion („Schulaufgabe Englisch“) until a date (entwurf-app-gliederung.md,
    S3); afterwards it is gone by itself."""
    __tablename__ = "hervorhebung"
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    anlass: Mapped[str] = mapped_column(Text)
    bis: Mapped[date] = mapped_column(Date)
    # a weekly plan: its topics and entries are gone through in the order of
    # `position`, the app starts "Los geht's" with the first not practised
    plan: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    erstellt_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    ziele: Mapped[list["HervorhebungZiel"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True,
        order_by="HervorhebungZiel.position")


class HervorhebungZiel(Basis):
    """One topic or one entry of an occasion."""
    __tablename__ = "hervorhebung_ziel"
    __table_args__ = (CheckConstraint("(thema_id is null) <> (dokument_id is null)",
                                      name="hervorhebung_ziel_eins"),)
    id: Mapped[uuid.UUID] = _id()
    hervorhebung_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("hervorhebung.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    thema_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("thema.id", ondelete="CASCADE"))
    dokument_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dokument.id", ondelete="CASCADE"))
    thema: Mapped["Thema | None"] = relationship()
    dokument: Mapped["Dokument | None"] = relationship()


class Original(Basis):
    """Scan/photo of a notebook page. ablage 'server': in the scan archive of
    the class (scans.py), visible to its moderators and whoever uploaded it;
    'nas'/'objekt': only a reference."""
    __tablename__ = "original"
    __table_args__ = (CheckConstraint("ablage in ('nas','objekt','server')",
                                      name="original_ablage"),
                      UniqueConstraint("klasse_id", "sha256_upload"))
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("klasse.id"), index=True)
    # of the stored file (without metadata); sha256_upload: of the file as
    # uploaded – the same file twice is recognised by it
    sha256: Mapped[str] = mapped_column(String(64))
    ablage: Mapped[str] = mapped_column(String(6))
    pfad: Mapped[str] = mapped_column(Text)
    dateiname: Mapped[str | None] = mapped_column(Text)
    aufgenommen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fach_id: Mapped[str | None] = mapped_column(ForeignKey("fach.id"))
    sichtbar_fuer: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("person.id"))
    # the teacher of the subject may see it (only to compare with the
    # transcription); whoever uploaded it can switch that off per scan
    fuer_lehrkraft: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    heft_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("heft.id"))
    sha256_upload: Mapped[str | None] = mapped_column(String(64))
    mime: Mapped[str | None] = mapped_column(String(40))
    groesse: Mapped[int | None] = mapped_column(BigInteger)
    seiten: Mapped[int | None] = mapped_column(Integer)
    hochgeladen_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    hochgeladen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # time of the uploader's confirmation (no names or marks visible,
    # moderators may transcribe it with their AI program)
    zustimmung: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # which wording was confirmed (scans.ZUSTIMMUNGEN)
    zustimmung_fassung: Mapped[str | None] = mapped_column(String(10))
    # locked by a moderator (e.g. a name is visible): only moderators see it
    gesperrt: Mapped[bool] = mapped_column(Boolean, default=False)
    # the photo itself deleted at the end of its school year (fristen.py);
    # the row stays: checksum, confirmation, page hashes (duplicates, proof
    # of where a transcription came from)
    datei_geloescht: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gesperrt_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    # lessons the photos can come from, fixed at the upload
    # (heftkalender.fenster): from the lesson after the last covered one up
    # to the day of the upload; fenster_von None: nothing covered before
    fenster_von: Mapped[date | None] = mapped_column(Date)
    fenster_bis: Mapped[date | None] = mapped_column(Date)
    # uploaded as „Heft weiß ich nicht“: lies in the main notebook of the
    # subject until a moderator confirms it or moves it (scans.heft_bestaetigen)
    heft_unklar: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # „Aus der Stunde am …“ from whoever uploaded it (optional): a suggestion
    datum_vorschlag: Mapped[date | None] = mapped_column(Date)
    # the page number from whoever uploaded it (optional, 27.11.2026): a
    # suggestion for assigning, in notebooks by page number
    seite_vorschlag: Mapped[int | None] = mapped_column(SmallInteger)
    heft: Mapped[Heft | None] = relationship()


class Heftstelle(Basis):
    """A spot in a notebook: a page (vocabulary book) or a date (binder).
    Several scans of the same spot are its versions („Stand vom …“); the
    newest one counts."""
    __tablename__ = "heftstelle"
    __table_args__ = (UniqueConstraint("heft_id", "seite"), UniqueConstraint("heft_id", "datum"),
                      CheckConstraint("seite is not null or datum is not null",
                                      name="heftstelle_seite_oder_datum"))
    id: Mapped[uuid.UUID] = _id()
    heft_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("heft.id", ondelete="CASCADE"))
    seite: Mapped[int | None] = mapped_column(Integer)
    datum: Mapped[date | None] = mapped_column(Date)
    # where the date comes from: heft (on the page), bestaetigt (a
    # moderator), geschaetzt (the AI, within the window – shown „ca.“);
    # None: from before, counts as confirmed
    datum_herkunft: Mapped[str | None] = mapped_column(String(12))
    # does it follow on from the spot before: schliesst_an | luecke | unklar
    anschluss: Mapped[str | None] = mapped_column(String(12))
    anschluss_notiz: Mapped[str | None] = mapped_column(Text)
    angelegt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    heft: Mapped[Heft] = relationship()

    @property
    def geschaetzt(self) -> bool:
        return self.datum is not None and self.datum_herkunft == "geschaetzt"


class ScanSeite(Basis):
    """One page of a scan (an image has one, a PDF one per page) with a
    rendered image for PDFs, fingerprints to recognise the same page in a
    new photo, and where in the notebook it belongs (spot and part)."""
    __tablename__ = "scan_seite"
    __table_args__ = (UniqueConstraint("original_id", "nr"),)
    id: Mapped[uuid.UUID] = _id()
    original_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("original.id", ondelete="CASCADE"),
                                                   index=True)
    nr: Mapped[int] = mapped_column(Integer)          # 1 = first page of the file
    pfad: Mapped[str] = mapped_column(Text)           # image of the page in the archive
    breite: Mapped[int] = mapped_column(Integer)
    hoehe: Mapped[int] = mapped_column(Integer)
    # difference hash of the whole page and of top/middle/bottom third (16 hex)
    hash: Mapped[str] = mapped_column(String(16))
    streifen: Mapped[list] = mapped_column(JSONTyp)
    # share of dark pixels in the bottom fifth: near 0 = room left on the page
    tinte_unten: Mapped[float] = mapped_column(Float)
    heftstelle_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("heftstelle.id", ondelete="SET NULL"), index=True)
    # several photos of one spot: their order (1, 2, 3 … – an entry over two
    # pages); pages with the same part are stands of the same page (photo
    # taken again), the newest counts
    teil: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # nothing to transcribe on this page (lesson plan, exercise, already in
    # another entry): why – the page leaves the work list
    ohne_abschrift: Mapped[str | None] = mapped_column(String(20))
    zugeordnet_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    original: Mapped[Original] = relationship()
    heftstelle: Mapped[Heftstelle | None] = relationship()


class Entwurf(Basis):
    """A transcription saved by a moderator (MCP `entwurf_speichern`),
    checked against the format, waiting for approval in the browser. In a
    class with quelle 'db' the approval writes it into the database; in a
    git class it is downloaded and committed to the class repo."""
    __tablename__ = "entwurf"
    __table_args__ = (CheckConstraint(
        "status in ('offen','freigegeben','verworfen')", name="entwurf_status"),)
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"),
                                                 index=True)
    pfad: Mapped[str] = mapped_column(Text)            # 'englisch/vokabeln-s05.md'
    markdown: Mapped[str] = mapped_column(Text)
    # version of the document it changes (None: a new document); approval
    # refuses if the document has changed since
    basis_version: Mapped[int | None] = mapped_column(Integer)
    scans: Mapped[list | None] = mapped_column(JSONTyp)   # ids of the scans it comes from
    hinweise: Mapped[list | None] = mapped_column(JSONTyp)  # warnings of the check
    status: Mapped[str] = mapped_column(String(11), default="offen")
    erstellt_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    geaendert: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    entschieden_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    entschieden: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kommentar: Mapped[str | None] = mapped_column(Text)
    # the author approved it although the class has other moderators
    ohne_zweite_pruefung: Mapped[bool] = mapped_column(Boolean, default=False,
                                                       server_default="false")
    # approved without a scan of the notebook page (confirmed on the page);
    # a scan can still be added afterwards
    ohne_scan: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # in the wastebasket of the class (the status stays for restoring)
    geloescht: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    geloescht_von: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("person.id", ondelete="SET NULL"))
    # ids of moderators who edited this draft of someone else (took it over)
    mitautoren: Mapped[list | None] = mapped_column(JSONTyp)


class UploadLink(Basis):
    """Short-lived link to upload scans without signing in, made by a
    moderator's AI program (MCP `upload_link`) – opened on the phone or
    used by Claude Code. Scans count as uploaded by that moderator. Stored
    as SHA-256 only."""
    __tablename__ = "upload_link"
    token_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("person.id", ondelete="CASCADE"),
                                                 index=True)
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id", ondelete="CASCADE"))
    heft_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("heft.id", ondelete="CASCADE"))
    fach_id: Mapped[str | None] = mapped_column(ForeignKey("fach.id"))
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    gueltig_bis: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DokumentSeite(Basis):
    """Which photos an entry comes from, in their order (step 2 of
    entwurf-themen.md): set on approval, with „stimmt so“ and when sorting.
    A page may belong to two entries (two dated entries on one notebook
    page); deleting a scan removes only the link, the entry stays."""
    __tablename__ = "dokument_seite"
    dokument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dokument.id", ondelete="CASCADE"),
                                                   primary_key=True)
    scan_seite_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scan_seite.id", ondelete="CASCADE"), primary_key=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)


class DokumentOriginal(Basis):
    __tablename__ = "dokument_original"
    dokument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dokument.id", ondelete="CASCADE"),
                                                   primary_key=True)
    original_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("original.id"), primary_key=True)
    seiten: Mapped[str | None] = mapped_column(Text)


class Ereignis(Basis):
    """Audit log – append only."""
    __tablename__ = "ereignis"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"),
                                    primary_key=True, autoincrement=True)
    zeit: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    person_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    aktion: Mapped[str] = mapped_column(Text)
    objekt: Mapped[str] = mapped_column(Text)
    objekt_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    daten: Mapped[dict | None] = mapped_column(JSONTyp)


class Paket(Basis):
    """Built content packages (katalog.json + ZIPs)."""
    __tablename__ = "paket"
    id: Mapped[uuid.UUID] = _id()
    klasse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("klasse.id"))
    fach_id: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(Text)
    datei: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    groesse: Mapped[int | None] = mapped_column(BigInteger)
    gebaut: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- Umfrage

class UmfrageAntwort(Basis):
    """One filled-in survey (konzept-umfrage.md): anonymous – no person, no
    IP, only the day it came in. Never linked to the waiting list."""
    __tablename__ = "umfrage_antwort"
    id: Mapped[uuid.UUID] = _id()
    umfrage: Mapped[str] = mapped_column(String(20))       # e.g. '2026-start'
    tag: Mapped[date] = mapped_column(Date)
    rolle: Mapped[str] = mapped_column(String(20))
    antworten: Mapped[dict] = mapped_column(JSONTyp)


class Warteliste(Basis):
    """Mail address for the pilot or the start of the crowdfunding – only
    with consent, confirmed by mail (double opt-in), on its own table."""
    __tablename__ = "warteliste"
    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(Text, unique=True)
    pilotklasse: Mapped[bool] = mapped_column(Boolean, default=False)
    crowdfunding: Mapped[bool] = mapped_column(Boolean, default=False)
    # link in the confirmation mail; stays for signing off again
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    erstellt: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now())
    bestaetigt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@event.listens_for(Session, "before_flush")
def _gruppe_fuer_neue_klasse(session, kontext, instanzen):
    """A new school year without a lasting class gets its own, keyed by its
    folder (the first school year of a class). A next school year (6c) is
    given the group of the 5c explicitly when it is created."""
    for k in list(session.new):
        if isinstance(k, Klasse) and k.gruppe is None and k.gruppe_id is None:
            with session.no_autoflush:
                g = session.scalar(select(Klassengruppe).where(
                    Klassengruppe.kennung == k.ordner))
            k.gruppe = g or Klassengruppe(kennung=k.ordner, schule=k.schule,
                                          schule_id=k.schule_id)


def _fk_ohne_index() -> list[tuple[str, str]]:
    """(table, column) of every foreign key no index starts with – except
    those to fach (a fixed list, never deleted). Deleting a person or a class
    looks these up (konten.konto_entfernen sets a dozen of them to NULL)."""
    fehlen = []
    for t in sorted(Basis.metadata.tables.values(), key=lambda t: t.name):
        anfaenge = {list(t.primary_key.columns)[0].name} if t.primary_key.columns else set()
        anfaenge |= {list(i.columns)[0].name for i in t.indexes}
        anfaenge |= {list(c.columns)[0].name for c in t.constraints
                     if isinstance(c, UniqueConstraint) and c.columns}
        for fk in sorted(t.foreign_keys, key=lambda f: f.parent.name):
            if fk.parent.name not in anfaenge and fk.column.table.name != "fach":
                fehlen.append((t.name, fk.parent.name))
    return fehlen


# migration 0034 creates the same indexes on PostgreSQL
for _tabelle, _spalte in _fk_ohne_index():
    Index(f"ix_{_tabelle}_{_spalte}", Basis.metadata.tables[_tabelle].c[_spalte])
