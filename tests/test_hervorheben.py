"""Occasions of moderators (entwurf-app-gliederung.md, S3): topics and
entries at the top of the app until a date, in the catalogue."""
import json
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from heftpilot_server import ausgabe, hervorheben, konten, themen
from heftpilot_server.models import Dokument, Heft, Hervorhebung

from test_entwuerfe import k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als, archiv  # noqa: F401

HEUTE = date.today()


def _thema(s, k_):
    h = Heft(klasse_id=k_.id, fach_id="geographie", nummer=1, name="Hefter", ordnung="datum")
    s.add(h)
    s.flush()
    return themen.anlegen(s, pid(s), h, "1", "Karten")


def test_anlass_im_katalog_bis_zum_datum(app_mit_konto, k, inhalte, tmp_path):
    s = app_mit_konto
    t = _thema(s, k)
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.fach_id == "geographie"))
    with pytest.raises(hervorheben.HervorhebenFehler, match="Vergangenheit"):
        hervorheben.anlegen(s, pid(s), k, "Probe", (HEUTE - timedelta(days=1)).isoformat())
    with pytest.raises(hervorheben.HervorhebenFehler, match="Namen"):
        hervorheben.anlegen(s, pid(s), k, "  ", HEUTE.isoformat())
    h = hervorheben.anlegen(s, pid(s), k, "Schulaufgabe  Geographie",
                            (HEUTE + timedelta(days=5)).isoformat())
    assert h.anlass == "Schulaufgabe Geographie"
    assert hervorheben.hinzufuegen(s, pid(s), h, [t], [d]) == 2
    assert hervorheben.hinzufuegen(s, pid(s), h, [t], [d]) == 0          # already there
    s.commit()
    assert hervorheben.fuer_katalog(s, k) == [{
        "id": f"h-{h.id}", "anlass": "Schulaufgabe Geographie",
        "bis": (HEUTE + timedelta(days=5)).isoformat(),
        "themen": [f"t-{t.id}"], "dokumente": [d.schluessel]}]
    # after the date it is gone; an entry out of the app is left out
    assert hervorheben.fuer_katalog(s, k, HEUTE + timedelta(days=6)) == []
    d.status = "gesperrt"
    assert hervorheben.fuer_katalog(s, k)[0]["dokumente"] == []
    d.status = "freigegeben"
    # in the catalogue the app loads
    k.quelle = "db"
    s.commit()
    ausgabe.veroeffentlichen(s, k, tmp_path / "www", inhalte)
    katalog = json.loads((tmp_path / "www" / KLASSE / "katalog.json").read_text("utf-8"))
    assert katalog["format"] == 2 and katalog["hervorgehoben"][0]["anlass"] == \
        "Schulaufgabe Geographie"
    # parents may not
    konten.anlegen(s, ANDERE_MAIL, "Elternteil 2", KLASSE)
    with pytest.raises(hervorheben.HervorhebenFehler, match="nur Moderatoren"):
        hervorheben.anlegen(s, pid(s, ANDERE_MAIL), k, "x", HEUTE.isoformat())


def test_im_browser(app_mit_konto, k, post):
    s = app_mit_konto
    t = _thema(s, k)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    bis = (HEUTE + timedelta(days=3)).isoformat()
    seite = c.get(f"/konto/scans/hervorheben?klasse={KLASSE}")
    assert seite.status_code == 200 and "Neu anlegen" in seite.text and "1 Karten" in seite.text
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE}
    r = c.post("/konto/scans/hervorheben", data={**daten, "aktion": "neu",
                                                 "anlass": "Probe", "bis": bis,
                                                 f"thema_{t.id}": "ja"})
    assert r.status_code == 200 and "„Probe“ angelegt" in r.text
    h = s.scalar(select(Hervorhebung))
    assert [z.thema_id for z in h.ziele] == [t.id]
    r = c.post("/konto/scans/hervorheben", data={**daten, "aktion": "ziel_weg", "id": str(h.id),
                                                 "ziel": str(h.ziele[0].id)})
    assert "entfernt" in r.text and s.scalar(select(Hervorhebung)).ziele == []
    r = c.post("/konto/scans/hervorheben", data={**daten, "aktion": "loeschen",
                                                 "id": str(h.id)})
    assert "Häkchen" in r.text
    r = c.post("/konto/scans/hervorheben", data={**daten, "aktion": "loeschen",
                                                 "id": str(h.id), "bestaetigt": "ja"})
    assert "gelöscht" in r.text and s.scalar(select(Hervorhebung)) is None
    assert "Wochenplan und Tests" in c.get(f"/konto/scans/hefte?klasse={KLASSE}").text


