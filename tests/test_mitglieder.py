"""Members and invitations (19a M4a): a moderator invites by mail, the
account comes into being only on accepting; withdrawing, expiry, limits;
removing, naming moderators, leaving."""
import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from heftpilot_server import anmeldung as an
from heftpilot_server import konten, mitglieder, rollen
from heftpilot_server.models import BrowserSitzung, Einladung, Ereignis, Klasse, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als

NEU = "neue-familie@example.org"


def _moderator(s, post):
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    return c


def _einladen(c, mail=NEU, rolle="eltern", **mehr):
    return c.post("/konto/mitglieder/einladen",
                  data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "mail": mail,
                        "name": "Familie Neu", "rolle": rolle, **mehr})


def test_einladen_und_beitreten(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    assert "<b>Mitglieder</b>" in c.get("/konto/").text
    r = _einladen(c)
    assert r.status_code == 200 and f"Einladung an {NEU} verschickt" in r.text
    assert "Offene Einladungen" in r.text and "Familie Neu" in r.text
    betreff, text, an_ = post[-1]
    assert an_ == NEU and "Einladung in die Klasse 5c" in betreff and "Beitreten" in text
    token = re.search(r"/konto/einladung/([A-Za-z0-9_-]+)", text).group(1)
    assert s.scalar(select(Person).where(Person.email == NEU)) is None   # no account yet
    # the log has ids, never the address
    assert all(NEU not in str(e.daten) for e in s.scalars(select(Ereignis)))

    neu = neuer_browser()
    seite = neu.get(f"/konto/einladung/{token}").text
    assert "lädt dich als <b>Eltern</b>" in seite and "Datenschutz" in seite and NEU in seite
    assert "Initiative von Eltern" in seite and "/datenschutz.html" in seite
    assert "sorgeberechtigt" in seite and "Initiative von Eltern" in text
    # without the confirmation no account (parent and legal guardian)
    r = neu.post(f"/konto/einladung/{token}", data={"csrf": neu.cookies["hp_csrf"]},
                 follow_redirects=False)
    assert r.status_code == 400 and "bitte vor dem beitreten bestätigen" in r.text.lower()
    assert s.scalar(select(Person).where(Person.email == NEU)) is None
    r = neu.post(f"/konto/einladung/{token}",
                 data={"csrf": neu.cookies["hp_csrf"], "zusage": "ja"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/konto/")
    angenommen = s.scalars(select(Ereignis).where(Ereignis.aktion == "einladung_angenommen")).one()
    assert angenommen.daten["zusage"] is True
    p = s.scalar(select(Person).where(Person.email == NEU))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert p.anzeigename == "Familie Neu" and rollen.rollen(s, p.id, k.id) == {"eltern"}
    # parents are fully signed in: the first upload works at once (27.11.2026)
    assert s.scalars(select(BrowserSitzung).where(BrowserSitzung.person_id == p.id)).one().stufe \
        == "voll"
    assert "Klasse 5c" in neu.get("/konto/").text
    assert neu.get(f"/konto/scans/?klasse={KLASSE}", follow_redirects=False).status_code == 200
    assert not s.scalars(select(Einladung)).all()                  # address gone
    assert neu.get(f"/konto/einladung/{token}").status_code == 404  # only once
    assert "Familie Neu" in c.get(f"/konto/mitglieder/?klasse={KLASSE}").text


def test_moderator_einladen_regeln_und_zurueckziehen(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    assert _einladen(c, MAIL).status_code == 400                    # already a parent
    r = _einladen(c, rolle="schueler")
    assert r.status_code == 400 and "mindestens 16" in r.text
    assert _einladen(c, rolle="schueler", ab16="ja").status_code == 200
    # pupils confirm their age, not custody
    token = re.search(r"/konto/einladung/([A-Za-z0-9_-]+)", post[-1][1]).group(1)
    seite = neuer_browser().get(f"/konto/einladung/{token}").text
    assert "mindestens 16 Jahre" in seite and "sorgeberechtigt" not in seite
    assert _einladen(c, rolle="moderator").status_code == 200       # replaces the open one
    (e,) = s.scalars(select(Einladung)).all()
    assert e.rolle == "moderator"
    r = c.post("/konto/mitglieder/zurueckziehen",
               data={"csrf": c.cookies["hp_csrf"], "einladung": str(e.id)})
    assert "zurückgezogen" in r.text and not s.scalars(select(Einladung)).all()
    # a moderator invitation gives reading and moderating
    _einladen(c, rolle="moderator")
    token = re.search(r"/konto/einladung/([A-Za-z0-9_-]+)", post[-1][1]).group(1)
    neu = neuer_browser()
    neu.get(f"/konto/einladung/{token}")
    neu.post(f"/konto/einladung/{token}", data={"csrf": neu.cookies["hp_csrf"], "zusage": "ja"})
    p = s.scalar(select(Person).where(Person.email == NEU))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert rollen.rollen(s, p.id, k.id) == {"eltern", "moderator"}


def test_nur_moderatoren_ablauf_und_grenze(app_mit_konto, post):
    s = app_mit_konto
    eltern = neuer_browser()
    anmelden_als(eltern, post, MAIL)
    assert eltern.get(f"/konto/mitglieder/?klasse={KLASSE}").status_code == 403
    assert _einladen(eltern).status_code == 403
    c = _moderator(s, post)
    _einladen(c)
    e = s.scalars(select(Einladung)).one()
    e.gueltig_bis = an.jetzt() - timedelta(minutes=1)              # expired
    s.commit()
    assert "Offene Einladungen" not in c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    assert not s.scalars(select(Einladung)).all()
    pid = s.scalar(select(Person.id).where(Person.email == MAIL))
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    for i in range(mitglieder.PRO_TAG):
        s.add(Ereignis(person_id=pid, aktion="eingeladen", objekt="klassengruppe",
                       objekt_id=k.gruppe_id))
    s.commit()
    r = _einladen(c, "noch-eine@example.org")
    assert r.status_code == 400 and f"Höchstens {mitglieder.PRO_TAG}" in r.text


def _beitreten(c, post, mail=NEU, rolle="eltern", **mehr):
    _einladen(c, mail, rolle, **mehr)
    token = re.search(r"/konto/einladung/([A-Za-z0-9_-]+)", post[-1][1]).group(1)
    neu = neuer_browser()
    neu.get(f"/konto/einladung/{token}")
    neu.post(f"/konto/einladung/{token}", data={"csrf": neu.cookies["hp_csrf"], "zusage": "ja"})
    return neu


def _person(s, mail=NEU):
    return s.scalar(select(Person).where(Person.email == mail))


def test_anrede_je_person(app_mit_konto, post):
    """du or Sie per person: chosen with the invitation (default by role),
    changed by a moderator or by the person; pages and mails follow it."""
    s = app_mit_konto
    c = _moderator(s, post)
    # a parent who wants Sie
    _einladen(c, anrede="sie")
    betreff, text, _ = post[-1]
    assert text.startswith("Guten Tag Familie Neu") and "Möchten Sie" in text
    assert "gesiezt" in c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    neu = _beitreten(c, post, anrede="sie")
    p = _person(s)
    assert p.anrede == "sie"
    seite = neu.get("/konto/").text
    assert "Heftpilot siezt Sie" in seite and "Lieber duzen" in seite
    # the person switches to du herself
    neu.post("/konto/einstellungen", data={"csrf": neu.cookies["hp_csrf"], "anrede": "du"})
    s.expire_all()
    assert _person(s).anrede == "du" and "Heftpilot duzt dich" in neu.get("/konto/").text
    # a moderator sets it again; nonsense is refused
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "person": str(p.id)}
    r = c.post("/konto/mitglieder/anrede", data={**daten, "anrede": "sie"})
    assert r.status_code == 200 and "Anrede jetzt „Sie“" in r.text
    assert c.post("/konto/mitglieder/anrede", data={**daten, "anrede": "ihr"}).status_code == 400
    s.expire_all()
    assert _person(s).anrede == "sie"
    # the mail on removal follows it
    c.post("/konto/mitglieder/entfernen", data={**daten, "bestaetigt": "ja"})
    assert post[-1][1].startswith("Guten Tag") and "ist Ihr Konto gelöscht" in post[-1][1]
    # the default by role: a teacher Sie, a moderator du
    from heftpilot_server.models import Einladung
    _einladen(c, "lehrer@example.org", "lehrkraft", fach_englisch="ja")
    _einladen(c, "mod@example.org", "moderator")
    assert {e.email: e.anrede for e in s.scalars(select(Einladung))} == {
        "lehrer@example.org": "sie", "mod@example.org": "du"}
    # pages before signing in use no address
    assert " du " not in neuer_browser().get("/konto/anmelden").text


def test_entfernen_mit_mail_und_konto(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    neu = _beitreten(c, post)
    p = _person(s)
    liste = c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    assert "entfernen" in liste and "zum Moderator" in liste and "seit" in liste
    frage = c.get(f"/konto/mitglieder/entfernen?klasse={KLASSE}&person={p.id}").text
    assert "Familie Neu" in frage and "Ja, entfernen" in frage
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "person": str(p.id)}
    c.post("/konto/mitglieder/entfernen", data=daten)               # without confirmation
    assert _person(s) is not None
    r = c.post("/konto/mitglieder/entfernen", data={**daten, "bestaetigt": "ja"})
    assert r.status_code == 200 and "das Konto ist gelöscht" in r.text
    s.expire_all()
    assert _person(s) is None                                       # no other class
    betreff, text, an_ = post[-1]
    assert an_ == NEU and "nicht mehr in der Klasse 5c" in betreff and "gelöscht" in text
    assert "Heftseiten bleiben" in text
    assert neu.get("/konto/", follow_redirects=False).status_code == 303   # signed out
    assert all(NEU not in str(e.daten) for e in s.scalars(select(Ereignis)))
    # oneself and the last moderator: not here
    ich = _person(s, MAIL)
    r = c.post("/konto/mitglieder/entfernen", data={**daten, "person": str(ich.id),
                                                    "bestaetigt": "ja"})
    assert r.status_code == 400 and "Klasse verlassen" in r.text


def test_moderatoren_ernennen_und_letzter_geschuetzt(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    _beitreten(c, post)
    p, ich = _person(s), _person(s, MAIL)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE}
    # the only moderator cannot give the role back – the page says why
    assert "einziger Moderator" in c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    r = c.post("/konto/mitglieder/moderator", data={**daten, "person": str(ich.id), "ja": "nein"})
    assert r.status_code == 400 and "letzte Moderator" in r.text
    r = c.post("/konto/mitglieder/moderator", data={**daten, "person": str(p.id), "ja": "ja"})
    assert "ist jetzt Moderator" in r.text and "kein Moderator mehr" in r.text
    assert rollen.rollen(s, p.id, k.id) == {"eltern", "moderator"}
    # one's own role: asked first, then given back
    r = c.post("/konto/mitglieder/moderator", data={**daten, "person": str(ich.id), "ja": "nein"})
    assert "Ja, Rolle abgeben" in r.text and "moderator" in rollen.rollen(s, ich.id, k.id)
    r = c.post("/konto/mitglieder/moderator", data={**daten, "person": str(ich.id), "ja": "ja"})
    r = c.post("/konto/mitglieder/moderator", data={**daten, "person": str(p.id), "ja": "nein"})
    assert "ist kein Moderator mehr" in r.text
    assert rollen.rollen(s, p.id, k.id) == {"eltern"}
    # someone outside the class cannot become moderator
    fremd = Person(email="fremd@example.org", anzeigename="Fremd")
    s.add(fremd)
    s.commit()
    r = c.post("/konto/mitglieder/moderator", data={**daten, "person": str(fremd.id),
                                                    "ja": "ja"})
    assert r.status_code == 400
    # parents may not
    with pytest.raises(mitglieder.MitgliedFehler, match="nur Moderatoren"):
        mitglieder.moderator_setzen(s, p.id, k, p.id, True)


def test_austreten(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    neu = _beitreten(c, post)
    assert "Klasse verlassen" in neu.get("/konto/").text
    frage = neu.get(f"/konto/austreten?klasse={KLASSE}").text
    assert "wird dein Konto gelöscht" in frage
    r = neu.post("/konto/austreten", data={"csrf": neu.cookies["hp_csrf"], "klasse": KLASSE,
                                           "bestaetigt": "ja"})
    assert r.status_code == 200 and "Konto ist gelöscht" in r.text
    s.expire_all()
    assert _person(s) is None
    # the last moderator stays
    r = c.post("/konto/austreten", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                         "bestaetigt": "ja"})
    assert r.status_code == 400 and "letzte Moderator" in r.text
    assert _person(s, MAIL) is not None


def test_rolle_und_faecher_aendern(app_mit_konto, post):
    """Parent ↔ pupil from 16 (moderator stays), subjects of a teacher."""
    from heftpilot_server import lehrkraft
    from heftpilot_server.models import Klassenleitung, Lehrauftrag
    s = app_mit_konto
    c = _moderator(s, post)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    konten.anlegen(s, "kind@example.org", "Kind", KLASSE)
    kind = _person(s, "kind@example.org")
    konten.moderator(s, "kind@example.org", KLASSE)
    s.commit()
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "person": str(kind.id)}
    assert "Rolle oder Anrede ändern" in c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    # pupil only with the confirmation of 16
    assert c.post("/konto/mitglieder/rolle", data={**daten, "rolle": "schueler"}
                  ).status_code == 400
    r = c.post("/konto/mitglieder/rolle", data={**daten, "rolle": "schueler", "ab16": "ja"})
    assert r.status_code == 200 and "jetzt Schüler ab 16" in r.text
    assert rollen.rollen(s, kind.id, k.id) == {"schueler", "moderator"}
    assert c.post("/konto/mitglieder/rolle", data={**daten, "rolle": "eltern"}).status_code == 200
    assert rollen.rollen(s, kind.id, k.id) == {"eltern", "moderator"}
    # a teacher: subjects and class teacher as ticked; nothing left – gone
    lehrer = Person(email="lehrer@example.org", anzeigename="Herr L")
    s.add(lehrer)
    s.flush()
    s.add(Lehrauftrag(person_id=lehrer.id, klasse_id=k.id, fach_id="englisch"))
    s.commit()
    ld = {**daten, "person": str(lehrer.id)}
    r = c.post("/konto/mitglieder/lehrauftrag",
               data={**ld, "fach_geographie": "ja", "klassenleitung": "ja"})
    assert r.status_code == 200 and "gespeichert" in r.text
    assert lehrkraft.lehr_faecher(s, lehrer.id, k.id) == {"geographie"}
    assert s.get(Klassenleitung, (lehrer.id, k.id)) is not None
    r = c.post("/konto/mitglieder/lehrauftrag", data=ld)
    assert "nicht mehr in der Klasse" in r.text
    assert not lehrkraft.ist_lehrkraft(s, lehrer.id, k.id)
    # not a teacher: refused
    assert c.post("/konto/mitglieder/lehrauftrag", data={**daten, "fach_englisch": "ja"}
                  ).status_code == 400
