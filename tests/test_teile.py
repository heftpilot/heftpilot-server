"""Several photos of one entry (parts), notebooks renamed, a scan moved to
another notebook, one page cut out of a PDF, photos for an AI program
without MCP."""
import io
import zipfile

from pypdf import PdfReader
from sqlalchemy import select

from heftpilot_server import entwuerfe, seiten
from heftpilot_server.models import Heft, Klasse, Original

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, pdf_aus, seiten_von, zuordnen  # noqa: F401


def _neueste(s):
    return s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))


def test_eintrag_ueber_zwei_fotos(moderator, app_mit_konto):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("a.jpg", jpg(heftseite(3)))], heft="neu:mathe")   # Mathe: nach Datum
    a = _neueste(s)
    hochladen(c, [("b.jpg", jpg(heftseite(4)))], heft=str(a.heft_id))
    b = _neueste(s)
    (xa,), (xb,) = seiten_von(s, a), seiten_von(s, b)
    zuordnen(c, xa, datum="2026-10-13", teil="auto")
    zuordnen(c, xb, datum="2026-10-13", teil="auto")                # another page: part 2
    s.refresh(xa), s.refresh(xb)
    assert (xa.teil, xb.teil) == (1, 2)
    assert [y.id for y in seiten.teile(s, xa.heftstelle)] == [xa.id, xb.id]
    assert "Teil 2 von 2" in c.get(f"/konto/scans/{b.id}").text
    # the same page photographed again: the same part, the newest counts
    hochladen(c, [("b2.jpg", jpg(heftseite(4), quality=70))], heft=str(a.heft_id))
    (xb2,) = seiten_von(s, _neueste(s))
    zuordnen(c, xb2, datum="2026-10-13")
    s.refresh(xb2)
    assert xb2.teil == 2
    assert [y.id for y in seiten.teile(s, xa.heftstelle)] == [xa.id, xb2.id]
    # changed by hand
    c.post(f"/konto/scans/seite/{xb2.id}/teil", data={"csrf": c.cookies["hp_csrf"], "teil": "3"})
    s.refresh(xb2)
    assert xb2.teil == 3 and len(seiten.teile(s, xa.heftstelle)) == 3

    # one task in the list, the editor has both photos, the prompt says so
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    (aufgabe,) = entwuerfe.arbeitsliste(s, k)
    assert aufgabe.stand == "abschreiben" and len(aufgabe.teile) == 3
    assert "(3 Fotos)" in c.get(f"/konto/scans/abschreiben?klasse={KLASSE}").text
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={a.id}&seite=1")
    assert "Alle 3 Teile als PDF" in r.text and "Im Anhang sind 3 Fotos desselben Eintrags" in r.text
    assert "Vor der Ausgabe prüfen" in r.text and 'data-kopieren="ki_prompt"' in r.text
    assert "Verknüpft mit 3 Foto(s)" in r.text
    ids = ",".join(str(y.id) for y in aufgabe.teile)
    pdf = c.get(f"/konto/bearbeiten/fotos.pdf?klasse={KLASSE}&fotos={ids}")
    assert pdf.headers["content-type"] == "application/pdf"
    assert len(PdfReader(io.BytesIO(pdf.content)).pages) == 3
    # a name that says what it is (not „heftseite.pdf“ every time), and a
    # button to share it straight into an AI app (13.11.2026)
    x = aufgabe.teile[0]
    assert pdf.headers["content-disposition"].endswith(
        f'filename="heftpilot-{x.original.heft.fach_id}-{x.heftstelle.datum.isoformat()}.pdf"')
    assert "data-teilen" in r.text and "An KI-App teilen" in r.text
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/konto/bearbeiten/fotos.zip?klasse={KLASSE}"
                                         f"&fotos={ids}").content))
    assert z.namelist() == ["teil-1.jpg", "teil-2.jpg", "teil-3.jpg"]
    js = c.get("/konto/kopieren.js")
    assert "clipboard" in js.text and js.headers["content-type"].startswith("text/javascript")
    assert "navigator.share" in js.text
    assert "script-src 'self'" in r.headers["content-security-policy"]


