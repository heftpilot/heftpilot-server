"""An entry as a worksheet on paper (15.11.2026): its cards as numbered
tasks to work out oneself, each with a squared field as in a maths
exercise book (bigger for written sums), an explanation video as a QR code
and a link beside its task, and the solutions on a page of their own.
A vocabulary page becomes a table with the German column empty. No photos,
no videos; without app.

Same PDF technique as „Zum Abschreiben“ (abschrift_pdf.py: fpdf2, DejaVu Sans).
"""
import re

from heftpilot_server.abschrift_pdf import PdfFehler, _schrift  # noqa: F401 (re-exported)
from heftpilot_server.models import Dokument, Karte

_ERGAENZUNG = re.compile(r"\s*\(Ergänzung\)\s*$")
_KLAMMER = re.compile(r"\[([^\[\]\n]+)\]")


def _ohne_klammern(text: str) -> str:
    return _lesbar(_KLAMMER.sub(r"\1", text or "").strip())


def _lesbar(text: str) -> str:
    """Large numbers with a space every three digits on paper („75 000“);
    the cards write them without, so the right one is not told by its look."""
    # whole numbers only: not the digits of a decimal („0,000045“) and not
    # a number with a leading zero („01234“) – review 16.11.2026
    return _GROSS.sub(lambda m: _dreier(m.group()), text)


_GROSS = re.compile(r"(?<![\d,.])[1-9]\d{4,}(?![\d]|[,.]\d)")


def _dreier(ziffern: str) -> str:
    teile = []
    while ziffern:
        teile.insert(0, ziffern[-3:])
        ziffern = ziffern[:-3]
    return " ".join(teile)


def loesung(k: Karte) -> str:
    extra = k.extra or {}
    if extra.get("richtig"):
        return ", ".join(_ohne_klammern(r) for r in extra["richtig"])
    return _ohne_klammern(k.antwort)


def frage(k: Karte) -> str:
    return _ERGAENZUNG.sub("", k.frage).strip()


def videos(k: Karte) -> list[tuple[str, str]]:
    """(title, address) of the YouTube videos of a card – clickable in the
    PDF, to watch on a computer (15.11.2026). The title comes from the
    source „Quelle: YouTube, <Kanal>, <Titel>“."""
    erg = []
    for km in k.medien:
        m = km.medium
        if m.art != "youtube" or not m.youtube_id:
            continue
        teile = (m.quelle or "").split(",", 2)
        titel = teile[2].strip() if len(teile) == 3 else "Erklärvideo"
        erg.append((titel, f"https://www.youtube.com/watch?v={m.youtube_id}"))
    return erg


def pdf(klasse_name: str, d: Dokument) -> bytes:
    """The worksheet of entry [d] as PDF bytes."""
    from fpdf import FPDF

    ordner = _schrift()
    p = FPDF(format="A4")
    p.set_auto_page_break(True, margin=15)
    p.set_margins(18, 15, 18)
    p.add_font("DejaVu", "", str(ordner / "DejaVuSans.ttf"))
    p.add_font("DejaVu", "B", str(ordner / "DejaVuSans-Bold.ttf"))
    p.set_title(f"Übungsblatt – {d.titel}")
    p.set_creator("Heftpilot")
    p.add_page()

    def zeile(hoehe: float, text: str):
        # left aligned: justified text stretched the gaps in short lines
        p.multi_cell(0, hoehe, text, align="L", new_x="LMARGIN", new_y="NEXT")

    def kopf(titel: str):
        p.set_font("DejaVu", "B", 15)
        zeile(8, titel)
        p.set_font("DejaVu", "", 9)
        p.set_text_color(91, 100, 114)
        zeile(5, f"{d.fach.name} · Klasse {klasse_name} · Heftpilot")
        p.set_text_color(0, 0, 0)
        p.ln(3)

    kopf(f"Übungsblatt: {d.titel}")
    p.set_font("DejaVu", "", 10)
    zeile(5, "Name: ______________________    Datum: ____________")
    p.ln(4)

    if d.vokabeln:
        p.set_font("DejaVu", "", 11)
        zeile(6, "Schreibe die deutsche Bedeutung daneben.")
        p.ln(1)
        _vokabeln(p, d, leer=True)
    # every task to work out oneself (15.11.2026): no choices to tick; a
    # squared field for calculations, lines for sentences (25.11.2026), the
    # kind of answer in brackets; a video as QR code beside it
    if d.karten:
        p.set_font("DejaVu", "", 10)
        zeile(5, ANLEITUNG)
        p.ln(3)
    for i, k in enumerate(d.karten, 1):
        filme = videos(k)
        art, feld, hinweis = aufgabe(k)
        if p.will_page_break(14 + feld + (QR_MM if filme else 0)):
            p.add_page()
        p.set_font("DejaVu", "B", 11)
        rechts = p.w - p.r_margin
        if filme:                                # leave room for the QR code
            p.set_right_margin(p.r_margin + QR_MM + 4)
        oben = p.get_y()
        zeile(6, f"{i}. {frage(k)}")
        p.set_font("DejaVu", "", 9)
        p.set_text_color(91, 100, 114)
        zeile(4.5, f"({hinweis})")
        p.set_text_color(0, 0, 0)
        for titel, url in filme:
            p.set_font("DejaVu", "", 9)
            p.set_text_color(37, 99, 235)
            zeile_link = f"▶ Erklärvideo: {titel}"
            p.multi_cell(0, 5, zeile_link, align="L", link=url, new_x="LMARGIN",
                         new_y="NEXT")
            p.set_text_color(0, 0, 0)
        if filme:
            p.set_right_margin(18)
            _qr(p, filme[0][1], rechts - QR_MM, oben, QR_MM)
            p.set_y(max(p.get_y(), oben + QR_MM + 1))
        p.ln(1)
        (_kariert if art == "kariert" else _linien)(
            p, p.l_margin, p.get_y(), p.w - p.l_margin - p.r_margin, feld)
        p.set_y(p.get_y() + feld + 5)

    # the solutions on a page of their own (cut off or folded back)
    p.add_page()
    kopf(f"Lösungen: {d.titel}")
    if d.vokabeln:
        _vokabeln(p, d, leer=False)
    p.set_font("DejaVu", "", 11)
    for i, k in enumerate(d.karten, 1):
        zeile(6, f"{i}. {loesung(k)}")
    return bytes(p.output())