def test_wochenplan_in_fester_reihenfolge(app_mit_konto, k, inhalte):
    s = app_mit_konto
    t = _thema(s, k)
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.fach_id == "geographie"))
    h = hervorheben.anlegen(s, pid(s), k, "Woche 48",
                            (HEUTE + timedelta(days=6)).isoformat(), plan=True)
    hervorheben.hinzufuegen(s, pid(s), h, [t], [d])
    s.commit()
    eintrag = hervorheben.fuer_katalog(s, k)[0]
    # the id marks a plan for the app; an occasion keeps "h-"
    assert eintrag["id"] == f"p-{h.id}"
    assert eintrag["themen"] == [f"t-{t.id}"] and eintrag["dokumente"] == [d.schluessel]
    assert [z.position for z in h.ziele] == [1, 2]
    anlass = hervorheben.anlegen(s, pid(s), k, "Test", (HEUTE + timedelta(days=2)).isoformat())
    hervorheben.hinzufuegen(s, pid(s), anlass, [t])
    s.commit()
    ids = [x["id"] for x in hervorheben.fuer_katalog(s, k)]
    assert f"h-{anlass.id}" in ids and f"p-{h.id}" in ids


def test_mcp_wochenplan_setzen_lesen_entfernen(app_mit_konto, k, inhalte):
    from mcp.server.mcpserver.exceptions import ToolError

    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    t = _thema(s, k)
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.fach_id == "geographie"))
    bis = (HEUTE + timedelta(days=6)).isoformat()
    with pytest.raises(ToolError, match="Thema nicht gefunden"):
        mcp_dienst.hervorhebung_setzen_text(s, pid(s), KLASSE, "Woche", bis, True,
                                            [{"fach": "geographie", "heft": 1,
                                              "themanummer": "99"}])
    erg = mcp_dienst.hervorhebung_setzen_text(
        s, pid(s), KLASSE, "Woche 48", bis, True,
        [{"fach": "geographie", "heft": 1, "themanummer": t.nummer}], [f"{d.schluessel}.md"])
    assert erg["art"] == "wochenplan" and erg["neue_ziele"] == 2
    assert [z["art"] for z in erg["ziele"]] == ["thema", "eintrag"]
    # change the date, add nothing new
    erg2 = mcp_dienst.hervorhebung_setzen_text(s, pid(s), KLASSE, "Woche 48",
                                               (HEUTE + timedelta(days=7)).isoformat(),
                                               id=erg["id"])
    assert erg2["neue_ziele"] == 0 and erg2["bis"] != bis
    # a past one stays in the history, a running one comes first
    s.add(Hervorhebung(klasse_id=k.id, anlass="Alt", bis=HEUTE - timedelta(days=3)))
    s.commit()
    liste = mcp_dienst.hervorhebungen_liste(s, pid(s), KLASSE)
    assert [x["anlass"] for x in liste] == ["Woche 48", "Alt"] and liste[1]["vorbei"]
    assert [x["anlass"] for x in mcp_dienst.hervorhebungen_liste(
        s, pid(s), KLASSE, vergangene=False)] == ["Woche 48"]
    assert mcp_dienst.hervorhebung_entfernen_text(s, pid(s), KLASSE, erg["id"]) == {
        "entfernt": "Woche 48"}


