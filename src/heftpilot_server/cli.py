"""Command line: `heftpilot <befehl>`.

    heftpilot datenbank            Schema anlegen/aktualisieren (Alembic)
    heftpilot import [--inhalte P] [--benachrichtigen]
                                   Klassen-Repo in die Datenbank übernehmen
                                   (--benachrichtigen: Mail „neue Inhalte“)
    heftpilot uebersicht           was in der Datenbank steht
    heftpilot app-schluessel       Lernstand-Schlüssel der App → DB-Schlüssel (TSV)
    heftpilot export <klasse> --ziel D        Datenbank → Markdown (Rundreise)
    heftpilot bauen <klasse> --ziel D [--vergleichen]
                                   App-Pakete aus der Datenbank (wie bauen.py --bauen)
    heftpilot vergleichen <a> <b>  zwei Paketordner vergleichen
    heftpilot mail-test [--an A]   Testmail (an HEFTPILOT_MAIL_BETRIEB)
    heftpilot eltern anlegen --mail M --name N --klasse K [--schueler-ab-16]
    heftpilot eltern liste
    heftpilot eltern loeschen --mail M [--ja]
                                   Elternkonten (nur die eigene Familie, Plan-Schritt 18)
    heftpilot moderator ernennen|entziehen --mail M --klasse K
                                   Moderator einer Klasse (darf ein KI-Programm über
                                   MCP verbinden, Plan-Schritt 19c)
    heftpilot bauen K --veroeffentlichen
                                   Klasse mit Quelle db: Pakete direkt in den Webordner
    heftpilot sichern --ziel D     Klassen mit Quelle db als Markdown (nächtlich)
    heftpilot spiegeln [--klasse K] [--ohne-push]
                                   Klassen mit Quelle db als Commit ins Klassen-Repo
                                   (Klon unter HEFTPILOT_SPIEGEL, nächtlich)
    heftpilot klasse quelle K db|git
    heftpilot schule KUERZEL [--name N] [--webseite URL]
                                   woher die Inhalte einer Klasse kommen: db = Entwürfe,
                                   im Browser freigegeben (der Import überspringt sie);
                                   git = Klassen-Repo wie bisher
    heftpilot scans seiten [--neu] Seiten (Bilder, Fingerabdrücke) für Scans nachholen,
                                   die vor M2b hochgeladen wurden; --neu: alle
                                   Fingerabdrücke neu berechnen
    heftpilot scans einlesen DATEI --klasse K --von M [--seiten 1-2] [--ohne-kopf 1]
                                   [--kopf-prozent 8] [--fach F] [--heft N] [--vorschau D]
                                   [--ausfuehren]
                                   vorhandene Scans (z. B. aus dem NAS, nur lesen) ins
                                   Scan-Archiv; ohne --ausfuehren nur anzeigen
    heftpilot umfrage auswerten [--csv D]
    heftpilot umfrage warteliste [--mails]
                                   Umfrage: Zahlen je Frage, alle Antworten als CSV;
                                   bestätigte Warteliste (Adressen nur mit --mails)

`--melden` bei import und bauen: bei Fehlern bzw. Unterschieden eine Mail an
HEFTPILOT_MAIL_BETRIEB (mail.py; ohne Einstellungen nur ein Hinweis).
"""
import argparse
import sys
from pathlib import Path

from sqlalchemy import func, select

from heftpilot_server import quellen
from heftpilot_server.config import einstellungen
from heftpilot_server.db import sitzung


def alembic_url(url: str) -> str:
    """Alembic keeps its options in a ConfigParser: a % (e.g. in the database
    password, or percent-encoded in the URL) must be doubled there."""
    return url.replace("%", "%%")


def datenbank(_):
    from alembic import command
    from alembic.config import Config
    wurzel = Path(__file__).resolve().parent
    cfg = Config()
    cfg.set_main_option("script_location", str(wurzel / "migrationen"))
    cfg.set_main_option("sqlalchemy.url", alembic_url(einstellungen().datenbank))
    vorher = _version(einstellungen().datenbank)
    command.upgrade(cfg, "head")
    nachher = _version(einstellungen().datenbank)
    if vorher == nachher:
        print(f"Datenbank ist auf dem neuesten Stand (Version {nachher}).")
    else:
        print(f"Datenbank aktualisiert: Version {vorher or 'leer'} → {nachher}.")


def _version(url: str) -> str | None:
    """Migration version of the database (None for an empty one)."""
    from sqlalchemy import create_engine, inspect, text
    engine = create_engine(url)
    try:
        with engine.connect() as v:
            if not inspect(v).has_table("alembic_version"):
                return None
            return v.execute(text("select version_num from alembic_version")).scalar()
    finally:
        engine.dispose()


