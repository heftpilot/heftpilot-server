"""Step 7 of entwurf-themen.md: MCP catches up with the browser (state per
page in `scans`, `nicht_abschreiben`, `zusammenfassen`, a hint when the spot
has an entry) and `dopplungen` – MCP tool and page „Dopplungen“."""
import uuid

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select

from heftpilot_server import dopplungen, entwuerfe, mcp_dienst
from heftpilot_server.models import Dokument, Karte, Klasse, Original, Person, Vokabel

from test_daten_richtig import _pfad, _textfeld
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, pdf_aus, seiten_von, zuordnen  # noqa: F401


def _neueste(s):
    return s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))


def _pid(s):
    return s.scalar(select(Person).where(Person.email == MAIL)).id


def test_mcp_stand_nicht_abschreiben_zusammenfassen(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    hochladen(c, [("a.pdf", pdf_aus(heftseite(4), heftseite(5), heftseite(6)))])
    o = _neueste(s)
    x1, x2, x3 = seiten_von(s, o)
    zuordnen(c, x1, seite="4")
    pid = _pid(s)
    eintrag = next(e for e in mcp_dienst.scans_liste(s, pid, KLASSE) if e["scan_id"] == str(o.id))
    assert [x["stand"] for x in eintrag["seiten"]] == ["abschreiben", "zuordnen", "zuordnen"]
    # nothing to transcribe on page 3; marking back works too
    r = mcp_dienst.nicht_abschreiben_text(s, pid, KLASSE, [{"scan_id": str(o.id), "seite": 3}],
                                          "kein_lernstoff")
    assert "erledigt" in r["hinweis"]
    s.refresh(x3)
    assert x3.ohne_abschrift == "kein_lernstoff"
    with pytest.raises(ToolError, match="grund"):
        mcp_dienst.nicht_abschreiben_text(s, pid, KLASSE, [{"scan_id": str(o.id), "seite": 3}],
                                          "weil")
    # pages 1 and 2 are one entry
    r = mcp_dienst.zusammenfassen_text(s, pid, KLASSE, [{"scan_id": str(o.id), "seite": 1},
                                                        {"scan_id": str(o.id), "seite": 2}])
    assert r["im_heft"] == "S. 4" and [t["teil"] for t in r["teile"]] == [1, 2]
    eintrag = next(e for e in mcp_dienst.scans_liste(s, pid, KLASSE) if e["scan_id"] == str(o.id))
    assert [x["stand"] for x in eintrag["seiten"]] == ["abschreiben", "abschreiben",
                                                      "ausgelassen"]
    # nur_offen: once all is done the scan drops out
    mcp_dienst.nicht_abschreiben_text(s, pid, KLASSE, [{"scan_id": str(o.id), "seite": 1},
                                                       {"scan_id": str(o.id), "seite": 2}],
                                      "uebung")
    assert str(o.id) not in {e["scan_id"] for e in
                             mcp_dienst.scans_liste(s, pid, KLASSE, nur_offen=True)}


def test_pruefen_meldet_vorhandenen_eintrag(moderator, app_mit_konto, tmp_path):
    s, c = app_mit_konto, moderator
    hochladen(c, [("a.jpg", jpg(heftseite(4)))])
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="4")
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1").text
    text = _textfeld(r).replace("Titel", "Seite vier")
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"
    s.commit()
    e, _ = entwuerfe.speichern(s, _pid(s), k, tmp_path, _pfad(r), text, [str(o.id)])
    entwuerfe.freigeben(s, _pid(s), e, tmp_path)
    s.commit()
    # a second file for the same spot: the hint names the entry
    ergebnis = mcp_dienst.pruefen_text(s, _pid(s), tmp_path, KLASSE, "englisch/zweite.md", text)
    assert any(f"schon den Eintrag {e.pfad}" in h for h in ergebnis["hinweise"])
    # the entry itself: no hint
    ergebnis = mcp_dienst.pruefen_text(s, _pid(s), tmp_path, KLASSE, e.pfad, text)
    assert not any("schon den Eintrag" in h for h in ergebnis["hinweise"])


def _dok(titel, fach="englisch", **kw):
    d = Dokument(id=uuid.uuid4(), fach_id=fach, schluessel=f"{fach}/{titel.lower()}",
                 titel=titel, rumpf_markdown=kw.pop("text", ""), **kw)
    return d


def test_dopplungen_in_inhalten():
    seite = _dok("Seite4", heftseite=4)
    seite.vokabeln = [Vokabel(fremd=w, deutsch=d) for w, d in
                      (("dog", "Hund"), ("cat", "Katze"), ("room", "Zimmer"))]
    blatt = _dok("Unit1", quelle_art="arbeitsblatt")
    blatt.vokabeln = [Vokabel(fremd=w, deutsch=d) for w, d in
                      (("Dog", "Hund"), ("cat", "Katze"), ("room", "Zimmer"), ("bed", "Bett"))]
    (v,) = dopplungen.vokabeln_doppelt([seite, blatt])
    assert v.titel == "3 gleiche Vokabeln" and "dog = hund" in v.begruendung
    assert "Unit1" in v.vorschlag and "Arbeitsblatt" in v.vorschlag

    a = _dok("Runden", fach="mathe", text="Beim Runden schaut man auf die nächste Ziffer.")
    a.karten = [Karte(frage="Was ist Runden?", antwort="x", typ="frage")]
    b = _dok("Zahlen", fach="mathe")
    b.karten = [Karte(frage="was ist  runden?", antwort="y", typ="frage")]
    (k,) = dopplungen.karten_doppelt([a, b])
    assert k.art == "karte" and len(k.eintraege) == 2

    text = ("Personalpronomen stehen für Personen oder Dinge. Das Verb heißt immer "
            "anders nach Person: kurze Formen gelten beim Sprechen, lange beim Schreiben.")
    g1 = _dok("Grammatik", text=text)
    g2 = _dok("Pronomen", text=text + " Ergänzung zur Verneinung.")
    (e,) = dopplungen.eintraege_aehnlich([g1, g2, a], set())
    assert e.art == "eintrag" and "%" in e.begruendung


def test_gleiche_fotos_ueber_hefte_und_seite(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    hochladen(c, [("a.jpg", jpg(heftseite(7), quality=90))])
    hochladen(c, [("b.jpg", jpg(heftseite(7), quality=70))], heft="neu:mathe")
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    funde = [x for x in dopplungen.finden(s, k) if x.art == "scan"]
    assert len(funde) == 1 and "verschiedenen Heften" in funde[0].begruendung
    r = mcp_dienst.dopplungen_liste(s, _pid(s), KLASSE)
    assert r["dopplungen"][0]["art"] == "scan" and len(r["dopplungen"][0]["fotos"]) == 2
    seite = c.get(f"/konto/scans/dopplungen?klasse={KLASSE}")
    assert seite.status_code == 200 and "2 gleiche Fotos" in seite.text
    assert "Dopplungen" in c.get(f"/konto/scans/hefte?klasse={KLASSE}").text