def test_heft_umbenennen_und_scan_verschieben(moderator, app_mit_konto):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("a.jpg", jpg(heftseite(1)))])                    # Englisch, Vokabelheft
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="1")
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE}
    r = c.post("/konto/scans/hefte", data={**daten, "aktion": "umbenennen",
                                           "heft": str(o.heft_id), "name": "Vokabelheft"})
    assert "heißt jetzt „Vokabelheft“" in r.text and "✎ bearbeiten" in r.text
    hochladen_seite = c.get(f"/konto/scans/?klasse={KLASSE}").text
    # the renamed notebook has its card on top (no longer in the choice below)
    assert '<span class="name">Englisch – Vokabelheft</span>' in hochladen_seite
    assert "Alle Hefte im Überblick" in hochladen_seite
    c.post("/konto/scans/hefte", data={**daten, "fach": "englisch", "name": "Schulheft",
                                       "ordnung": "datum"})
    schulheft = s.scalar(select(Heft).where(Heft.name == "Schulheft"))
    r = c.post("/konto/scans/hefte", data={**daten, "aktion": "umbenennen",
                                           "heft": str(schulheft.id), "name": "vokabelheft"})
    assert "hat schon ein Heft" in r.text
    # uploaded into the wrong notebook: moved, the spot is gone
    r = c.post(f"/konto/scans/{o.id}/heft", data={"csrf": c.cookies["hp_csrf"],
                                                  "heft": str(schulheft.id)})
    assert "Jetzt in Englisch – Schulheft" in r.text
    s.refresh(o), s.refresh(x)
    assert o.heft_id == schulheft.id and x.heftstelle_id is None
    assert zuordnen(c, x, datum="2026-09-22").status_code == 303


def test_pdf_seite_loeschen(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("heft.pdf", pdf_aus(heftseite(1), heftseite(5), heftseite(6)))])
    o = _neueste(s)
    alt = archiv / o.pfad
    assert [x.nr for x in seiten_von(s, o)] == [1, 2, 3]
    mitte = seiten_von(s, o)[1]
    bild_mitte = archiv / mitte.pfad
    seite = c.get(f"/konto/scans/{o.id}").text
    assert "Markierte löschen" in seite and "Urheberrecht" in seite
    r = c.post(f"/konto/scans/{o.id}/seite-loeschen",
               data={"csrf": c.cookies["hp_csrf"], "seite": "2", "bestaetigt": "ja"})
    assert "Seite(n) 2 gelöscht" in r.text
    s.expire_all()
    o = s.get(Original, o.id)
    rest = seiten_von(s, o)
    assert [x.nr for x in rest] == [1, 2] and o.seiten == 2
    assert len(PdfReader(archiv / o.pfad).pages) == 2
    assert not alt.exists() and not bild_mitte.exists()             # nothing of it stays
    assert all((archiv / x.pfad).exists() for x in rest)
    # the last pages: only the whole scan
    c.post(f"/konto/scans/{o.id}/seite-loeschen",
           data={"csrf": c.cookies["hp_csrf"], "seite": "1", "bestaetigt": "ja"})
    r = c.post(f"/konto/scans/{o.id}/seite-loeschen",
               data={"csrf": c.cookies["hp_csrf"], "seite": "1", "bestaetigt": "ja"})
    assert r.status_code == 400 and "ganzen Scan löschen" in r.text