def import_(args):
    """Every content repo on its own: errors in one repo leave its classes
    unchanged, the others are imported anyway (exit code 1 at the end)."""
    from heftpilot_server.importer import ImportFehler, importieren
    alle = quellen.repos(Path(args.inhalte) if args.inhalte else None)
    if not alle:
        sys.exit(f"Kein Klassen-Repo unter {args.inhalte or einstellungen().inhalte}")
    abgebrochen = False
    with sitzung() as s:
        for inhalte in alle:
            print(f"== {inhalte.name}")
            try:
                e = importieren(s, inhalte, args.erzwingen)
            except ImportFehler as f:
                s.rollback()
                abgebrochen = True
                print("\n".join(f.fehler), file=sys.stderr)
                print(f"Abbruch: {len(f.fehler)} Fehler in {inhalte.name} – dort nichts "
                      "geändert.", file=sys.stderr)
                if args.melden:
                    from heftpilot_server.mail import betrieb_melden
                    betrieb_melden(f"Import abgebrochen ({len(f.fehler)} Fehler)",
                                   f"Der Import aus {inhalte} wurde abgebrochen, in der "
                                   "Datenbank ist für dieses Repo nichts geändert.\n\n"
                                   + "\n".join(f.fehler))
                continue
            print(f"Klassen: {', '.join(e.klassen) or '–'}")
            print(f"neu {e.neu}, geändert {e.geaendert}, unverändert {e.unveraendert}, "
                  f"entfernt {e.entfernt}")
            for h in e.hinweise:
                print(h)
            if args.benachrichtigen and e.aenderungen:
                from heftpilot_server.benachrichtigung import benachrichtigen
                b = benachrichtigen(s, e)
                print(f"Mail „neue Inhalte“: {b.gesendet} geschickt"
                      + (f", {b.fehler} fehlgeschlagen" if b.fehler else ""))
    if abgebrochen:
        sys.exit(1)


def uebersicht(_):
    from heftpilot_server.models import Dokument, Karte, Klasse, Medium, Vokabel
    with sitzung() as s:
        for k in s.scalars(select(Klasse).order_by(Klasse.ordner)):
            n = s.scalar(select(func.count()).select_from(Dokument)
                         .where(Dokument.klasse_id == k.id))
            print(f"{k.ordner}: {n} Dokumente")
        for name, tabelle in (("Vokabeln", Vokabel), ("Karten", Karte), ("Medien", Medium)):
            print(f"{name}: {s.scalar(select(func.count()).select_from(tabelle))}")


def app_schluessel(args):
    """Table: key the app uses today (list title::question) -> database key."""
    import heftpilot_format as fmt
    print("klasse\tapp_schluessel\tart\tdokument\tdb_schluessel")
    for inhalte in quellen.repos(Path(args.inhalte) if args.inhalte else None):
        b = fmt.Bericht(inhalte)
        eintraege = fmt.repo_lesen(inhalte, b)
        if b.fehler:
            print("\n".join(b.fehler), file=sys.stderr)
            sys.exit(1)
        for zeile in fmt.app_schluessel(inhalte, eintraege):
            print("\t".join(zeile))


def export(args):
    from heftpilot_server.export import exportieren
    with sitzung() as s:
        try:
            dateien = exportieren(s, args.klasse, Path(args.ziel))
        except LookupError as f:
            sys.exit(str(f))
    print(f"{len(dateien)} Dateien nach {args.ziel}")


def bauen(args):
    import tempfile

    import heftpilot_format as fmt
    from heftpilot_server.pakete import bauen as aus_db, vergleichen
    if args.veroeffentlichen:
        return veroeffentlichen_(args)
    if not args.ziel:
        sys.exit("--ziel fehlt (oder --veroeffentlichen für eine Klasse mit Quelle db)")
    inhalte = quellen.repo_fuer(args.klasse, Path(args.inhalte) if args.inhalte else None)
    if inhalte is None:
        sys.exit(f"Klasse {args.klasse} in keinem Klassen-Repo gefunden")
    with sitzung() as s:
        try:
            # compared with the Markdown build: the structure from the headers
            ordner = aus_db(s, args.klasse, inhalte, Path(args.ziel),
                            mit_gliederung=not args.vergleichen)
        except LookupError as f:
            sys.exit(str(f))
    print(f"Pakete aus der Datenbank: {ordner}")
    if not args.vergleichen:
        return
    # the same build from the Markdown (as bauen.py --bauen), then compare
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)
    if b.fehler:
        print("\n".join(b.fehler), file=sys.stderr)
        sys.exit(1)
    with tempfile.TemporaryDirectory() as tmp:
        fmt.pakete_bauen(inhalte, eintraege, Path(tmp), fmt.Bericht(inhalte))
        unterschiede = vergleichen(Path(tmp) / ordner.relative_to(Path(args.ziel)), ordner)
    _unterschiede_melden(unterschiede, args.klasse if args.melden else None)


def veroeffentlichen_(args):
    from heftpilot_server import ausgabe
    from heftpilot_server.models import Klasse
    with sitzung() as s:
        k = s.scalar(select(Klasse).where(Klasse.ordner == args.klasse))
        if k is None:
            sys.exit(f"Klasse {args.klasse} nicht in der Datenbank")
        try:
            dateien = ausgabe.veroeffentlichen(s, k, einstellungen().www, einstellungen().inhalte)
        except (ausgabe.AusgabeFehler, LookupError) as f:
            sys.exit(str(f))
    print(f"{args.klasse}: {', '.join(dateien)} nach {einstellungen().www}/{args.klasse}/")


def spiegeln_(args):
    from heftpilot_server import spiegel
    from heftpilot_server.models import Klasse
    e = einstellungen()
    if not e.spiegel_autor:
        sys.exit("HEFTPILOT_SPIEGEL_AUTOR fehlt in .env (Autor der Commits)")
    with sitzung() as s:
        try:
            if args.klasse:
                k = s.scalar(select(Klasse).where(Klasse.ordner == args.klasse))
                if k is None:
                    sys.exit(f"Klasse {args.klasse} nicht in der Datenbank")
                repo = quellen.repo_fuer(k.ordner, e.spiegel)
                if repo is None:
                    sys.exit(f"Kein Klon von {k.ordner} unter {e.spiegel}")
                zeilen = [spiegel.spiegeln(s, k, repo, e.spiegel_autor, not args.ohne_push)
                          or f"{k.ordner}: unverändert"]
            else:
                zeilen = spiegel.alle(s, e.spiegel, e.spiegel_autor, not args.ohne_push)
        except spiegel.SpiegelFehler as f:
            sys.exit(str(f))
    print("\n".join(zeilen) or "Keine Klasse mit Quelle db.")


