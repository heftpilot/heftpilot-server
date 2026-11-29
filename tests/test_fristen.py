"""Retention (fristen.py, Datenschutz-Paket Löschkonzept): expired links
go, drafts leave the wastebasket after 30 days, scan photos go at the end of
their school year (the row stays), unused accounts get a reminder and are
deleted a month later – an app-only family is not unused, the last
moderator stays. Contribution conditions before the first upload."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from heftpilot_server import anmeldung as an
from heftpilot_server import bedingungen, entwuerfe, fristen, konten
from heftpilot_server.models import (AppZugang, BrowserSitzung, Entwurf, Klasse, Original,
                                     Person, ScanSeite)

from test_entwuerfe import NEU, pid
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, foto, hochladen  # noqa: F401

ANDERE = "zweite-familie@example.org"


def _k(s):
    return s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))


def test_abgelaufenes_und_papierkorb(app_mit_konto, inhalte, archiv):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    jetzt = datetime.now(timezone.utc)
    s.add(BrowserSitzung(person_id=pid(s), token_sha256="a" * 64, gueltig_bis=jetzt - timedelta(1),
                         erstellt=jetzt, zuletzt_genutzt=jetzt))
    e, _ = entwuerfe.speichern(s, pid(s), _k(s), inhalte, "englisch/vokabeln-s02.md", NEU)
    entwuerfe.entwurf_loeschen(s, pid(s), e)
    s.commit()
    b = fristen.ausfuehren(s, archiv, jetzt + timedelta(days=10), mails=False)
    assert b.abgelaufen >= 1 and b.entwuerfe == 0 and s.get(Entwurf, e.id) is not None
    b = fristen.ausfuehren(s, archiv, jetzt + timedelta(days=31), mails=False)
    assert b.entwuerfe == 1 and s.get(Entwurf, e.id) is None


def test_fotos_zum_schuljahresende(app_mit_konto, post, archiv):
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert hochladen(c, [("a.jpg", foto())]).status_code == 200
    o = s.scalar(select(Original))
    dateien = [archiv / o.pfad] + [archiv / x.pfad for x in s.scalars(select(ScanSeite))]
    assert all(d.is_file() for d in dateien)
    assert fristen.schuljahresende("2026/27") == date(2027, 8, 1)
    fristen.ausfuehren(s, archiv, datetime(2027, 7, 31, tzinfo=timezone.utc), mails=False)
    assert o.datei_geloescht is None
    from heftpilot_server.models import Dienst
    s.add(Dienst(klasse_id=_k(s).id, fach_id="englisch", jahr=2027, woche=20,
                 person_id=pid(s), eingetragen=datetime(2027, 5, 1, tzinfo=timezone.utc)))
    s.commit()
    b = fristen.ausfuehren(s, archiv, datetime(2027, 8, 1, 3, tzinfo=timezone.utc), mails=False)
    assert b.fotos == 1 and not any(d.exists() for d in dateien)
    assert not s.scalars(select(Dienst)).all()             # Heftdienst of the year gone
    # the row stays with checksum and confirmation, but nobody sees it any more
    o = s.get(Original, o.id)
    assert o.datei_geloescht and o.gesperrt and o.sha256 and o.zustimmung
    from heftpilot_server import scans
    assert not scans.sichtbar(s, pid(s), o) and not scans.liste(s, pid(s), _k(s))


def test_ungenutzte_konten_erinnern_loeschen(app_mit_konto, post, archiv):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    p = s.scalar(select(Person).where(Person.email == ANDERE))
    alt = datetime.now(timezone.utc) - timedelta(days=400)
    p.zuletzt_angemeldet = alt
    s.scalar(select(Person).where(Person.email == MAIL)).zuletzt_angemeldet = alt
    s.commit()
    jetzt = datetime.now(timezone.utc)
    b = fristen.ausfuehren(s, archiv, jetzt)
    assert b.erinnert == 2 and post[-1][0] == "Heftpilot: Dein Konto wird bald gelöscht"
    # signed in after the reminder: stays
    b = fristen.ausfuehren(s, archiv, jetzt + timedelta(days=31))
    assert b.geloescht == 1                          # the other family
    assert s.scalar(select(Person).where(Person.email == ANDERE)) is None
    # the last moderator stays – with a hint for the operator
    assert s.scalar(select(Person).where(Person.email == MAIL)) is not None
    assert any("letzter Moderator" in h for h in b.hinweise)


def test_nur_app_genutzt_ist_nicht_ungenutzt(app_mit_konto, archiv):
    s = app_mit_konto
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    p = s.scalar(select(Person).where(Person.email == ANDERE))
    p.zuletzt_angemeldet = datetime.now(timezone.utc) - timedelta(days=500)
    s.add(AppZugang(person_id=p.id, gruppe_id=_k(s).gruppe_id, benutzer="zweite",
                    passwort_hash="x", erstellt=an.jetzt(),
                    zuletzt_genutzt=date.today() - timedelta(days=3)))
    s.commit()
    b = fristen.ausfuehren(s, archiv, mails=False)
    assert b.erinnert == 0 and b.geloescht == 0


def test_beitragsbedingungen_vor_dem_ersten_hochladen(app_mit_konto, post, archiv):
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get(f"/konto/scans/?klasse={KLASSE}").text
    # one checkbox per form: what the photos are, and the conditions with it
    # (no notebook yet: only the form for another or a new notebook)
    assert "Beitragsbedingungen" in seite and seite.count('type="checkbox" name="zustimmung"') == 1
    assert 'name="bedingungen"' not in seite and 'name="bedingungen_mit" value="ja"' in seite
    # the conditions themselves right at the form, no link away (27.11.2026)
    assert "Nutzungsrecht:" in seite and 'href="/konto/bedingungen"' not in seite
    c.get("/konto/scans/")
    r = c.post("/konto/scans/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                      "heft": "neu:englisch"},
               files=[("dateien", ("a.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 400
    p = s.scalar(select(Person).where(Person.email == MAIL))
    assert not bedingungen.bestaetigt(p)
    r = c.post("/konto/scans/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                      "heft": "neu:englisch", "zustimmung": "ja",
                                      "bedingungen_mit": "ja"},
               files=[("dateien", ("a.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 200, r.text
    s.expire_all()
    p = s.scalar(select(Person).where(Person.email == MAIL))
    assert bedingungen.bestaetigt(p) and p.bedingungen_fassung == bedingungen.FASSUNG
    # afterwards the checkbox no longer names them; the page shows the date
    seite = c.get(f"/konto/scans/?klasse={KLASSE}").text
    assert "bedingungen_mit" not in seite and "Beitragsbedingungen</a>" not in seite
    assert "bestätigt" in c.get("/konto/bedingungen").text
