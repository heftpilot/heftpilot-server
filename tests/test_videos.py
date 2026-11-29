"""Explanation videos per class (videos.py, plan-fachkanaele 21.10.2026):
channels per subject in order, the list that grows with approvals, hints in
the check, what YouTube says (oEmbed, faked here), MCP, page, prompt."""
import pytest
from sqlalchemy import select

import heftpilot_format as fmt
from heftpilot_server import entwuerfe, mcp_dienst, prompt, videos
from heftpilot_server.models import Klasse, Video, YoutubeInfo

from test_entwuerfe import k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als

EINTRAG = """---
fach: mathe
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-06
quelle: heft
titel: Runden
---

# Runden

Text.

## Karten

- F: Wann rundet man?
  id: runden-wann
  V: youtube:{vid} "Quelle: YouTube, {quelle}"
  A: Für einen [ungefähren] Wert.
- F: Runde 3456 auf Hunderter.
  id: runden-3456
  A: [3500]
"""

YOUTUBE = {"q8Euh7L2aKY": ("ok", "Große Zahlen RUNDEN – auf Hunderter, Tausender", "MathemaTrick"),
           "4Yoku3fJT2k": ("ok", "Römische Zahlen - ganz einfach erklärt | Lehrerschmidt",
                           "Lehrerschmidt"),
           "AAAAAAAAAAA": ("fehlt", None, None), "BBBBBBBBBBB": ("gesperrt", None, None)}


@pytest.fixture
def youtube(monkeypatch):
    gefragt = []

    def abrufen(vid):
        gefragt.append(vid)
        return YOUTUBE.get(vid)
    monkeypatch.setattr(videos, "_abrufen", abrufen)
    return gefragt


def eintrag(vid="q8Euh7L2aKY", quelle="MathemaTrick, Große Zahlen RUNDEN – auf Hunderter"):
    return EINTRAG.format(vid=vid, quelle=quelle)


def test_kanaele_in_rangfolge(app_mit_konto, k):
    s = app_mit_konto
    assert videos.kanaele_setzen(s, k, "mathe", [" Lehrerschmidt ", "", "lehrerschmidt",
                                                 "MathemaTrick"]) == ["Lehrerschmidt",
                                                                      "MathemaTrick"]
    assert videos.kanaele(s, k, "mathe") == ["Lehrerschmidt", "MathemaTrick"]
    videos.kanaele_setzen(s, k, "mathe", ["MathemaTrick", "Lehrerschmidt"])
    assert videos.alle_kanaele(s, k) == {"mathe": ["MathemaTrick", "Lehrerschmidt"]}
    with pytest.raises(videos.VideoFehler, match="Höchstens"):
        videos.kanaele_setzen(s, k, "mathe", list("abcdef"))
    with pytest.raises(videos.VideoFehler, match="gibt es nicht"):
        videos.kanaele_setzen(s, k, "zauberei", ["x"])
    assert videos.kanaele_setzen(s, k, "mathe", []) == [] and not videos.kanaele(s, k, "mathe")


def test_hinweise_in_der_pruefung(app_mit_konto, k, inhalte, youtube):
    s = app_mit_konto
    videos.kanaele_setzen(s, k, "mathe", ["Lehrerschmidt"])
    h = entwuerfe.pruefen(s, k, inhalte, "mathe/2026-10-06-runden.md", eintrag())["hinweise"]
    text = " ".join(h)
    # another channel than the class set, new for the class; title fits
    assert "ist von „MathemaTrick“ – festgelegt für Mathe: Lehrerschmidt" in text
    assert "ist neu für die Klasse" in text and "Titel laut YouTube" not in text
    # invented title, wrong channel name, missing and blocked videos
    h = " ".join(videos.hinweise(s, k, eintrag("4Yoku3fJT2k", "Lehrerschmidt, Roman numerals")))
    assert "Titel laut YouTube „Römische Zahlen - ganz einfach erklärt | Lehrerschmidt“" in h
    assert "festgelegt" not in h
    h = " ".join(videos.hinweise(s, k, eintrag("4Yoku3fJT2k", "Lehrer Schmitt, Römische Zahlen")))
    assert "Kanal laut YouTube „Lehrerschmidt“" in h
    assert "gibt es auf YouTube nicht" in " ".join(videos.hinweise(s, k, eintrag("AAAAAAAAAAA")))
    assert "nicht einbetten" in " ".join(videos.hinweise(s, k, eintrag("BBBBBBBBBBB")))
    # asked once per video (kept in youtube_info)
    assert youtube.count("4Yoku3fJT2k") == 1
    assert s.get(YoutubeInfo, "4Yoku3fJT2k").kanal == "Lehrerschmidt"


def test_youtube_nicht_erreichbar_nur_hinweis(app_mit_konto, k):
    # conftest: oEmbed unreachable
    h = videos.hinweise(app_mit_konto, k, eintrag())
    assert any("nicht erreichbar" in x for x in h) and any("neu für die Klasse" in x for x in h)


