"""Timetable in the browser (S1) and reported cancellations (S2),
entwurf-stundenplan.md: moderators and the class teacher keep the grid;
whoever has the duty or a moderator reports a lesson that did not take
place – no gap, no reminder."""
from datetime import timedelta

from sqlalchemy import select

from heftpilot_server import heftdienst, konten
from heftpilot_server.models import Ausfall, Klassenleitung, Person

from test_heftdienst import ANDERE, HEUTE, _browser, _eintragen, _k, heute  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, post  # noqa: F401


def _raster(c, **zellen):
    return c.post("/konto/heftdienst/stundenplan",
                  data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, **zellen})


def test_raster_im_browser(app_mit_konto, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    k = _k(s)
    k.quelle = "db"
    # a column of its own (the time) stays
    k.stundenplan = [{"Std.": "1", "Zeit": "8:00", "Mo": "Englisch", "Di": "Mathe"}]
    s.commit()
    mod = _browser(post, MAIL)
    seite = mod.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert 'name="z_1_0"' in seite and "Kalender-Abo (freiwillig)" in seite
    # from klasse.md: Monday 1st lesson English is preselected
    assert 'name="z_1_0" list="faecherliste" maxlength="120"\n        value="Englisch"' in seite
    r = _raster(mod, z_1_0="englisch", z_1_2="geographie", z_3_4="mathe")
    assert r.status_code == 200 and "Stundenplan gespeichert." in r.text
    assert "Ohne Heft" not in r.text
    k = _k(s)
    assert heftdienst.raster(s, k) == {1: {0: [("englisch", "Englisch")],
                                           2: [("geographie", "Geographie")]},
                                       3: {4: [("mathe", "Mathe")]}}
    assert k.stundenplan[0]["Zeit"] == "8:00" and len(k.stundenplan) == 3
    assert "| Std. | Zeit | Mo | Di | Mi | Do | Fr |" in k.rumpf_markdown
    assert "| 3 |  |  |  |  |  | Mathe |" in k.rumpf_markdown
    assert heftdienst.stunden(s, k)[4] == {"mathe"}
    # lessons without a notebook and parallel groups stay as text, named on
    # the page (a typo would otherwise go unnoticed); no gap from them
    r = _raster(mod, z_1_0="Englisch", z_2_0="K/Ev/Eth", z_3_0="sport", z_4_0="E / Lernzeit")
    assert r.status_code == 200
    assert "Ohne Heft (kein Foto nötig): K, Ev, Eth, sport, Lernzeit." in r.text
    k = _k(s)
    assert [z["Mo"] for z in k.stundenplan] == ["Englisch", "K / Ev / Eth", "sport",
                                                "Englisch / Lernzeit"]
    assert heftdienst.stunden(s, k)[0] == {"englisch"}
    assert 'value="K / Ev / Eth"' in mod.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    # a family may not
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    k.heftdienst_faecher = ["englisch"]
    s.commit()
    familie = _browser(post, ANDERE)
    assert 'name="z_1_0"' not in familie.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert _raster(familie, z_1_0="mathe").status_code == 400
    # a git class keeps it in klasse.md
    k.quelle = "git"
    s.commit()
    assert _raster(mod, z_1_0="mathe").status_code == 400


def test_klassenleitung_pflegt_den_stundenplan(app_mit_konto, post):
    s = app_mit_konto
    k = _k(s)
    k.quelle = "db"
    lehrer = Person(email="lehrer@example.org", anzeigename="Lehrkraft")
    s.add(lehrer)
    s.flush()
    s.add(Klassenleitung(person_id=lehrer.id, klasse_id=k.id))
    s.commit()
    c = _browser(post, "lehrer@example.org")
    # no Heftdienst yet: she still gets the timetable
    seite = c.get(f"/konto/heftdienst/?klasse={KLASSE}")
    assert seite.status_code == 200 and 'name="z_1_0"' in seite.text
    assert "Fächer mit Heftdienst" not in seite.text          # that stays with moderators
    assert _raster(c, z_2_1="englisch").status_code == 200
    assert heftdienst.raster(s, _k(s)) == {2: {1: [("englisch", "Englisch")]}}


PLAN = [{"Std.": "1", "Mo": "Englisch", "Di": "Mathe"}, {"Std.": "2", "Mo": "Englisch"},
        {"Std.": "3", "Di": "Mathe"}, {"Std.": "4", "Di": "Sport"}]


def _mit_plan(s):
    """Moderator, Heftcrew for English and maths, no photos yet: English
    Monday 1st and 2nd lesson, maths Tuesday 1st and 3rd."""
    konten.moderator(s, MAIL, KLASSE)
    k = _k(s)
    k.heftdienst_faecher = ["englisch", "mathe"]
    k.stundenplan = [dict(z) for z in PLAN]
    s.commit()
    return s.scalar(select(Person.id).where(Person.email == MAIL)), heftdienst.woche_von(HEUTE)


def test_ausfall_einer_stunde_und_vertretung(app_mit_konto, post):
    """Ausfall → no photo asked for, but a single lesson only once all
    lessons of the subject that day are cancelled; Vertretung → still asked,
    with a hint; only for its day, the timetable stays."""
    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    pid, w = _mit_plan(s)
    montag, dienstag = w.montag, w.montag + timedelta(days=1)
    assert {(x.fach, x.tag) for x in heftdienst.luecken(s, _k(s), w)} == {
        ("englisch", montag), ("mathe", dienstag)}
    # English 1st lesson cancelled, the 2nd took place: still a gap
    mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, [
        {"datum": montag.isoformat(), "stunde": 1, "fach": "E"}])
    assert ("englisch", montag) in {(x.fach, x.tag) for x in heftdienst.luecken(s, _k(s), w)}
    # both lessons (a double lesson): no gap, no reminder
    mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, [
        {"datum": montag.isoformat(), "stunden": [1, 2], "fach": "Englisch"}])
    assert {(x.fach, x.tag) for x in heftdienst.luecken(s, _k(s), w)} == {("mathe", dienstag)}
    # substitute in maths: the gap stays, the page says so
    erg = mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, [
        {"datum": dienstag.isoformat(), "stunde": 1, "fach": "M", "art": "vertretung"}])
    assert erg["aenderungen"][0]["wirkung"].startswith("Foto weiter nötig")
    assert {(x.fach, x.tag) for x in heftdienst.luecken(s, _k(s), w)} == {("mathe", dienstag)}
    x = next(x for x in heftdienst.wochenstunden(s, _k(s), w, pid) if x["fach"] == "mathe")
    assert x["vertretung"] and x["fehlt"]
    seite = _browser(post, MAIL).get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert "Vertretung – vielleicht nichts Neues" in seite
    # the weekly timetable is untouched; next week English is there again
    assert _k(s).stundenplan == PLAN
    naechste = heftdienst.woche_von(montag + timedelta(days=7))
    assert (naechste.montag, "englisch") in heftdienst.stunden_der_woche(s, _k(s), naechste)


