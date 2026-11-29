"""Step 1 „Daten richtig“ (entwurf-themen.md, points 1–6): file names from
notebook and spot, parts move back, `heft:` follows the scans, gone scans
are left out, notebook names without the number, hints after moving."""
import re

from sqlalchemy import select

from heftpilot_server import entwuerfe, mcp_dienst, seiten
from heftpilot_server.models import Entwurf, Heft, Klasse, Original, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, pdf_aus, seiten_von, zuordnen  # noqa: F401


def _neueste(s):
    return s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))


def _textfeld(html):
    return (html.split('name="markdown"', 1)[1].split(">", 1)[1].split("</textarea>")[0]
            .replace("&#39;", "'").replace("&quot;", '"').replace("&amp;", "&"))


def _pfad(html):
    return re.search(r'name="pfad" value="([^"]+)"', html).group(1)


def test_dateinamen_aus_heft_und_stelle(moderator, app_mit_konto, inhalte):
    s, c = app_mit_konto, moderator
    # workbook by page number: name from notebook and page
    hochladen(c, [("a.pdf", pdf_aus(heftseite(5), heftseite(6)))])          # Englisch
    o = _neueste(s)
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "aktion": "umbenennen", "heft": str(o.heft_id),
                                       "name": "Arbeitsheft"})
    x4, x5 = seiten_von(s, o)
    zuordnen(c, x4, seite="4")
    zuordnen(c, x5, seite="5")
    r4 = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1").text
    r5 = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=2").text
    assert _pfad(r4) == "englisch/arbeitsheft-s04.md"
    assert _pfad(r5) == "englisch/arbeitsheft-s05.md"
    # by date: date + title after „Prüfen“
    hochladen(c, [("m.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    m = _neueste(s)
    (xm,) = seiten_von(s, m)
    zuordnen(c, xm, datum="2026-10-13")
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={m.id}&seite=1").text
    assert _pfad(r) == "mathe/2026-10-13-thema.md"
    text = _textfeld(r).replace("titel: Titel", "titel: Römische Zahlzeichen")
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": "mathe/2026-10-13-thema.md", "neu": "ja",
                                           "markdown": text, "scans": str(m.id),
                                           "aktion": "pruefen"})
    assert _pfad(r.text) == "mathe/2026-10-13-roemische-zahlzeichen.md"
    # a new file never takes the name of an entry that exists
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    vorhanden = s.scalar(select(entwuerfe.Dokument).where(
        entwuerfe.Dokument.klasse_id == k.id)).schluessel + ".md"
    assert entwuerfe.neuer_pfad(s, k, vorhanden) == vorhanden.removesuffix(".md") + "-2.md"


def test_teile_ruecken_nach(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    hochladen(c, [("a.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    a = _neueste(s)
    hochladen(c, [("b.jpg", jpg(heftseite(4)))], heft=str(a.heft_id))
    b = _neueste(s)
    (xa,), (xb,) = seiten_von(s, a), seiten_von(s, b)
    zuordnen(c, xa, datum="2026-10-13", teil="1")
    zuordnen(c, xb, datum="2026-10-13", teil="2")
    # B to part 1: A moves back instead of disappearing behind it
    zuordnen(c, xb, datum="2026-10-13", teil="1")
    s.refresh(xa), s.refresh(xb)
    assert (xb.teil, xa.teil) == (1, 2)
    assert [y.id for y in seiten.teile(s, xa.heftstelle)] == [xb.id, xa.id]
    # explicitly the same page photographed again: replaces part 1
    hochladen(c, [("b2.jpg", jpg(heftseite(5)))], heft=str(a.heft_id))
    (xb2,) = seiten_von(s, _neueste(s))
    zuordnen(c, xb2, datum="2026-10-13", teil="stand:1")
    s.refresh(xa)
    assert xb2.teil == 1 and xa.teil == 2
    assert [y.id for y in seiten.teile(s, xa.heftstelle)] == [xb2.id, xa.id]
    assert "neues Foto von Teil 1 (ersetzt es)" in c.get(f"/konto/scans/{a.id}").text


def test_heft_im_kopf_und_vergleich_je_heft(moderator, app_mit_konto, inhalte):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    # two notebooks by date in one subject
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "mathe", "name": "Schulheft", "ordnung": "datum"})
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "mathe", "name": "Hefter", "ordnung": "datum"})
    hefter = s.scalar(select(Heft).where(Heft.name == "Hefter"))
    assert hefter.nummer == 2
    hochladen(c, [("h.jpg", jpg(heftseite(6)))], heft=str(hefter.id))
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, datum="2026-10-02")
    text = ("---\nfach: mathe\nart: eintrag\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5c\n"
            "datum: 2026-10-02\nquelle: heft\ntitel: Brüche\n---\n\n# Brüche\n\nText.\n")
    e, _ = entwuerfe.speichern(s, pid, k, inhalte, "mathe/2026-10-02-brueche.md", text,
                               [str(o.id)])
    assert "heft: 2" in e.markdown and "Heft im Kopf auf 2 gesetzt" in " ".join(e.hinweise)
    # an entry of notebook 1 on the same date is not the transcription of the binder
    st = x.heftstelle
    d1 = entwuerfe.Dokument(klasse_id=k.id, fach_id="mathe", schluessel="mathe/x", titel="X",
                            art="eintrag", datum=st.datum, heft=1, rumpf_markdown="",
                            inhalt_sha256="0" * 64, version=1)
    s.add(d1)
    s.flush()
    assert seiten.abschrift(s, hefter, st) is None


