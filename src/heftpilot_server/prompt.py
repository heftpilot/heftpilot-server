"""A prompt to copy into any AI program – for moderators without MCP
(konzept-plattform.md 17.5).

The moderator copies the prompt from the editor into an AI program that
reads photos (also the free ChatGPT or Gemini), attaches the same photo of
the notebook page, and pastes the answer back into the editor. The prompt
carries the rules and the format in short, the finished header of the spot
and, if there is one, the transcription so far; `aus_antwort` takes the file
out of the answer (AI programs like to add a sentence and a code block).
"""
import re

import heftpilot_format as fmt

WICHTIG = """WICHTIG – sonst lehnt Heftpilot die Datei ab: Jede Lücke in [ ] hat
mindestens ZWEI Zeichen. [5], [I], [a] sind Fehler. Stattdessen das Wort als
Lücke ([fünf]) oder gar keine Lücke – dann wird die Karte eine Auswahl mit X:."""

REGELN = """Regeln:
- Schreibe nur ab, was auf dem Foto im Heft steht, in richtiger Rechtschreibung.
  Übernimm keine Fehler des Kindes.
- Keine Namen, keine Noten, keine Anmerkungen der Lehrkraft.
- Was du nicht sicher lesen kannst, markierst du mit *offen – bitte im Heft prüfen*
  und machst keine Karte dazu.
- Ergänzungen, die nicht im Heft stehen, nur in einem eigenen Abschnitt
  „## Ergänzung (nicht aus dem Heft)“, die Fragen dazu enden mit „ (Ergänzung)“.
- Der Text ist Lernstoff für die Kinder: keine Bemerkungen über die Abschrift, die
  Quelle oder Rechte („Blatt der Lehrkraft, mit Zustimmung“, „Lösungen
  nachgerechnet“).
- Arbeitsblatt mit Aufgaben: die Aufgaben übernehmen, die Lösungen selbst richtig
  ausrechnen (nie die Lösung aus dem Heft, wenn sie falsch ist), durchgestrichene
  Aufgaben weglassen."""

VOKABELN = """Format (Vokabelseite):
# <kurzer Titel, worum es auf der Seite geht>

| {sprache} | Deutsch | Hinweis |
|---|---|---|
| <Wort> | <Bedeutung> | <leer oder kurzer Hinweis> |

- Eine Zeile je Vokabel, in der Reihenfolge wie im Heft.
- Mehrere Bedeutungen mit Komma: „unheimlich, gruselig“.
- Hat ein Wort auf der Seite mehrere Bedeutungen (sie = she / they), kommt in
  „Hinweis“ ein Unterscheidungswort: Einzahl, Mehrzahl, eine Person …"""

EINTRAG = """Format (Hefteintrag):
# <Titel wie im Heft>

<Text des Hefteintrags, Aufbau wie im Heft: Nummern, Aufzählungen, Pfeile,
wichtige Begriffe **fett**>

## Karten

- F: <Frage>?
  id: <kurzer-name>
  A: <kurze Antwort; Fachbegriffe zum Eintippen in [eckigen Klammern]>
  X: <falsche Antwort> | <falsche Antwort>

- 8 bis 15 Karten, jede fragt eine Sache, nur zu dem, was im Eintrag steht.
- id: Kleinbuchstaben und Bindestriche, in der Datei nur einmal.
- Eine Lücke in [ ] ist genau das Wort, das das Kind als Antwort eintippt – nie die
  id und kein Platzhalter. Fragt die Karte nach dem englischen Wort, steht das
  englische Wort in der Lücke ([they]), nicht das deutsche.
- Eine Lücke hat mindestens zwei Zeichen. Ist die Antwort ein einzelner Buchstabe
  (I, V, X), keine Lücke setzen – die Karte wird dann eine Auswahl mit X:.
- X: zwei falsche, aber plausible Antworten (keine offensichtlichen) – am besten
  typische Fehler (verrechnet, Stelle verrutscht) – in derselben Form wie die
  richtige: gleiche Schreibweise und Länge, Zahlen ohne Leerzeichen (65008, nicht
  65 008), damit man die richtige nicht am Aussehen erkennt.
- Mehrere richtige Antworten (z. B. „Welche Organe gehören zur Verdauung?“): statt
  A: eine Zeile R: <richtig> | <richtig> | … und X: mit falschen; ohne Lücken."""

