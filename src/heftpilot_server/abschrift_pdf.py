"""„Zum Abschreiben“ as a PDF (11.11.2026): the entries of a time span, as
on the page `zeitraum_abschreiben.html` – notebook by notebook, text and vocabulary
tables, no cards, no photos – to save, print or pass on to a child who
missed school.

fpdf2 (LGPL, pure Python) with DejaVu Sans, so umlauts, „ “ and − come out
right; the Docker image has the font (fonts-dejavu-core).
"""
import html
import logging
import re
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

SCHRIFTEN = [Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/dejavu")]


class PdfFehler(Exception):
    pass


def _schrift() -> Path:
    for ordner in SCHRIFTEN:
        if (ordner / "DejaVuSans.ttf").is_file() and (ordner / "DejaVuSans-Bold.ttf").is_file():
            return ordner
    raise PdfFehler("Für das PDF fehlt die Schrift DejaVu Sans auf dem Server.")


_TABELLE = re.compile(r"(<table\b.*?</table>)", re.S)


def _zellen(teil: str) -> list[list[str]]:
    """Rows of an HTML table as plain text (bold and the like dropped)."""
    zeilen = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", teil, re.S):
        zeilen.append([html.unescape(re.sub(r"<[^>]+>", "", z)).strip()
                       for z in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", tr, re.S)])
    return [z for z in zeilen if z]


def _tabelle(p, zeilen: list[list[str]]) -> None:
    """A table with fpdf2's own table: columns that wrap, the first row bold,
    left aligned (write_html set every cell bold and justified, or gave up)."""
    breite = max(len(z) for z in zeilen)
    p.set_font("DejaVu", "", 10)
    with p.table(text_align="LEFT", first_row_as_headings=True, line_height=5.5,
                 borders_layout="HORIZONTAL_LINES", padding=1) as t:
        for z in zeilen:
            r = t.row()
            for zelle in z + [""] * (breite - len(z)):
                r.cell(zelle)
    p.set_font("DejaVu", "", 11)
    p.ln(2)


def _text(p, text: str, stile: dict, notfall) -> None:
    """HTML of an entry: tables with `_tabelle`, the rest with write_html."""
    for teil in _TABELLE.split(text):
        if not teil.strip():
            continue
        if teil.startswith("<table"):
            zeilen = _zellen(teil)
            if zeilen:
                _tabelle(p, zeilen)
            continue
        try:
            p.write_html(teil, tag_styles=stile)
        except Exception:                      # noqa: BLE001 – one part as plain text
            log.exception("PDF: Teil als einfacher Text")
            p.set_x(p.l_margin)
            notfall(html.unescape(re.sub(r"<[^>]+>", " ", teil)).strip())


def pdf(klasse_name: str, von: date, bis: date, hefte: dict) -> bytes:
    """[hefte]: notebook name → [(day, how, entry, text as HTML, with
    hints)] – notebook by notebook, to copy one after the other (as on the
    page „Zum Abschreiben“)."""
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    from heftpilot_server.lesen import WOCHENTAGE, datum_de

    ordner = _schrift()
    p = FPDF(format="A4")
    p.set_auto_page_break(True, margin=15)
    p.set_margins(18, 15, 18)
    p.add_font("DejaVu", "", str(ordner / "DejaVuSans.ttf"))
    p.add_font("DejaVu", "B", str(ordner / "DejaVuSans-Bold.ttf"))
    # italics as normal text (the pages show nothing in italics, LRS)
    p.add_font("DejaVu", "I", str(ordner / "DejaVuSans.ttf"))
    p.add_font("DejaVu", "BI", str(ordner / "DejaVuSans-Bold.ttf"))
    p.set_title(f"Zum Nachtragen – Klasse {klasse_name}")
    p.set_creator("Heftpilot")
    p.add_page()

    def zeile(hoehe: float, text: str):
        # back to the left margin afterwards (fpdf2 stays at the right edge)
        p.multi_cell(0, hoehe, text, new_x="LMARGIN", new_y="NEXT")
    p.set_font("DejaVu", "B", 16)
    zeitraum = (f"{WOCHENTAGE[von.weekday()]}, {datum_de(von)}" if von == bis
                else f"{datum_de(von)} bis {datum_de(bis)}")
    zeile(8, f"Zum Nachtragen ins Heft – Klasse {klasse_name}")
    p.set_font("DejaVu", "", 11)
    zeile(6, zeitraum)
    p.ln(4)
    if not hefte:
        zeile(6, "In dieser Zeit ist nichts Neues dazugekommen.")
    for heft, liste in hefte.items():
        p.set_font("DejaVu", "B", 14)
        p.set_text_color(37, 99, 235)
        zeile(8, heft)
        p.set_text_color(0, 0, 0)
        p.ln(1)
        for tag, wie, d, text, hinweise in liste:
            p.set_font("DejaVu", "B", 12)
            zeile(7, d.titel)
            p.set_font("DejaVu", "", 9)
            woher = f"{WOCHENTAGE[tag.weekday()]}, {datum_de(tag)}"
            if d.heftseite:
                woher += f" · S. {d.heftseite}"
            if wie != "im Unterricht":
                woher += f" · {wie}"
            p.set_text_color(91, 100, 114)
            zeile(5, woher)
            p.set_text_color(0, 0, 0)
            p.set_font("DejaVu", "", 11)
            if text:
                # pictures stay on the page of the entry (fpdf2 would load
                # them from a path); a part fpdf2 cannot lay out comes as
                # plain text instead of failing the whole PDF
                _text(p, re.sub(r"<img\b[^>]*>", "", text),
                      {"h2": FontFace(size_pt=12, emphasis="BOLD"),
                       "h3": FontFace(size_pt=11, emphasis="BOLD")},
                      lambda t: zeile(6, t))
            if d.vokabeln:
                kopf = [d.vokabeln[0].sprache or "Fremdsprache", "Deutsch"] + \
                    (["Hinweis"] if hinweise else [])
                _tabelle(p, [kopf] + [[v.fremd, v.deutsch] + ([v.hinweis or ""] if hinweise
                                                               else []) for v in d.vokabeln])
            p.ln(4)
    return bytes(p.output())