def test_wochenplan_endet_in_seiner_woche(app_mit_konto, k, inhalte):
    """The app counts a plan by the week of its end: a hint for a Monday and
    for an end weeks ahead, none for a Friday or an occasion."""
    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id))
    mo = hervorheben.montag(HEUTE)
    def plan(bis, ist_plan=True):
        return Hervorhebung(klasse_id=k.id, anlass="P", bis=bis, plan=ist_plan)
    assert hervorheben.plan_hinweise(plan(mo + timedelta(days=4)), HEUTE) == []
    assert hervorheben.plan_hinweise(plan(mo + timedelta(days=11)), HEUTE) == []
    assert "Montag" in hervorheben.plan_hinweise(plan(mo + timedelta(days=7)), HEUTE)[0]
    # several weeks are fine
    assert hervorheben.plan_hinweise(plan(mo + timedelta(days=18)), HEUTE) == []
    assert hervorheben.plan_hinweise(plan(mo + timedelta(days=7), False), HEUTE) == []
    # a plan over three weeks shows in each of them on the time line
    lang = hervorheben.anlegen(s, pid(s), k, "Drei Wochen",
                               (mo + timedelta(days=18)).isoformat(), plan=True)
    s.commit()
    zl = hervorheben.zeitleiste(s, k)
    assert [bool(w["plaene"]) for w in zl[:4]] == [True, True, True, False]
    assert zl[0]["weiter"] == lang.bis and zl[2]["weiter"] is None
    erg = mcp_dienst.hervorhebung_setzen_text(s, pid(s), KLASSE, "Plan bis Montag",
                                              (mo + timedelta(days=7)).isoformat(), True,
                                              eintraege=[f"{d.schluessel}.md"])
    assert "Montag" in erg["hinweise"][0]


def test_reihenfolge_im_plan_und_zwei_formulare(app_mit_konto, k, post):
    """23.11.2026: the order of a plan can be changed (↑ ↓); a test is made
    with its own form, never a plan by a forgotten tick."""
    s = app_mit_konto
    t = _thema(s, k)
    docs = s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.status == "freigegeben")).all()[:2]
    plan = hervorheben.anlegen(s, pid(s), k, "Woche", (HEUTE + timedelta(days=4)).isoformat(),
                               plan=True)
    hervorheben.hinzufuegen(s, pid(s), plan, [t], docs)          # t, d0, d1
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get(f"/konto/scans/hervorheben?klasse={KLASSE}").text
    assert "＋ Wochenplan" in seite and "＋ Schulaufgabe oder Test" in seite and "↑" in seite
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "id": str(plan.id)}
    letzter = plan.ziele[-1]
    r = c.post("/konto/scans/hervorheben", data={**daten, "aktion": "ziel_hoch",
                                                 "ziel": str(letzter.id)})
    assert "Reihenfolge" in r.text
    s.refresh(plan)
    assert [z.thema_id or z.dokument_id for z in sorted(plan.ziele, key=lambda z: z.position)] \
        == [t.id, docs[1].id, docs[0].id]
    # at the top it stays at the top
    erster = sorted(plan.ziele, key=lambda z: z.position)[0]
    c.post("/konto/scans/hervorheben", data={**daten, "aktion": "ziel_hoch", "ziel": str(erster.id)})
    s.refresh(plan)
    assert sorted(plan.ziele, key=lambda z: z.position)[0].id == erster.id
    # the form for a test makes no plan
    r = c.post("/konto/scans/hervorheben", data={
        "csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "aktion": "neu", "anlass": "KA Geo",
        "bis": (HEUTE + timedelta(days=3)).isoformat()})
    assert not s.scalar(select(Hervorhebung).where(Hervorhebung.anlass == "KA Geo")).plan