def test_mcp_teile(moderator, app_mit_konto):
    from heftpilot_server import mcp_dienst
    from heftpilot_server.models import Person
    s = app_mit_konto
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    hochladen(moderator, [("a.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    a = _neueste(s)
    hochladen(moderator, [("b.jpg", jpg(heftseite(4)))], heft=str(a.heft_id))
    b = _neueste(s)
    mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(a.id), 1, datum="2026-10-13")
    r = mcp_dienst.scan_zuordnen_text(s, pid, KLASSE, str(b.id), 1, datum="2026-10-13", teil=2)
    assert r["teil"] == 2 and "2 Teile" in r["hinweis"]
    info = mcp_dienst.heftstelle_info(s, pid, KLASSE, "mathe", datum="2026-10-13")
    assert [t["scan_id"] for t in info["teile"]] == [str(a.id), str(b.id)]
    (eintrag,) = [x for x in mcp_dienst.scans_liste(s, pid, KLASSE) if x["scan_id"] == str(b.id)]
    assert eintrag["seiten"][0]["im_heft"] == "13.10.2026, Teil 2"


def test_pdf_seiten_in_neues_heft(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("heft.pdf", pdf_aus(heftseite(1), heftseite(5), heftseite(6), heftseite(7)))])
    o = _neueste(s)
    seite = c.get(f"/konto/scans/{o.id}").text
    assert "Markierte verschieben" in seite and "＋ neues Heft in Englisch" in seite
    daten = {"csrf": c.cookies["hp_csrf"], "seite_2": "ja", "seite_3": "ja", "heft": "neu",
             "name": "Arbeitsheft"}
    r = c.post(f"/konto/scans/{o.id}/seiten-verschieben", data=daten)
    assert r.status_code == 400 and "nach Datum oder nach Seitenzahl" in r.text
    r = c.post(f"/konto/scans/{o.id}/seiten-verschieben", data={**daten, "ordnung": "datum"})
    assert "Seite(n) 2, 3 sind jetzt ein eigener Scan in Englisch – Arbeitsheft" in r.text
    s.expire_all()
    o = s.get(Original, o.id)
    neu = s.scalar(select(Original).where(Original.id != o.id))
    assert neu.heft.name == "Arbeitsheft" and neu.heft.ordnung == "datum"
    assert neu.hochgeladen_von == o.hochgeladen_von and neu.zustimmung == o.zustimmung
    assert len(PdfReader(archiv / neu.pfad).pages) == 2 and len(seiten_von(s, neu)) == 2
    assert len(PdfReader(archiv / o.pfad).pages) == 2 and [x.nr for x in seiten_von(s, o)] == [1, 2]
    # all pages: only as a whole scan
    r = c.post(f"/konto/scans/{neu.id}/seiten-verschieben",
               data={"csrf": c.cookies["hp_csrf"], "seite_1": "ja", "seite_2": "ja",
                     "heft": str(o.heft_id)})
    assert r.status_code == 400 and "alle Seiten" in r.text
    # the whole scan into a new notebook
    r = c.post(f"/konto/scans/{neu.id}/heft", data={"csrf": c.cookies["hp_csrf"], "heft": "neu",
                                                    "name": "Hefter", "ordnung": "datum"})
    assert "Jetzt in Englisch – Hefter" in r.text
    # the overview of the notebooks: by subject, new one, delete an empty one
    seite = c.get(f"/konto/scans/hefte?klasse={KLASSE}").text
    assert "＋ Neues Heft anlegen" in seite and "＋ Neues Heft in Englisch" in seite
    assert "Hefter" in seite and "Arbeitsheft" in seite and "leeres Heft löschen" in seite
    leer = s.scalar(select(Heft).where(Heft.name == "Arbeitsheft"))
    r = c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "aktion": "loeschen", "heft": str(leer.id)})
    assert "Englisch – Arbeitsheft: gelöscht" in r.text
    voll = s.scalar(select(Heft).where(Heft.name == "Hefter"))
    r = c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "aktion": "loeschen", "heft": str(voll.id)})
    assert "hat noch Scans" in r.text
    assert "<b>Hefte</b>" in c.get("/konto/").text