# an AI program answered half in YAML, half as text; asked for „YAML“ it
# wrote the whole body as YAML keys, and it went through (13.11.2026)
FORM = """Form der Datei – genau so, sonst lehnt Heftpilot sie ab:
- Eine Markdown-Datei. Nur der kurze Kopf ganz oben steht zwischen zwei Zeilen ---
  (fach:, art:, … titel:, ki:). Danach kommt normaler Markdown-Text: Überschrift mit #,
  Absätze, Listen, Tabellen.
- Der Teil nach dem zweiten --- ist KEIN YAML: keine Schlüssel wie inhalt:, text:,
  karten:, frage:, antwort:, falsche_antworten:. Karten nur als „- F:“, „id:“, „A:“,
  „X:“ unter „## Karten“, wie im Format oben.
- Bittet dich jemand um „YAML“ oder „die Datei“, ist genau diese Markdown-Datei
  gemeint – nicht anders umbauen.
- Die ganze Datei in einem einzigen Codeblock, nicht aufgeteilt, kein Teil davon als
  Fließtext außerhalb."""

PRUEFEN = """Vor der Ausgabe prüfen:
- Nach dem Kopf keine Zeile, die mit inhalt:, text:, karten: oder „- frage:“ beginnt.
- Die Datei beginnt in der ersten Zeile mit ---, der Kopf ist vollständig, bei
  „titel:“ steht der echte Titel (nicht „Titel“).
- Jede Lücke [ ] hat mindestens zwei Zeichen, keine id kommt doppelt vor.
- Keine Karte zu einer Stelle mit *offen – bitte im Heft prüfen*.
- Nur, was auf dem Foto steht: jede Erklärung, die dort nicht steht – auch wenn sie
  richtig ist –, gehört in „## Ergänzung (nicht aus dem Heft)“, und die Karten dazu
  enden mit „ (Ergänzung)“.
- Bei jeder Karte mit X: sehen die falschen Antworten aus wie die richtige."""


def _fotos(anzahl: int) -> str:
    if anzahl <= 1:
        return "Im Anhang ist ein Foto der Seite."
    return (f"Im Anhang sind {anzahl} Fotos desselben Eintrags, in dieser Reihenfolge "
            f"(Teil 1 bis {anzahl}, der Eintrag geht von Foto zu Foto weiter). Schreibe "
            "alle zusammen als einen Eintrag ab.")


def _themen(themen: list[str]) -> str:
    text = ("Thema: Steht über dem Eintrag eine Überschrift mit Nummer (z. B. „I.5 Römische "
            "Zahlzeichen“, „Unit 1“), trage im Kopf themanummer: (I.5) und thema: (Römische "
            "Zahlzeichen) ein, sonst beide weglassen.")
    if themen:
        text += (" Themen, die es in diesem Heft schon gibt – passt eins, genau so übernehmen: "
                 + "; ".join(themen) + ".")
    return text


VIDEO = """Lehrvideo (zusätzlich): Gibt es zu diesem Thema ein kurzes, gut passendes
Erklärvideo auf YouTube (für die Klassenstufe, sachlich, auf Deutsch – bei
Englisch auch auf Englisch), kommt es an die ERSTE Karte unter „## Karten“ –
in der Regel genau ein Video; ein zweites nur, wenn der Eintrag zwei deutlich
verschiedene Themen hat, dann an die erste Karte des zweiten Themas. Die
Karte mit dem Video fragt nach dem Kern des Eintrags (z. B. „Wie schreibt man
Zahlen mit römischen Zahlzeichen?“), die Antwort fasst ihn kurz zusammen; so
schaut man das Video zuerst und übt danach mit den anderen Karten. Das Video
ist eine eigene, eingerückte Zeile nach „F:“ und „id:“, vor „A:“:
  V: youtube:<ID> "Quelle: YouTube, <Kanalname>, <Titel des Videos>"
Nur so – nie im Text des Eintrags, nie als eigene Frage zum Video („Was
zeigt das Video?“, „Schau dir das Video an“). <ID> sind die 11 Zeichen nach
„watch?v=“ aus einem Link, den du wirklich gefunden hast – nie erfinden, nie
raten. Kanal und Titel genau wie auf YouTube, nicht übersetzt. Findest du
kein passendes Video, lass es ganz weg. Keine Bilder
einfügen (Zeilen mit „B:“), die gehen hier nicht."""
MEDIEN = """Bilder und Ton (zusätzlich, sparsam): Nur wo ein Bild oder eine Tonaufnahme
wirklich hilft (Karte, Tier, Pflanze, Gerät, Aussprache), höchstens zwei bis
drei je Eintrag – lieber keins als ein unpassendes. Nur Dateien von Wikimedia
Commons mit freier Lizenz (CC0, gemeinfrei, CC BY, CC BY-SA), die es dort
wirklich gibt – nie erfinden. Schreibe dafür an die passende Karte, eingerückt
nach „F:“ und „id:“, vor „A:“, einen Platzhalter mit dem Dateinamen auf
Commons:
  B: commons:"Datei:<Dateiname auf Commons>"
(Ton mit T:, kurzes Video mit V:). Heftpilot holt die Datei beim Speichern
selbst und setzt Quelle und Lizenz ein."""
# the AI names itself in the header (ki:), also when it reworks an entry
# another program wrote (it kept „ki: Claude“ before, 21.10.2026)
KI_ZEILE = ("Im Kopf steht in der Zeile „ki:“ der Name des KI-Programms, das die Datei "
            "schreibt – setze dort deinen eigenen Namen ein (z. B. ki: Gemini), auch wenn "
            "schon ein anderer dasteht; fehlt die Zeile, ergänze sie unter „titel:“.")