def test_freigabe_nimmt_das_video_in_die_liste(app_mit_konto, k, inhalte, youtube):
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "mathe/2026-10-06-runden.md", eintrag())
    entwuerfe.freigeben(s, pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    s.commit()
    v = s.scalars(select(Video)).one()
    assert (v.youtube_id, v.kanal, v.thema, v.fach_id, v.jahrgang, v.geprueft_von) == (
        "q8Euh7L2aKY", "MathemaTrick", "Runden", "mathe", 5, pid(s))
    assert v.titel == "Große Zahlen RUNDEN – auf Hunderter, Tausender"     # as on YouTube
    # now known: no hint „neu“ any more
    assert not any("neu für" in x for x in videos.hinweise(s, k, eintrag()))
    # it hangs at the lasting class: the next school year has it too
    k6 = Klasse(schuljahr="2027/28", jahrgang=6, name="6c", ordner="gap-2027-28-6c",
                gruppe_id=k.gruppe_id, schule_id=k.schule_id)
    s.add(k6)
    s.flush()
    assert [x.youtube_id for x in videos.liste(s, k6, "mathe", "runden")] == ["q8Euh7L2aKY"]
    assert videos.liste(s, k6, "mathe", "brüche") == []
    # taken in once for entries approved before the list (CLI) – also the
    # video of the geography entry from the import
    s.delete(v)
    s.flush()
    assert {x.youtube_id for x in videos.uebernehmen(s, k)} == {"q8Euh7L2aKY", "V5k3aKdhpYk"}
    assert videos.uebernehmen(s, k) == []


def test_mcp_und_prompt(app_mit_konto, k):
    s = app_mit_konto
    p = pid(s)
    erg = mcp_dienst.videokanaele_setzen_text(s, p, KLASSE, "mathe", ["Lehrerschmidt"],
                                              trockenlauf=True)
    assert erg == {"fach": "mathe", "vorher": [], "kanaele": ["Lehrerschmidt"],
                   "gespeichert": False}
    assert videos.kanaele(s, k, "mathe") == []
    mcp_dienst.videokanaele_setzen_text(s, p, KLASSE, "mathe",
                                        ["Lehrerschmidt", "MathemaTrick"])
    videos.aufnehmen(s, k, "mathe", eintrag(), "Runden", p, abfragen=False)
    s.commit()
    erg = mcp_dienst.videos_text(s, p, KLASSE, "mathe", "Runden")
    assert erg["kanaele"] == ["Lehrerschmidt", "MathemaTrick"]
    assert erg["videos"][0]["zeile"] == ('V: youtube:q8Euh7L2aKY "Quelle: YouTube, '
                                         'MathemaTrick, Große Zahlen RUNDEN – auf Hunderter"')
    mathe = next(f for f in mcp_dienst.klassen_liste(s, p)[0]["faecher"] if f["fach"] == "mathe")
    assert mathe["videokanaele"] == ["Lehrerschmidt", "MathemaTrick"]
    # the prompt of the editor names channels and the fitting videos
    liste = videos.fuer_prompt(s, k, "mathe", "Runden")
    assert "Lehrerschmidt; MathemaTrick" in liste and "youtube:q8Euh7L2aKY" in liste
    text = prompt.prompt(eintrag(), neu=False, video=True, videoliste=liste)
    assert "(Thema: Runden)" in text
    assert videos.fuer_prompt(s, k, "englisch", "Unit 1") == ""


def test_seite_kanaele_und_liste(app_mit_konto, k, post):
    s = app_mit_konto
    videos.aufnehmen(s, k, "mathe", eintrag(), "Runden", pid(s), abfragen=False)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert f'href="/konto/videos/?klasse={KLASSE}">Videos und Medien</a>' in \
        c.get(f"/konto/scans/hefte?klasse={KLASSE}").text
    r = c.get(f"/konto/videos/?klasse={KLASSE}")
    assert r.status_code == 200 and "Große Zahlen RUNDEN" in r.text
    r = c.post("/konto/videos/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "mathe",
                                       "kanaele": "Lehrerschmidt\r\nMathemaTrick\r\n"})
    assert "Kanäle für Mathe: Lehrerschmidt, MathemaTrick." in r.text
    assert videos.kanaele(s, k, "mathe") == ["Lehrerschmidt", "MathemaTrick"]
    r = c.post("/konto/videos/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "video": "q8Euh7L2aKY", "aktion": "entfernen"})
    assert "nicht mehr in der Liste" in r.text and not videos.liste(s, k)


def test_format_video_an_der_ersten_karte_und_nur_einmal(inhalte):
    datei = inhalte / "2026-27" / "5" / "5c" / "mathe" / "2026-10-06-runden.md"
    datei.parent.mkdir(parents=True, exist_ok=True)
    v = '  V: youtube:q8Euh7L2aKY "Quelle: YouTube, MathemaTrick, Runden"\n'
    text = eintrag(quelle="MathemaTrick, Runden").replace(v, "").replace("  A: [3500]\n", v + "  A: [3500]\n")
    datei.write_text(text + "- F: Noch eine?\n  id: noch\n" + v + "  A: Ja.\n",
                     encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.datei_lesen(inhalte, datei, b)
    assert not b.fehler, b.fehler
    w = " ".join(b.warnungen)
    assert "Video nicht an der ersten Karte" in w and "steht auf mehreren Karten" in w
    # an own video on the first card counts (23.10.2026): no hint for the
    # YouTube video further down
    (datei.parent / "medien").mkdir(exist_ok=True)
    (datei.parent / "medien" / "lampe.mp4").write_bytes(b"\0" * 100)
    eigenes = '  V: medien/lampe.mp4 "Quelle: selbst gefilmt"\n'
    erste = text.index("  A: ")
    datei.write_text(text[:erste] + eigenes + text[erste:], encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.datei_lesen(inhalte, datei, b)
    assert not b.fehler, b.fehler
    assert "Video nicht an der ersten Karte" not in " ".join(b.warnungen)
