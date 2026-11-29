"""Reading and checking the files of a class repo.

Every function that needs to know where a file sits in the repo takes the
repo root (`root`) explicitly; nothing depends on where this code lives.
Errors and notices are collected in a `Bericht` (German texts, they are
shown to the people writing the transcripts).
"""
import hashlib
import re
import unicodedata
from pathlib import Path

SCHULJAHR_DIR = re.compile(r"^\d{4}-\d{2}$")

PFLICHT = {
    "vokabeln": {"fach", "art", "schuljahr", "jahrgang", "klasse", "heftseite", "titel"},
    "eintrag": {"fach", "art", "schuljahr", "jahrgang", "klasse", "datum", "titel"},
    "klasse": {"art", "schuljahr", "jahrgang", "klasse"},
}
# klasse.md may name the school by a short code (e.g. gap); it prefixes the
# class folder on the content server: gap-2026-27-5c
SCHUL_KUERZEL = re.compile(r"^[a-z0-9]{2,10}$")
ERLAUBT = {"fach", "art", "schuljahr", "jahrgang", "klasse", "heft", "heftseite", "thema",
           "themanummer",
           "datum", "titel", "nummer", "sprache", "quelle", "schule", "zugang",
           "herkunft", "ki"}
# where an entry comes from (optional; without it: abschrift, from a worksheet
# arbeitsblatt-inhalt) and which AI helped (optional, the program's name)
HERKUNFT = {"abschrift", "lehrkraft", "arbeitsblatt-inhalt", "ki-entwurf", "frei"}
# who has the class login: only one family, or the whole class
ZUGAENGE = {"familie", "klasse"}
# worksheets (PDF, only on the content server): rights must be stated
#   - server:x.pdf "Titel" "Quelle: …" recht: lehrkraft
ARBEITSBLATT = re.compile(
    r'^-\s+(?P<ziel>server:\S+)\s+"(?P<titel>[^"]+)"\s+'
    r'"Quelle:\s*(?P<quelle>[^"]+)"\s+recht:\s*(?P<recht>\S+)\s*$')
RECHTE = {
    "selbst": "selbst erstellt",
    "frei": "freie Lizenz (z. B. CC)",
    "lehrkraft": "Blatt der Lehrkraft, Zustimmung liegt vor",
    "privat": "nur für die eigene Familie (Privatkopie)",
}


def arbeitsblatt_erlaubt(recht, zugang):
    """May everyone of the class open and download a worksheet with
    [recht]? The same rule for the reading pages and the app packages:
    selbst, frei, lehrkraft (the teacher agreed for the class) yes; privat
    only in a family class (zugang: familie)."""
    return recht in ("selbst", "frei", "lehrkraft") or (recht == "privat"
                                                         and zugang == "familie")


QUELLEN = {"heft", "tafel", "arbeitsblatt"}
# a body written as YAML instead of Markdown (keys at the start of a line)
YAML_RUMPF = re.compile(r"^(inhalt|text|karten|vokabeln):[ \t]*\|?[ \t]*$|^[ \t]*- (frage|antwort):",
                        re.M)
SPALTEN_OK = {"englisch", "deutsch", "französisch", "latein", "hinweis"}
BILD_ENDUNGEN = {".png", ".jpg", ".jpeg", ".webp"}
# media in cards: line letter -> kind, allowed endings, max size
MEDIEN_ARTEN = {
    "B": ("bild", BILD_ENDUNGEN, 300 * 1024),
    "T": ("ton", {".m4a", ".mp3"}, 2 * 1024 * 1024),
    # every family downloads the package: a longer video goes on the
    # content server (server:) and is played from there (22.10.2026)
    "V": ("video", {".mp4"}, 5 * 1024 * 1024),
}
MEDIUM_ZEILE = re.compile(r'^(?P<ziel>\S+)\s+"Quelle:\s*(?P<quelle>[^"]+)"\s*$')
YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
# in the text only the file name: `server:<datei>`; it lies under
# <jahrgang>/<fach>/ of the class folder (format 8), as the class folder is
# a fixed key over all school years and says nothing about the grade
SERVER_DATEI = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
BILD_MAX = 300 * 1024
# subjects (folder name -> name in the app), in this order on the pages. The
# folder name goes into the key of every document, the learning states and
# the media path, so it is fixed here: a typo (geografie) is an error. A new
# subject: one more line here, nothing else.
FAECHER = {
    "deutsch": "Deutsch",
    "mathe": "Mathe",
    "englisch": "Englisch",
    "geographie": "Geographie",
    "natur-und-technik": "Natur und Technik",
    "biologie": "Biologie",
    "musik": "Musik",
    "kunst": "Kunst",
    "werken": "Werken",
    # secondary school (29.11.2026, first a 9th grade Realschule)
    "physik": "Physik",
    "chemie": "Chemie",
    # primary school (from grade 1): Sachunterricht, in Bavaria Heimat- und
    # Sachunterricht (HSU)
    "sachunterricht": "Sachunterricht",
    "heimat-und-sachunterricht": "Heimat- und Sachunterricht",
}
# explicit key of a card (`id: …` line); without it the key is a hash of
# the question, so a corrected typo would make it a new card
# a number written with a space between thousands: 10 000, 65 080
ZAHL_GETRENNT = re.compile(r"\d \d{3}\b")
# source marks of AI programs (Gemini): [span_14](start_span)[span_14](end_span)
KI_RESTE = re.compile(r"\[span_\d+\]\((?:start|end)_span\)")
KARTEN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")