def test_mcp_einzelne_ziele_entfernen_id_bleibt(app_mit_konto, k, inhalte):
    """23.11.2026: taking a subject out of a plan by deleting and creating it
    again gave it a new id – the app lost what was practised in it."""
    from mcp.server.mcpserver.exceptions import ToolError

    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    t = _thema(s, k)
    docs = s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.status == "freigegeben")).all()
    geo = [d for d in docs if d.fach_id == "geographie"]
    andere = [d for d in docs if d.fach_id != "geographie"]
    bis = (HEUTE + timedelta(days=4)).isoformat()
    erg = mcp_dienst.hervorhebung_setzen_text(
        s, pid(s), KLASSE, "Woche", bis, True,
        [{"fach": "geographie", "heft": 1, "themanummer": t.nummer}],
        [f"{d.schluessel}.md" for d in docs])
    # one entry by its path
    r = mcp_dienst.hervorhebung_ziele_entfernen_text(s, pid(s), KLASSE, erg["id"],
                                                     eintraege=[f"{andere[0].schluessel}.md"])
    assert r["id"] == erg["id"] and r["entfernt"] == [f"{andere[0].schluessel}.md"]
    # a whole subject: its topic and its entries
    r = mcp_dienst.hervorhebung_ziele_entfernen_text(s, pid(s), KLASSE, erg["id"],
                                                     faecher=["geographie"])
    assert r["id"] == erg["id"] and len(r["entfernt"]) == 1 + len(geo)
    assert all(z.get("pfad", "").split("/")[0] != "geographie" and z["art"] == "eintrag"
               for z in r["ziele"])
    with pytest.raises(ToolError, match="nichts geändert"):
        mcp_dienst.hervorhebung_ziele_entfernen_text(s, pid(s), KLASSE, erg["id"],
                                                     faecher=["geographie"])
    assert s.get(Hervorhebung, __import__("uuid").UUID(erg["id"])) is not None


def test_mcp_baut_die_app_pakete_neu(app_mit_konto, k, inhalte, tmp_path):
    """22.11.2026: an occasion set by MCP reached the app only after the next
    approval – now the packages are built at once, as on the page."""
    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.fach_id == "geographie"))
    k.quelle = "db"
    s.commit()
    bis = (HEUTE + timedelta(days=4)).isoformat()
    erg = mcp_dienst.hervorhebung_setzen_text(s, pid(s), KLASSE, "Kurzarbeit Geographie", bis,
                                              eintraege=[f"{d.schluessel}.md"])
    assert "Pakete neu gebaut" in erg["app"]
    katalog = json.loads((tmp_path / "www" / KLASSE / "katalog.json").read_text("utf-8"))
    assert [x["anlass"] for x in katalog["hervorgehoben"]] == ["Kurzarbeit Geographie"]
    erg = mcp_dienst.hervorhebung_entfernen_text(s, pid(s), KLASSE, erg["id"])
    assert "Pakete neu gebaut" in erg["app"]
    katalog = json.loads((tmp_path / "www" / KLASSE / "katalog.json").read_text("utf-8"))
    assert not katalog.get("hervorgehoben")


def test_plan_bleibt_eine_woche_nach_dem_ende_im_katalog(app_mit_konto, k, inhalte):
    s = app_mit_konto
    t = _thema(s, k)
    assert not hervorheben.plan_laeuft(s, k)
    plan = hervorheben.anlegen(s, pid(s), k, "Woche", HEUTE.isoformat(), plan=True)
    anlass = hervorheben.anlegen(s, pid(s), k, "Test", HEUTE.isoformat())
    hervorheben.hinzufuegen(s, pid(s), plan, [t])
    hervorheben.hinzufuegen(s, pid(s), anlass, [t])
    s.commit()
    assert hervorheben.plan_laeuft(s, k)
    ids = lambda tag: [x["anlass"] for x in hervorheben.fuer_katalog(s, k, tag)]  # noqa: E731
    assert ids(HEUTE) == ["Woche", "Test"] or sorted(ids(HEUTE)) == ["Test", "Woche"]
    # a day later: the occasion is gone, the plan stays for its days of grace
    assert ids(HEUTE + timedelta(days=1)) == ["Woche"]
    assert ids(HEUTE + timedelta(days=7)) == ["Woche"]
    assert ids(HEUTE + timedelta(days=8)) == []
    assert not hervorheben.plan_laeuft(s, k, HEUTE + timedelta(days=1))


