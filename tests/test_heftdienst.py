"""Heftdienst H1 (entwurf-heftdienst.md): moderators choose the subjects,
families take free duties up to the next holidays and give them back, a
family sees only "vergeben", moderators the names and assign; holidays have
no duties; duties go with the account."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from heftpilot_server import ferien, heftdienst, konten
from heftpilot_server.models import Dienst, Klasse, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, foto, hochladen  # noqa: F401

ANDERE = "zweite-familie@example.org"
HEUTE = date(2026, 10, 14)            # Wednesday KW 42, autumn holidays from 2.11.


@pytest.fixture(autouse=True)
def heute(monkeypatch):
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)


def _k(s):
    return s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))


def _browser(post, mail):
    c = neuer_browser()
    anmelden_als(c, post, mail)
    return c


def _eintragen(c, fach, w, **mehr):
    return c.post("/konto/heftdienst/eintragen",
                  data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "fach": fach,
                        "jahr": w.jahr, "woche": w.woche, **mehr})


def test_wochen_bis_zu_den_ferien():
    w = heftdienst.wochen(HEUTE)
    assert [x.woche for x in w] == [42, 43, 44]           # Herbstferien from 2.11.
    assert w[0].text == "KW 42 · 12.10.–16.10."
    assert heftdienst.wochen(date(2026, 11, 3))[0].woche == 46    # after the holidays
    assert ferien.schulfrei(date(2026, 11, 18)) and ferien.schulfrei(date(2027, 3, 26))


def test_einschalten_eintragen_freigeben(app_mit_konto, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    mod = _browser(post, MAIL)
    familie = _browser(post, ANDERE)
    # off: families do not see it, moderators can switch it on
    assert familie.get(f"/konto/heftdienst/?klasse={KLASSE}").status_code == 404
    seite = mod.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert "Fächer der Heftcrew" in seite
    r = mod.post("/konto/heftdienst/faecher", data={"csrf": mod.cookies["hp_csrf"],
                                                  "klasse": KLASSE, "fach_englisch": "ja",
                                                  "fach_geographie": "ja"})
    assert r.status_code == 200 and "eingeschaltet" in r.text
    assert _k(s).heftdienst_faecher == ["englisch", "geographie"]
    # the family takes English this week
    w = heftdienst.wochen(HEUTE)[0]
    r = _eintragen(familie, "englisch", w)
    assert r.status_code == 200 and "Eingetragen" in r.text and "<b>du</b>" in r.text
    assert "Diese Woche: Englisch" in familie.get("/konto/").text
    # taken: the moderator sees the name, nobody else can take it
    assert "Zweite Familie" in mod.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    r = _eintragen(_browser(post, MAIL), "englisch", w)       # moderator himself
    assert r.status_code == 200                                # moderator reassigns
    familie_seite = familie.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert "vergeben" in familie_seite and "Elternteil" not in familie_seite
    # the moderator gives it back to the family, the family frees it
    andere = s.scalar(select(Person).where(Person.email == ANDERE))
    assert _eintragen(mod, "englisch", w, fuer=str(andere.id)).status_code == 200
    d = s.scalar(select(Dienst))
    assert d.person_id == andere.id
    r = familie.post("/konto/heftdienst/freigeben",
                     data={"csrf": familie.cookies["hp_csrf"], "klasse": KLASSE,
                           "fach": "englisch", "jahr": w.jahr, "woche": w.woche})
    assert r.status_code == 200 and not s.scalars(select(Dienst)).all()


def _fach(c, fach, **mehr):
    return c.post("/konto/heftdienst/fach", data={"csrf": c.cookies["hp_csrf"],
                                                  "klasse": KLASSE, "fach": fach, **mehr})


def test_fach_fuer_das_schuljahr_mit_vertretung(app_mit_konto, post):
    """By subject (17.10.2026): one family keeps the notebook of a subject,
    gives single weeks back, another covers them."""
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    k = _k(s)
    mod = s.scalar(select(Person).where(Person.email == MAIL))
    andere = s.scalar(select(Person).where(Person.email == ANDERE))
    heftdienst.faecher_setzen(s, mod.id, k, ["englisch", "geographie"])
    s.commit()
    familie = _browser(post, ANDERE)
    r = _fach(familie, "englisch")
    assert r.status_code == 200 and "für das ganze Schuljahr" in r.text
    # every week English belongs to the family
    wochen = heftdienst.wochen(HEUTE)
    plan = heftdienst.plan(s, k, wochen)
    assert all(plan[("englisch", w.jahr, w.woche)].person == andere.id for w in wochen)
    assert "Diese Woche: Englisch" in familie.get("/konto/").text
    # a subject taken: another family cannot take it, a moderator reassigns
    konten.anlegen(s, "dritte@example.org", "Dritte Familie", KLASSE)
    dritte = s.scalar(select(Person).where(Person.email == "dritte@example.org"))
    with pytest.raises(heftdienst.DienstFehler, match="andere Familie"):
        heftdienst.pate_uebernehmen(s, dritte.id, k, "englisch")
    heftdienst.pate_uebernehmen(s, mod.id, k, "englisch", fuer=dritte.id)
    heftdienst.pate_uebernehmen(s, mod.id, k, "englisch", fuer=andere.id)
    s.commit()
    moderator = _browser(post, MAIL)
    # one week back: free, the moderator covers it
    w = wochen[1]
    r = familie.post("/konto/heftdienst/freigeben",
                     data={"csrf": familie.cookies["hp_csrf"], "klasse": KLASSE,
                           "fach": "englisch", "jahr": w.jahr, "woche": w.woche})
    assert r.status_code == 200
    assert heftdienst.zustaendig(s, k, "englisch", w) is None
    assert heftdienst.zustaendig(s, k, "englisch", wochen[0]) == andere.id
    r = _eintragen(moderator, "englisch", w)
    assert r.status_code == 200 and "(Vertretung)" in r.text
    assert heftdienst.zustaendig(s, k, "englisch", w) == mod.id
    # reminders follow the subject: KW 44 the family, KW 43 the cover
    post.clear()
    heftdienst.erinnern(s, date(2026, 10, 26))
    assert any(x[2] == ANDERE and "Heftseiten für Englisch" in x[1] for x in post)
    post.clear()
    heftdienst.erinnern(s, date(2026, 10, 19))
    assert any(x[2] == MAIL and "Heftseiten für Englisch" in x[1] for x in post)
    assert not any(x[2] == ANDERE and "Heftseiten für Englisch" in x[1] for x in post)
    # giving the subject back frees the weeks
    _fach(familie, "englisch", aktion="abgeben")
    assert heftdienst.zustaendig(s, k, "englisch", wochen[0]) is None
    # leaving the class frees the subject
    _fach(familie, "geographie")
    s.commit()
    konten.loeschen(s, ANDERE)
    assert not heftdienst.paten(s, k)


def test_luecken_aus_dem_stundenplan(app_mit_konto, post, archiv):
    # timetable of the test class: Monday English, Tuesday Mathe
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    k = _k(s)
    mod = s.scalar(select(Person).where(Person.email == MAIL))
    heftdienst.faecher_setzen(s, mod.id, k, ["englisch", "mathe"])
    s.commit()
    assert heftdienst.stunden(s, k) == {0: {"englisch"}, 1: {"mathe"}}
    w = heftdienst.woche_von(HEUTE)
    assert [(x.fach, x.tag) for x in heftdienst.luecken(s, k, w)] == [
        ("englisch", date(2026, 10, 12)), ("mathe", date(2026, 10, 13))]
    # an upload of English this week covers Monday (vocabulary: by page)
    c = _browser(post, MAIL)
    assert hochladen(c, [("a.jpg", foto())]).status_code == 200
    from heftpilot_server.models import Original
    o = s.scalar(select(Original))
    o.hochgeladen = datetime(2026, 10, 13, 18, tzinfo=timezone.utc)
    s.commit()
    assert [x.fach for x in heftdienst.luecken(s, k, w)] == ["mathe"]
    seite = c.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert "Noch ohne Foto" in seite and "Mathe, Dienstag 13.10." in seite
    assert "Mathe, Dienstag 13.10." in c.get(f"/konto/scans/?klasse={KLASSE}").text


def test_erinnerungen(app_mit_konto, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    k = _k(s)
    mod = s.scalar(select(Person).where(Person.email == MAIL))
    familie = s.scalar(select(Person).where(Person.email == ANDERE))
    heftdienst.faecher_setzen(s, mod.id, k, ["englisch", "mathe"])
    montag = date(2026, 10, 19)
    w = heftdienst.woche_von(montag)
    heftdienst.eintragen(s, familie.id, k, "mathe", w, tag=montag)
    s.commit()
    post.clear()
    # Monday: the family its duty, the moderator the free ones
    b = heftdienst.erinnern(s, montag)
    assert (b.familien, b.moderatoren) == (1, 1)
    an_familie = [x for x in post if x[2] == ANDERE][0]
    assert "Heftseiten für Mathe" in an_familie[1] and "KW 43" in an_familie[1]
    an_mod = [x for x in post if x[2] == MAIL][0]
    assert "Englisch" in an_mod[1] and "KW 44" in an_mod[1]
    # a second run the same day sends nothing
    assert heftdienst.erinnern(s, montag).familien == 0
    # Tuesday nothing; Thursday only with a gap (Tuesday Mathe, no photo)
    assert heftdienst.erinnern(s, date(2026, 10, 20)).familien == 0
    post.clear()
    assert heftdienst.erinnern(s, date(2026, 10, 22)).familien == 1
    assert "Mathe fehlt noch" in post[-1][0]
    # switched off in the account: no mail (a duty in KW 44 as well)
    heftdienst.eintragen(s, familie.id, k, "mathe", heftdienst.woche_von(date(2026, 10, 26)),
                         tag=montag)
    s.commit()
    c = _browser(post, ANDERE)
    c.post("/konto/einstellungen", data={"csrf": c.cookies["hp_csrf"], "heftdienst": "nein"})
    post.clear()
    assert heftdienst.erinnern(s, date(2026, 10, 26)).familien == 0
    # holidays: nothing
    assert heftdienst.erinnern(s, date(2026, 11, 2)).moderatoren == 0


def test_grenzen(app_mit_konto, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    k = _k(s)
    heftdienst.faecher_setzen(s, s.scalar(select(Person).where(Person.email == MAIL)).id, k,
                              ["englisch"])
    s.commit()
    familie = _browser(post, ANDERE)
    w = heftdienst.wochen(HEUTE)[0]
    assert "Dieses Fach fotografiert die Heftcrew" in _eintragen(familie, "mathe", w).text
    ferienwoche = heftdienst.woche_von(date(2026, 11, 2))
    assert "bis zu den" in _eintragen(familie, "englisch", ferienwoche).text
    # families do not assign others
    ich = s.scalar(select(Person).where(Person.email == ANDERE))
    mod = s.scalar(select(Person).where(Person.email == MAIL))
    with pytest.raises(heftdienst.DienstFehler, match="Moderatoren"):
        heftdienst.eintragen(s, ich.id, k, "englisch", w, fuer=mod.id)
    # leaving the class frees the duties
    heftdienst.eintragen(s, ich.id, k, "englisch", w)
    s.commit()
    konten.loeschen(s, ANDERE)
    assert not s.scalars(select(Dienst)).all()