def test_aenderungen_ueber_mcp(app_mit_konto):
    """From a screenshot: dry run first, all or nothing, lessons without
    notebook skipped, hints where the timetable has another subject;
    listing and removing."""
    import pytest
    from mcp.server.mcpserver.exceptions import ToolError

    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    pid, w = _mit_plan(s)
    montag = w.montag + timedelta(days=7)
    dienstag = montag + timedelta(days=1)
    liste = [{"datum": dienstag.isoformat(), "stunden": [1], "fach": "M"},
             {"datum": dienstag.isoformat(), "stunde": 4, "fach": "SP"},
             {"datum": dienstag.isoformat(), "fach": "Geo"},
             {"datum": montag.isoformat(), "stunde": 3, "fach": "E", "art": "vertretung"},
             {"datum": (montag + timedelta(days=4)).isoformat()}]
    erg = mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, liste, trockenlauf=True)
    assert erg["gespeichert"] is False and s.scalar(select(Ausfall)) is None
    assert [(x["stunde"], x["fach"], x["art"]) for x in erg["aenderungen"]] == [
        (1, "Mathe", "ausfall"), (3, "Englisch", "vertretung"), (None, None, "ausfall")]
    assert [x.split(":")[0] for x in erg["uebersprungen"]] == [
        f"{dienstag:%d.%m.} SP", f"{dienstag:%d.%m.} Geographie"]
    assert erg["hinweise"] == [f"{montag:%d.%m.} 3. Std.: laut Wochenplan nichts, nicht "
                               "Englisch – Screenshot oder Plan prüfen"]
    erg = mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, liste)
    assert erg["gespeichert"] is True
    assert {(a.tag, a.stunde, a.fach_id, a.art) for a in s.scalars(select(Ausfall))} == {
        (dienstag, 1, "mathe", "ausfall"), (montag, 3, "englisch", "vertretung"),
        (montag + timedelta(days=4), None, None, "ausfall")}
    # overwrite: the same lesson becomes a substitution
    mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, [
        {"datum": dienstag.isoformat(), "stunde": 1, "fach": "Mathe", "art": "vertretung"}])
    assert s.scalar(select(Ausfall).where(Ausfall.tag == dienstag)).art == "vertretung"
    # one bad entry: nothing at all
    with pytest.raises(ToolError, match="Nichts eingetragen") as f:
        mcp_dienst.aenderung_setzen_text(s, pid, KLASSE, [
            {"datum": montag.isoformat(), "fach": "E"},
            {"datum": (montag + timedelta(days=21)).isoformat(), "fach": "E"},
            {"datum": "22.10."}, {"datum": montag.isoformat(), "art": "vertretung"}])
    assert "zwei Wochen" in str(f.value) and "JJJJ-MM-TT" in str(f.value)
    assert "fach nötig" in str(f.value)
    assert s.scalar(select(Ausfall).where(Ausfall.tag == montag, Ausfall.stunde.is_(None))) \
        is None
    # the list, a range
    erg = mcp_dienst.aenderungen_liste(s, pid, KLASSE, montag.isoformat(), dienstag.isoformat())
    assert [(x["datum"], x["stunde"], x["fach"], x["art"]) for x in erg["aenderungen"]] == [
        (montag.isoformat(), 3, "Englisch", "vertretung"),
        (dienstag.isoformat(), 1, "Mathe", "vertretung")]
    # remove: nothing there → says what is; dry run; then for real
    with pytest.raises(ToolError, match="3. Std. Englisch vertretung"):
        mcp_dienst.aenderung_entfernen_text(s, pid, KLASSE, montag.isoformat(), stunde=2)
    erg = mcp_dienst.aenderung_entfernen_text(s, pid, KLASSE, montag.isoformat(), 3,
                                              trockenlauf=True)
    assert erg["gespeichert"] is False and len(erg["entfernt"]) == 1
    assert s.scalar(select(Ausfall).where(Ausfall.tag == montag)) is not None
    mcp_dienst.aenderung_entfernen_text(s, pid, KLASSE, montag.isoformat(), fach="Englisch")
    assert s.scalar(select(Ausfall).where(Ausfall.tag == montag)) is None
    assert _k(s).stundenplan == PLAN