def sichern_(args):
    from heftpilot_server import ausgabe
    with sitzung() as s:
        klassen = ausgabe.sichern(s, Path(args.ziel))
    print(f"Gesichert nach {args.ziel}: {', '.join(klassen) or 'keine Klasse mit Quelle db'}")


def fristen_(args):
    from heftpilot_server import fristen
    with sitzung() as s:
        b = fristen.ausfuehren(s, einstellungen().scans, mails=not args.ohne_mail)
    print(b.text())


def loeschliste_(args):
    """After playing back a database backup: delete again what was deleted
    since the dump (RECOVERY.md, Abschnitt Heftpilot)."""
    from datetime import datetime

    from heftpilot_server import loeschliste
    if einstellungen().loeschliste is None:
        sys.exit("Keine Löschliste eingestellt (HEFTPILOT_LOESCHLISTE)")
    if args.aktion == "liste":
        for e in loeschliste.lesen():
            print(f"{e['zeit']:%d.%m.%Y %H:%M}  {e['art']}  {e['id']}")
        return
    try:
        seit = datetime.fromisoformat(args.seit)
    except (TypeError, ValueError):
        sys.exit("--seit: Zeit des eingespielten Dumps, z. B. 2026-10-18T07:02")
    if seit.tzinfo is None:                     # local time on the Pi, as ls -l shows it
        seit = seit.astimezone()
    with sitzung() as s:
        getan = loeschliste.anwenden(s, einstellungen().scans, seit)
    print("\n".join(getan) or "nichts nachzuholen")
    print(f"{len(getan)} Löschung(en) seit {seit:%d.%m.%Y %H:%M} nachgeholt – danach "
          "`heftpilot fristen` laufen lassen")


def klasse_neu_(args):
    from heftpilot_server import betrieb, konten
    moderator = (args.moderator, args.moderator_name or args.moderator.split("@")[0]) \
        if args.moderator else None
    with sitzung() as s:
        try:
            k = betrieb.klasse_neu(s, args.schule, args.schuljahr, args.jahrgang, args.name,
                                   moderator)
        except (betrieb.BetriebFehler, konten.KontoFehler) as f:
            sys.exit(str(f))
    print(f"Klasse {k.ordner} angelegt (Quelle Datenbank)"
          + (f", Moderator {args.moderator}" if moderator else
             " – Moderator mit `heftpilot moderator ernennen` festlegen"))


def nachtlauf_(args):
    from heftpilot_server import betrieb
    zeilen, ok = betrieb.nachtlauf(sitzung, mails=not args.ohne_mail)
    print("\n".join(zeilen))
    if not ok:
        sys.exit(1)


def aktiv_(args):
    from heftpilot_server import betrieb
    with sitzung() as s:
        zeilen, ruhig = betrieb.aktiv(s)
    print("\n".join(zeilen))
    if not ruhig:
        sys.exit(1)


def umfrage_(args):
    """Survey results (counts, CSV) and the confirmed waiting list."""
    from heftpilot_server import umfrage
    from heftpilot_server.models import Warteliste
    with sitzung() as s:
        if args.aktion == "auswerten":
            print(umfrage.als_text(umfrage.auswerten(s)))
            if args.csv:
                Path(args.csv).write_text(umfrage.als_csv(s), encoding="utf-8-sig")
                print(f"CSV: {args.csv}")
            return
        bestaetigt = s.scalars(select(Warteliste).where(Warteliste.bestaetigt.is_not(None))
                               .order_by(Warteliste.erstellt)).all()
        offen = s.scalar(select(func.count()).select_from(Warteliste)
                         .where(Warteliste.bestaetigt.is_(None)))
        print(f"bestätigt: {len(bestaetigt)} (Pilotklasse "
              f"{sum(w.pilotklasse for w in bestaetigt)}, Crowdfunding "
              f"{sum(w.crowdfunding for w in bestaetigt)}), unbestätigt: {offen}")
        if args.mails:
            for w in bestaetigt:
                art = ",".join(x for x, ja in (("pilot", w.pilotklasse),
                                               ("crowdfunding", w.crowdfunding)) if ja)
                print(f"{w.email}\t{art}")


def videos_uebernehmen_(args):
    """Once per class: the videos of the entries approved before the video
    list existed into the list (title and channel from YouTube)."""
    from sqlalchemy import select

    from heftpilot_server import videos
    from heftpilot_server.models import Klasse
    with sitzung() as s:
        k = s.scalar(select(Klasse).where(Klasse.ordner == args.klasse))
        if k is None:
            sys.exit(f"Klasse {args.klasse} gibt es nicht.")
        neu = videos.uebernehmen(s, k)
        s.commit()
        for v in neu:
            print(f"{v.fach_id:12} {v.youtube_id}  {v.kanal} – {v.titel}  ({v.thema})")
        print(f"{len(neu)} Video(s) übernommen.")