def test_vergangene_nach_woche_und_kopieren(app_mit_konto, k, inhalte):
    s = app_mit_konto
    t = _thema(s, k)
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.fach_id == "geographie"))
    heute = date(2026, 11, 30)
    # two past ones in the same week (Mon 16.11. .. Sun 22.11.), one a week earlier
    for anlass, tag, plan in [("Plan A", date(2026, 11, 22), True),
                              ("Test B", date(2026, 11, 18), False),
                              ("Plan C", date(2026, 11, 15), True)]:
        h = Hervorhebung(klasse_id=k.id, anlass=anlass, bis=tag, plan=plan)
        s.add(h)
        s.flush()
        if anlass == "Plan A":
            hervorheben.hinzufuegen(s, pid(s), h, [t], [d])
    hervorheben.anlegen(s, pid(s), k, "Läuft", "2026-12-03", heute)
    s.commit()
    laufend, gruppen = hervorheben.gruppen(hervorheben.alle(s, k), heute)
    assert [h.anlass for h in laufend] == ["Läuft"]
    titel = {t_: [h.anlass for h in hs] for t_, hs in gruppen}
    assert titel["Woche 47 (16.11.–22.11.2026)"] == ["Plan A", "Test B"]
    assert titel["Woche 46 (09.11.–15.11.2026)"] == ["Plan C"]
    # copy: same targets in the same order, plan stays a plan
    alt = s.scalar(select(Hervorhebung).where(Hervorhebung.anlass == "Plan A"))
    neu = hervorheben.kopieren(s, pid(s), alt, "2026-12-06", heute)
    s.commit()
    assert neu.plan and neu.id != alt.id
    assert [(z.thema_id, z.dokument_id, z.position) for z in neu.ziele] ==         [(z.thema_id, z.dokument_id, z.position) for z in alt.ziele]
    with pytest.raises(hervorheben.HervorhebenFehler, match="Vergangenheit"):
        hervorheben.kopieren(s, pid(s), alt, "2026-11-29", heute)


def test_vorschlag_grundlage_stundenplan_und_termine(app_mit_konto, k, inhalte):
    from heftpilot_server import mcp_dienst
    s = app_mit_konto
    t = _thema(s, k)
    h = hervorheben.anlegen(s, pid(s), k, "Schulaufgabe Geographie",
                            (HEUTE + timedelta(days=4)).isoformat())
    hervorheben.hinzufuegen(s, pid(s), h, [t])
    hervorheben.anlegen(s, pid(s), k, "Wochenplan", (HEUTE + timedelta(days=6)).isoformat(),
                        plan=True)
    s.commit()
    g = mcp_dienst.vorschlag_grundlage(s, k)
    # the plan is no date of a test; the occasion is, with days left
    assert [x["anlass"] for x in g["schulaufgaben_und_termine"]] == ["Schulaufgabe Geographie"]
    assert g["schulaufgaben_und_termine"][0]["in_tagen"] == 4
    assert isinstance(g["stunden_pro_woche"], dict) and "vorschlag_wochenplan" in g["hinweis"]
    # a plan runs this week: the proposal is for the next one, with reasons
    v = g["vorschlag_wochenplan"]
    assert v["woche_ab"] == (hervorheben.montag(HEUTE) + timedelta(weeks=1)).isoformat()
    assert all(e["grund"] and e["pfad"].endswith(".md") for e in v["eintraege"])


