# Glossary (German → English)

Heftpilot is made for German secondary schools. Its domain language is
German, and so are identifiers, database tables, API paths, package fields,
command names and MCP tools – on purpose, so code and school life use the
same words. Code comments are in English. This list explains the terms that
appear in the code of all Heftpilot repositories (`heftpilot` app,
`heftpilot-server`, `heftpilot-inhalte`); the same file is in each of them.

## School and class

| German | English | Notes |
|---|---|---|
| Schule | school | short code in `klasse.md`, e.g. `gap` |
| Schuljahr | school year | `2026/27`, folder `2026-27` |
| Jahrgang | grade, year group | 5 to 13 – Heftpilot starts at grade 5 |
| Klasse | class (form) | e.g. `5c`; its folder/key is `<schule>-<schuljahr>-<klasse>`, e.g. `gap-2026-27-5c` |
| Klassen-Repo | class repository | private repo with the transcriptions of one class |
| Fach | subject | `englisch`, `geographie`, `mathe` … – in the app also a Leitner box compartment, see below |
| Stundenplan | timetable | |
| Lehrkraft | teacher | |
| Eltern | parents | account role |
| Schüler ab 16 | pupils aged 16+ | account role (may consent themselves) |
| Moderator | moderator | parent who curates a class's content |
| Betreiber | operator | who runs an installation (imprint, privacy) |

## Notebooks and content

| German | English | Notes |
|---|---|---|
| Heft | notebook | numbered per subject (`heft: 2` when the first is full) |
| Vokabelheft | vocabulary notebook | ordered by page |
| Hefter | binder | ordered by date |
| Heftseite | notebook page (number) | page numbers count per notebook |
| Hefteintrag, Eintrag | notebook entry | dated text written in class |
| Heftstelle | spot in a notebook | a page number or a date; scans and transcriptions meet there |
| Tafel, Tafelbild | board, board picture | |
| Arbeitsblatt | worksheet | PDF, only on the content server, with `recht:` (rights) |
| Abschrift | transcription | Markdown file of a page or entry, with a header (`---`) |
| Kopf | header | the `key: value` block of a transcription |
| Vokabel, Vokabeln | word, vocabulary | table rows: foreign word, German, hint |
| Hinweis | hint | tells ambiguous words apart (`sie` = she / they) |
| Karte, Lernkarte | (flash)card | `F:` question, `A:` answer, `id:` stable name |
| Lücke | gap | `[word]` in an answer – the app asks to type it |
| falsche Antworten (`X:`) | wrong answers | for multiple choice |
| Medium, Medien | media | picture `B:`, sound `T:`, video `V:`, always with source |
| Quelle | source | of a medium; also `quelle: heft | tafel | arbeitsblatt` |
| Recht | rights | `selbst`, `frei`, `lehrkraft`, `privat` |
| Schlüssel | key | stable key of a card or word (learning progress hangs on it) |
| Richtung (hin / zurück) | direction (forward / back) | foreign → German and German → foreign |
| Paket | package | what the app downloads per subject (ZIP + `katalog.json`) |
| Katalog | catalogue | list of packages on the content server |
| Inhalte-Server | content server | where the app gets the packages |
| Leseseite | reading page | the transcriptions in the browser |

## Scans

| German | English | Notes |
|---|---|---|
| Scan, Original | scan | photo or PDF of notebook pages |
| Scan-Archiv | scan archive | per class, only moderators and the uploader see a scan |
| Seite (eines Scans) | page (of a scan) | a PDF has several |
| Stand | version | a newer scan of the same spot („Stand vom …“) |
| Zustimmung | confirmation | checkbox on upload; the wording is versioned |
| sperren | lock | a moderator hides a scan (e.g. a name is visible) |
| einlesen | import (scans) | read existing scans into the archive |
| Upload-Link | upload link | short-lived link to upload without signing in |
| Weiter scannen | continue scanning | where to go on in each notebook |
| Entwurf, Freigabe | draft, approval | coming: transcriptions saved as drafts, approved in the browser |

## Accounts and access

| German | English | Notes |
|---|---|---|
| Konto | account | |
| Anmelde-Link | sign-in link (magic link) | |
| Sitzung | session | |
| Zugang | access | `familie` (one family) or `klasse` (the whole class) |
| Verbindung | connection | an AI program connected over MCP |

## App

| German | English | Notes |
|---|---|---|
| Liste | list | a vocabulary list or the cards of an entry |
| Teil, Kapitel | part, chapter | a vocabulary page inside a list |
| Wortkasten | Leitner box | spaced repetition; boxes (`Fach`) 0–5 |
| Lernstand | learning progress | per card and direction, on the device only |
| Karteikarten, Schreiben, Lücke, Auswahl | flashcards, writing, gap, multiple choice | practice modes |
| Reisepass, Stempel, Stadt | passport, stamp, city | reward: a stamp per finished chapter |
| Belohnung | reward | |
| Lernhilfe | learning aid | settings for children with reading/spelling difficulties |
| Vorlesen | read aloud | text to speech |
| Eltern-Bereich | parents' area | protected by a PIN |
| Neuanfang | fresh start | first start of the rewritten app clears old data |

## Commands and code

| German | English | Notes |
|---|---|---|
| Werkzeug | tool | the command line service (`heftpilot …`) |
| prüfen | check | against the format (`bauen.py`, MCP `pruefen`) |
| bauen | build | packages from the transcriptions |
| Import, importieren | import | class repo → database |
| ausführen | execute | `--ausfuehren`: really do it (otherwise only show) |
| Vorschau | preview | |
| Fehler, Hinweis | error, warning | of a check |
| Migration | migration | database schema step (Alembic) |
