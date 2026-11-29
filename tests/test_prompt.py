"""Prompt to copy into any AI program (without MCP) and taking the file out
of its answer."""
from sqlalchemy import select

from heftpilot_server import konten, prompt
from heftpilot_server.models import Entwurf

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als

NEU = """---
fach: geographie
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-13
quelle: heft
titel: Titel
---

# Titel
"""


def test_prompt_fuer_neuen_eintrag_und_vorhandene_abschrift():
    p = prompt.prompt(NEU, neu=True)
    assert "Foto der Seite" in p and "## Karten" in p and "id: <kurzer-name>" in p
    assert "Beginne die Datei mit diesem Kopf" in p and "datum: 2026-10-13" in p
    assert "Keine Namen" in p and "offen – bitte im Heft prüfen" in p
    v = prompt.prompt(NEU.replace("art: eintrag", "art: vokabeln").replace(
        "fach: geographie", "fach: englisch") + "\n| a | b |  |\n", neu=False)
    assert "| Englisch | Deutsch | Hinweis |" in v and "Es gibt schon eine Abschrift" in v
    assert "„id:“-Zeilen bleiben unverändert" in v


def test_prompt_sagt_markdown_nicht_yaml():
    """13.11.2026: an AI program, asked for „YAML“, wrote the whole body as
    YAML keys. Both prompts say what the file is and what it is not."""
    for p in (prompt.prompt(NEU, neu=True),
              prompt.sammel_prompt([(NEU, True, "13.10.2026", 1),
                                    (NEU.replace("2026-10-13", "2026-10-14"), True,
                                     "14.10.2026", 1)])):
        assert "KEIN YAML" in p and "„YAML“" in p and "einzigen Codeblock" in p
        assert p.index("KEIN YAML") < p.index("Vor der Ausgabe prüfen")


