"""Survey before the crowdfunding (umfrage.py): anonymous answers, questions
by role, waiting list with double opt-in, retention, results."""
import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from heftpilot_server import api, mail, umfrage
from heftpilot_server.db import sitzung_api
from heftpilot_server.models import UmfrageAntwort, Warteliste

from test_konto import neuer_browser


@pytest.fixture
def app_s(s):
    api.app.dependency_overrides[sitzung_api] = lambda: s
    yield s
    api.app.dependency_overrides.clear()


@pytest.fixture
def post(monkeypatch):
    gesendet = []
    monkeypatch.setattr(mail, "senden",
                        lambda betreff, text, an=None: gesendet.append((betreff, text, an)) or True)
    return gesendet


def _ausfuellen(c, rolle, **antworten):
    r = c.get(f"/konto/umfrage/fragen?rolle={rolle}")
    assert r.status_code == 200
    daten = {"csrf": c.cookies["hp_csrf"], "rolle": rolle, **antworten}
    return r, c.post("/konto/umfrage/fragen", data=daten, follow_redirects=False)


def test_eltern_fragen_ohne_lehrkraft_fragen_und_anonym(app_s):
    c = neuer_browser()
    r = c.get("/konto/umfrage")
    assert r.status_code == 200 and 'name="rolle"' in r.text
    assert "Lernstände bleiben auf dem Gerät" in r.text
    assert "Demo-Klasse ausprobieren" in r.text and "/app/android/" in r.text
    # link preview (26.11.2026): absolute picture address, the picture itself
    bild = re.search(r'<meta property="og:image" content="([^"]+)"', r.text).group(1)
    assert bild.startswith("https://") and bild.endswith("/konto/umfrage/vorschau.jpg")
    v = c.get("/konto/umfrage/vorschau.jpg")
    assert v.status_code == 200 and v.headers["content-type"] == "image/jpeg"
    seite, r = _ausfuellen(c, "eltern", stufen=["5-6", "erfunden"], heute_gut="4",
                           mitmachen="pro_woche", unterstuetzen="ja", betrag="10-20",
                           abschriften="ja", freitext="  gute Idee  ",
                           lern_apps=["andere"], lern_apps_andere=" phase6 ")
    assert "Wie gut klappt das?" in seite.text and "Tafelbilder" not in seite.text
    assert "Was motiviert Ihr Kind" in seite.text and "ANTON" in seite.text
    assert "nur für Ihr eigenes Kind" in seite.text              # 26.11.2026
    # „andere“ apps as one line of text (25.11.2026)
    assert '<input type="text" name="lern_apps_andere"' in seite.text
    assert "freiwilligen Beiträgen" in seite.text and "Spende" not in seite.text
    assert r.status_code == 303 and r.headers["location"] == "/konto/umfrage/danke"
    a = app_s.scalar(select(UmfrageAntwort))
    assert a.rolle == "eltern"
    # unknown options and questions of other roles are dropped
    assert a.antworten == {"stufen": ["5-6"], "heute_gut": 4, "mitmachen": "pro_woche",
                           "unterstuetzen": "ja", "betrag": "10-20", "freitext": "gute Idee",
                           "lern_apps": ["andere"], "lern_apps_andere": "phase6"}
    # a second answer from this browser does not count twice
    _ausfuellen(c, "eltern", unterstuetzen="nein")
    assert len(app_s.scalars(select(UmfrageAntwort)).all()) == 1
    assert "schon teilgenommen" in c.get("/konto/umfrage").text


def test_unterstuetzer_nur_unterstuetzung(app_s):
    c = neuer_browser()
    seite, _ = _ausfuellen(c, "unterstuetzer", unterstuetzen="vielleicht")
    assert "Welche Schulart?" not in seite.text and "Dankeschön" in seite.text
    assert c.get("/konto/umfrage/fragen?rolle=unbekannt", follow_redirects=False) \
        .status_code == 303


def test_ohne_csrf_nichts_gespeichert(app_s):
    c = neuer_browser()
    r = c.post("/konto/umfrage/fragen", data={"rolle": "eltern"})
    assert r.status_code == 403
    assert app_s.scalar(select(UmfrageAntwort)) is None


