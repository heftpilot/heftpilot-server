"""One card of a draft changed by its id, without the Markdown
(karte_aendern.py, 27.11.2026): in the browser on the draft page and from the
app's trial area; media stay, the id stays, the format check runs."""
import pytest
from sqlalchemy import select

from heftpilot_server import karte_aendern as ka
from heftpilot_server.models import Entwurf

from test_entwuerfe import k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_probe import _app, zugang_an  # noqa: F401
from test_scans import anmelden_als
from test_vorschau import _entwurf

TEXT = """# Titel

## Karten

- F: Erste?
  id: erste
  A: Eins.
- F: Schräg oder senkrecht?
  id: schraeg
  B: medien/bild.jpg "Quelle: Wikimedia Commons, CC0"
  A: Schräg.
      Man sieht Wände.
  X: Senkrecht | Waagrecht

- F: Mehrere?
  id: mehrere
  R: Mund | Magen
  X: Lunge
"""


def test_aendern_behaelt_medien_und_mehrzeilige_antwort():
    karten = ka.karten(TEXT)
    assert karten["schraeg"].antwort == "Schräg.\nMan sieht Wände."
    assert karten["schraeg"].vorne == ['  B: medien/bild.jpg "Quelle: Wikimedia Commons, CC0"']
    neu = ka.aendern(TEXT, "schraeg", frage="Schräg- oder Senkrechtluftbild?",
                     antwort="Ein [Schrägluftbild].\nMan sieht die Wände.",
                     falsch=["Ein Senkrechtluftbild.", ""])
    k2 = ka.karten(neu)["schraeg"]
    assert k2.frage == "Schräg- oder Senkrechtluftbild?" and k2.id == "schraeg"
    assert k2.antwort == "Ein [Schrägluftbild].\nMan sieht die Wände."
    assert k2.falsch == ["Ein Senkrechtluftbild."] and k2.vorne == karten["schraeg"].vorne
    assert "      Man sieht die Wände." in neu                       # continuation indented
    assert ka.karten(neu)["erste"].antwort == "Eins."               # others untouched
    # several right answers stay R:, left-out fields stay as they were
    neu = ka.aendern(TEXT, "mehrere", richtig=["Mund", "Magen", "Dünndarm"])
    assert "  R: Mund | Magen | Dünndarm" in neu and "  X: Lunge" in neu
    # taken out, the others stay
    neu = ka.aendern(TEXT, "erste", loeschen=True)
    assert "erste" not in ka.karten(neu) and set(ka.karten(neu)) == {"schraeg", "mehrere"}
    with pytest.raises(ka.KarteFehler):
        ka.aendern(TEXT, "gibtsnicht", frage="x")
    with pytest.raises(ka.KarteFehler):
        ka.aendern(TEXT, "erste", antwort="  ")


def test_neuer_eintrag_bekommt_ids(app_mit_konto, k, inhalte):
    """A draft of a new entry: every card gets its id when saved, so a
    change later keeps its key (an existing entry keeps cards as they are)."""
    from heftpilot_server import entwuerfe
    from conftest import EINTRAG_MD
    s = app_mit_konto
    e, pruefung = entwuerfe.speichern(s, pid(s), k, inhalte, "geographie/2026-11-27-neu.md",
                                      EINTRAG_MD.replace("2026-10-02", "2026-11-27"))
    s.commit()
    assert all(x.id for x in ka.liste(e.markdown))
    assert any("ohne id: haben eine bekommen" in h for h in pruefung["hinweise"]) or \
        any("ohne id: haben eine bekommen" in h for h in (e.hinweise or []))