def normalisieren(text):
    """Form for comparing and keys: NFC, lower case, single spaces."""
    text = unicodedata.normalize("NFC", text).strip().lower()
    return " ".join(text.split())


def karte_schluessel(frage, kid=None):
    """Stable key of a card within its document: the `id:` if given,
    otherwise SHA-256 of the normalised question (64 hex characters, so it
    never looks like an id)."""
    if kid:
        return kid
    return hashlib.sha256(normalisieren(frage).encode("utf-8")).hexdigest()


UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def id_vorschlag(frage, vergeben=()):
    """Name for a card from its question: 'Was zeigt ein Luftbild?' ->
    'was-zeigt-ein-luftbild'; at most 40 characters (whole words), with -2,
    -3 … if the name is taken in the file."""
    text = normalisieren(frage).translate(UMLAUTE)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    woerter = re.findall(r"[a-z0-9]+", text) or ["karte"]
    name = woerter[0][:40]
    for w in woerter[1:]:
        if len(name) + 1 + len(w) > 40:
            break
        name += "-" + w
    kandidat, n = name, 2
    while kandidat in vergeben:
        kandidat = f"{name[:40 - len(str(n)) - 1]}-{n}"
        n += 1
    return kandidat


def ids_ergaenzen(text):
    """Adds an `id:` line to every card in `## Karten` that has none.
    Works on the whole file text and changes nothing else (line endings
    kept). Returns (new text, number of ids added)."""
    nl = "\r\n" if "\r\n" in text else "\n"
    zeilen = text.split(nl)
    # cards: (index of the '- F:' line, has an id)
    karten_, vergeben, in_karten = [], set(), False
    for i, z in enumerate(zeilen):
        s = z.strip()
        if s.startswith("## "):
            in_karten = s[3:].strip().lower() == "karten"
        elif in_karten and s.startswith("- F:"):
            karten_.append([i, False])
        elif in_karten and s.startswith("id:") and karten_:
            karten_[-1][1] = True
            vergeben.add(s[3:].strip())
    # names in reading order, then insert from the bottom (indexes stay valid)
    einfuegen = []
    for i, hat_id in karten_:
        if not hat_id:
            name = id_vorschlag(zeilen[i].strip()[4:], vergeben)
            vergeben.add(name)
            einfuegen.append((i, name))
    for i, name in reversed(einfuegen):
        z = zeilen[i]
        einzug = z[:len(z) - len(z.lstrip())] + "  "
        zeilen.insert(i + 1, f"{einzug}id: {name}")
    return nl.join(zeilen), len(einfuegen)


def vokabel_schluessel(fs, de):
    """Key of a word within its page: both sides, so „sie = she“ and
    „sie = they“ stay two words."""
    return f"{normalisieren(fs)}={normalisieren(de)}"