def test_warteliste_double_opt_in_und_austragen(app_s, post):
    c = neuer_browser()
    c.get("/konto/umfrage/danke")
    daten = {"csrf": c.cookies["hp_csrf"], "mail": "Mama@Example.org", "pilotklasse": "ja"}
    # without consent nothing is stored
    r = c.post("/konto/umfrage/warteliste", data=daten)
    assert r.status_code == 400 and app_s.scalar(select(Warteliste)) is None and not post
    r = c.post("/konto/umfrage/warteliste", data={**daten, "einwilligung": "ja"})
    assert r.status_code == 200 and "Mail ist unterwegs" in r.text
    w = app_s.scalar(select(Warteliste))
    assert w.email == "mama@example.org" and w.pilotklasse and not w.crowdfunding
    assert w.bestaetigt is None
    token = re.search(r"/konto/umfrage/warteliste/([A-Za-z0-9_-]+)", post[-1][1]).group(1)
    # opening the link alone (mail scanner) confirms nothing
    assert "Bestätigen" in c.get(f"/konto/umfrage/warteliste/{token}").text
    assert w.bestaetigt is None
    c.post("/konto/umfrage/warteliste/link",
           data={"csrf": c.cookies["hp_csrf"], "token": token, "aktion": "bestaetigen"})
    app_s.refresh(w)
    assert w.bestaetigt is not None
    c.post("/konto/umfrage/warteliste/link",
           data={"csrf": c.cookies["hp_csrf"], "token": token, "aktion": "austragen"})
    assert app_s.scalar(select(Warteliste)) is None
    assert c.get(f"/konto/umfrage/warteliste/{token}").status_code == 404


def test_unbestaetigte_nach_7_tagen_weg(s):
    umfrage.eintragen(s, "a@example.org", True, False)
    umfrage.eintragen(s, "b@example.org", False, True)
    b = s.scalar(select(Warteliste).where(Warteliste.email == "b@example.org"))
    b.bestaetigt = datetime.now(timezone.utc)
    s.commit()
    assert umfrage.aufraeumen(s, datetime.now(timezone.utc)) == 0
    assert umfrage.aufraeumen(s, datetime.now(timezone.utc) + timedelta(days=8)) == 1
    s.commit()
    assert [w.email for w in s.scalars(select(Warteliste))] == ["b@example.org"]


def test_auswerten_und_csv(s):
    umfrage.speichern(s, "eltern", {"heute_gut": 2, "faecher": ["englisch", "mathe"],
                                    "freitext": "WhatsApp reicht; eigentlich"})
    umfrage.speichern(s, "eltern", {"heute_gut": 4, "faecher": ["englisch"]})
    umfrage.speichern(s, "lehrkraft", {"abschriften": "ja"})
    e = umfrage.auswerten(s)
    f = {x["schluessel"]: x for x in e["fragen"]}
    assert e["antworten"] == 3 and e["rollen"]["eltern"] == 2
    assert f["heute_gut"]["schnitt"] == 3.0 and f["heute_gut"]["gefragt"] == 2
    assert f["faecher"]["zahlen"]["Englisch"] == 2 and f["faecher"]["zahlen"]["Mathe"] == 1
    assert f["abschriften"]["gefragt"] == 1 and f["abschriften"]["zahlen"]["ja"] == 1
    assert "WhatsApp reicht" in umfrage.als_text(e)
    zeilen = umfrage.als_csv(s).splitlines()
    assert zeilen[0].startswith("tag;rolle;herkunft;stufen") and "englisch|mathe" in zeilen[1]


def test_neue_frage_zaehlt_erst_ab_ihrem_tag(s):
    """A question added later: older answers never saw it and do not count as
    „asked, not answered“ (23.11.2026: „Woher kennen Sie Heftpilot?“)."""
    from datetime import date
    umfrage.speichern(s, "eltern", {"faecher": ["mathe"]}, heute=date(2026, 11, 20))
    umfrage.speichern(s, "unterstuetzer", {"herkunft": "bekannte"}, heute=date(2026, 11, 24))
    umfrage.speichern(s, "unterstuetzer", {"herkunft": "social"}, heute=date(2026, 11, 26))
    f = {x["schluessel"]: x for x in umfrage.auswerten(s)["fragen"]}
    assert f["herkunft"]["gefragt"] == 2 and f["herkunft"]["beantwortet"] == 2
    assert f["herkunft"]["zahlen"]["über Social Media (LinkedIn, Instagram …)"] == 1
    assert f["lern_apps"]["gefragt"] == 0                      # only from 22.11., parents
    assert f["lern_apps_andere"]["gefragt"] == 0               # only from 25.11.
    assert f["familie"]["gefragt"] == 0                        # parents, from 26.11.
    assert f["faecher"]["gefragt"] == 1                       # asked from the start
