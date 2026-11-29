"""Step 4: sort topics and entries by hand (↑↓ and dragged), entries with
their photos into another notebook, photos of an entry in order or taken
off."""
from sqlalchemy import select

from heftpilot_server import entwuerfe, scans, seiten, themen
from heftpilot_server.models import Heft, Klasse, Original, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, pdf_aus, seiten_von, zuordnen  # noqa: F401


def _vokabelheft_mit_zwei(s, c):
    """S. 1 and S. 2 of the vocabulary book with their entries (s01, s02)."""
    hochladen(c, [("s.pdf", pdf_aus(heftseite(1), heftseite(2)))])     # Englisch
    o = s.scalar(select(Original))
    x1, x2 = seiten_von(s, o)
    zuordnen(c, x1, seite="1")
    zuordnen(c, x2, seite="2")
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    d1 = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s01.md")
    from heftpilot_server.models import Dokument, DokumentVersion
    d2 = Dokument(klasse_id=k.id, fach_id="englisch", schluessel="englisch/vokabeln-s02",
                  titel="S. 2", art="vokabeln", heftseite=2, heft=1, rumpf_markdown="# S. 2\n",
                  inhalt_sha256="0" * 64, version=1)
    s.add(d2)
    s.flush()
    s.add(DokumentVersion(dokument_id=d2.id, version=1, markdown_komplett=(
        "---\nfach: englisch\nart: vokabeln\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5a\n"
        "heftseite: 2\ntitel: S. 2\n---\n\n# S. 2\n")))
    seiten.verbinden(s, d1, [x1])
    seiten.verbinden(s, d2, [x2])
    s.commit()
    return k, o, d1, d2, x1, x2


def test_themen_und_eintraege_sortieren(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k, o, d1, d2, x1, x2 = _vokabelheft_mit_zwei(s, c)
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    h = o.heft
    t1 = themen.anlegen(s, pid, h, "1", "Unit 1")
    t2 = themen.anlegen(s, pid, h, "2", "Unit 2")
    themen.zuweisen(s, pid, [d1, d2], t1)
    s.commit()
    url = f"/konto/scans/hefte/{h.id}/ordnen"
    daten = {"csrf": c.cookies["hp_csrf"]}
    # topics: Unit 2 up – by hand comes before the number
    c.post(url, data={**daten, "schieben": f"thema:{t2.id}:hoch"})
    assert [t.name for t in themen.themen(s, h)] == ["Unit 2", "Unit 1"]
    # entries: dragged (JSON) – S. 2 before S. 1
    r = c.post(url, data={**daten, "art": "eintrag", "reihenfolge": f"{d2.id},{d1.id}"},
               headers={"Accept": "application/json"})
    assert r.json() == {"ok": True}
    s.refresh(d1), s.refresh(d2)
    assert (d2.position, d1.position) == (1, 2)
    seite = c.get(f"/konto/scans/hefte/{h.id}").text
    assert seite.index(f'data-id="{d2.id}"') < seite.index(f'data-id="{d1.id}"')
    assert 'class="griff"' in seite and "ordnen.js?v=" in seite
    # the script may save the dragged order (fetch needs connect-src)
    assert "connect-src 'self'" in c.get(f"/konto/scans/hefte/{h.id}").headers[
        "content-security-policy"]
    # and back with the arrow
    c.post(url, data={**daten, "schieben": f"eintrag:{d1.id}:hoch"})
    s.refresh(d1), s.refresh(d2)
    assert (d1.position, d2.position) == (1, 2)
    assert "pointerdown" in c.get("/konto/scans/ordnen.js").text
    # arrows across topics: ↑ on the first entry of Unit 1 → end of Unit 2 above
    c.post(url, data={**daten, "schieben": f"eintrag:{d1.id}:hoch"})
    s.refresh(d1)
    assert d1.thema_id == t2.id
    c.post(url, data={**daten, "schieben": f"eintrag:{d1.id}:runter"})   # back below
    s.refresh(d1)
    assert d1.thema_id == t1.id
    # dragged into another topic: it gets that topic, in the dropped place
    r = c.post(url, data={**daten, "art": "eintrag", "id": str(d2.id), "thema": str(t2.id),
                          "reihenfolge": str(d2.id)}, headers={"Accept": "application/json"})
    assert r.json() == {"ok": True}
    s.refresh(d2)
    assert d2.thema_id == t2.id and d2.position == 1
    r = c.post(url, data={**daten, "art": "eintrag", "id": str(d2.id), "thema": "ohne",
                          "reihenfolge": str(d2.id)}, headers={"Accept": "application/json"})
    s.refresh(d2)
    assert d2.thema_id is None
    assert 'data-thema="ohne"' in c.get(f"/konto/scans/hefte/{h.id}").text


def test_eintrag_mit_fotos_in_anderes_heft(moderator, app_mit_konto, archiv):
    s, c = app_mit_konto, moderator
    k, o, d1, d2, x1, x2 = _vokabelheft_mit_zwei(s, c)
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "englisch", "name": "Schulheft",
                                       "ordnung": "datum"})
    schulheft = s.scalar(select(Heft).where(Heft.name == "Schulheft"))
    r = c.post(f"/konto/scans/hefte/{o.heft_id}/eintraege-verschieben",
               data={"csrf": c.cookies["hp_csrf"], f"zeile_{x2.id}": "ja",
                     "ziel_heft": str(schulheft.id)})
    assert "mit ihren Fotos jetzt in Englisch – Schulheft" in r.text
    s.expire_all()
    d2 = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    assert d2.heft == schulheft.nummer and d2.thema_id is None
    (foto,) = seiten.seiten_des_eintrags(s, d2)
    assert foto.original.heft_id == schulheft.id                   # page 2 cut out with it
    assert [x.nr for x in seiten_von(s, s.get(Original, o.id))] == [1]
    assert seiten.seiten_des_eintrags(s, d1)[0].original_id == o.id
    assert f"heft: {schulheft.nummer}" in entwuerfe.text_von(s, d2)    # editor keeps it
    # another subject: refused
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "mathe", "name": "Mathe", "ordnung": "datum"})
    mathe = s.scalar(select(Heft).where(Heft.name == "Mathe"))
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    try:
        scans.eintraege_in_heft(s, archiv, pid, [d1], mathe)
        assert False
    except scans.ScanFehler as e:
        assert "nur Einträge dieses Fachs" in str(e)