def prompt(markdown: str, neu: bool, fotos: int = 1, themen: list[str] | None = None,
           video: bool = False, videoliste: str = "", medienliste: str = "") -> str:
    """The prompt for the file in the editor: [markdown] is its text (a new
    file with the header filled in when [neu], else the transcription so
    far); [fotos]: how many photos of the spot go with it, in order;
    [themen]: the topics of the notebook („I.5 Römische Zahlzeichen“);
    [video]: also ask for a fitting explanation video on YouTube (V: line);
    [videoliste]: channels and checked videos of the class (videos.fuer_prompt);
    with [video] also pictures and sounds from Commons as placeholders,
    [medienliste]: the media the class has for the subject."""
    kopf, rumpf = fmt.kopf_lesen(markdown)
    kopf = kopf or {}
    vokabeln = kopf.get("art") == "vokabeln"
    teile = ["Du hilfst, eine Heftseite für die Lern-App Heftpilot abzuschreiben. "
             + _fotos(fotos), WICHTIG, REGELN,
             VOKABELN.format(sprache=fmt.fachname(kopf.get("fach", "englisch")))
             if vokabeln else EINTRAG]
    kopf_text = fmt.datei_schreiben(kopf, "").rstrip("\n")
    if neu or not (rumpf or "").strip():
        teile.append("Beginne die Datei mit diesem Kopf – unverändert übernehmen, nur bei "
                     "„titel:“ den Titel eintragen und die Zeile „ki:“ ergänzen (siehe "
                     "unten):\n\n" + kopf_text)
    else:
        teile.append("Es gibt schon eine Abschrift dieser Seite. Ergänze oder korrigiere sie "
                     "nach dem Foto; der Kopf (außer „ki:“, siehe unten) und vorhandene "
                     "„id:“-Zeilen bleiben unverändert:\n\n" + markdown.rstrip("\n"))
    teile.append(KI_ZEILE)
    teile.append(_themen(themen or []))
    if video and not vokabeln:
        teile.append(VIDEO)
        if videoliste:
            teile.append(videoliste)
        teile.append(MEDIEN)
        if medienliste:
            teile.append("Bilder und Töne, die diese Klasse schon hat – passt eins, genau diese "
                         "Zeile nehmen:\n" + medienliste)
    teile.append(FORM)
    teile.append(PRUEFEN)
    teile.append("Gib nur die fertige Datei aus, in einem Codeblock, beginnend mit der "
                 "Zeile ---, ohne Erklärung davor oder danach.")
    return "\n\n".join(teile) + "\n"