class Bericht:
    """Errors and notices, with file paths relative to the repo root."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.fehler, self.warnungen = [], []

    def f(self, datei, text):
        self.fehler.append(f"FEHLER  {datei.relative_to(self.root)}: {text}")

    def w(self, datei, text):
        self.warnungen.append(f"Hinweis {datei.relative_to(self.root)}: {text}")


def kopf_lesen(text):
    """YAML-Kopf (nur `schluessel: wert`) und Rest."""
    if not text.startswith("---\n"):
        return None, text
    ende = text.find("\n---", 4)
    if ende < 0:
        return None, text
    kopf = {}
    for zeile in text[4:ende].splitlines():
        if not zeile.strip() or zeile.lstrip().startswith("#"):
            continue
        k, _, v = zeile.partition(":")
        kopf[k.strip()] = v.split("#", 1)[0].strip()
    return kopf, text[ende + 4:].lstrip("\n")


def datei_schreiben(kopf, rumpf):
    """Inverse of `kopf_lesen`: header (in the given order) and text as a
    file. One blank line after the header, as in the templates."""
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in kopf.items()) + "---\n\n" + rumpf


def tabellen(rumpf):
    """[(kopfzeile, [zeilen…]), …] aller Markdown-Tabellen."""
    ergebnis, aktuell = [], None
    for zeile in rumpf.splitlines():
        s = zeile.strip()
        if not s.startswith("|"):
            aktuell = None
            continue
        zellen = [c.strip() for c in s.strip("|").split("|")]
        if aktuell is None:
            aktuell = (zellen, [])
            ergebnis.append(aktuell)
        elif set("".join(zellen)) <= set("-: "):
            continue
        else:
            aktuell[1].append(zellen)
    return ergebnis


def klasse_kopf(root, datei):
    """Header of klasse.md of the class [datei] belongs to ({} if none)."""
    teile = datei.relative_to(root).parts
    klasse_md = Path(root).joinpath(*teile[:3], "klasse.md")
    if not klasse_md.exists():
        return {}
    kopf, _ = kopf_lesen(klasse_md.read_text(encoding="utf-8"))
    return kopf or {}


def klassen_id(root, datei):
    """2026-27/5/5c/geographie/x.md -> gap-2026-27-5c (class folder on the
    content server; school code from klasse.md, without one 2026-27-5c)."""
    teile = datei.relative_to(root).parts
    schule = klasse_kopf(root, datei).get("schule")
    basis = f"{teile[0]}-{teile[2]}"
    return f"{schule}-{basis}" if schule else basis


def server_ablage(root, datei, name):
    """server:<name> in 2026-27/5/5c/geographie/x.md -> 5/geographie/<name>,
    the path below <klassen-ordner>/medien/ on the content server and below
    server-medien/<klassen-ordner>/ locally."""
    teile = datei.relative_to(root).parts
    return f"{teile[1]}/{teile[3]}/{name}"


def arbeitsblaetter(root, rumpf, datei, b):
    """Worksheets from `## Arbeitsblätter`: PDFs on the content server only
    (never in the repo or the packages), each with source and rights."""
    ergebnis, drin = [], False
    zugang = klasse_kopf(root, datei).get("zugang", "klasse")
    for zeile in rumpf.splitlines():
        s = zeile.strip()
        if s.startswith("## "):
            drin = s[3:].strip().lower() in ("arbeitsblätter", "arbeitsblaetter")
            continue
        if not drin or not s:
            continue
        m = ARBEITSBLATT.match(s)
        if not m:
            b.f(datei, 'Arbeitsblatt: - server:<datei>.pdf "Titel" "Quelle: …" '
                       f"recht: {'|'.join(RECHTE)} – nicht: {s}")
            continue
        name = m.group("ziel")[len("server:"):]
        recht = m.group("recht")
        if not SERVER_DATEI.match(name) or ".." in name or not name.endswith(".pdf"):
            b.f(datei, "Arbeitsblatt: server:<datei>.pdf, nur der Dateiname in "
                       f"Kleinbuchstaben (ohne Ordner), kein PDF oder ungültig: {name}")
            continue
        pfad = server_ablage(root, datei, name)
        if recht not in RECHTE:
            b.f(datei, f"Arbeitsblatt {pfad}: recht muss {', '.join(RECHTE)} sein, "
                       f"nicht „{recht}“ (Verlagsblätter gar nicht)")
            continue
        if recht == "privat" and zugang != "familie":
            b.f(datei, f"Arbeitsblatt {pfad}: recht: privat nur, wenn in klasse.md "
                       "zugang: familie steht – den Klassen-Zugang haben andere Familien")
            continue
        kid = klassen_id(root, datei)
        if not (Path(root) / "server-medien" / kid / pfad).exists():
            b.w(datei, f"Arbeitsblatt liegt nicht in server-medien/"
                       f"{kid}/ (wird nicht hochgeladen): {pfad}")
        ergebnis.append({"server": pfad, "titel": m.group("titel").strip(),
                         "quelle": m.group("quelle").strip(), "recht": recht})
    return ergebnis


def medium(root, buchstabe, wert, datei, b):
    """One media line of a card (B:/T:/V:) -> dict for the app, or None.
    Allowed: a file next to the text (medien/…), server:<path> on the own
    content server, youtube:<id> (videos only). Source is mandatory."""
    art, endungen, groesse = MEDIEN_ARTEN[buchstabe]
    if wert.startswith("commons:") or (wert.startswith("http") and "wikimedia.org/" in wert):
        b.f(datei, f"{buchstabe}: Commons-Datei noch nicht geholt – im Editor speichern (holt "
                   f"sie) oder über MCP medium_holen: {wert}")
        return None
    m = MEDIUM_ZEILE.match(wert)
    if not m:
        b.f(datei, f'{buchstabe}: braucht Ziel und Quelle, z. B. '
                   f'{buchstabe}: medien/datei "Quelle: …" – nicht: {wert}')
        return None
    ziel, quelle = m.group("ziel"), m.group("quelle").strip()
    if ziel.startswith("youtube:"):
        vid = ziel[len("youtube:"):]
        if buchstabe != "V" or not YOUTUBE_ID.match(vid):
            b.f(datei, f"YouTube nur als V: youtube:<11 Zeichen>: {ziel}")
            return None
        return {"art": "youtube", "id": vid, "quelle": quelle}
    if ziel.startswith("server:"):
        name = ziel[len("server:"):]
        if not SERVER_DATEI.match(name) or ".." in name \
                or Path(name).suffix.lower() not in endungen:
            b.f(datei, "server:<datei>, nur der Dateiname in Kleinbuchstaben (ohne "
                       f"Ordner), ungültig oder Format nicht erlaubt: {ziel}")
            return None
        pfad = server_ablage(root, datei, name)
        kid = klassen_id(root, datei)
        if not (Path(root) / "server-medien" / kid / pfad).exists():
            b.w(datei, f"liegt nicht in server-medien/{kid}/ "
                       f"(wird nicht mit hochgeladen): {pfad}")
        return {"art": art, "server": pfad, "quelle": quelle}
    if "://" in ziel:
        b.f(datei, f"Adressen sind nicht erlaubt (nur medien/…, server:…, "
                   f"youtube:…): {ziel}")
        return None
    pfad = (datei.parent / ziel).resolve()
    if datei.parent.resolve() not in pfad.parents:
        b.f(datei, f"Medium muss neben dem Text liegen: {ziel}")
        return None
    if pfad.suffix.lower() not in endungen:
        b.f(datei, f"Format für {buchstabe}: nicht erlaubt: {ziel}")
        return None
    if not pfad.exists():
        b.f(datei, f"Datei fehlt: {ziel}")
        return None
    if pfad.stat().st_size > groesse:
        b.f(datei, f"zu groß ({pfad.stat().st_size // 1024} KB, max. "
                   f"{groesse // 1024} KB): {ziel}")
        return None
    return {"art": art, "lokal": pfad, "quelle": quelle}


LUECKE = re.compile(r"\[([^\[\]\n]+)\]")
# number of a topic: 1, 2.3, I.5, IV.2a
THEMANUMMER = re.compile(r"^(?:[0-9]+|[IVXLCDM]+)(?:\.[0-9]+[a-z]?)*$")
# lower case words joined by hyphens, like a card id (brothers-friend)
ID_ARTIG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")


def luecken_lesen(antwort):
    """'Die gewohnte [Seitenansicht] mit …' -> ('Die gewohnte Seitenansicht
    mit …', ['Seitenansicht']). Brackets mark the words to type in the gap
    exercise; the answer itself is shown without them."""
    woerter = [w.strip() for w in LUECKE.findall(antwort)]
    return LUECKE.sub(lambda m: m.group(1), antwort), woerter


def karten(root, rumpf, datei, b):
    """Karten aus dem Abschnitt `## Karten`: (frage, antwort, medien, id,
    pruefung).

    Medien-Zeilen (B:/T:/V:) vor `A:` gehören zur Vorderseite, eingerückt
    nach `A:` zur Rückseite. `id: <name>` gibt der Karte einen festen
    Schlüssel (sonst None). Für die geprüften Übungen: `[Wort]` in der
    Antwort wird zur Lücke, `X: falsch | auch falsch` sind eigene falsche
    Antworten für die Auswahl. Format 10: `R: richtig | auch richtig` statt
    `A:` – Multiple Choice mit mehreren richtigen (dazu `X:` mit falschen).
    pruefung = {"luecken": […], "falsch": […], "richtig": […]}, nur mit den
    Angaben, die es gibt."""
    karten_, in_karten, offen = [], False, None

    def neu(frage):
        return {"frage": frage, "antwort": None, "vorne": [], "hinten": [],
                "id": None, "falsch": None, "richtig": None}

    for nr, zeile in enumerate(rumpf.splitlines(), 1):
        s = zeile.strip()
        if s.startswith("## "):
            in_karten = s[3:].strip().lower() == "karten"
            continue
        if not in_karten or not s:
            continue
        # the card the next line belongs to: still without answer, or the last
        k = offen or (karten_[-1] if karten_ else None)
        if s.startswith("- F:"):
            if offen:
                b.f(datei, f"Karte ohne Antwort: „{offen['frage']}“")
            offen = neu(s[4:].strip())
        elif s.startswith("A:"):
            if not offen:
                b.f(datei, f"Antwort ohne Frage (Zeile {nr} im Text)")
            else:
                offen["antwort"] = s[2:].strip()
                karten_.append(offen)
                offen = None
        elif s.startswith("R:"):
            richtig = [x.strip() for x in s[2:].split("|") if x.strip()]
            if not offen:
                b.f(datei, "R: ersetzt A: – eine Karte hat entweder A: oder R: "
                           f"(Zeile {nr} im Text)" if karten_ else
                           f"R: ohne Frage (Zeile {nr} im Text)")
            elif len(richtig) < 2:
                b.f(datei, "R: braucht mindestens zwei richtige Antworten, getrennt mit | "
                           f"(sonst A:) – „{offen['frage']}“")
                offen = None
            else:
                offen["antwort"], offen["richtig"] = ", ".join(richtig), richtig
                karten_.append(offen)
                offen = None
        elif s.startswith("id:"):
            wert = s[3:].strip()
            if not KARTEN_ID.match(wert):
                b.f(datei, f"id: nur Kleinbuchstaben, Ziffern und Bindestrich, "
                           f"höchstens 60 Zeichen – nicht: {wert}")
            elif k is not None and k["id"] is None:
                k["id"] = wert
            else:
                b.f(datei, f"id: gehört zu genau einer Karte (Zeile {nr} im Text)")
        elif s.startswith("X:"):
            falsch = [x.strip() for x in s[2:].split("|") if x.strip()]
            if k is None or k["falsch"] is not None:
                b.f(datei, f"X: gehört zu genau einer Karte (Zeile {nr} im Text)")
            elif not falsch:
                b.f(datei, "X: braucht falsche Antworten, getrennt mit |")
            else:
                k["falsch"] = falsch
        elif len(s) > 2 and s[0] in MEDIEN_ARTEN and s[1] == ":":
            m = medium(root, s[0], s[2:].strip(), datei, b)
            if m and k is not None:
                k["vorne" if k is offen else "hinten"].append(m)
        elif zeile.startswith("    ") and not offen and karten_:
            # indented follow-up line: the answer goes on (line break kept)
            karten_[-1]["antwort"] += "\n" + s
    if offen:
        b.f(datei, f"Karte ohne Antwort: „{offen['frage']}“")

    paare, gesehen = [], {}
    ids = {k["id"] for k in karten_ if k["id"]}
    for k in karten_:
        f = k["frage"]
        antwort, luecken = luecken_lesen(k["antwort"])
        # a gap is the word the child types – not a card id (an AI program
        # likes to put the id there: [brothers-friend], [im-kurz])
        for w in luecken:
            if w in ids:
                b.f(datei, f"Lücke [{w}] ist eine Karten-id – in die Lücke gehört das Wort, "
                           f"das das Kind eintippt – „{f}“")
            elif ID_ARTIG.match(w):
                b.w(datei, f"Lücke [{w}] sieht aus wie eine id, nicht wie ein Wort – bitte "
                           f"prüfen – „{f}“")
        if "[" in antwort or "]" in antwort:
            b.f(datei, f"Lücke: eckige Klammern paarweise, z. B. [Seitenansicht] – „{f}“")
        if any(len(w) < 2 for w in luecken):
            b.f(datei, f"Lücke: mindestens zwei Buchstaben – „{f}“")
        pruefung = {}
        if luecken:
            pruefung["luecken"] = luecken
        if k["falsch"]:
            gleich = [x for x in k["falsch"] if normalisieren(x) == normalisieren(antwort)]
            if gleich:
                b.f(datei, f"X: enthält die richtige Antwort – „{f}“")
            if len({normalisieren(x) for x in k["falsch"]}) < len(k["falsch"]):
                b.f(datei, f"X: eine falsche Antwort doppelt – „{f}“")
            # the right one must not stand out by its look (an AI wrote
            # [65008] with X: 65 080 | 6508, 21.10.2026)
            if any(bool(ZAHL_GETRENNT.search(x)) != bool(ZAHL_GETRENNT.search(antwort))
                   for x in k["falsch"]):
                b.w(datei, f"X: Zahlen anders geschrieben als in der Antwort (Leerzeichen) – "
                           f"die richtige ist sonst am Aussehen zu erkennen – „{f}“")
            pruefung["falsch"] = k["falsch"]
        if k["richtig"]:
            richtig_n = {normalisieren(x) for x in k["richtig"]}
            if luecken:
                b.f(datei, f"R: ohne Lücken in eckigen Klammern – „{f}“")
            if len(richtig_n) < len(k["richtig"]):
                b.f(datei, f"R: eine richtige Antwort doppelt – „{f}“")
            if not k["falsch"]:
                b.f(datei, f"R: braucht X: mit mindestens einer falschen Antwort – „{f}“")
            elif richtig_n & {normalisieren(x) for x in k["falsch"]}:
                b.f(datei, f"X: enthält eine richtige Antwort aus R: – „{f}“")
            pruefung["richtig"] = k["richtig"]
        if len(antwort) > 200 or antwort.count("\n") >= 6:
            b.w(datei, f"Karte sehr lang – lieber in mehrere Karten aufteilen: „{f}“")
        schl = karte_schluessel(f, k["id"])
        if schl in gesehen:
            b.f(datei, f"id doppelt: {k['id']}" if k["id"] else
                f"Frage doppelt: „{f}“ – einer der Karten eine eigene id: geben")
        gesehen[schl] = f
        paare.append((f, antwort, {"vorne": k["vorne"], "hinten": k["hinten"]},
                      k["id"], pruefung))
    # explanation videos (MITMACHEN „Lehrvideos“): on the first card, each
    # video once – watched first, then practised with the other cards; an
    # own video (V: medien/…) on the first card counts as well
    videos = [(i, m["id"]) for i, p in enumerate(paare)
              for m in p[2]["vorne"] + p[2]["hinten"] if m.get("art") == "youtube"]
    erstes = min([i for i, p in enumerate(paare) for m in p[2]["vorne"] + p[2]["hinten"]
                  if m.get("art") in ("youtube", "video")], default=None)
    if erstes not in (None, 0):
        b.w(datei, f"Video nicht an der ersten Karte – das erste Video gehört an die erste "
                   f"Karte („{paare[0][0]}“)")
    for vid in sorted({v for _, v in videos if [w for _, w in videos].count(v) > 1}):
        b.w(datei, f"Video youtube:{vid} steht auf mehreren Karten – nur einmal, an der "
                   "ersten passenden")
    ohne_id = sum(1 for p in paare if p[3] is None)
    if ohne_id:
        b.w(datei, f"{ohne_id} Karte(n) ohne id: – „python tools/bauen.py --ids“ "
                   "ergänzt sie (danach nicht mehr ändern, daran hängt der Lernstand)")
    return paare


def bilder_pruefen(datei, rumpf, b):
    for ziel in re.findall(r"!\[[^\]]*\]\(([^)\s]+)", rumpf):
        pfad = (datei.parent / ziel).resolve()
        if not pfad.exists():
            b.f(datei, f"Bild fehlt: {ziel}")
        elif pfad.suffix.lower() not in BILD_ENDUNGEN:
            b.f(datei, f"Bildformat nicht erlaubt: {ziel}")
        elif pfad.stat().st_size > BILD_MAX:
            b.f(datei, f"Bild zu groß ({pfad.stat().st_size // 1024} KB, max. 300): {ziel}")


def datei_lesen(root, datei, b):
    text = datei.read_text(encoding="utf-8")
    kopf, rumpf = kopf_lesen(text)
    if kopf is None:
        b.f(datei, "Kopf (--- … ---) fehlt")
        return None
    art = kopf.get("art")
    if art not in PFLICHT:
        b.f(datei, f"art muss vokabeln, eintrag oder klasse sein, nicht „{art}“")
        return None
    pflicht = PFLICHT[art]
    if art == "vokabeln" and kopf.get("quelle") == "arbeitsblatt":
        # words from a worksheet: no notebook page, the date instead
        pflicht = pflicht - {"heftseite"} | {"datum"}
    for k in sorted(pflicht - kopf.keys()):
        b.f(datei, f"Angabe fehlt im Kopf: {k}")
    for k in sorted(kopf.keys() - ERLAUBT):
        b.f(datei, f"Angabe im Kopf nicht vorgesehen: {k} (keine persönlichen Daten)")
    # topic of the notebook (Format 9): a number like a chapter in a book
    if kopf.get("themanummer") and not THEMANUMMER.match(str(kopf["themanummer"])):
        b.f(datei, "themanummer: Ziffern bzw. römische Zahlen mit Punkten, z. B. 1, I.5, "
                   f"2.3 – nicht „{kopf['themanummer']}“")
    if kopf.get("themanummer") and not kopf.get("thema"):
        b.f(datei, "themanummer: braucht auch thema: (den Namen, z. B. Römische Zahlzeichen)")
    if len(str(kopf.get("thema", ""))) > 80:
        b.f(datei, "thema: höchstens 80 Zeichen")
    if "herkunft" in kopf and kopf["herkunft"] not in HERKUNFT:
        b.f(datei, f"herkunft: eins von {', '.join(sorted(HERKUNFT))} – nicht "
                   f"„{kopf['herkunft']}“")
    if "ki" in kopf and not 1 <= len(str(kopf["ki"]).strip()) <= 60:
        b.f(datei, "ki: Name des KI-Programms, höchstens 60 Zeichen (z. B. Claude)")
    if str(kopf.get("titel", "")).strip().lower() in ("titel", "thema", "titel des eintrags"):
        b.f(datei, "titel: bitte den Titel des Eintrags eintragen (nicht „Titel“)")
    # source marks some AI programs (Gemini) leave in their answers
    if KI_RESTE.search(rumpf or ""):
        b.f(datei, "Reste eines KI-Programms im Text, z. B. „[span_3](start_span)“ – bitte "
                   "entfernen (im Browser-Editor geschieht das beim Einfügen von selbst)")

    # jahrgang is the grade (Schulstufe) 1–13, from primary school on; the
    # name of the class is free (in Austria the AHS „1b“ is grade 5)
    if kopf.get("jahrgang", "").isdigit() and not 1 <= int(kopf["jahrgang"]) <= 13:
        b.f(datei, f"jahrgang ist die Schulstufe 1 bis 13, nicht {kopf['jahrgang']}")

    # Kopf muss zum Ordner passen: <schuljahr>/<jahrgang>/<klasse>/…
    teile = datei.relative_to(root).parts
    erwartet = (kopf.get("schuljahr", "").replace("/", "-"),
                kopf.get("jahrgang", ""), kopf.get("klasse", ""))
    if tuple(teile[:3]) != erwartet:
        b.f(datei, f"liegt in {'/'.join(teile[:3])}, Kopf sagt {'/'.join(erwartet)}")
    if art != "klasse" and len(teile) >= 5 and teile[3] != kopf.get("fach"):
        b.f(datei, f"liegt im Ordner {teile[3]}, Kopf sagt fach: {kopf.get('fach')}")
    if art != "klasse" and "fach" in kopf and kopf["fach"] not in FAECHER:
        b.f(datei, f"Fach „{kopf['fach']}“ gibt es nicht (Fächer: {', '.join(FAECHER)}); "
                   "ein neues Fach kommt in heftpilot_format FAECHER dazu")

    # notebook of the subject (vocabulary book 2 when 1 is full); page
    # numbers count per notebook, so the file name carries it: vokabeln-h2-s05.md
    if "heft" in kopf:
        if art == "klasse" or not kopf["heft"].isdigit() or not 1 <= int(kopf["heft"]) <= 20:
            b.f(datei, f"heft: Nummer des Hefts (1, 2, …), nicht „{kopf['heft']}“")
        elif (art == "vokabeln" and int(kopf["heft"]) > 1
              and f"-h{int(kopf['heft'])}-" not in datei.name):
            b.w(datei, f"Heft {int(kopf['heft'])}: Dateiname mit Heft, z. B. "
                       f"vokabeln-h{int(kopf['heft'])}-s05.md")

    if "zugang" in kopf and (art != "klasse" or kopf["zugang"] not in ZUGAENGE):
        b.f(datei, "zugang: nur in klasse.md, familie oder klasse")
    if "schule" in kopf and (art != "klasse"
                             or not SCHUL_KUERZEL.match(kopf["schule"])):
        b.f(datei, "schule: nur in klasse.md, als kurzes Kürzel (z. B. gap)")
    if "quelle" in kopf and kopf["quelle"] not in QUELLEN:
        b.f(datei, f"quelle muss heft, tafel oder arbeitsblatt sein, nicht „{kopf['quelle']}“")
    if kopf.get("quelle") == "arbeitsblatt" and re.search(r"!\[", rumpf):
        b.f(datei, "quelle: arbeitsblatt – keine Bilder vom Arbeitsblatt (Urheberrecht)")
    bilder_pruefen(datei, rumpf, b)
    # an AI program wrote the body as YAML (13.11.2026: „inhalt: |“ and
    # „karten:“ with „- frage:“) – it went through as a text without cards
    if YAML_RUMPF.search(rumpf):
        b.f(datei, "Der Text steht als YAML da (inhalt:, karten:, - frage:) – bitte als "
                   "Markdown: Text mit # Überschrift, Karten unter „## Karten“ mit "
                   "- F: / A: (siehe Anleitung)")
    eintrag = {"datei": datei, "kopf": kopf, "rumpf": rumpf, "art": art}

    if art == "vokabeln":
        woerter, gesehen = [], set()
        for kopfzeile, zeilen in tabellen(rumpf):
            spalten = [c.lower() for c in kopfzeile]
            fremd = [c for c in spalten if c not in SPALTEN_OK]
            if fremd:
                b.f(datei, f"Spalte nicht vorgesehen: {', '.join(fremd)} "
                           "(erlaubt: Sprache, Deutsch, Hinweis)")
                continue
            if "deutsch" not in spalten or len(spalten) < 2:
                b.f(datei, "Tabelle braucht eine Fremdsprachen- und eine Deutsch-Spalte")
                continue
            i_de = spalten.index("deutsch")
            i_fs = next(i for i, c in enumerate(spalten) if c not in ("deutsch", "hinweis"))
            i_hw = spalten.index("hinweis") if "hinweis" in spalten else None
            for z in zeilen:
                z = z + [""] * (len(spalten) - len(z))
                fs, de = z[i_fs], z[i_de]
                if not fs or not de:
                    b.f(datei, f"Zeile unvollständig: {' | '.join(z)}")
                    continue
                schluessel = vokabel_schluessel(fs, de)
                if schluessel in gesehen:
                    b.f(datei, f"doppelt in derselben Datei: {fs}")
                gesehen.add(schluessel)
                woerter.append({"fs": fs, "de": de,
                                "hinweis": z[i_hw] if i_hw is not None else "",
                                "sprache": kopfzeile[i_fs]})
        if not woerter:
            b.f(datei, "keine Vokabeln gefunden")
        eintrag["woerter"] = woerter
    elif art == "eintrag":
        eintrag["karten"] = karten(root, rumpf, datei, b)
        eintrag["arbeitsblaetter"] = arbeitsblaetter(root, rumpf, datei, b)
        if not eintrag["karten"]:
            b.w(datei, "noch keine Karten (## Karten mit - F: / A:)")
    # all errors of the file are reported above; without a required header
    # field it is left out, so nothing after this sees an incomplete header
    # (bauen.py builds before it prints the errors)
    if pflicht - kopf.keys():
        return None
    return eintrag


def repo_lesen(root, b):
    """All files of all school years in the repo, checked. Errors and
    notices go to [b]; files that cannot be read at all are left out."""
    root = Path(root)
    eintraege = []
    for sj in sorted(p for p in root.iterdir() if p.is_dir() and SCHULJAHR_DIR.match(p.name)):
        for datei in sorted(sj.rglob("*.md")):
            e = datei_lesen(root, datei, b)
            if e:
                eintraege.append(e)

    # the same word in several files: only a notice (teachers repeat words)
    gesehen = {}
    for e in eintraege:
        for w in e.get("woerter", []):
            schl = (e["kopf"]["klasse"], e["kopf"]["fach"], w["fs"].lower())
            if schl in gesehen and gesehen[schl] != e["datei"]:
                b.w(e["datei"], f"„{w['fs']}“ steht auch in {gesehen[schl].name}")
            gesehen.setdefault(schl, e["datei"])
    return eintraege


def bedeutungen(text):
    """Meanings of a word without hints in brackets: 'ihnen, sie' -> {ihnen, sie}."""
    ohne = re.sub(r"\([^)]*\)", " ", text)
    return {re.sub(r"[?!.,;:\"„“]", "", t).strip().lower()
            for t in re.split(r"[,;/]", ohne) if t.strip()}


def mit_hinweisen(woerter, b, datei_von):
    """Questions that can mean several things get their hint in brackets:
    'sie' -> 'sie (Mehrzahl)'. Without a hint: a notice to add one.
    Returns [(fs_frage, de_frage)] per word."""
    ergebnis = []
    for i, w in enumerate(woerter):
        fs_gleich = [o for j, o in enumerate(woerter) if j != i
                     and bedeutungen(o["fs"]) & bedeutungen(w["fs"])]
        de_gleich = [o for j, o in enumerate(woerter) if j != i
                     and bedeutungen(o["de"]) & bedeutungen(w["de"])]
        hw = w["hinweis"]
        fs = f'{w["fs"]} ({hw})' if fs_gleich and hw else w["fs"]
        de = f'{w["de"]} ({hw})' if de_gleich and hw else w["de"]
        for gleich, seite in ((fs_gleich, w["fs"]), (de_gleich, w["de"])):
            if gleich and not hw:
                b.w(datei_von[id(w)],
                    f"mehrdeutig ohne Hinweis: „{seite}“ – ähnlich wie "
                    + ", ".join(f'„{o["fs"]} = {o["de"]}“' for o in gleich)
                    + " (Spalte Hinweis, z. B. Einzahl/Mehrzahl)")
        ergebnis.append((fs, de))
    return ergebnis


def fachname(fach):
    return FAECHER.get(fach, fach.replace("-", " ").title())


# ------------------------------------------------- lists as the app sees them

def titel_vokabeln(fach, richtung):
    """List title in the app: 'Englisch → Deutsch' (hin) / 'Deutsch → Englisch'."""
    name = fachname(fach)
    return f"{name} → Deutsch" if richtung == "hin" else f"Deutsch → {name}"


def titel_eintrag(fach, titel):
    return f"{fachname(fach)}: {titel}"


def heft_nr(kopf):
    """Number of the notebook (`heft:`, without it 1)."""
    h = kopf.get("heft", "1")
    return int(h) if str(h).isdigit() else 1


def heftseite_text(kopf):
    """'Heft S. 5' – or 'Heft 2 S. 5' from the second notebook on."""
    n = heft_nr(kopf)
    return f"Heft{f' {n}' if n > 1 else ''} S. {kopf['heftseite']}"


def vokabel_reihenfolge(e):
    """Order of vocabulary files in a subject's list: notebook pages by
    notebook and number, then worksheet words by date."""
    k = e["kopf"]
    seite = k.get("heftseite")
    if seite:
        return (k["fach"], 0, heft_nr(k), int(seite), "")
    return (k["fach"], 1, 0, 0, k.get("datum", ""))


def dokument_schluessel(root, datei):
    """'geographie/2026-10-02-luftbilder-karten' – path below the class."""
    return "/".join(datei.relative_to(root).parts[3:])[:-3]


def app_schluessel(root, eintraege):
    """Which key the app uses today for each word and card.

    The app keeps the learning progress under 'list title::question'
    (heftpilot lib/utilities/wortkasten.dart), the question with its hint in
    brackets where the word is ambiguous. Returns rows (class folder,
    app key, 'vokabel'|'karte', document key, key in the database) – the
    table needed to carry the progress over when the app switches to ids.
    """
    zeilen, klassen = [], {}
    for e in eintraege:
        if e["art"] != "klasse":
            klassen.setdefault(klassen_id(root, e["datei"]), []).append(e)
    for kid, liste in sorted(klassen.items()):
        vok = sorted((e for e in liste if e["art"] == "vokabeln"), key=vokabel_reihenfolge)
        for fach in sorted({e["kopf"]["fach"] for e in vok}):
            seiten = [e for e in vok if e["kopf"]["fach"] == fach]
            alle = [w for s in seiten for w in s["woerter"]]
            datei_von = {id(w): s["datei"] for s in seiten for w in s["woerter"]}
            fragen = iter(mit_hinweisen(alle, Bericht(root), datei_von))
            for s in seiten:
                dok = dokument_schluessel(root, s["datei"])
                for w in s["woerter"]:
                    fs_frage, de_frage = next(fragen)
                    schl = vokabel_schluessel(w["fs"], w["de"])
                    zeilen.append((kid, f"{titel_vokabeln(fach, 'hin')}::{fs_frage}",
                                   "vokabel", dok, schl))
                    zeilen.append((kid, f"{titel_vokabeln(fach, 'zurueck')}::{de_frage}",
                                   "vokabel", dok, schl))
        for e in sorted((e for e in liste if e["art"] == "eintrag" and e["karten"]),
                        key=lambda e: (e["kopf"]["fach"], e["kopf"]["datum"])):
            titel = titel_eintrag(e["kopf"]["fach"], e["kopf"]["titel"])
            dok = dokument_schluessel(root, e["datei"])
            for frage, _a, _m, k, _p in e["karten"]:
                zeilen.append((kid, f"{titel}::{frage}", "karte", dok,
                               karte_schluessel(frage, k)))
    return zeilen