def test_fotos_eines_eintrags(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k, o, d1, d2, x1, x2 = _vokabelheft_mit_zwei(s, c)
    seiten.verbinden(s, d1, [x2])                                    # by mistake
    s.commit()
    url = "/konto/versionen/fotos"
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "pfad": "englisch/vokabeln-s01.md"}
    seite = c.get(f"/konto/versionen/?klasse={KLASSE}&pfad=englisch/vokabeln-s01.md").text
    assert "Fotos dieses Eintrags" in seite and "lösen" in seite
    c.post(url, data={**daten, "foto": f"hoch:{x2.id}"})
    assert [x.id for x in seiten.seiten_des_eintrags(s, d1)] == [x2.id, x1.id]
    r = c.post(url, data={**daten, "foto": f"loesen:{x2.id}"})
    assert "gehört nicht mehr zu diesem Eintrag" in r.text
    assert [x.id for x in seiten.seiten_des_eintrags(s, d1)] == [x1.id]
    assert [x.id for x in seiten.seiten_des_eintrags(s, d2)] == [x2.id]   # the other stays


def test_mcp_zeigt_position_fotos_und_alle_abschriften(moderator, app_mit_konto):
    from heftpilot_server import mcp_dienst
    s, c = app_mit_konto, moderator
    k, o, d1, d2, x1, x2 = _vokabelheft_mit_zwei(s, c)
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    themen.neu_ordnen(s, pid, [d2, d1], "eintrag")
    seiten.verbinden(s, d2, [x1])                        # page 1 holds two entries
    s.commit()
    liste = {e["pfad"]: e for e in mcp_dienst.eintraege_liste(s, pid, KLASSE, "englisch")}
    assert liste["englisch/vokabeln-s02.md"]["position"] == 1
    assert liste["englisch/vokabeln-s02.md"]["fotos"] == 2
    info = mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1)
    assert {a["pfad"] for a in info["abschriften"]} == {"englisch/vokabeln-s01.md",
                                                        "englisch/vokabeln-s02.md"}