def test_planung_datum_schon_dran_zeitleiste_vorschlag(app_mit_konto, k, post):
    """23.11.2026: the page „Wochenplan“ – when an entry is in the notebook,
    whether a plan had it, the coming weeks and a proposal for a week."""
    from heftpilot_server.models import HervorhebungZiel
    s = app_mit_konto
    docs = s.scalars(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.status == "freigegeben")).all()
    alt, termin_doc = docs[0], docs[-1]
    alt.datum = HEUTE - timedelta(days=40)
    # a plan four weeks ago had [alt]
    vor = hervorheben.montag(HEUTE) - timedelta(weeks=4)
    plan = Hervorhebung(klasse_id=k.id, anlass="Alt", bis=vor + timedelta(days=4), plan=True)
    plan.ziele.append(HervorhebungZiel(dokument_id=alt.id, position=1))
    s.add(plan)
    # a test next week with [termin_doc]
    naechste = hervorheben.montag(HEUTE) + timedelta(weeks=1)
    test = hervorheben.anlegen(s, pid(s), k, "Schulaufgabe", (naechste + timedelta(days=4))
                               .isoformat())
    hervorheben.hinzufuegen(s, pid(s), test, [], [termin_doc])
    s.commit()
    info = {e["dokument"].id: e for e in hervorheben.eintraege_info(s, k)}
    assert info[alt.id]["dran_text"] == f"zuletzt KW {vor.isocalendar()[1]}"
    assert hervorheben.TAGE[alt.datum.weekday()] in info[alt.id]["wann"]
    assert all(e["dran_text"] == "noch nie dran" for i, e in info.items() if i != alt.id)
    # the time line: this week first, the test in its week, still empty of a plan
    zl = hervorheben.zeitleiste(s, k)
    assert len(zl) == hervorheben.WOCHEN and zl[0]["jetzt"] and not zl[1]["plaene"]
    assert [h.anlass for h in zl[1]["termine"]] == ["Schulaufgabe"]
    # the proposal for next week: the test first, the old one to repeat
    vor_ = hervorheben.vorschlag(s, k, naechste)
    assert vor_[0][0].id == termin_doc.id and vor_[0][1].startswith("für Schulaufgabe")
    gruende = {d.id: g for d, g in vor_}
    assert gruende[alt.id].startswith("wiederholen, zuletzt KW")
    # on the page: ticked, with the reason, name and date prefilled
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get(f"/konto/scans/hervorheben?klasse={KLASSE}&vorschlag={naechste}").text
    kw = naechste.isocalendar()[1]
    assert f'value="Wochenplan KW {kw}"' in seite and "Vorschlag: für Schulaufgabe" in seite
    assert f'name="dok_{termin_doc.id}" value="ja" checked' in seite
    assert "noch nie dran" in seite and "Wochenplan ✓" not in seite.split("Neu anlegen")[0]
    # copying the last plan into a week without one, under a new name
    r = c.post("/konto/scans/hervorheben", data={
        "csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "aktion": "kopieren", "id": str(plan.id),
        "anlass": f"Wochenplan KW {kw}", "bis": (naechste + timedelta(days=4)).isoformat()})
    assert f"„Wochenplan KW {kw}“ kopiert" in r.text


def test_plan_im_katalog_mit_stunden_je_fach(app_mit_konto, k, inhalte):
    s = app_mit_konto
    t = _thema(s, k)
    k.stundenplan = [{"Std": "1", "Mo": "Geographie", "Di": "Geographie", "Mi": "Sport"}]
    plan = hervorheben.anlegen(s, pid(s), k, "Woche", (HEUTE + timedelta(days=3)).isoformat(),
                               plan=True)
    anlass = hervorheben.anlegen(s, pid(s), k, "Test", (HEUTE + timedelta(days=3)).isoformat())
    hervorheben.hinzufuegen(s, pid(s), plan, [t])
    hervorheben.hinzufuegen(s, pid(s), anlass, [t])
    s.commit()
    assert hervorheben.stunden_je_fach(s, k) == {"geographie": 2}
    eintraege = {x["anlass"]: x for x in hervorheben.fuer_katalog(s, k)}
    assert eintraege["Woche"]["gewichte"] == {"geographie": 2}
    assert "gewichte" not in eintraege["Test"]      # only plans carry weights
