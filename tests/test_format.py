import heftpilot_format as fmt


def test_repo_lesen_liefert_eintraege_und_klassen_id(inhalte):
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)
    assert b.fehler == []
    assert sorted(e["art"] for e in eintraege) == ["eintrag", "klasse", "vokabeln"]
    geo = next(e for e in eintraege if e["art"] == "eintrag")
    assert fmt.klassen_id(inhalte, geo["datei"]) == "gap-2026-27-5c"
    assert [k[0] for k in geo["karten"]][1] == "Schräg oder senkrecht?"
    assert geo["arbeitsblaetter"][0]["recht"] == "selbst"


def test_server_datei_liegt_unter_jahrgang_und_fach(inhalte):
    # format 8: only the file name in the text; the class folder keeps its
    # name over all school years, so grade and subject are folders below it
    b = fmt.Bericht(inhalte)
    geo = next(e for e in fmt.repo_lesen(inhalte, b) if e["art"] == "eintrag")
    assert geo["arbeitsblaetter"][0]["server"] == "5/geographie/blatt.pdf"
    assert not any("blatt.pdf" in z for z in b.warnungen)   # found locally
    datei = geo["datei"]
    datei.write_text(datei.read_text(encoding="utf-8").replace(
        "server:blatt.pdf", "server:geo/blatt.pdf"), encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("nur der Dateiname" in z and "geo/blatt.pdf" in z for z in b.fehler)


def test_fach_nur_aus_der_faecherliste(inhalte):
    # the folder name goes into keys and media paths: a typo is an error
    alt = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-02-luftbilder.md"
    neu = inhalte / "2026-27" / "5" / "5c" / "geografie" / alt.name
    neu.parent.mkdir()
    neu.write_text(alt.read_text(encoding="utf-8").replace(
        "fach: geographie", "fach: geografie"), encoding="utf-8")
    alt.unlink()
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("Fach „geografie“ gibt es nicht" in z for z in b.fehler)
    assert fmt.fachname("natur-und-technik") == "Natur und Technik"


def test_fehler_mit_pfad_relativ_zum_repo(inhalte):
    datei = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s02.md"
    datei.write_text("---\nfach: englisch\nart: vokabeln\nname: Max\n---\n",
                     encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("2026-27" in z and "name" in z and "nicht vorgesehen" in z
               for z in b.fehler)
    assert all(str(inhalte) not in z for z in b.fehler)


def test_fehlende_pflichtangabe_meldet_statt_abzustuerzen(inhalte, tmp_path):
    datei = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    datei.write_text(datei.read_text(encoding="utf-8").replace("fach: englisch\n", ""),
                     encoding="utf-8")
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)          # was: KeyError 'fach'
    assert any("Angabe fehlt im Kopf: fach" in z for z in b.fehler)
    assert all(e["datei"] != datei for e in eintraege)
    # what bauen.py does next (build before printing errors) works as well
    fmt.pakete_bauen(inhalte, eintraege, tmp_path, fmt.Bericht(inhalte))
    fmt.app_schluessel(inhalte, eintraege)


def test_medium_adresse_und_youtube(inhalte, tmp_path):
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-02-luftbilder.md"
    b = fmt.Bericht(inhalte)
    assert fmt.medium(inhalte, "B", 'https://x.de/a.jpg "Quelle: x"', datei, b) is None
    assert fmt.medium(inhalte, "B", 'youtube:V5k3aKdhpYk "Quelle: x"', datei, b) is None
    v = fmt.medium(inhalte, "V", 'youtube:V5k3aKdhpYk "Quelle: YouTube"', datei, b)
    assert v == {"art": "youtube", "id": "V5k3aKdhpYk", "quelle": "YouTube"}
    assert len(b.fehler) == 2


def test_doppelte_vokabel_ueber_dateien_nur_hinweis(inhalte):
    k = inhalte / "2026-27" / "5" / "5c" / "englisch"
    text = (k / "vokabeln-s01.md").read_text(encoding="utf-8")
    (k / "vokabeln-s02.md").write_text(text.replace("heftseite: 1", "heftseite: 2"),
                                       encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert b.fehler == [] and any("steht auch in" in z for z in b.warnungen)


GEO = ("2026-27", "5", "5c", "geographie", "2026-10-02-luftbilder.md")


def _karten(inhalte, alt, neu):
    datei = inhalte.joinpath(*GEO)
    datei.write_text(datei.read_text(encoding="utf-8").replace(alt, neu), encoding="utf-8")
    b = fmt.Bericht(inhalte)
    e = fmt.datei_lesen(inhalte, datei, b)
    return e["karten"], b


def test_id_vor_und_nach_der_antwort(inhalte):
    karten, b = _karten(inhalte, "  A: Einen Blick",
                        "  id: luftbild\n  A: Einen Blick")
    assert b.fehler == [] and karten[0][3] == "luftbild"
    karten, b = _karten(inhalte, "  A: Nachzeichnen.", "  A: Nachzeichnen.\n  id: zur-karte")
    assert b.fehler == [] and karten[2][3] == "zur-karte" and karten[1][3] is None
    assert fmt.karte_schluessel(karten[0][0], karten[0][3]) == "luftbild"
    assert len(fmt.karte_schluessel(karten[1][0], None)) == 64


def test_id_ungueltig_oder_doppelt(inhalte):
    _, b = _karten(inhalte, "  A: Einen Blick", "  id: Luft Bild\n  A: Einen Blick")
    assert any("id: nur Kleinbuchstaben" in z for z in b.fehler)
    _, b = _karten(inhalte, "  id: Luft Bild\n", "  id: a\n")
    _, b = _karten(inhalte, "  A: Nachzeichnen.", "  A: Nachzeichnen.\n  id: a")
    assert any("id doppelt: a" in z for z in b.fehler)


def test_gleiche_frage_zweimal_braucht_id(inhalte):
    doppelt = "- F: Was zeigt ein Luftbild?\n  A: Die Erde von oben.\n"
    _, b = _karten(inhalte, "- F: Wie wird", doppelt + "- F: Wie wird")
    assert any("Frage doppelt" in z for z in b.fehler)
    _, b = _karten(inhalte, "  A: Die Erde von oben.", "  A: Die Erde von oben.\n  id: zweite")
    assert b.fehler == []


def test_id_vorschlag():
    assert fmt.id_vorschlag("Was zeigt ein Luftbild?") == "was-zeigt-ein-luftbild"
    assert fmt.id_vorschlag("Schräg- oder Senkrechtluftbild? Größe!") \
        == "schraeg-oder-senkrechtluftbild-groesse"
    lang = fmt.id_vorschlag("Diese Drohne fliegt schräg über ein Dorf. Was siehst du jetzt?")
    assert len(lang) <= 40 and not lang.endswith("-") and fmt.KARTEN_ID.match(lang)
    assert fmt.id_vorschlag("Was zeigt ein Luftbild?", {"was-zeigt-ein-luftbild"}) \
        == "was-zeigt-ein-luftbild-2"
    assert fmt.id_vorschlag("???") == "karte"


def test_ids_ergaenzen_nur_wo_es_fehlt(inhalte):
    datei = inhalte.joinpath(*GEO)
    text = datei.read_text(encoding="utf-8").replace(
        "  A: Nachzeichnen.", "  id: zur-karte\n  A: Nachzeichnen.")
    neu, n = fmt.ids_ergaenzen(text.replace("\n", "\r\n"))
    assert n == 2 and "\r\n  id: was-zeigt-ein-luftbild\r\n" in neu
    assert "\n  id: schraeg-oder-senkrecht\r\n  B: medien/bild.jpg" in neu
    assert neu.count("id: zur-karte") == 1
    datei.write_bytes(neu.encode("utf-8"))
    b = fmt.Bericht(inhalte)
    e = fmt.datei_lesen(inhalte, datei, b)
    assert b.fehler == [] and not any("ohne id" in z for z in b.warnungen)
    assert [k[3] for k in e["karten"]] == ["was-zeigt-ein-luftbild",
                                           "schraeg-oder-senkrecht", "zur-karte"]
    assert fmt.ids_ergaenzen(neu) == (neu, 0)


def test_vokabeln_vom_arbeitsblatt_mit_datum_statt_seite(inhalte):
    k = inhalte / "2026-27" / "5" / "5c" / "englisch"
    blatt = (k / "vokabeln-s01.md").read_text(encoding="utf-8").replace(
        "heftseite: 1\n", "quelle: arbeitsblatt\n").replace("Welcome | Willkommen", "cat | Katze")
    (k / "unit-1-woerter.md").write_text(blatt, encoding="utf-8")
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)
    assert b.fehler == []
    vok = sorted((e for e in eintraege if e["art"] == "vokabeln"), key=fmt.vokabel_reihenfolge)
    assert [e["datei"].name for e in vok] == ["vokabeln-s01.md", "unit-1-woerter.md"]
    (k / "unit-1-woerter.md").write_text(blatt.replace("datum: 2026-09-22\n", ""),
                                         encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("fehlt im Kopf: datum" in z for z in b.fehler)


def test_luecke_und_falsche_antworten(inhalte):
    karten, b = _karten(inhalte, "  A: Einen Blick von oben auf die Erde.",
                        "  A: Einen Blick von [oben] auf die [Erde].\n"
                        "  X: Einen Blick von der Seite | Einen Blick unter die Erde")
    assert b.fehler == []
    frage, antwort, _m, _id, pruefung = karten[0]
    assert antwort == "Einen Blick von oben auf die Erde."
    assert pruefung == {"luecken": ["oben", "Erde"],
                        "falsch": ["Einen Blick von der Seite", "Einen Blick unter die Erde"]}
    assert karten[1][4] == {}


def test_luecke_und_x_fehler(inhalte):
    _, b = _karten(inhalte, "  A: Einen Blick", "  A: Einen [Blick")
    assert any("paarweise" in z for z in b.fehler)
    _, b = _karten(inhalte, "  A: Einen [Blick", "  A: Einen [B]lick")
    assert any("zwei Buchstaben" in z for z in b.fehler)
    _, b = _karten(inhalte, "  A: Einen [B]lick von oben auf die Erde.",
                   "  A: Erde\n  X: erde | Mond")
    assert any("richtige Antwort" in z for z in b.fehler)
    _, b = _karten(inhalte, "  X: erde | Mond", "  X: Mond | mond")
    assert any("doppelt" in z for z in b.fehler)
    _, b = _karten(inhalte, "  X: Mond | mond", "  X:")
    assert any("braucht falsche" in z for z in b.fehler)


def test_vokabelschluessel_beide_seiten():
    assert fmt.vokabel_schluessel("sie", "she") != fmt.vokabel_schluessel("sie", "they")
    assert fmt.vokabel_schluessel(" Colour ", "Farbe") == "colour=farbe"


def test_app_schluessel_wie_die_app(inhalte):
    k = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    k.write_text(k.read_text(encoding="utf-8") + "| she | sie | eine Person |\n",
                 encoding="utf-8")
    b = fmt.Bericht(inhalte)
    zeilen = fmt.app_schluessel(inhalte, fmt.repo_lesen(inhalte, b))
    app = {z[1]: z for z in zeilen}
    # 'sie' is ambiguous now: the hint goes into the question, as in the app
    assert "Deutsch → Englisch::sie (mehrere Personen)" in app
    assert "Deutsch → Englisch::sie (eine Person)" in app
    assert app["Englisch → Deutsch::they"][4] == "they=sie"
    karte = app["Geographie: Luftbilder::Was zeigt ein Luftbild?"]
    assert karte[:4] == ("gap-2026-27-5c", karte[1], "karte",
                         "geographie/2026-10-02-luftbilder")
    assert len(zeilen) == 2 * 3 + 3


def _listen(ziel):
    import json
    import zipfile
    with zipfile.ZipFile(ziel / "2026-27" / "5c" / "heftpilot-import.zip") as z:
        return {n: json.loads(z.read(n)) for n in z.namelist() if n.endswith(".json")}


def test_paket_mit_stabilen_schluesseln_datum_und_seiten(inhalte, tmp_path):
    """Format version 6: every card carries the server keys, every list the
    newest notebook date, every vocabulary page is a chapter."""
    assert fmt.FORMAT_VERSION == 10
    b = fmt.Bericht(inhalte)
    fmt.pakete_bauen(inhalte, fmt.repo_lesen(inhalte, b), tmp_path, b)
    listen = _listen(tmp_path)
    hin, zur = listen["englisch-deutsch.json"], listen["deutsch-englisch.json"]
    assert hin["words"][1] == {
        "word": "they", "definition": "sie", "dokument": "englisch/vokabeln-s01",
        "schluessel": "they=sie", "richtung": "hin"}
    assert zur["words"][1]["richtung"] == "zurueck"
    assert zur["words"][1]["schluessel"] == "they=sie"
    assert hin["subsets"] == [{"from": 0, "to": 1, "dokument": "englisch/vokabeln-s01",
                               "titel": "Heft S. 1"}]
    assert hin["datum"] == "2026-09-22"
    eintrag = listen["geographie-2026-10-02.json"]
    assert eintrag["datum"] == "2026-10-02"
    w = eintrag["words"][0]
    assert w["dokument"] == "geographie/2026-10-02-luftbilder"
    assert w["schluessel"] == fmt.karte_schluessel("Was zeigt ein Luftbild?")
    assert "richtung" not in w


def test_paket_schluessel_passen_zu_app_schluessel(inhalte, tmp_path):
    """The app maps 'list title::question' to the keys of the new packages –
    the same table app-schluessel gives."""
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)
    fmt.pakete_bauen(inhalte, eintraege, tmp_path, b)
    aus_paket = {(f"{l['title']}::{w['word']}", w["dokument"], w["schluessel"])
                 for l in _listen(tmp_path).values() for w in l["words"]}
    tabelle = {(z[1], z[3], z[4]) for z in fmt.app_schluessel(inhalte, eintraege)}
    assert aus_paket == tabelle


def test_ab_klasse_1_mit_sachunterricht(inhalte):
    # primary school too: grade 2 with Heimat- und Sachunterricht
    k = inhalte / "2026-27" / "2" / "2a"
    (k / "heimat-und-sachunterricht").mkdir(parents=True)
    (k / "klasse.md").write_text("---\nart: klasse\nschuljahr: 2026/27\njahrgang: 2\n"
                                 "klasse: 2a\nschule: gap\n---\n", encoding="utf-8")
    (k / "heimat-und-sachunterricht" / "2026-10-07-igel.md").write_text(
        "---\nfach: heimat-und-sachunterricht\nart: eintrag\nschuljahr: 2026/27\n"
        "jahrgang: 2\nklasse: 2a\ndatum: 2026-10-07\ntitel: Der Igel\n---\n\n"
        "# Der Igel\n\nDer Igel hat Stacheln.\n\n## Karten\n\n"
        "- F: Was hat der Igel?\n  id: igel\n  A: [Stacheln]\n", encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert b.fehler == []
    assert fmt.fachname("heimat-und-sachunterricht") == "Heimat- und Sachunterricht"
    datei = k / "klasse.md"
    datei.write_text(datei.read_text(encoding="utf-8").replace("jahrgang: 2", "jahrgang: 14"),
                     encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("Schulstufe 1 bis 13" in f for f in b.fehler)


def test_heft_zwei_zaehlt_seiten_neu(inhalte, tmp_path):
    """Format version 7: `heft:` – vocabulary book 2 starts at page 1 again,
    its pages come after book 1 and are named "Heft 2 S. …"."""
    k = inhalte / "2026-27" / "5" / "5c" / "englisch"
    text = (k / "vokabeln-s01.md").read_text(encoding="utf-8")
    zwei = text.replace("heftseite: 1", "heft: 2\nheftseite: 1").replace(
        "| Welcome | Willkommen |  |", "| school | Schule |  |")
    (k / "vokabeln-h2-s01.md").write_text(zwei, encoding="utf-8")
    b = fmt.Bericht(inhalte)
    eintraege = fmt.repo_lesen(inhalte, b)
    assert b.fehler == []
    fmt.pakete_bauen(inhalte, eintraege, tmp_path, b)
    # one list per notebook (Katalog format 2): book 2 has a list of its own
    listen = _listen(tmp_path)
    eins, zwei_ = listen["englisch-h1-ohne-thema-deutsch.json"], \
        listen["englisch-h2-ohne-thema-deutsch.json"]
    assert eins["subsets"][0]["titel"] == "Heft S. 1"
    assert [t["titel"] for t in zwei_["subsets"]] == ["Heft 2 S. 1"]
    assert zwei_["subsets"][0]["dokument"] == "englisch/vokabeln-h2-s01"
    assert zwei_["description"].startswith("Heft 2 S. 1 · Stand")
    assert zwei_["ort"]["heft"] == 2 and zwei_["art"] == "vokabeln"
    # without the notebook in the file name: a hint; a wrong number: an error
    (k / "vokabeln-h2-s01.md").rename(k / "vokabeln-s01-neu.md")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("vokabeln-h2-s05.md" in z for z in b.warnungen)
    (k / "vokabeln-s01-neu.md").write_text(zwei.replace("heft: 2", "heft: zwei"),
                                           encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("heft: Nummer des Hefts" in z for z in b.fehler)


def test_text_als_yaml_ist_ein_fehler(inhalte):
    """13.11.2026: an AI program wrote the body as YAML (inhalt: |, karten:,
    - frage:) – it went through as a text without cards; now an error."""
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-02-luftbilder.md"
    kopf = datei.read_text(encoding="utf-8").split("\n---\n", 1)[0]
    datei.write_text(kopf + "\n---\n\ninhalt: |\n  # Luftbilder\n\n  Text.\n\nkarten:\n"
                     "  - frage: Was?\n    antwort: Das.\n", encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.repo_lesen(inhalte, b)
    assert any("als YAML" in z for z in b.fehler)


def test_ergaenzung_nicht_auf_der_karte_schluessel_bleibt():
    """22.11.2026: „ (Ergänzung)“ is for the moderators, not for the child –
    the app gets the question without it, the key stays on the original."""
    frage = "Ist 97 eine Primzahl? (Ergänzung)"
    schluessel = [{"dokument": "d", "schluessel": fmt.karte_schluessel(frage, None)}]
    liste = fmt.quizflow_liste("T", "B", [(frage, "Ja")], schluessel=schluessel)
    assert liste["words"][0]["word"] == "Ist 97 eine Primzahl?"
    assert liste["words"][0]["schluessel"] == fmt.karte_schluessel(frage, None)
    assert fmt.quizflow_liste("T", "B", [("Was ist eine Ergänzung?", "x")])["words"][0][
        "word"] == "Was ist eine Ergänzung?"