def test_prompt_mit_lehrvideo(inhalte):
    """Only when asked for: rules for at most two real YouTube videos as V:
    lines; never for vocabulary, never images."""
    ohne, mit = prompt.prompt(NEU, neu=True), prompt.prompt(NEU, neu=True, video=True)
    assert "youtube:" not in ohne
    assert 'V: youtube:<ID> "Quelle: YouTube, <Kanalname>, <Titel des Videos>"' in mit
    assert "ERSTE Karte" in mit and "in der Regel genau ein Video" in mit
    assert "nie als eigene Frage zum Video" in mit
    assert "nie erfinden" in mit and "Keine Bilder" in mit
    # the AI names itself in the header, also over another program's name
    assert "setze dort deinen eigenen Namen ein" in ohne
    alt = prompt.prompt(NEU.replace("titel: Titel", "titel: Titel\nki: Claude") + "\nText.\n",
                        neu=False)
    assert "der Kopf (außer „ki:“" in alt and "auch wenn schon ein anderer dasteht" in alt
    vokabeln = NEU.replace("art: eintrag", "art: vokabeln").replace("fach: geographie",
                                                                   "fach: englisch")
    assert "youtube:" not in prompt.prompt(vokabeln, neu=True, video=True)
    # a V: line as the prompt describes it passes the format check
    import heftpilot_format as fmt
    karte = ("\n## Karten\n\n- F: Was zeigt ein Luftbild?\n  id: luftbild\n"
             '  V: youtube:V5k3aKdhpYk "Quelle: YouTube, Kanal, Titel"\n'
             "  A: Einen Blick von oben auf die Erde.\n")
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-13-video.md"
    datei.write_text(NEU.replace("Titel", "Luftbilder") + karte, encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.datei_lesen(inhalte, datei, b)
    assert not b.fehler, b.fehler


def test_aus_antwort_nimmt_nur_die_datei():
    antwort = ("Gern! Hier ist die Abschrift:\n\n```markdown\n" + NEU.rstrip("\n")
               + "\n```\n\nViel Erfolg beim Lernen!")
    assert prompt.aus_antwort(antwort) == NEU
    assert prompt.aus_antwort("Hier:\n" + NEU) == NEU                 # without a code block
    assert prompt.aus_antwort(NEU) == NEU                              # unchanged
    # source marks Gemini leaves in the text go
    mit_resten = NEU + "\nIst 3999[span_14](start_span)[span_14](end_span).\n"
    assert prompt.aus_antwort(mit_resten) == NEU + "\nIst 3999.\n"


def test_prompt_regeln_aus_dem_mathe_blatt():
    """What an AI got wrong on a worksheet (21.10.2026): wrong answers that
    look different, explanations not marked as addition, remarks about the
    source in the text, tasks of a sheet."""
    p = prompt.prompt(NEU, neu=True)
    assert "in derselben Form wie die" in p and "65008, nicht" in p
    assert "auch wenn sie\n  richtig ist" in p and "keine Bemerkungen über die Abschrift" in p
    assert "durchgestrichene\n  Aufgaben weglassen" in p


def test_falsche_antworten_anders_geschrieben(inhalte):
    """The check notices when the right answer stands out by its look."""
    import heftpilot_format as fmt
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-13-zahlen.md"
    karten = ("\n## Karten\n\n- F: Schreibe als eine Zahl: 6 · 10⁴ + 5 · 10³ + 8\n"
              "  id: potenz-b\n  A: [65008]\n  X: {}\n")
    for falsch, hinweis in (("65 080 | 6508", True), ("65080 | 6508", False)):
        datei.write_text(NEU.replace("Titel", "Zahlen") + karten.format(falsch),
                         encoding="utf-8")
        b = fmt.Bericht(inhalte)
        fmt.datei_lesen(inhalte, datei, b)
        assert not b.fehler, b.fehler
        assert any("am Aussehen zu erkennen" in h for h in b.warnungen) is hinweis, b.warnungen


def test_ki_reste_sind_ein_fehler(inhalte):
    import heftpilot_format as fmt
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-13-reste.md"
    datei.write_text(NEU.replace("Titel", "Zahlen") + "\nIst 3999[span_15](start_span).\n",
                     encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.datei_lesen(inhalte, datei, b)
    assert any("Reste eines KI-Programms" in f for f in b.fehler), b.fehler


def test_editor_zeigt_prompt_und_nimmt_die_antwort(app_mit_konto, inhalte, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad=englisch/vokabeln-s01.md")
    assert "Mit einem anderen KI-Programm abschreiben" in r.text
    assert "Es gibt schon eine Abschrift" in r.text
    # vocabulary: no video checkbox; an entry has both prompts and the checkbox
    assert 'id="mit_video"' not in r.text
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad=geographie/2026-10-02-luftbilder.md")
    assert 'id="mit_video"' in r.text and 'data-kopieren="ki_prompt_video"' in r.text
    assert r.text.count("youtube:&lt;ID&gt;") == 1
    # the row of ways on top: reading, versions; and back from the versions
    oben = r.text.split('<div class="mit-fotos">')[0]
    assert f'href="/konto/lesen/{KLASSE}/geographie/2026-10-02-luftbilder">Lesen</a>' in oben
    assert "Versionen (1)" in oben
    v = c.get(f"/konto/versionen/?klasse={KLASSE}&pfad=geographie/2026-10-02-luftbilder.md")
    assert '<nav class="wege">' in v.text and ">Bearbeiten</a>" in v.text
    text = NEU.replace("titel: Titel", "titel: Test").replace("# Titel", "# Test")
    antwort = "Klar, hier:\n```\n" + text + "```\nFertig."
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": "geographie/2026-10-13-test.md",
                                           "markdown": antwort, "aktion": "speichern"},
               follow_redirects=False)
    assert r.status_code == 303, r.text
    e = s.scalars(select(Entwurf)).one()
    assert e.markdown.startswith("---\nfach: geographie") and "Fertig." not in e.markdown
