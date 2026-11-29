"""State of the notebooks of a subject for everyone (plan-heftkalender.md,
K1): lessons from the timetable, ✓ ◐ ○ – per lesson, a sentence on top,
pages for a notebook by page – and no photos."""
from datetime import date

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select

from heftpilot_server import entwuerfe, heftdienst, heftkalender, konten, mcp_dienst, scans
from heftpilot_server.models import Klasse, Original, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_mcp import dienst, person_id  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als, archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, seiten_von, zuordnen  # noqa: F401

HEUTE = date(2026, 10, 28)          # a Wednesday, after two weeks of Mathe Mo + Di


def test_stand_eines_hefters(moderator, app_mit_konto, post, monkeypatch):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    hochladen(moderator, [("m.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    o = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    zuordnen(moderator, seiten_von(s, o)[0], datum="2026-10-19")
    ich = s.scalar(select(Person).where(Person.email == MAIL))
    heftdienst.ausfall_setzen(s, ich.id, k, date(2026, 10, 20), "mathe", "nichts")
    s.commit()

    (st,) = heftkalender.fach_stand(s, k, "mathe", heute=HEUTE)
    assert st.nach_datum
    felder = [(f.tag.isoformat(), f.zustand) for _, fs in reversed(st.wochen) for f in fs]
    assert felder == [("2026-10-19", "teil"), ("2026-10-20", "nichts"),
                      ("2026-10-26", "fehlt"), ("2026-10-27", "fehlt")]
    assert st.satz == "Seit 26.10.2026 nichts fotografiert (2 Stunden)."

    # the page: for everyone of the class, never a photo itself; each field
    # opens its lesson (13.11.2026), there the moderator finds the photo
    r = moderator.get(f"/konto/lesen/{KLASSE}/mathe/stand")
    assert r.status_code == 200 and "Seit 26.10.2026 nichts fotografiert" in r.text
    assert "/bild" not in r.text and f"/konto/lesen/{KLASSE}/mathe/tag/2026-10-19" in r.text
    tag = moderator.get(f"/konto/lesen/{KLASSE}/mathe/tag/2026-10-19").text
    assert f"/konto/scans/{o.id}#seite-1" in tag
    assert f"/konto/scans/?klasse={KLASSE}&amp;heft={o.heft_id}" in r.text
    # „Was war wann?“ as a tile on the overview and in the bar of every class page
    assert f'/konto/lesen/{KLASSE}/zeitraum"' in moderator.get("/konto/").text
    leiste = moderator.get(f"/konto/lesen/{KLASSE}/zeitraum").text.split(
        'class="wege bereiche"')[1].split("</nav>")[0]
    assert "Was war wann?" in leiste and "aktiv" in leiste
    # reachable from the class page, also for a subject without entries yet
    assert f'href="/konto/lesen/{KLASSE}/mathe/stand"' in moderator.get(
        f"/konto/lesen/{KLASSE}/").text
    # a subject without a notebook gets no link (it led to a 404, review 16.11.)
    assert f'href="/konto/lesen/{KLASSE}/englisch/stand"' not in moderator.get(
        f"/konto/lesen/{KLASSE}/englisch/").text
    konten.anlegen(s, ANDERE_MAIL, "Zweites Elternteil", KLASSE)
    s.commit()
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    r = andere.get(f"/konto/lesen/{KLASSE}/mathe/stand")
    assert r.status_code == 200 and "◐" in r.text and f"/konto/scans/{o.id}" not in r.text
    assert andere.get(f"/konto/lesen/{KLASSE}/kunst/stand").status_code == 404


def test_heft_nach_seiten_und_ohne_stundenplan(moderator, app_mit_konto):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    hochladen(moderator, [("v.jpg", jpg(heftseite(1)))], heft="neu:englisch")
    o = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    o.heft.ordnung = "seite"
    s.commit()
    zuordnen(moderator, seiten_von(s, o)[0], seite="1")
    (st,) = heftkalender.fach_stand(s, k, "englisch")
    assert not st.nach_datum and [(f.seite, f.zustand) for f in st.seiten] == [(1, "teil")]
    # a page of it opens its own page (photos, entry, connection)
    stand = moderator.get(f"/konto/lesen/{KLASSE}/englisch/stand").text
    assert f'href="/konto/lesen/{KLASSE}/englisch/seite/1/1"' in stand
    r = moderator.get(f"/konto/lesen/{KLASSE}/englisch/seite/1/1")
    assert r.status_code == 200 and "S. 1" in r.text and f"/konto/scans/{o.id}" in r.text
    assert moderator.get(f"/konto/lesen/{KLASSE}/englisch/seite/9/1").status_code == 404
    # an entry in the app without a photo (imported, typed in) covers its date
    hochladen(moderator, [("g.jpg", jpg(heftseite(3)))], heft="neu:geographie")
    h = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1)).heft
    stellen, _ = heftkalender._stellen(s, k, h)
    assert stellen[date(2026, 10, 2)][0] == "da" and stellen[date(2026, 10, 2)][2].titel == \
        "Luftbilder"
    assert st.satz.startswith("Zuletzt fotografiert am ")
    # a binder without a timetable says so
    hochladen(moderator, [("m.jpg", jpg(heftseite(2)))], heft="neu:mathe")
    k.stundenplan = None
    s.commit()
    (st,) = heftkalender.fach_stand(s, k, "mathe")
    assert "Stundenplan" in st.satz


def test_stunde_im_anderen_heft_fehlt_nicht(moderator, app_mit_konto, monkeypatch):
    """A Mathe lesson goes into the school notebook or the exercise book: in
    the other one it is not missing."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    hochladen(moderator, [("m.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    schulheft = _neuester(s)
    zuordnen(moderator, seiten_von(s, schulheft)[0], datum="2026-10-26")
    uebungsheft = scans.heft_anlegen(s, person_id(s), k, "mathe", "Übungsheft")
    s.commit()
    hochladen(moderator, [("u.jpg", jpg(heftseite(5)))], heft=str(uebungsheft.id))
    zuordnen(moderator, seiten_von(s, _neuester(s))[0], datum="2026-10-27")
    erster, zweiter = heftkalender.fach_stand(s, k, "mathe", heute=HEUTE)
    felder = {f.tag.isoformat(): f for _, fs in erster.wochen for f in fs}
    assert felder["2026-10-27"].zustand == "anders" and felder["2026-10-27"].text == \
        "im Übungsheft"
    assert felder["2026-10-26"].zustand == "teil"
    # only lessons in no notebook count as missing
    assert erster.fehlt_danach == [] and "Vollständig bis" in erster.satz
    # the pages start at the first spot of each notebook
    assert {f.tag.isoformat(): f.zustand for _, fs in zweiter.wochen for f in fs} == \
        {"2026-10-27": "teil"}
    seite = moderator.get(f"/konto/lesen/{KLASSE}/mathe/stand").text
    assert "im Übungsheft" in seite and "· im anderen Heft" in seite


def test_datum_mit_herkunft_und_anschluss(dienst, moderator, app_mit_konto, archiv,
                                          monkeypatch):
    """K3: a date the AI estimated shows „ca.“ until a moderator confirms it;
    a day given at the upload is prefilled. K4: a suspected gap before a
    spot shows ⚠ in the calendar."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    pid = person_id(s)
    hochladen(moderator, [("m1.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    o = _neuester(s)
    e = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(o.id), 1, datum="2026-10-26",
                                      datum_herkunft="geschaetzt", anschluss="luecke",
                                      anschluss_notiz="beginnt mitten in einer Aufgabe")
    assert e["im_heft"] == "ca. 26.10.2026" and "geschätzt" in e["datum"]
    assert e["anschluss"] == "Lücke davor vermutet"
    (st,) = heftkalender.fach_stand(s, k, "mathe", heute=HEUTE)
    (feld,) = [f for _, fs in st.wochen for f in fs if f.tag == date(2026, 10, 26)]
    assert feld.ca and feld.luecke == "beginnt mitten in einer Aufgabe"
    assert "Lücke vermutet vor 26.10.2026" in st.satz
    seite = moderator.get(f"/konto/lesen/{KLASSE}/mathe/stand").text
    assert "ca. Mo 26.10." in seite and "⚠" in seite
    # an estimate never replaces a date from the page; a moderator confirms
    x = seiten_von(s, o)[0]
    assert "Datum stimmt" in moderator.get(f"/konto/scans/{o.id}").text
    r = moderator.post(f"/konto/scans/seite/{x.id}/datum-bestaetigen",
                       data={"csrf": moderator.cookies["hp_csrf"]}, follow_redirects=False)
    assert r.status_code in (302, 303)
    s.refresh(x.heftstelle)
    assert x.heftstelle.datum_herkunft == "bestaetigt" and not x.heftstelle.geschaetzt
    # the gap can be cleared on the scan page
    r = moderator.post(f"/konto/scans/seite/{x.id}/anschluss",
                       data={"csrf": moderator.cookies["hp_csrf"], "anschluss": "schliesst_an"},
                       follow_redirects=False)
    s.refresh(x.heftstelle)
    assert x.heftstelle.anschluss == "schliesst_an" and x.heftstelle.anschluss_notiz is None
    # „Aus der Stunde am …“ at the upload: prefilled on the page to place photos
    moderator.get("/konto/scans/")
    moderator.post("/konto/scans/", data={
        "csrf": moderator.cookies["hp_csrf"], "klasse": KLASSE, "heft": str(o.heft_id),
        "zustimmung": "ja", "bedingungen": "ja", "datum_vorschlag": "2026-10-27"},
        files=[("dateien", ("m2.jpg", jpg(heftseite(5)), "image/jpeg"))])
    neu = _neuester(s)
    assert neu.datum_vorschlag == date(2026, 10, 27)
    seite = moderator.get(f"/konto/scans/hefte/{o.heft_id}/zuordnen").text
    assert 'value="2026-10-27"' in seite and "beim Hochladen angegeben: 27.10." in seite
    (eintrag,) = [x for x in mcp_dienst.scans_liste(s, pid, KLASSE) if x["scan_id"] == str(neu.id)]
    assert eintrag["datum_laut_upload"] == "2026-10-27"


def test_schaetzung_ueberschreibt_kein_datum_aus_dem_heft(dienst, moderator, app_mit_konto):
    s = app_mit_konto
    pid = person_id(s)
    hochladen(moderator, [("a.jpg", jpg(heftseite(4))), ("b.jpg", jpg(heftseite(5)))],
              heft="neu:mathe")
    a, b = s.scalars(select(Original).order_by(Original.hochgeladen)).all()
    mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(a.id), 1, datum="2026-10-26")
    e = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(b.id), 1, datum="2026-10-26",
                                      datum_herkunft="geschaetzt")
    assert e["im_heft"] == "26.10.2026" and "datum" not in e


def test_bitte_fotografieren(moderator, app_mit_konto, post, inhalte, monkeypatch):
    """K6: a family that missed a lesson asks for it; the Heftcrew (here
    nobody: the moderators) gets one mail, without the family's name; when
    the entry is approved, the family gets the link to copy it."""
    from heftpilot_server import bitte, mail
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    k.quelle = "db"
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    hochladen(moderator, [("m.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    konten.anlegen(s, ANDERE_MAIL, "Familie Beispiel", KLASSE)
    s.commit()
    familie = neuer_browser()
    anmelden_als(familie, post, ANDERE_MAIL)
    gesendet = []
    monkeypatch.setattr(mail, "senden", lambda betreff, text, an=None:
                        gesendet.append((betreff, text, an)) or True)
    # the field of the lesson opens its page; there the family asks
    seite = familie.get(f"/konto/lesen/{KLASSE}/mathe/stand").text
    assert f'href="/konto/lesen/{KLASSE}/mathe/tag/2026-10-27"' in seite
    seite = familie.get(f"/konto/lesen/{KLASSE}/mathe/tag/2026-10-27").text
    assert "Gefehlt? Bitte fotografieren" in seite and "Fiel aus" not in seite
    r = familie.post("/konto/heftdienst/bitte", data={
        "csrf": familie.cookies["hp_csrf"], "klasse": KLASSE, "fach": "mathe",
        "tag": "2026-10-27", "zurueck": f"lesen/{KLASSE}/mathe/tag/2026-10-27"})
    assert r.status_code == 200 and "Angefragt – die Heftcrew fotografiert es" in r.text
    assert "angefragt" in familie.get(f"/konto/lesen/{KLASSE}/mathe/stand").text
    (betreff, text, an), = gesendet
    assert an == MAIL and "Bitte Mathe vom 27.10.2026 fotografieren" in betreff
    assert "Familie Beispiel" not in text and "eine Familie der Klasse" in text
    # asked again (also by someone else): no second mail
    ich = s.scalar(select(Person).where(Person.email == MAIL))
    assert not bitte.anfragen(s, ich.id, k, "mathe", date(2026, 10, 27), heute=HEUTE)
    s.commit()
    assert len(gesendet) == 1
    # the entry of that lesson is approved: everyone who asked gets the link
    e, _ = entwuerfe.speichern(s, ich.id, k, inhalte, "mathe/2026-10-27-runden.md", EINTRAG)
    entwuerfe.freigeben(s, ich.id, e, inhalte, selbst_bestaetigt=True,
                        ohne_scan_bestaetigt=True)
    s.commit()
    antworten = [g for g in gesendet[1:]]
    assert {g[2] for g in antworten} == {ANDERE_MAIL, MAIL}
    assert all("zeitraum?von=2026-10-27&bis=2026-10-27&abschreiben=1" in g[1]
               for g in antworten)
    assert bitte.angefragt(s, k, "mathe") == set()
    # older than six weeks or in the future: no
    with pytest.raises(bitte.BitteFehler):
        bitte.anfragen(s, ich.id, k, "mathe", date(2026, 10, 29), heute=HEUTE)


def test_seite_der_stunde(moderator, app_mit_konto, monkeypatch):
    """13.11.2026: a field of the calendar opens its lesson; there everything
    is done right away – confirm the estimated date, mark a gap, place a
    photo of the window, report „nichts Neues“ – and each form comes back."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    pid = person_id(s)
    hochladen(moderator, [("a.jpg", jpg(heftseite(4))), ("b.jpg", jpg(heftseite(5)))],
              heft="neu:mathe")
    a, b = s.scalars(select(Original).order_by(Original.hochgeladen)).all()
    mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(a.id), 1, datum="2026-10-26",
                                  datum_herkunft="geschaetzt")
    tag = f"/konto/lesen/{KLASSE}/mathe/tag/2026-10-26"
    zurueck = tag.removeprefix("/konto/")
    assert f'href="{tag}"' in moderator.get(f"/konto/lesen/{KLASSE}/mathe/stand").text
    seite = moderator.get(tag).text
    assert "ca. 26.10." in seite and "Datum stimmt" in seite and "Schließt an" in seite
    # the other photo has no spot, its window holds the day
    assert "Fotos ohne Datum, die von diesem Tag sein können" in seite
    assert f'href="/konto/lesen/{KLASSE}/mathe/tag/2026-10-27"' in seite   # next lesson
    x = seiten_von(s, a)[0]
    csrf = moderator.cookies["hp_csrf"]
    r = moderator.post(f"/konto/scans/seite/{x.id}/datum-bestaetigen",
                       data={"csrf": csrf, "zurueck": zurueck}, follow_redirects=False)
    assert r.headers["location"] == tag
    r = moderator.post(f"/konto/scans/seite/{x.id}/anschluss",
                       data={"csrf": csrf, "zurueck": zurueck, "anschluss": "luecke",
                             "notiz": "fängt mitten an"}, follow_redirects=False)
    assert r.headers["location"] == tag
    y = seiten_von(s, b)[0]
    r = moderator.post(f"/konto/scans/seite/{y.id}/zuordnen",
                       data={"csrf": csrf, "zurueck": zurueck, "datum": "2026-10-26"},
                       follow_redirects=False)
    assert r.headers["location"] == tag
    seite = moderator.get(tag).text
    assert "ca. 26.10." not in seite and "⚠ Lücke davor vermutet" in seite
    assert "Fotos ohne Datum" not in seite
    # a lesson without photos: report it, back on its page
    leer = f"/konto/lesen/{KLASSE}/mathe/tag/2026-10-27"
    assert "Nichts Neues im Heft" in moderator.get(leer).text
    r = moderator.post("/konto/heftdienst/ausfall", data={
        "csrf": csrf, "zurueck": leer.removeprefix("/konto/"), "klasse": KLASSE,
        "tag": "2026-10-27", "fach": "mathe", "aktion": "nichts"}, follow_redirects=False)
    assert r.headers["location"] == leer
    assert "Gemeldet: nichts Neues im Heft" in moderator.get(leer).text
    # only in the account, and never a foreign address to go back to
    from heftpilot_server.konto import _ZURUECK
    assert not _ZURUECK.fullmatch("lesen/x/y/tag/2026-10-27/../../../konto")
    assert not _ZURUECK.fullmatch("https://example.org/")


def test_review_16_11(moderator, app_mit_konto, post, monkeypatch):
    """Findings of the review of 16.11.2026 (package A)."""
    from heftpilot_server import bitte, mail
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    pid = person_id(s)
    hochladen(moderator, [("m.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    o = _neuester(s)
    lesen = f"/konto/lesen/{KLASSE}/mathe"
    # 1. ?wochen= bounded (a binder without any spot gave an error 500)
    assert moderator.get(f"{lesen}/stand?wochen=100000000").status_code == 200
    assert moderator.get(f"{lesen}/stand?wochen=-5").status_code == 200
    # 12. a day far outside: 404, not 500
    assert moderator.get(f"{lesen}/tag/9999-12-31").status_code == 404
    # 2. without the CSRF cookie the page of a lesson sets one, so its forms work
    moderator.cookies.delete("hp_csrf")
    r = moderator.get(f"{lesen}/tag/2026-10-27")
    assert "hp_csrf" in r.headers.get("set-cookie", "")
    # 3./5. only lessons that took place: not a Wednesday without Mathe
    assert bitte.anfragbar(s, k, "mathe", date(2026, 10, 27))
    assert not bitte.anfragbar(s, k, "mathe", date(2026, 10, 28))
    assert not bitte.anfragbar(s, k, "mathe", date(2026, 9, 1))      # older than 6 weeks
    with pytest.raises(bitte.BitteFehler):
        bitte.anfragen(s, pid, k, "mathe", date(2026, 10, 28), heute=HEUTE)
    assert "Gefehlt? Bitte fotografieren" not in moderator.get(f"{lesen}/tag/2026-10-28").text
    # 10. the mail failed: not marked as reported, the next request tries again
    monkeypatch.setattr(mail, "senden", lambda *a, **kw: False)
    assert not bitte.anfragen(s, pid, k, "mathe", date(2026, 10, 27), heute=HEUTE)
    s.commit()
    gesendet = []
    monkeypatch.setattr(mail, "senden", lambda b, t, an=None: gesendet.append(an) or True)
    assert bitte.anfragen(s, pid, k, "mathe", date(2026, 10, 27), heute=HEUTE)
    s.commit()
    assert gesendet
    # 7. placing a „Heft weiß ich nicht“ photo in the browser confirms its notebook
    uebungsheft = scans.heft_anlegen(s, pid, k, "mathe", "Übungsheft")
    s.commit()
    hochladen(moderator, [("u.jpg", jpg(heftseite(5)))], heft="unklar:mathe")
    u = _neuester(s)
    assert u.heft_unklar
    zuordnen(moderator, seiten_von(s, u)[0], datum="2026-10-26")
    s.refresh(u)
    assert not u.heft_unklar
    # 8. moved into another notebook: its time window anew for that one
    zuordnen(moderator, seiten_von(s, o)[0], datum="2026-10-26")
    hochladen(moderator, [("v.jpg", jpg(heftseite(6)))], heft=str(o.heft_id))
    v = _neuester(s)
    assert v.fenster_von == date(2026, 10, 27)                 # after the spot of 26.10.
    scans.heft_wechseln(s, pid, v, uebungsheft)
    s.commit()
    assert v.fenster_von is None                               # nothing covered there yet
    # 6. back from the upload on the page of a lesson: a message there
    moderator.get("/konto/scans/")
    r = moderator.post("/konto/scans/", data={
        "csrf": moderator.cookies["hp_csrf"], "klasse": KLASSE, "heft": str(o.heft_id),
        "zustimmung": "ja", "bedingungen": "ja", "datum_vorschlag": "2026-10-27",
        "zurueck": f"lesen/{KLASSE}/mathe/tag/2026-10-27"},
        files=[("dateien", ("w.jpg", jpg(heftseite(7)), "image/jpeg"))],
        follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(
        "/tag/2026-10-27?hochgeladen=1")
    assert "1 Foto gespeichert" in moderator.get(r.headers["location"]).text
    # 9. no link to „Stand der Hefte“ for a subject without a notebook
    assert f"{KLASSE}/geographie/stand" not in moderator.get(
        f"/konto/lesen/{KLASSE}/geographie/").text


def _neuester(s):
    return s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))


def test_zeitfenster_beim_hochladen(dienst, moderator, app_mit_konto, archiv, monkeypatch):
    """K2: an upload knows the lessons its photos come from – from the lesson
    after the last covered one up to the day of the upload."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    hochladen(moderator, [("m1.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    erstes = _neuester(s)
    assert (erstes.fenster_von, erstes.fenster_bis) == (None, HEUTE)
    assert heftkalender.fenster_text(s, k, erstes).startswith("Erste Fotos dieses Hefts")
    zuordnen(moderator, seiten_von(s, erstes)[0], datum="2026-10-19")
    # the next batch: Di 20.10., Mo 26.10., Di 27.10.
    hochladen(moderator, [("m2.jpg", jpg(heftseite(5)))], heft=str(erstes.heft_id))
    o = _neuester(s)
    assert (o.fenster_von, o.fenster_bis) == (date(2026, 10, 20), HEUTE)
    satz = "Fotos aus den Stunden vom 20.10. bis 27.10. (3 Stunden Mathe)"
    assert heftkalender.fenster_text(s, k, o) == satz
    assert satz in moderator.get(f"/konto/scans/{o.id}").text
    assert satz in moderator.get(f"/konto/scans/hefte/{o.heft_id}/zuordnen").text
    pid = person_id(s)
    (eintrag,) = [e for e in mcp_dienst.scans_liste(s, pid, KLASSE) if e["scan_id"] == str(o.id)]
    assert eintrag["zeitfenster"] == satz and "heft_unklar" not in eintrag
    text, _ = mcp_dienst.scan_seite(s, pid, archiv, KLASSE, str(o.id))
    assert satz in text


def test_heft_pruefen_und_hinweis_abgedeckt(dienst, moderator, app_mit_konto, archiv, inhalte,
                                            monkeypatch):
    """K4b: the notebook for the own AI – state, missing lessons, the last
    spots with start and end of their transcription, open scans with their
    window; in the browser a hint when nothing can be new."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.stundenplan = [{"Std.": "1", "Mo": "Mathe", "Di": "Mathe"}]
    k.quelle = "db"                              # texts in the database
    s.commit()
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    pid = person_id(s)
    hochladen(moderator, [("m1.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    erstes = _neuester(s)
    zuordnen(moderator, seiten_von(s, erstes)[0], datum="2026-10-27")
    ich = s.scalar(select(Person).where(Person.email == MAIL))
    e, _ = entwuerfe.speichern(s, ich.id, k, inhalte, "mathe/2026-10-27-runden.md",
                               EINTRAG, scan_ids=[str(erstes.id)])
    entwuerfe.freigeben(s, ich.id, e, inhalte, selbst_bestaetigt=True)
    s.commit()
    # covered up to the last lesson (Di 27.10.), today Mi 28.10.: nothing new possible
    r = hochladen(moderator, [("m2.jpg", jpg(heftseite(5)))], heft=str(erstes.heft_id))
    assert "schon abgedeckt" in r.text and "Sind die Fotos vielleicht schon da?" in r.text
    zweites = _neuester(s)
    info = mcp_dienst.heft_pruefen_info(s, pid, KLASSE, "mathe")
    (h,) = info["hefte"]
    assert h["heft_nr"] == 1 and h["ordnung"] == "nach Datum"
    assert h["folge"][-1]["stelle"] == "27.10.2026" and h["folge"][-1]["titel"] == "Runden"
    assert h["folge"][-1]["anfang"] and h["folge"][-1]["letzte_zeilen"]
    assert [x["scan_id"] for x in h["offene_scans"]] == [str(zweites.id)]
    assert "zeitfenster" in h["offene_scans"][0]
    assert "gleich" in info["ablauf"] and "ergänzt" in info["ablauf"]
    with pytest.raises(ToolError):
        mcp_dienst.heft_pruefen_info(s, pid, KLASSE, "kunst")


EINTRAG = """---
fach: mathe
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-27
quelle: heft
titel: Runden
---

# Runden

Beim Runden schaut man auf die Ziffer rechts von der Rundungsstelle.

0 bis 4 abrunden, 5 bis 9 aufrunden.

## Karten

- F: Wie rundet man 347 auf Zehner?
  id: runden
  A: Auf 350.
"""


def test_heft_weiss_ich_nicht(dienst, moderator, app_mit_konto, archiv, monkeypatch):
    """Only the subject is known: the photo waits in the first notebook until
    a moderator (or the AI, with heft_nr) confirms or moves it."""
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    monkeypatch.setattr(heftdienst, "heute", lambda: HEUTE)
    hochladen(moderator, [("m1.jpg", jpg(heftseite(4)))], heft="neu:mathe")
    # one notebook: nothing to choose
    assert "unklar:mathe" not in moderator.get(f"/konto/scans/?klasse={KLASSE}").text
    pid = person_id(s)
    uebungsheft = scans.heft_anlegen(s, pid, k, "mathe", "Übungsheft")
    s.commit()
    assert "Mathe – Heft weiß ich nicht" in moderator.get(f"/konto/scans/?klasse={KLASSE}").text
    r = hochladen(moderator, [("m2.jpg", jpg(heftseite(5)))], heft="unklar:mathe")
    assert "Heft noch offen" in r.text
    o = _neuester(s)
    assert o.heft_unklar and o.heft.nummer == 1
    assert "Heft weiß ich" in moderator.get(f"/konto/scans/{o.id}").text
    # in the lists it is not shown as if its notebook were known
    assert f"Mathe – Heft unklar (vorerst {o.heft.name})" in moderator.get(
        f"/konto/scans/abschreiben?klasse={KLASSE}").text
    assert "Heft unklar" in moderator.get(f"/konto/scans/?klasse={KLASSE}").text
    (eintrag,) = [e for e in mcp_dienst.scans_liste(s, pid, KLASSE) if e["scan_id"] == str(o.id)]
    assert [h["heft_nr"] for h in eintrag["hefte_des_fachs"]] == [1, 2]
    # the AI may not place it without saying which notebook
    with pytest.raises(ToolError, match="heft_nr"):
        mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(o.id), 1, datum="2026-10-27")
    e = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(o.id), 1, datum="2026-10-27",
                                      heft_nr=2)
    s.refresh(o)
    assert not o.heft_unklar and o.heft_id == uebungsheft.id and e["heft_nr"] == 2
    # a moderator confirms in the browser
    hochladen(moderator, [("m3.jpg", jpg(heftseite(6)))], heft="unklar:mathe")
    o = _neuester(s)
    assert o.heft_unklar
    r = moderator.post(f"/konto/scans/{o.id}/heft-bestaetigen",
                       data={"csrf": moderator.cookies["hp_csrf"]})
    assert r.status_code == 200 and "Bleibt in Mathe" in r.text
    s.refresh(o)
    assert not o.heft_unklar
    # with „Aus der Stunde am …“ from the form below the cards: prefilled on
    # the scan page
    moderator.get("/konto/scans/")
    moderator.post("/konto/scans/", data={
        "csrf": moderator.cookies["hp_csrf"], "klasse": KLASSE, "heft": "unklar:mathe",
        "zustimmung": "ja", "bedingungen": "ja", "datum_vorschlag": "2026-10-27"},
        files=[("dateien", ("m4.jpg", jpg(heftseite(7)), "image/jpeg"))])
    o = _neuester(s)
    assert o.heft_unklar and o.datum_vorschlag == date(2026, 10, 27)
    seite = moderator.get(f"/konto/scans/{o.id}").text
    assert 'value="2026-10-27"' in seite and "beim Hochladen angegeben: 27.10." in seite