def test_im_browser_auf_der_entwurfsseite(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    e = _entwurf(s, k, inhalte)
    erste = ka.liste(e.markdown)[0]
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get(f"/konto/entwuerfe/{e.id}").text
    # the cards here have no id: their key comes from the question, as in the app
    assert not erste.id and len(erste.schluessel) == 64
    assert f'id="karte-{erste.schluessel}"' in seite and "✎ Karte ändern" in seite
    r = c.post(f"/konto/entwuerfe/{e.id}/karte",
               data={"csrf": c.cookies["hp_csrf"], "karte": erste.schluessel,
                     "frage": "Was zeigt ein Luftbild von oben?",
                     "antwort": "Die Erde von [oben].", "falsch": "Den Himmel.\nDas Meer."})
    assert r.status_code == 200 and "Karte geändert" in r.text
    s.refresh(e)
    # changed, it got an id from its old question – it keeps it from now on
    erste = ka.liste(e.markdown)[0]
    assert erste.id == "was-zeigt-ein-luftbild"
    k2 = ka.karten(e.markdown)[erste.id]
    assert (k2.frage, k2.antwort, k2.falsch) == ("Was zeigt ein Luftbild von oben?",
                                                  "Die Erde von [oben].",
                                                  ["Den Himmel.", "Das Meer."])
    assert len(s.scalars(select(Entwurf)).all()) == 1               # the same draft
    # a gap of one letter is a format error: nothing saved
    r = c.post(f"/konto/entwuerfe/{e.id}/karte",
               data={"csrf": c.cookies["hp_csrf"], "karte": erste.id, "frage": "x?",
                     "antwort": "[a]", "falsch": ""})
    assert r.status_code == 400
    s.refresh(e)
    assert ka.karten(e.markdown)[erste.id].antwort == "Die Erde von [oben]."
    r = c.post(f"/konto/entwuerfe/{e.id}/karte",
               data={"csrf": c.cookies["hp_csrf"], "karte": erste.id, "loeschen": "ja"})
    assert "Karte gestrichen" in r.text
    s.refresh(e)
    assert erste.id not in ka.karten(e.markdown)


def test_mehrfachauswahl_aus_der_app_im_paket(zugang_an, k, inhalte):
    """A new wrong answer on a card with R: (several right ones) is in the
    draft, in katalog.json and in the package the app loads next (27.11.2026,
    asked by the app session)."""
    import io
    import zipfile
    from conftest import EINTRAG_MD
    s = zugang_an
    text = EINTRAG_MD.rstrip("\n") + "\n- F: Was gehört zum Skelett?\n  id: skelett\n" \
        "  R: Wirbel | Rippen\n  X: Muskeln\n"
    e = _entwurf(s, k, inhalte, text)
    app = _app(s, k, MAIL)
    basis = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/"
    alt = app.get(basis + "katalog.json").json()
    r = app.post(basis + "karten/skelett",
                 json={"richtig": ["Wirbel", "Rippen"], "falsch": ["Muskeln", "Knochen"]})
    assert r.status_code == 200, r.text
    s.refresh(e)
    assert ka.karten(e.markdown)["skelett"].falsch == ["Muskeln", "Knochen"]
    neu = app.get(basis + "katalog.json").json()
    assert neu["probe"]["karten"]["skelett"]["falsch"] == ["Muskeln", "Knochen"]
    assert neu["probe"]["geaendert"] != alt["probe"]["geaendert"]
    z = app.get(basis + neu["pakete"][0]["datei"])
    with zipfile.ZipFile(io.BytesIO(z.content)) as paket:
        texte = "".join(paket.read(n).decode() for n in paket.namelist() if n.endswith(".json"))
    assert "Knochen" in texte
    # one text instead of a list counts too; unknown fields are named
    r = app.post(basis + "karten/skelett", json={"falsch": "Muskeln\nKnochen\nHaut", "x": 1})
    assert r.status_code == 200 and "x" in " ".join(r.json()["hinweise"])
    s.refresh(e)
    assert ka.karten(e.markdown)["skelett"].falsch == ["Muskeln", "Knochen", "Haut"]


def test_anfuegen_ans_ende_der_karten():
    neu, kid = ka.anfuegen(TEXT, "Was gehört zum Skelett?", richtig=["Wirbel", "Rippen"],
                           falsch="Muskeln".split("|"))
    assert kid and kid not in ("erste", "schraeg", "mehrere")
    k = ka.liste(neu)[-1]
    assert (k.id, k.richtig, k.falsch, k.antwort) == (kid, ["Wirbel", "Rippen"], ["Muskeln"], None)
    assert neu.count("## Karten") == 1 and neu.rstrip().endswith("X: Muskeln")
    # without a section „## Karten“ it is added at the end
    neu, kid = ka.anfuegen("# Titel\n\nText.\n", "Frage?", antwort="Antwort.")
    assert neu.endswith(f"## Karten\n\n- F: Frage?\n  id: {kid}\n  A: Antwort.\n")
    with pytest.raises(ka.KarteFehler):
        ka.anfuegen(TEXT, " ", antwort="x")
    with pytest.raises(ka.KarteFehler):
        ka.anfuegen(TEXT, "Frage ohne Antwort?")


@pytest.mark.parametrize("aenderung", [
    {"antwort": "Schräg.\nX: Senkrecht"},                 # would become wrong answers
    {"antwort": "Schräg.\n- F: Neue Karte?"},             # would become a card
    {"antwort": "Schräg.\nid: anders"},
    {"antwort": "Schräg.\nB: medien/x.jpg"},
    {"falsch": ["Senkrecht | Waagrecht"]},                # | separates the answers
])
def test_zeilen_die_der_parser_anders_liest_abgelehnt(aenderung):
    with pytest.raises(ka.KarteFehler):
        ka.aendern(TEXT, "schraeg", **aenderung)
    with pytest.raises(ka.KarteFehler):
        ka.aendern(TEXT, "mehrere", richtig=["Mund | Magen", "Darm"])
    with pytest.raises(ka.KarteFehler):
        ka.anfuegen(TEXT, "Neu?", antwort="Eins.\nR: a | b")
    # a colon later in the line is fine
    neu = ka.aendern(TEXT, "schraeg", antwort="Schräg.\nWichtig: man sieht Wände.")
    assert ka.karten(neu)["schraeg"].antwort == "Schräg.\nWichtig: man sieht Wände."


def test_video_an_der_karte():
    neu = ka.aendern(TEXT, "erste", video="https://www.youtube.com/watch?v=V5k3aKdhpYk&t=3")
    k = ka.karten(neu)["erste"]
    assert k.vorne == ['  V: youtube:V5k3aKdhpYk "Quelle: YouTube"'] and ka.video(k) == "V5k3aKdhpYk"
    neu = ka.aendern(neu, "erste", video="https://youtu.be/abcdefghijk")
    assert ka.video(ka.karten(neu)["erste"]) == "abcdefghijk"
    assert neu.count("youtube:") == 1                                # replaced, not added
    neu = ka.aendern(neu, "erste", video="")
    assert ka.video(ka.karten(neu)["erste"]) is None
    # the picture of the other card stays when its video changes
    neu = ka.aendern(TEXT, "schraeg", video="V5k3aKdhpYk")
    assert len(ka.karten(neu)["schraeg"].vorne) == 2
    for falsch in ("https://example.com/watch?v=V5k3aKdhpYk", "kein video"):
        with pytest.raises(ka.KarteFehler):
            ka.aendern(TEXT, "erste", video=falsch)
    neu, kid = ka.anfuegen(TEXT, "Mit Video?", antwort="Ja.", video="V5k3aKdhpYk")
    assert ka.video(ka.karten(neu)[kid]) == "V5k3aKdhpYk"


def test_anfuegen_aus_der_app(zugang_an, k, inhalte):
    s = zugang_an
    e = _entwurf(s, k, inhalte)
    app = _app(s, k, MAIL)
    basis = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/"
    anzahl = len(ka.liste(e.markdown))
    r = app.post(basis + "karten", json={"frage": "Was zeigt eine Karte?",
                                         "antwort": "Die Erde von oben, [verkleinert].",
                                         "falsch": "Den Himmel.\nDas Meer."})
    assert r.status_code == 200, r.text
    schluessel = r.json()["schluessel"]
    s.refresh(e)
    karten = ka.liste(e.markdown)
    assert len(karten) == anzahl + 1 and karten[-1].schluessel == schluessel
    assert karten[-1].falsch == ["Den Himmel.", "Das Meer."]
    katalog = app.get(basis + "katalog.json").json()
    assert katalog["probe"]["karten"][schluessel]["frage"] == "Was zeigt eine Karte?"
    assert katalog["probe"]["karten"][schluessel]["video"] is None
    # the video field from the app; the catalogue names it for the form
    r = app.post(basis + f"karten/{schluessel}", json={"video": "https://youtu.be/V5k3aKdhpYk"})
    assert r.status_code == 200 and not any("unbekannt" in h for h in r.json()["hinweise"])
    katalog = app.get(basis + "katalog.json").json()
    assert katalog["probe"]["karten"][schluessel]["video"] == "V5k3aKdhpYk"
    assert app.post(basis + f"karten/{schluessel}",
                    json={"antwort": "Eins.\nX: zwei"}).status_code == 400
    # several right answers without wrong ones: the format check says no
    r = app.post(basis + "karten", json={"frage": "Mehrere?", "richtig": ["a", "b"]})
    assert r.status_code == 400 and "fehler" in r.json()
    assert app.post(basis + "karten", json={"frage": "Ohne Antwort?"}).status_code == 400
    s.refresh(e)
    assert len(ka.liste(e.markdown)) == anzahl + 1


def test_aus_der_app(zugang_an, k, inhalte):
    s = zugang_an
    e = _entwurf(s, k, inhalte)
    zweite = ka.liste(e.markdown)[1]
    app = _app(s, k, MAIL)
    weg = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/karten/{zweite.schluessel}"
    vorher = e.geaendert
    r = app.post(weg, json={"antwort": "Schräg – man sieht die Wände.", "falsch": ["Senkrecht."]})
    assert r.status_code == 200, r.text
    s.refresh(e)
    zweite = ka.liste(e.markdown)[1]
    assert zweite.antwort == "Schräg – man sieht die Wände."
    assert zweite.vorne                                               # the picture stays
    # the new time stamp: the app reloads the draft (SQLite drops the zone)
    assert r.json()["geaendert"][:19] == e.geaendert.isoformat()[:19]
    assert e.geaendert.replace(tzinfo=None) >= vorher.replace(tzinfo=None)
    weg = f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/karten/{zweite.id}"
    assert app.post(weg, json={"antwort": " "}).status_code == 400
    assert app.post(f"/v1/klassen/{k.gruppe.kennung}/entwuerfe/{e.id}/karten/x",
                    json={"frage": "y?"}).status_code == 400