def medien_uebernehmen_(args):
    """Once per class: the media files of its repo and the large videos of
    its web folder into the media store (medien.py)."""
    from sqlalchemy import select

    from heftpilot_server import medien
    from heftpilot_server.config import einstellungen
    from heftpilot_server.models import Klasse
    e = einstellungen()
    with sitzung() as s:
        k = s.scalar(select(Klasse).where(Klasse.ordner == args.klasse))
        if k is None:
            sys.exit(f"Klasse {args.klasse} gibt es nicht.")
        neu = medien.uebernehmen(s, k, e.inhalte, e.www)
        s.commit()
        for m in neu:
            print(f"{m.fach_id:12} {m.ablage:6} {m.name}  ({m.quelle})")
        print(f"{len(neu)} Medium/Medien übernommen.")


def app_web_(args):
    """Install the Flutter web build for the preview (plan-web-vorschau)."""
    from heftpilot_server import konto_vorschau, vorschau
    try:
        zeilen = vorschau.app_einspielen(Path(args.zip), konto_vorschau.app_ordner())
    except vorschau.VorschauFehler as f:
        sys.exit(str(f))
    print("\n".join(zeilen))


def pruefen_(args):
    from heftpilot_server import betrieb
    with sitzung() as s:
        erg = betrieb.pruefen(s)
    for art, zeile in erg:
        print(f"{art:8} {zeile}")
    fehlt = sum(1 for art, _ in erg if art == "FEHLT")
    print(f"\n{fehlt} Punkt(e) fehlen." if fehlt else "\nAlles Nötige ist eingerichtet.")
    if fehlt:
        sys.exit(1)


def webuntis_lesen_(args):
    from heftpilot_server import webuntis
    with sitzung() as s:
        zeilen = webuntis.alle_lesen(s)
    print("\n".join(zeilen) or "WebUntis: keine Klasse mit Adresse")


def heftdienst_erinnern_(args):
    from heftpilot_server import heftdienst
    with sitzung() as s:
        b = heftdienst.erinnern(s)
    print(f"Heftdienst: {b.familien} Erinnerung(en) an Familien, {b.moderatoren} an "
          f"Moderatoren, {b.fehler} fehlgeschlagen")


def _unterschiede_melden(unterschiede, melden_fuer=None):
    for u in unterschiede:
        print(u)
    if unterschiede:
        print(f"{len(unterschiede)} Unterschied(e)", file=sys.stderr)
        if melden_fuer:
            from heftpilot_server.mail import betrieb_melden
            betrieb_melden(f"Pakete aus der DB ungleich ({melden_fuer})",
                           f"heftpilot bauen {melden_fuer} --vergleichen: "
                           f"{len(unterschiede)} Unterschied(e) zu den Paketen aus dem "
                           "Markdown.\n\n" + "\n".join(unterschiede))
        sys.exit(1)
    print("gleich")


def vergleichen_(args):
    from heftpilot_server.pakete import vergleichen
    _unterschiede_melden(vergleichen(Path(args.a), Path(args.b)))


def mail_test(args):
    from heftpilot_server.mail import MailFehler, eingerichtet, senden
    e = einstellungen()
    if not eingerichtet(e):
        sys.exit("Mail ist nicht eingerichtet: HEFTPILOT_SMTP_HOST, _BENUTZER und "
                 "_PASSWORT fehlen (mail.env)")
    an = args.an or e.mail_betrieb
    if not an:
        sys.exit("Kein Empfänger: --an angeben oder HEFTPILOT_MAIL_BETRIEB setzen")
    try:
        senden("Heftpilot: Testmail",
               f"Testmail vom Heftpilot-Server über {e.smtp_host}:{e.smtp_port}.\n"
               f"Absender {e.mail_absender}, Antwort an {e.mail_antwort_an or '–'}.\n\n"
               "Wenn diese Mail ankommt, klappt der Versand. Im Kopf der Mail\n"
               "(„Original anzeigen“) sollten SPF, DKIM und DMARC „pass“ zeigen.\n", an)
    except MailFehler as f:
        sys.exit(str(f))
    print(f"Testmail an {an} geschickt.")


def melden(args):
    """A message to the operator from outside the server (e.g. the backup
    alarm of the Pi); the text comes from stdin. Exit code 1 if not sent."""
    from heftpilot_server.mail import MailFehler, senden
    try:
        if not senden(f"Heftpilot: {args.betreff}", sys.stdin.read()[:20_000]):
            sys.exit("Keine Meldung geschickt (Mail oder HEFTPILOT_MAIL_BETRIEB fehlt)")
    except MailFehler as f:
        sys.exit(f"Meldung nicht geschickt: {f}")
    print(f"Meldung an {einstellungen().mail_betrieb} geschickt.")


def eltern(args):
    from heftpilot_server import konten
    with sitzung() as s:
        try:
            if args.aktion == "anlegen":
                rolle = "schueler" if args.schueler_ab_16 else "eltern"
                p, neu = konten.anlegen(s, args.mail, args.name, args.klasse, rolle)
                print(f"{'Angelegt' if neu else 'Schon da'}: {p.anzeigename} <{p.email}>, "
                      f"Klasse {args.klasse} ({konten.ROLLENNAMEN[rolle]})")
            elif args.aktion == "liste":
                zeilen = konten.liste(s)
                for e in zeilen:
                    print(f"{e.name} <{e.mail}>  Klassen: {', '.join(e.klassen) or '–'}  "
                          f"zuletzt angemeldet: {e.zuletzt_angemeldet}  "
                          f"Browser: {e.sitzungen}  neue Inhalte per Mail: "
                          f"{'ja' if e.neue_inhalte else 'nein'}")
                if not zeilen:
                    print("Keine Elternkonten.")
            elif args.aktion == "loeschen":
                treffer = [e for e in konten.liste(s)
                           if e.mail == konten.mail_normal(args.mail)]
                if not treffer:
                    sys.exit(f"kein Konto mit {args.mail}")
                e = treffer[0]
                if not args.ja:
                    print(f"Würde löschen: {e.name} <{e.mail}> mit Klassen "
                          f"{', '.join(e.klassen) or '–'}, {e.sitzungen} Browser, "
                          "Anmelde-Links und Einstellungen. Zum Löschen: --ja")
                    return
                konten.loeschen(s, args.mail)
                print(f"Gelöscht: {e.name} <{e.mail}>")
        except konten.KontoFehler as f:
            sys.exit(str(f))