def sammel_prompt(dateien: list[tuple[str, bool, str, int]],
                  themen: list[str] | None = None) -> str:
    """One prompt for several spots of a notebook at once (all pages of a new
    upload: the rest of a half page and the next one). [dateien]: (Markdown,
    neu, where in the notebook, number of photos) per file, in the order of
    the photos."""
    vokabeln = any((fmt.kopf_lesen(m)[0] or {}).get("art") == "vokabeln"
                   for m, _, _, _ in dateien)
    eintraege = any((fmt.kopf_lesen(m)[0] or {}).get("art") != "vokabeln"
                    for m, _, _, _ in dateien)
    gesamt = sum(n for _, _, _, n in dateien)
    teile = [f"Du hilfst, {len(dateien)} Heftstellen für die Lern-App Heftpilot abzuschreiben. "
             f"Im Anhang sind {gesamt} Fotos in dieser Reihenfolge; welche Fotos zu welcher "
             "Datei gehören, steht unten. Zu jeder Stelle gibt es genau eine Datei.",
             WICHTIG, REGELN]
    if vokabeln:
        kopf = fmt.kopf_lesen(next(m for m, _, _, _ in dateien
                                   if (fmt.kopf_lesen(m)[0] or {}).get("art") == "vokabeln"))[0]
        teile.append(VOKABELN.format(sprache=fmt.fachname((kopf or {}).get("fach", "englisch"))))
    if eintraege:
        teile.append(EINTRAG)
    teile.append("Eine Seite, die schon zum Teil abgeschrieben ist, steht hier mit ihrer "
                 "bisherigen Abschrift: nur ergänzen, was auf dem Foto neu dazugekommen ist, "
                 "nichts doppelt. Der Kopf (außer „ki:“) und vorhandene „id:“-Zeilen bleiben "
                 "unverändert.")
    foto = 1
    for i, (markdown, neu, stelle, anzahl) in enumerate(dateien, 1):
        fotos = (f"Foto {foto}" if anzahl == 1
                 else f"Fotos {foto} bis {foto + anzahl - 1}, ein Eintrag über alle")
        foto += anzahl
        kopf, rumpf = fmt.kopf_lesen(markdown)
        if neu or not (rumpf or "").strip():
            text = ("neu – beginne mit diesem Kopf, unverändert, nur bei „titel:“ den Titel "
                    "eintragen und „ki:“ ergänzen:\n\n"
                    + fmt.datei_schreiben(kopf or {}, "").rstrip("\n"))
        else:
            text = "bisherige Abschrift, nach dem Foto ergänzen:\n\n" + markdown.rstrip("\n")
        teile.append(f"Datei {i} – {stelle} ({fotos}), {text}")
    teile.append(KI_ZEILE)
    teile.append(_themen(themen or []))
    teile.append(FORM)
    teile.append(PRUEFEN)
    # one block: one copy button in the AI program (Gemini showed four, 07.11.2026)
    teile.append(f"Gib die {len(dateien)} fertigen Dateien zusammen in EINEM einzigen "
                 "Codeblock aus, eine nach der anderen in der Reihenfolge oben, jede "
                 "beginnend mit ihrer Kopfzeile ---, ohne Erklärung davor, dazwischen oder "
                 "danach.")
    return "\n\n".join(teile) + "\n"


_BLOCK = re.compile(r"```[^\n]*\n(.*?)\n```", re.S)
_KOPFZEILE = re.compile(r"^[a-z_]+:")


def dateien_aus_antwort(text: str) -> list[str]:
    """The files out of an AI answer with several: from the code blocks with
    a header (one block with all files, or one block each), else from the
    whole text – cut at every line --- that starts a header."""
    text = fmt.KI_RESTE.sub("", text.replace("\r\n", "\n"))
    bloecke = [b for b in _BLOCK.findall(text) if "---" in b]
    if bloecke:
        return [d for b in bloecke for d in _nach_koepfen(b)]
    return _nach_koepfen(text)


def _nach_koepfen(text: str) -> list[str]:
    zeilen = text.split("\n")
    dateien: list[list[str]] = []
    im_kopf = False
    for i, z in enumerate(zeilen):
        if z.strip() == "---":
            if im_kopf:
                im_kopf = False
            else:
                folgt = next((y for y in zeilen[i + 1:] if y.strip()), "")
                if _KOPFZEILE.match(folgt):
                    dateien.append([])
                    im_kopf = True
        if dateien:
            dateien[-1].append(z)
    return ["\n".join(d).strip("\n") + "\n" for d in dateien]


def aus_antwort(text: str) -> str:
    """The file out of an AI answer: the content of a code block if there is
    one, and nothing before the first line ---, without source marks of the
    AI program (Gemini: [span_3](start_span)). Unchanged if it already is a
    clean file."""
    text = fmt.KI_RESTE.sub("", text.replace("\r\n", "\n"))
    m = _BLOCK.search(text)
    if m and "---" in m.group(1):
        text = m.group(1)
    zeilen = text.split("\n")
    for i, z in enumerate(zeilen):
        if z.strip() == "---":
            return "\n".join(zeilen[i:]).strip("\n") + "\n"
    return text


_KURZ = re.compile(r"\[([^\[\]\n])\]")


def kurze_luecken_loesen(markdown: str) -> tuple[str, list[str]]:
    """A gap of one character ([5], [I]) is an error of the format – an AI
    program likes to write it. In the editor it becomes a normal answer
    (the card is then practised as a choice or a flash card)."""
    gefunden = _KURZ.findall(markdown)
    if not gefunden:
        return markdown, []
    return _KURZ.sub(r"\1", markdown), [f"[{z}]" for z in gefunden]