def test_alle_seiten_zusammen(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("blatt.pdf", pdf_aus(heftseite(5), heftseite(6), heftseite(7)))],
              heft="neu:mathe")                                    # Mathe: nach Datum
    o = _neueste(s)
    assert "als ein Eintrag vom" in c.get(f"/konto/scans/{o.id}").text
    r = c.post(f"/konto/scans/{o.id}/zuordnen-alle",
               data={"csrf": c.cookies["hp_csrf"], "datum": "2026-10-14"})
    assert "3 Seiten zugeordnet" in r.text and "alle 3 Teile zusammen abschreiben" in r.text
    assert [x.teil for x in seiten_von(s, o)] == [1, 2, 3]
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1")
    assert "Alle 3 Teile als PDF" in r.text and "Im Anhang sind 3 Fotos" in r.text
    # vocabulary book: consecutive pages
    hochladen(c, [("vok.pdf", pdf_aus(heftseite(8), heftseite(9)))])  # Englisch: nach Seite
    v = _neueste(s)
    c.post(f"/konto/scans/{v.id}/zuordnen-alle",
           data={"csrf": c.cookies["hp_csrf"], "ab_seite": "6"})
    assert [x.heftstelle.seite for x in seiten_von(s, v)] == [6, 7]


def test_hefte_fuer_eltern(app_mit_konto, post, archiv):
    from test_scans import anmelden_als
    c = neuer_browser()
    anmelden_als(c, post, MAIL)                                      # parent, not moderator
    hochladen(c, [("a.jpg", jpg(heftseite(1)))])
    seite = c.get(f"/konto/scans/hefte?klasse={KLASSE}").text
    assert "Englisch" in seite and "1 eigener Scan" in seite and "hierher hochladen" in seite
    assert "✎ bearbeiten" not in seite and "Neues Heft" not in seite


def test_heft_seite_zeigt_den_stand(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("a.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    a = _neueste(s)
    hochladen(c, [("b.jpg", jpg(heftseite(4)))], heft=str(a.heft_id))
    (xa,) = seiten_von(s, a)
    zuordnen(c, xa, datum="2026-10-13")
    uebersicht = c.get(f"/konto/scans/hefte?klasse={KLASSE}").text
    assert f"/konto/scans/hefte/{a.heft_id}" in uebersicht and "2 offen" in uebersicht
    seite = c.get(f"/konto/scans/hefte/{a.heft_id}").text
    assert "0 von 1 Stelle abgeschrieben" in seite and "1 Seite noch nicht zugeordnet" in seite
    assert seite.index('zeile stand-zuordnen') < seite.index('zeile stand-abschreiben')
    assert "<b>13.10.2026</b>" in seite


def test_mehrere_seiten_loeschen_und_zurueck_zur_stelle(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("heft.pdf", pdf_aus(heftseite(1), heftseite(5), heftseite(6), heftseite(7)))])
    o = _neueste(s)
    seite = c.get(f"/konto/scans/{o.id}").text
    assert 'class="raster"' in seite and 'action="/konto/scans/' in seite
    assert f'/konto/scans/{o.id}/seite-loeschen#seiten' in seite        # back to the grid
    r = c.post(f"/konto/scans/{o.id}/seite-loeschen",
               data={"csrf": c.cookies["hp_csrf"], "seite_2": "ja", "seite_4": "ja",
                     "bestaetigt": "ja"})
    assert "Seite(n) 2, 4 gelöscht" in r.text
    s.expire_all()
    assert len(PdfReader(archiv / s.get(Original, o.id).pfad).pages) == 2
    (x, _) = seiten_von(s, s.get(Original, o.id))
    r = zuordnen(c, x, seite="1")
    assert r.headers["location"].endswith(f"/konto/scans/{o.id}#seite-1")


def test_nicht_abschreiben(moderator, app_mit_konto, archiv):
    from heftpilot_server import mcp_dienst
    from heftpilot_server.models import Person
    s = app_mit_konto
    c = moderator
    hochladen(c, [("heft.pdf", pdf_aus(heftseite(1), heftseite(5), heftseite(6)))],
              heft="neu:mathe")
    o = _neueste(s)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert [a.stand for a in entwuerfe.arbeitsliste(s, k)] == ["zuordnen"] * 3
    r = c.post(f"/konto/scans/{o.id}/ohne-abschrift",
               data={"csrf": c.cookies["hp_csrf"], "seite_1": "ja", "seite_3": "ja",
                     "grund": "kein_lernstoff"})
    assert "Seite(n) 1, 3: nicht abschreiben – kein Lernstoff" in r.text
    assert [a.stand for a in entwuerfe.arbeitsliste(s, k)] == ["ausgelassen", "zuordnen",
                                                               "ausgelassen"]
    assert entwuerfe.offen_zu_tun(s, k) == 1
    liste = c.get(f"/konto/scans/abschreiben?klasse={KLASSE}").text
    assert "Nicht abzuschreiben" in liste
    heft = c.get(f"/konto/scans/hefte/{o.heft_id}").text
    assert "2 nicht abzuschreiben" in heft and "zeile stand-ausgelassen" in heft
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    (eintrag,) = mcp_dienst.scans_liste(s, pid, KLASSE)
    assert "nicht_abschreiben" in eintrag["seiten"][0] and "nicht_abschreiben" not in \
        eintrag["seiten"][1]
    # taken back
    c.post(f"/konto/scans/{o.id}/ohne-abschrift",
           data={"csrf": c.cookies["hp_csrf"], "seite": "1", "grund": "aufheben"})
    assert entwuerfe.offen_zu_tun(s, k) == 2


def test_ein_eintrag_ueber_seiten_im_arbeitsheft(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("ah.pdf", pdf_aus(heftseite(5), heftseite(6), heftseite(7)))])  # Englisch
    o = _neueste(s)
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "aktion": "umbenennen", "heft": str(o.heft_id),
                                       "name": "Arbeitsheft"})
    c.post(f"/konto/scans/{o.id}/zuordnen-alle",
           data={"csrf": c.cookies["hp_csrf"], "ab_seite": "4", "art": "ein_eintrag"})
    assert [(x.heftstelle.seite, x.teil) for x in seiten_von(s, o)] == [(4, 1), (4, 2), (4, 3)]
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1")
    assert "Alle 3 Teile als PDF" in r.text
    assert "art: eintrag" in r.text and "heftseite: 4" in r.text       # no vocabulary page


