"""Step 6 of entwurf-themen.md: the editor shows the photos of the spot next
to the text (also for an entry and a draft), the draft page only the photos
of its spot (the other pages folded), and what comes next in the notebook."""
from sqlalchemy import select

from heftpilot_server import entwuerfe
from heftpilot_server.models import Entwurf, Klasse, Original

from test_daten_richtig import _pfad, _textfeld
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, moderator, pdf_aus, seiten_von, zuordnen  # noqa: F401


def _neueste(s):
    return s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))


def test_fotos_im_editor_und_auf_der_freigabeseite(moderator, app_mit_konto, tmp_path):
    s, c = app_mit_konto, moderator
    hochladen(c, [("a.pdf", pdf_aus(heftseite(4), heftseite(5), heftseite(6)))])
    o = _neueste(s)
    x4, x5, x6 = seiten_von(s, o)
    zuordnen(c, x4, seite="4")
    zuordnen(c, x5, seite="5")
    # the editor of a spot: its photo next to the text
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1").text
    assert 'class="fotos-spalte"' in r and f"/konto/scans/seite/{x4.id}/bild" in r
    assert f"/konto/scans/seite/{x5.id}/bild" not in r
    text = (_textfeld(r).replace("titel: Titel", "titel: Seite vier")
            .replace("# Titel", "# Seite vier"))
    r = c.post("/konto/bearbeiten/", data={
        "csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "pfad": _pfad(r), "neu": "ja",
        "markdown": text, "scans": str(o.id), "fotos": str(x4.id), "aktion": "speichern"},
        follow_redirects=False)
    assert r.status_code == 303, r.text
    e = s.scalar(select(Entwurf))
    # the draft page: the photo of S. 4, the other pages of the PDF folded
    seite = c.get(f"/konto/entwuerfe/{e.id}").text
    oben, unten = seite.split("Weitere Seiten derselben Fotos")
    assert f"seite/{x4.id}/bild" in oben and f"seite/{x5.id}/bild" not in oben
    assert f"seite/{x5.id}/bild" in unten and f"seite/{x6.id}/bild" in unten
    # what comes next: S. 5, then back to the notebook
    assert "weiter: S. 5 abschreiben" in seite and "zurück zum Heft" in seite
    assert f"scan={o.id}&amp;seite=2" in seite
    assert "1 Seite zuzuordnen" in seite and "1 wartet auf Freigabe" in seite
    # the draft page leads back to the editor (button at the top), the photo again
    oben = seite.split('<button type="submit">Freigeben')[0]
    assert f'href="/konto/bearbeiten/?klasse={KLASSE}&amp;entwurf={e.id}">Bearbeiten</a>' in oben
    assert 'href="#fotos">Foto der Heftseite</a>' in oben and 'id="fotos"' in seite
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&entwurf={e.id}").text
    assert f"/konto/scans/seite/{x4.id}/bild" in r and f"seite/{x5.id}/bild" not in r
    assert 'href="/konto/hilfe"' in r
    # the help folded in the editor, not only behind a link that leaves the
    # form; a photo opens big over the page (27.11.2026)
    assert '<details class="mehr" id="hilfe">' in r and 'id="hilfe-karten"' in r
    assert "bild-gross" in c.get("/konto/klappen.js").text
    assert entwuerfe.fotos_des_entwurfs(s, e) == ([x4], [x5, x6])
    # approved: the editor of the entry shows its photo
    k = s.get(Klasse, e.klasse_id)
    k.quelle = "db"
    s.commit()
    entwuerfe.freigeben(s, e.erstellt_von, e, tmp_path)
    s.commit()
    d = entwuerfe.dokument_zu(s, k, e.pfad)
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad={e.pfad}").text
    assert f"/konto/scans/seite/{x4.id}/bild" in r and f"seite/{x5.id}/bild" not in r
    assert entwuerfe.fotos_des_eintrags(s, k, d) == [x4]
    stand = {a.seite.id: a.stand for a in entwuerfe.arbeitsliste(s, k)}
    assert stand[x4.id] == "erledigt"
    # the entry deleted for good: the photo is to transcribe again, even
    # though the approved draft still names its scan
    entwuerfe.sichtbarkeit(s, e.erstellt_von, d, False)
    entwuerfe.endgueltig_loeschen(s, e.erstellt_von, d)
    s.commit()
    stand = {a.seite.id: a.stand for a in entwuerfe.arbeitsliste(s, k)}
    assert stand[x4.id] == "abschreiben"


def test_hilfe_zum_aufbau(app_mit_konto):
    seite = neuer_browser().get("/konto/hilfe")         # also without signing in
    assert seite.status_code == 200
    for wort in ("themanummer", "Karteikarten", "Auswahl", "Lücke", "Schreiben", "X:"):
        assert wort in seite.text