KAESTCHEN = 5          # mm, as in a maths exercise book
QR_MM = 22             # side of a QR code


ZEILE = 9              # mm between the writing lines of a text answer

# a number as the whole answer, with or without a unit („1,5 km“, „30705“)
_ZAHL = re.compile(r"^\s*[\d][\d\s.,]*\s*[A-Za-zÄÖÜäöüß²³%€°]{0,4}\s*$")
# plain arithmetic: no answer sentence („Rechne schriftlich: …“, „Runde …“)
_RECHENAUFTRAG = ("rechne", "berechne", "runde", "schreibe als", "zerlege")

ANLEITUNG = ("Schreib die Antworten selbst auf – in ganzen Sätzen. Bei Rechenaufgaben "
             "rechnest du im Kästchenfeld; steht „Antwortsatz“ dabei, schreibst du danach "
             "einen Satz mit dem Ergebnis. Die Lösungen stehen auf der letzten Seite.")


def aufgabe(k: Karte) -> tuple[str, int, str]:
    """How a card is worked on paper (25.11.2026): (art, height in mm,
    hint). Free text throughout – nothing to tick: a calculation gets a
    squared field („rechne“), a task in words with a number as its result
    also an answer sentence, everything else lines for whole sentences."""
    f = frage(k).lower()
    # a number as result, or a term („2 · 1000 + 5 · 10 + 8“), from numbers in the task
    rechnung = bool(re.search(r"\d", f)) and bool(
        _ZAHL.match(loesung(k)) or re.fullmatch(r"[\d\s.,·:+−\-=()⁰¹²³⁴⁵⁶⁷⁸⁹]+", loesung(k)))
    if "schriftlich" in f:
        return "kariert", 8 * KAESTCHEN, "rechne"
    if rechnung or f.startswith(_RECHENAUFTRAG) or "kombination" in f:
        if f.startswith(_RECHENAUFTRAG):
            return "kariert", 6 * KAESTCHEN, "rechne"
        return "kariert", 6 * KAESTCHEN, "rechne, dann Antwortsatz"
    woerter = len(loesung(k).split())
    if woerter > 14:
        return "linien", 4 * ZEILE, "in zwei bis drei Sätzen"
    return "linien", 2 * ZEILE, "in einem Satz"


def feld_hoehe(k: Karte) -> int:
    """Height of the field of a card (see aufgabe)."""
    return aufgabe(k)[1]


def _linien(p, x: float, y: float, breite: float, hoehe: float) -> None:
    """Writing lines as in a notebook, one every ZEILE mm."""
    p.set_draw_color(190, 200, 215)
    p.set_line_width(0.2)
    for j in range(1, int(hoehe // ZEILE) + 1):
        p.line(x, y + j * ZEILE, x + breite, y + j * ZEILE)
    p.set_draw_color(0, 0, 0)


def _kariert(p, x: float, y: float, breite: float, hoehe: float) -> None:
    """A squared field (light grey lines every 5 mm)."""
    spalten = int(breite // KAESTCHEN)
    breite = spalten * KAESTCHEN
    p.set_draw_color(190, 200, 215)
    p.set_line_width(0.15)
    for j in range(int(hoehe // KAESTCHEN) + 1):
        p.line(x, y + j * KAESTCHEN, x + breite, y + j * KAESTCHEN)
    for j in range(spalten + 1):
        p.line(x + j * KAESTCHEN, y, x + j * KAESTCHEN, y + hoehe)
    p.set_draw_color(0, 0, 0)


def _qr(p, url: str, x: float, y: float, seite: float) -> None:
    """A QR code of [url] (segno, as for „App verbinden“), drawn as squares,
    and clickable as well."""
    import segno
    q = segno.make(url, error="m")
    matrix = list(q.matrix_iter(border=2))
    modul = seite / len(matrix)
    p.set_fill_color(0, 0, 0)
    for r, reihe in enumerate(matrix):
        for c, dunkel in enumerate(reihe):
            if dunkel:
                p.rect(x + c * modul, y + r * modul, modul, modul, style="F")
    p.link(x, y, seite, seite, url)


def _vokabeln(p, d: Dokument, leer: bool) -> None:
    p.set_font("DejaVu", "", 10)
    with p.table(text_align="LEFT", first_row_as_headings=True, line_height=7,
                 borders_layout="HORIZONTAL_LINES", padding=1) as t:
        r = t.row()
        r.cell(d.vokabeln[0].sprache or "Fremdsprache")
        r.cell("Deutsch")
        for v in d.vokabeln:
            r = t.row()
            r.cell(v.fremd)
            r.cell("" if leer else v.deutsch)
    p.set_font("DejaVu", "", 11)
    p.ln(3)