def moderator(args):
    from heftpilot_server import konten
    with sitzung() as s:
        try:
            p = konten.moderator(s, args.mail, args.klasse, args.aktion == "ernennen")
        except konten.KontoFehler as f:
            sys.exit(str(f))
        print(f"{p.anzeigename} <{p.email}> ist in {args.klasse} "
              f"{'Moderator' if args.aktion == 'ernennen' else 'kein Moderator mehr'}.")


def pruefkonto_(args):
    """Review account for the app stores (pruefzugang.py): create, show, remove."""
    from heftpilot_server import pruefzugang
    from heftpilot_server.config import einstellungen
    with sitzung() as s:
        if args.aktion == "neu":
            try:
                benutzer, wort, bis = pruefzugang.neu(s, args.tage)
            except pruefzugang.PruefFehler as f:
                sys.exit(str(f))
            print(f"Benutzer {benutzer}, Passwort {wort} – wird nur jetzt angezeigt")
            print(f"gültig bis {bis:%d.%m.%Y %H:%M} UTC, Anmeldung: /konto/pruefung")
            if not einstellungen().pruefzugang:
                print("Hinweis: HEFTPILOT_PRUEFZUGANG=true fehlt in .env – so geht die "
                      "Anmeldung noch nicht.")
        elif args.aktion == "entfernen":
            print(f"{pruefzugang.entfernen(s)} Prüfkonto/-konten entfernt")
        else:
            alle = pruefzugang.liste(s)
            print(f"Schalter: {'an' if einstellungen().pruefzugang else 'aus'}")
            for z in alle:
                zuletzt = f"{z['zuletzt']:%d.%m.%Y %H:%M}" if z["zuletzt"] else "nie"
                print(f"{z['benutzer']}: gültig bis {z['gueltig_bis']:%d.%m.%Y}, zuletzt "
                      f"angemeldet {zuletzt}{', gesperrt' if z['gesperrt'] else ''}")
            if not alle:
                print("kein Prüfkonto")


def app_zugang_(args):
    """Accesses without a person (create, remove), or the accesses of a
    class – names only, never hashes."""
    from datetime import datetime, timezone
    from heftpilot_server import app_zugang
    from heftpilot_server.models import AppZugang
    with sitzung() as s:
        g = app_zugang.gruppe_von(s, args.klasse)
        if g is None:
            sys.exit(f"Klasse {args.klasse} nicht in der Datenbank")
        if args.aktion == "neu":
            if not args.benutzer:
                sys.exit("--benutzer fehlt")
            bis = (datetime.fromisoformat(args.bis).replace(tzinfo=timezone.utc)
                   if args.bis else None)
            try:
                geheim = app_zugang.neu_von_hand(s, args.klasse, args.benutzer,
                                                 args.bezeichnung, bis)
            except app_zugang.ZugangFehler as f:
                sys.exit(str(f))
            s.commit()
            print(f"Benutzer {args.benutzer}, Passwort {geheim} – wird nur jetzt angezeigt")
            return
        if args.aktion == "entfernen":
            # an access by hand goes (e.g. a shared class user, as in M4c); a
            # family's own access is removed with the family, not here
            if not args.benutzer:
                sys.exit("--benutzer fehlt")
            z = s.scalar(select(AppZugang).where(AppZugang.gruppe_id == g.id,
                                                 AppZugang.benutzer == args.benutzer))
            if z is None:
                sys.exit(f"Kein Zugang {args.benutzer} in {args.klasse}")
            if z.person_id is not None:
                sys.exit(f"{args.benutzer} ist der Zugang einer Familie – den entfernt ein "
                         "Moderator mit der Familie (Mitglieder)")
            s.delete(z)
            app_zugang._ereignis(s, "app_zugang_entfernt", None, g.id, benutzer=args.benutzer)
            s.commit()
            print(f"{args.benutzer} entfernt (nginx merkt sich gültige Anmeldungen bis zu "
                  "5 Minuten)")
            return
        for z in s.scalars(select(AppZugang).where(AppZugang.gruppe_id == g.id)
                           .order_by(AppZugang.benutzer)):
            art = z.bezeichnung or f"Familie, {z.geraet or 'Gerät'}"
            bis = f", bis {z.gueltig_bis:%d.%m.%Y}" if z.gueltig_bis else ""
            zuletzt = (f", zuletzt genutzt {z.zuletzt_genutzt:%d.%m.%Y}" if z.zuletzt_genutzt
                       else ", noch nicht genutzt")
            print(f"{z.benutzer}  ({art}{bis}{zuletzt})")


def schule_(args):
    from heftpilot_server.models import Schule
    with sitzung() as s:
        sch = s.scalar(select(Schule).where(Schule.kuerzel == args.kuerzel))
        if sch is None:
            sys.exit(f"Schule {args.kuerzel} nicht in der Datenbank (kommt mit dem Import "
                     "aus klasse.md, schule: …)")
        if args.name is not None:
            sch.name = args.name.strip() or None
        if args.webseite is not None:
            w = args.webseite.strip()
            if w and not w.startswith("https://"):
                sys.exit("Webseite mit https://")
            sch.webseite = w or None
        s.commit()
        print(f"{sch.kuerzel}: {sch.name or '(ohne Name)'} · {sch.webseite or '(ohne Webseite)'}")


