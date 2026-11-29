"""heftpilot_format – parser and checks for the Markdown of a class repo.

One set of rules for everyone: `tools/bauen.py` in the class repo (checks
and app packages) and the server import use this package. The server never
runs code from a class repo; the repo only supplies data.

Standard library only, so `bauen.py` can use it without installing anything
(it finds `../heftpilot-server/src` or `HEFTPILOT_FORMAT`).
"""
from heftpilot_format.parser import (ARBEITSBLATT, BILD_ENDUNGEN, BILD_MAX,
                                     ERLAUBT, FAECHER, KARTEN_ID, KI_RESTE,
                                     MEDIEN_ARTEN, MEDIUM_ZEILE, PFLICHT,
                                     QUELLEN, RECHTE, SCHUL_KUERZEL,
                                     SCHULJAHR_DIR, SERVER_DATEI, SPALTEN_OK,
                                     YOUTUBE_ID, ZUGAENGE, Bericht,
                                     app_schluessel, arbeitsblaetter,
                                     arbeitsblatt_erlaubt,
                                     bedeutungen, bilder_pruefen, datei_lesen,
                                     datei_schreiben,
                                     dokument_schluessel, fachname, heft_nr,
                                     heftseite_text,
                                     id_vorschlag, ids_ergaenzen,
                                     karte_schluessel, karten, klasse_kopf,
                                     luecken_lesen,
                                     klassen_id, kopf_lesen, medium,
                                     server_ablage,
                                     mit_hinweisen, normalisieren, repo_lesen,
                                     tabellen, titel_eintrag, titel_vokabeln,
                                     vokabel_reihenfolge, vokabel_schluessel)
from heftpilot_format.pakete import (KATALOG_FORMAT, gliederung_aus_koepfen, letzter_commit,
                                     pakete_bauen, quizflow_liste, thema_sortierung)

# raised when the format changes in a way bauen.py or the import must know
#   2: cards are (frage, antwort, medien, id); `id:` lines; keys
#   3: vocabulary files with `quelle: arbeitsblatt` have a date, no page
#   4: cards (frage, antwort, medien, id, pruefung): [gaps] and X: lines
#   5: the build of the app packages is here too (pakete_bauen), so
#      bauen.py and the server build from the database cannot drift apart
#   6: packages carry the stable keys per card (dokument, schluessel,
#      richtung), the newest notebook date per list and per vocabulary page
#      a chapter (subset with dokument and titel); jahrgang from 5
#   7: `heft:` in the header (notebook number, page numbers count per
#      notebook): chapters "Heft 2 S. 5", sections <fach>-h2-s05
#   8: `server:<datei>` is only a file name; it lies under <jahrgang>/<fach>/
#      of the class folder, which keeps its name over all school years
#   9: `thema:` and `themanummer:` in the header – the topic (chapter) of the
#      notebook an entry belongs to, numbered like chapters in a book
#  10: `R: richtig | auch richtig` instead of `A:` – a card with several
#      right answers (multiple choice, with `X:` for the wrong ones); the
#      packages carry them as `richtig`
FORMAT_VERSION = 10

__all__ = [
    "ARBEITSBLATT", "BILD_ENDUNGEN", "BILD_MAX", "ERLAUBT", "FAECHER",
    "FORMAT_VERSION", "KARTEN_ID", "KI_RESTE", "MEDIEN_ARTEN", "MEDIUM_ZEILE", "PFLICHT",
    "QUELLEN", "RECHTE", "SCHUL_KUERZEL", "SCHULJAHR_DIR", "SERVER_DATEI",
    "SPALTEN_OK", "YOUTUBE_ID", "ZUGAENGE", "Bericht", "app_schluessel",
    "arbeitsblaetter", "arbeitsblatt_erlaubt", "bedeutungen", "bilder_pruefen", "datei_lesen",
    "datei_schreiben",
    "dokument_schluessel", "fachname", "heft_nr", "heftseite_text", "id_vorschlag", "ids_ergaenzen",
    "karte_schluessel", "karten", "luecken_lesen",
    "klasse_kopf", "klassen_id", "kopf_lesen", "letzter_commit", "medium", "server_ablage",
    "mit_hinweisen", "normalisieren", "pakete_bauen", "quizflow_liste",
    "KATALOG_FORMAT", "gliederung_aus_koepfen", "thema_sortierung",
    "repo_lesen", "tabellen", "titel_eintrag",
    "titel_vokabeln", "vokabel_reihenfolge", "vokabel_schluessel",
]