def test_ausfall_melden(app_mit_konto, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    konten.anlegen(s, ANDERE, "Zweite Familie", KLASSE)
    k = _k(s)
    k.heftdienst_faecher = ["englisch"]
    k.stundenplan = [{"Std.": "1", "Mo": "Englisch", "Di": "Englisch"}]
    s.commit()
    w = heftdienst.woche_von(HEUTE)
    montag, dienstag = w.montag, w.montag + timedelta(days=1)
    familie = _browser(post, ANDERE)
    mod = _browser(post, MAIL)
    assert _eintragen(familie, "englisch", w).status_code == 200
    assert {x.tag for x in heftdienst.luecken(s, _k(s), w)} == {montag, dienstag}
    seite = familie.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    assert "Foto fehlt" in seite and "fiel aus" in seite

    def melden(c, tag, fach, aktion="ja"):
        return c.post("/konto/heftdienst/ausfall",
                      data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                            "tag": tag.isoformat(), "fach": fach, "aktion": aktion})
    # whoever has the duty reports Monday: no gap any more
    r = melden(familie, montag, "englisch")
    assert r.status_code == 200 and "fiel aus" in r.text
    assert {x.tag for x in heftdienst.luecken(s, _k(s), w)} == {dienstag}
    a = s.scalar(select(Ausfall))
    assert a.fach_id == "englisch" and a.gemeldet_von == s.scalar(
        select(Person.id).where(Person.email == ANDERE))
    # the family may not report a whole day, the moderator may
    assert melden(familie, dienstag, "").status_code == 403
    assert melden(mod, dienstag, "").status_code == 200
    assert heftdienst.luecken(s, _k(s), w) == []
    assert "ganzer Tag" in mod.get(f"/konto/heftdienst/?klasse={KLASSE}").text
    # taken back: the gap is there again
    assert melden(mod, dienstag, "", "nein").status_code == 200
    assert melden(familie, montag, "englisch", "nein").status_code == 200
    assert {x.tag for x in heftdienst.luecken(s, _k(s), w)} == {montag, dienstag}
    # the lesson took place, but there was no new sheet: no gap either
    r = melden(familie, dienstag, "englisch", "nichts")
    assert r.status_code == 200 and "nichts Neues im Heft" in r.text
    assert {x.tag for x in heftdienst.luecken(s, _k(s), w)} == {montag}
    assert s.scalar(select(Ausfall).where(Ausfall.tag == dienstag)).art == "nichts"
    # changed to cancelled: one row, the other kind
    assert melden(familie, dienstag, "englisch", "ausfall").status_code == 200
    assert [a.art for a in s.scalars(select(Ausfall))] == ["ausfall"]
    # "nichts Neues" only once the day has come
    zukunft = HEUTE + timedelta(days=1)
    assert melden(mod, zukunft, "englisch", "nichts").status_code == 403
    # someone without the duty may not
    konten.anlegen(s, "dritte@example.org", "Dritte", KLASSE)
    assert melden(_browser(post, "dritte@example.org"), montag, "englisch").status_code == 403