def klasse_(args):
    from heftpilot_server.models import Klasse
    with sitzung() as s:
        k = s.scalar(select(Klasse).where(Klasse.ordner == args.klasse))
        if k is None:
            sys.exit(f"Klasse {args.klasse} nicht in der Datenbank")
        alt, k.quelle = k.quelle, args.wert
        s.commit()
    print(f"{args.klasse}: Quelle {alt} → {args.wert}")
    if args.wert == "db":
        print("Der Import überspringt die Klasse jetzt; neue Inhalte kommen als Entwürfe "
              "(MCP entwurf_speichern) und werden im Browser freigegeben.")
    elif alt == "db":
        print("Achtung: Der nächste Import übernimmt wieder das Klassen-Repo – vorher "
              "freigegebene Einträge mit `heftpilot export` ins Repo bringen.")


def scans_(args):
    if args.aktion == "einlesen":
        return einlesen_(args)
    from heftpilot_server import seiten
    with sitzung() as s:
        n = seiten.nachholen(s, einstellungen().scans, args.neu)
    print(f"Fingerabdrücke für {n} Seite(n) neu berechnet." if args.neu
          else f"Seiten für {n} Scan(s) angelegt.")


def einlesen_(args):
    import heftpilot_format as fmt
    from heftpilot_server import einlesen, konten, scans
    from heftpilot_server.models import Klasse, Person
    if not args.datei:
        sys.exit("Datei fehlt: heftpilot scans einlesen DATEI --klasse K --von MAIL")
    datei = Path(args.datei)
    try:
        if not datei.is_file():
            sys.exit(f"{datei} gibt es nicht")
        datei.open("rb").close()
    except PermissionError:
        sys.exit(f"{datei}: keine Leserechte (der Container läuft als uid 1000) – die Datei "
                 "vorher in einen lesbaren Ordner kopieren")
    with sitzung() as s:
        k = s.scalar(select(Klasse).where(Klasse.ordner == args.klasse))
        if k is None:
            sys.exit(f"Klasse {args.klasse} nicht in der Datenbank")
        try:
            p = s.scalar(select(Person).where(Person.email == konten.mail_normal(args.von or "")))
        except konten.KontoFehler as f:
            sys.exit(str(f))
        if p is None:
            sys.exit(f"kein Konto mit {args.von}")
        try:
            heft, liste = einlesen.einlesen(
                s, einstellungen().scans, datei, k, p, args.fach, args.heft, args.seiten,
                args.ohne_kopf, args.ausfuehren, Path(args.vorschau) if args.vorschau else None,
                args.kopf_prozent / 100)
        except einlesen.EinleseFehler as f:
            sys.exit(str(f))
        fach = args.fach or einlesen.aus_dateiname(datei.name)[1]
        ziel = (f"{heft.fach.name} – {heft.name}" if heft else
                f"{fmt.fachname(fach)} – Heft 1 (wird angelegt)")
        print(f"{datei.name}\n  → {k.ordner}, {ziel}, als Scans von {p.anzeigename}")
        for x in liste:
            zeile = f"  Seite {x.nr}"
            if x.kopf_weg:
                zeile += f" (oben {args.kopf_prozent:g} % abgeschnitten)"
            if x.aehnlich:
                zeile += f" – sieht aus wie {', '.join(x.aehnlich)}"
            if x.ergebnis:
                zeile += f": {x.ergebnis}"
            print(zeile)
        if not args.ausfuehren:
            print("\nNichts gespeichert. Mit --ausfuehren einlesen; damit bestätigst du für "
                  f"diese Seiten:\n  {scans.ZUSTIMMUNG}")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="heftpilot", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="befehl", required=True)
    sub.add_parser("datenbank", help="Schema anlegen/aktualisieren").set_defaults(f=datenbank)
    p = sub.add_parser("import", help="Klassen-Repo übernehmen")
    p.add_argument("--inhalte", help="Klassen-Repo oder Ordner mit mehreren (sonst HEFTPILOT_INHALTE)")
    p.add_argument("--erzwingen", action="store_true",
                   help="auch einen älteren Repo-Stand als den zuletzt importierten")
    p.add_argument("--melden", action="store_true",
                   help="bei Fehlern eine Mail an HEFTPILOT_MAIL_BETRIEB")
    p.add_argument("--benachrichtigen", action="store_true",
                   help="Mail „neue Inhalte“ an Eltern und Schüler ab 16 der Klasse "
                        "(wer es eingeschaltet hat)")
    p.set_defaults(f=import_)
    p = sub.add_parser("export", help="Datenbank → Markdown (Rundreise)")
    p.add_argument("klasse", help="Ordner der Klasse, z. B. gap-2026-27-5c")
    p.add_argument("--ziel", required=True, help="leerer Ordner für die Dateien")
    p.set_defaults(f=export)
    p = sub.add_parser("bauen", help="App-Pakete aus der Datenbank")
    p.add_argument("klasse", help="Ordner der Klasse, z. B. gap-2026-27-5c")
    p.add_argument("--ziel",
                   help="Ordner für <schuljahr>/<klasse>/ (wie build/ bei bauen.py)")
    p.add_argument("--veroeffentlichen", action="store_true",
                   help="Klasse mit Quelle db: Pakete direkt in den Webordner "
                        "(HEFTPILOT_WWW/<klasse>/), wie nach einer Freigabe")
    p.add_argument("--inhalte", help="Klassen-Repo oder Ordner mit mehreren, für Medien "
                                     "und Commit-Daten (sonst HEFTPILOT_INHALTE)")
    p.add_argument("--vergleichen", action="store_true",
                   help="zusätzlich aus dem Markdown bauen und vergleichen")
    p.add_argument("--melden", action="store_true",
                   help="bei Unterschieden eine Mail an HEFTPILOT_MAIL_BETRIEB")
    p.set_defaults(f=bauen)
    p = sub.add_parser("mail-test", help="Testmail schicken")
    p.add_argument("--an", help="Empfänger (sonst HEFTPILOT_MAIL_BETRIEB)")
    p.set_defaults(f=mail_test)
    p = sub.add_parser("melden", help="Meldung an HEFTPILOT_MAIL_BETRIEB, Text von stdin "
                                      "(z. B. Alarm der Sicherung)")
    p.add_argument("betreff")
    p.set_defaults(f=melden)
    p = sub.add_parser("eltern", help="Elternkonten verwalten (nur eigene Familie)")
    esub = p.add_subparsers(dest="aktion", required=True)
    e = esub.add_parser("anlegen", help="Konto anlegen bzw. Klasse hinzufügen")
    e.add_argument("--mail", required=True)
    e.add_argument("--name", required=True)
    e.add_argument("--klasse", required=True, help="Ordner, z. B. gap-2026-27-5c")
    e.add_argument("--schueler-ab-16", action="store_true",
                   help="Schülerin/Schüler statt Elternteil – nur, wenn mindestens 16 "
                        "(darf selbst einwilligen); gespeichert wird nur die Rolle")
    esub.add_parser("liste", help="alle Elternkonten")
    e = esub.add_parser("loeschen", help="Konto mit allem löschen")
    e.add_argument("--mail", required=True)
    e.add_argument("--ja", action="store_true", help="wirklich löschen")
    p.set_defaults(f=eltern)
    p = sub.add_parser("moderator", help="Moderator einer Klasse ernennen oder entziehen")
    p.add_argument("aktion", choices=["ernennen", "entziehen"])
    p.add_argument("--mail", required=True)
    p.add_argument("--klasse", required=True, help="Ordner, z. B. gap-2026-27-5c")
    p.set_defaults(f=moderator)
    p = sub.add_parser("app-zugang", help="einen Zugang ohne Person anlegen (z. B. den "
                       "offenen Demo-Zugang) oder entfernen, die Zugänge einer Klasse zeigen")
    p.add_argument("aktion", choices=["neu", "liste", "entfernen"])
    p.add_argument("klasse", help="Kennung der Klasse, z. B. gap-2026-27-5c")
    p.add_argument("--benutzer", help="Name des Zugangs ohne Person, z. B. demo")
    p.add_argument("--bezeichnung", default="von Hand",
                   help="z. B. „Demo öffentlich“")
    p.add_argument("--bis", help="gültig bis JJJJ-MM-TT (sonst unbegrenzt)")
    p.set_defaults(f=app_zugang_)
    p = sub.add_parser("pruefkonto", help="Konto für die App-Prüfung (nur Demo-Klasse, "
                       "befristet, nur mit HEFTPILOT_PRUEFZUGANG=true)")
    p.add_argument("aktion", choices=["neu", "zeigen", "entfernen"])
    p.add_argument("--tage", type=int, default=30, help="gültig so viele Tage (Vorgabe 30)")
    p.set_defaults(f=pruefkonto_)
    p = sub.add_parser("spiegeln", help="Klassen mit Quelle db als Commit ins Klassen-Repo")
    p.add_argument("--klasse", help="nur diese Klasse (sonst alle mit Quelle db)")
    p.add_argument("--ohne-push", dest="ohne_push", action="store_true",
                   help="nur committen, nicht pushen")
    p.set_defaults(f=spiegeln_)
    p = sub.add_parser("sichern", help="Klassen mit Quelle db als Markdown sichern")
    p.add_argument("--ziel", required=True, help="Ordner, je Klasse ein Unterordner")
    p.set_defaults(f=sichern_)
    p = sub.add_parser("fristen", help="Löschfristen anwenden (nächtlich): abgelaufene Links, "
                                       "Papierkorb, Fotos zum Schuljahresende, ungenutzte Konten")
    p.add_argument("--ohne-mail", action="store_true",
                   help="keine Erinnerungen an ungenutzte Konten schicken")
    p.set_defaults(f=fristen_)
    p = sub.add_parser("nachtlauf", help="nächtliche Aufgaben (cron): Fristen, Kalender-Abos, "
                                         "Erinnerungen der Heftcrew")
    p.add_argument("--ohne-mail", action="store_true", help="keine Mails schicken (Test)")
    p.set_defaults(f=nachtlauf_)
    p = sub.add_parser("pruefen", help="Einrichtung der Instanz prüfen (was fehlt?)")
    p.set_defaults(f=pruefen_)
    p = sub.add_parser("aktiv", help="ist gerade jemand aktiv? (vor dem Ausrollen; nur Zahlen)")
    p.set_defaults(f=aktiv_)
    p = sub.add_parser("videos-uebernehmen",
                       help="Videos der freigegebenen Einträge in die Videoliste (einmalig)")
    p.add_argument("klasse", help="Klassen-Ordner, z. B. gap-2026-27-5c")
    p.set_defaults(f=videos_uebernehmen_)
    p = sub.add_parser("medien-uebernehmen",
                       help="Mediendateien aus Klassen-Repo und Webordner in die Medienablage "
                            "(einmalig)")
    p.add_argument("klasse", help="Klassen-Ordner, z. B. gap-2026-27-5c")
    p.set_defaults(f=medien_uebernehmen_)
    p = sub.add_parser("app-web", help="Web-Version der App für die Vorschau einspielen "
                                       "(ZIP von build/web)")
    p.add_argument("zip", help="z. B. /einspielen/app-web.zip")
    p.set_defaults(f=app_web_)
    p = sub.add_parser("klasse-neu", help="Klasse ohne Klassen-Repo anlegen (Quelle Datenbank)")
    p.add_argument("--schule", required=True, help="Kürzel, z. B. gap")
    p.add_argument("--schuljahr", required=True, help="z. B. 2026/27")
    p.add_argument("--jahrgang", required=True, type=int, help="Schulstufe, z. B. 5")
    p.add_argument("--name", required=True, help="z. B. 5c")
    p.add_argument("--moderator", help="Mailadresse des ersten Moderators")
    p.add_argument("--moderator-name", help="Anzeigename des Moderators")
    p.set_defaults(f=klasse_neu_)
    p = sub.add_parser("loeschliste", help="nach dem Einspielen einer Sicherung: Löschungen "
                                           "seit dem Dump nachholen")
    p.add_argument("aktion", choices=["anwenden", "liste"])
    p.add_argument("--seit", help="Zeit des eingespielten Dumps (Ortszeit), z. B. "
                                  "2026-10-18T07:02")
    p.set_defaults(f=loeschliste_)
    p = sub.add_parser("heftdienst", help="Heftdienst: Erinnerungen (montags, donnerstags; "
                                          "an anderen Tagen nichts)")
    p.add_argument("aktion", choices=["erinnern"])
    p.set_defaults(f=heftdienst_erinnern_)
    p = sub.add_parser("webuntis", help="Stundenpläne aus WebUntis lesen (nächtlich)")
    p.add_argument("aktion", choices=["lesen"])
    p.set_defaults(f=webuntis_lesen_)
    p = sub.add_parser("klasse", help="Einstellungen einer Klasse")
    p.add_argument("aktion", choices=["quelle"])
    p.add_argument("klasse", help="Ordner, z. B. demo-2026-27-5x")
    p.add_argument("wert", choices=["db", "git"])
    p.set_defaults(f=klasse_)
    p = sub.add_parser("schule", help="Name und Webseite einer Schule (für die Seiten)")
    p.add_argument("kuerzel", help="Kürzel aus klasse.md, z. B. gap")
    p.add_argument("--name", help="z. B. „Städtische Gesamtschule am Park“")
    p.add_argument("--webseite", help="https://…")
    p.set_defaults(f=schule_)
    p = sub.add_parser("scans", help="Scan-Archiv pflegen")
    p.add_argument("aktion", choices=["seiten", "einlesen"])
    p.add_argument("datei", nargs="?", help="einlesen: PDF oder Bild (nur gelesen)")
    p.add_argument("--klasse", help="einlesen: Ordner der Klasse, z. B. gap-2026-27-5c")
    p.add_argument("--von", help="einlesen: Konto, dem die Scans gehören (Eltern/Moderator)")
    p.add_argument("--fach", help="einlesen: sonst aus dem Dateinamen")
    p.add_argument("--heft", type=int, help="einlesen: Nummer des Hefts (sonst das offene)")
    p.add_argument("--seiten", help="einlesen: nur diese Seiten, z. B. 1-2,4")
    p.add_argument("--ohne-kopf", dest="ohne_kopf",
                   help="einlesen: bei diesen Seiten den Kopf (Namensfeld) abschneiden")
    p.add_argument("--kopf-prozent", dest="kopf_prozent", type=float, default=8,
                   help="einlesen: so viel Prozent der Höhe schneidet --ohne-kopf ab (8)")
    p.add_argument("--vorschau", help="einlesen: die Seiten als JPEG hierher (zum Prüfen)")
    p.add_argument("--ausfuehren", action="store_true", help="einlesen: wirklich speichern")
    p.add_argument("--neu", action="store_true",
                   help="seiten: Fingerabdrücke aller Seiten neu berechnen")
    p.set_defaults(f=scans_)
    p = sub.add_parser("vergleichen", help="zwei Paketordner vergleichen")
    p.add_argument("a")
    p.add_argument("b")
    p.set_defaults(f=vergleichen_)
    p = sub.add_parser("umfrage", help="Umfrage: Ergebnisse und Warteliste")
    p.add_argument("aktion", choices=["auswerten", "warteliste"])
    p.add_argument("--csv", help="auswerten: alle Antworten als CSV hierher")
    p.add_argument("--mails", action="store_true",
                   help="warteliste: die bestätigten Adressen ausgeben")
    p.set_defaults(f=umfrage_)
    sub.add_parser("uebersicht", help="Inhalt der Datenbank").set_defaults(f=uebersicht)
    p = sub.add_parser("app-schluessel",
                       help="Tabelle App-Schlüssel (Listentitel::Frage) → DB-Schlüssel")
    p.add_argument("--inhalte", help="Klassen-Repo oder Ordner mit mehreren (sonst HEFTPILOT_INHALTE)")
    p.set_defaults(f=app_schluessel)
    args = ap.parse_args(argv)
    args.f(args)


if __name__ == "__main__":
    main()