def test_mcp_heftname_ohne_nummer(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "englisch", "name": "Schulheft 1",
                                       "ordnung": "datum"})
    h = s.scalar(select(Heft).where(Heft.name == "Schulheft 1"))
    hochladen(c, [("a.jpg", jpg(heftseite(1)))], heft=str(h.id))
    (eintrag,) = mcp_dienst.scans_liste(s, pid, KLASSE)
    assert eintrag["heft"] == "Englisch – Schulheft 1" and eintrag["heft_nr"] == h.nummer


def test_verschieben_nennt_abschriften_und_raeumt_auf(moderator, app_mit_konto, inhalte):
    s, c = app_mit_konto, moderator
    hochladen(c, [("v.jpg", jpg(heftseite(1)))])                    # Englisch, Vokabelheft
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="1")                                        # S. 1 has a transcription
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert seiten.abschrift(s, o.heft, x.heftstelle) is not None
    alt_heft = o.heft_id
    r = c.post(f"/konto/scans/{o.id}/heft", data={"csrf": c.cookies["hp_csrf"], "heft": "neu",
                                                  "name": "Schulheft", "ordnung": "datum"})
    assert "Kopf anpassen" in r.text and "/konto/bearbeiten/?klasse=" in r.text
    from heftpilot_server.models import Heftstelle
    assert not s.scalars(select(Heftstelle).where(Heftstelle.heft_id == alt_heft)).all()
    assert k is not None and not s.scalars(select(Entwurf)).all()


def test_pruefung_titel_und_luecken(app_mit_konto, inhalte):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    text = ("---\nfach: englisch\nart: eintrag\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5c\n"
            "datum: 2026-10-01\nquelle: heft\ntitel: Titel\n---\n\n# Pronomen\n\n"
            "## Karten\n\n- F: Was heißt „sie“ (Mehrzahl)?\n  id: pronomen-they\n"
            "  A: [pronomen-they]\n  X: she | we\n\n- F: Kurzform von „I am“?\n"
            "  id: kurz-i-am\n  A: [im-kurz]\n  X: Im | I'am\n")
    p = entwuerfe.pruefen(s, k, inhalte, "englisch/2026-10-01-pronomen.md", text)
    fehler = " ".join(p["fehler"])
    assert "nicht „Titel“" in fehler and "Lücke [pronomen-they] ist eine Karten-id" in fehler
    assert any("[im-kurz] sieht aus wie eine id" in h for h in p["hinweise"])


def test_aus_der_app_nehmen_und_zurueck(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    d = s.scalar(select(entwuerfe.Dokument).where(entwuerfe.Dokument.klasse_id == k.id))
    pfad = d.schluessel + ".md"
    seite = c.get(f"/konto/versionen/?klasse={KLASSE}&pfad={pfad}").text
    assert "Löschen (aus der App nehmen)" in seite
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "pfad": pfad}
    r = c.post("/konto/versionen/sichtbar", data={**daten, "aktion": "aus"})
    assert "Häkchen" in r.text and d.status == "freigegeben"
    r = c.post("/konto/versionen/sichtbar", data={**daten, "aktion": "aus", "bestaetigt": "ja"})
    s.refresh(d)
    assert d.status == "gesperrt" and "aus der App genommen" in r.text
    assert "Wieder in die App" in r.text
    assert "Papierkorb" in c.get("/konto/entwuerfe/").text
    assert d.titel in c.get(f"/konto/entwuerfe/papierkorb?klasse={KLASSE}").text
    r = c.post("/konto/versionen/sichtbar", data={**daten, "aktion": "ein"})
    s.refresh(d)
    assert d.status == "freigegeben" and "wieder in der App" in r.text


def test_kurze_luecken_im_editor_repariert(moderator, app_mit_konto):
    from heftpilot_server import prompt
    text, kurz = prompt.kurze_luecken_loesen("A: [5]\nA: [fünf]\nA: [I] und [iv]\n")
    assert text == "A: 5\nA: [fünf]\nA: I und [iv]\n" and kurz == ["[5]", "[I]"]
    assert "WICHTIG" in prompt.prompt("---\nfach: mathe\nart: eintrag\n---\n", True)
    c = moderator
    md = ("---\nfach: mathe\nart: eintrag\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5c\n"
          "datum: 2026-10-13\nquelle: heft\ntitel: Römische Zahlen\n---\n\n# Römische Zahlen\n\n"
          "## Karten\n\n- F: Welche Zahl ist V?\n  id: v-zahl\n  A: [5]\n  X: 10 | 50\n")
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": "mathe/2026-10-13-roemisch.md",
                                           "markdown": md, "aktion": "pruefen"})
    assert "Lücke [5] zu kurz" in r.text and "Keine Fehler" in r.text