def test_im_heft_markierte_zusammen_abschreiben(moderator, app_mit_konto, archiv):
    s = app_mit_konto
    c = moderator
    hochladen(c, [("ah.pdf", pdf_aus(heftseite(5), heftseite(6), heftseite(7)))])  # Englisch
    o = _neueste(s)
    for x, n in zip(seiten_von(s, o), (1, 2, 3)):
        zuordnen(c, x, seite=str(n))                      # each page a spot of its own
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert len(entwuerfe.arbeitsliste(s, k)) == 3
    seite = c.get(f"/konto/scans/hefte/{o.heft_id}").text
    assert "Mehrere Seiten sind ein Eintrag" in seite
    daten = {"csrf": c.cookies["hp_csrf"]}
    daten.update({f"zeile_{x.id}": "ja" for x in seiten_von(s, o)})
    # without the confirmation nothing happens (it sits next to „zuweisen“)
    r = c.post(f"/konto/scans/hefte/{o.heft_id}/zusammen", data=daten)
    assert r.status_code == 400 and "nichts geändert" in r.text
    daten["ein_eintrag"] = "ja"
    r = c.post(f"/konto/scans/hefte/{o.heft_id}/zusammen", data=daten, follow_redirects=False)
    assert r.status_code == 303 and "/konto/bearbeiten/" in r.headers["location"]
    s.expire_all()
    assert [(x.heftstelle.seite, x.teil) for x in seiten_von(s, s.get(Original, o.id))] == \
        [(1, 1), (1, 2), (1, 3)]
    (aufgabe,) = entwuerfe.arbeitsliste(s, k)
    assert len(aufgabe.teile) == 3
    assert "Alle 3 Teile als PDF" in c.get(r.headers["location"]).text
    # nothing ticked: refused, back on the notebook page
    r = c.post(f"/konto/scans/hefte/{o.heft_id}/zusammen",
               data={"csrf": c.cookies["hp_csrf"], "ein_eintrag": "ja"})
    assert r.status_code == 400 and "mindestens zwei" in r.text
