import subprocess
from datetime import date

import pytest

import heftpilot_format as fmt
from heftpilot_server.export import exportieren
from heftpilot_server.importer import ImportFehler, importieren
from heftpilot_server.models import Karte, Klasse
from heftpilot_server.pakete import bauen, vergleichen

KLASSE = "gap-2026-27-5c"
HEUTE = date(2026, 10, 9)

# a card with gaps and wrong answers: the parser keeps luecken before falsch,
# JSONB on PostgreSQL does not – the rebuild from the database must
LUECKEN_MD = """---
fach: biologie
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-06
nummer: 3
quelle: tafel
titel: Zellen
---

# Zellen

Alle Lebewesen bestehen aus Zellen.

## Karten

- F: Woraus bestehen alle Lebewesen?
  id: lebewesen
  X: Aus Steinen. | Aus Wasser.
  A: Aus [Zellen].
"""


@pytest.fixture
def inhalte_mehr(inhalte):
    k = inhalte / "2026-27" / "5" / "5c" / "biologie"
    k.mkdir()
    (k / "2026-10-06-zellen.md").write_text(LUECKEN_MD, encoding="utf-8")
    # vocabulary book 2 (format 7): page 1 again, `heft: 2`
    e = inhalte / "2026-27" / "5" / "5c" / "englisch"
    zwei = (e / "vokabeln-s01.md").read_text(encoding="utf-8").replace(
        "heftseite: 1", "heft: 2\nheftseite: 1").replace(
        "| Welcome | Willkommen |  |", "| school | Schule |  |")
    (e / "vokabeln-h2-s01.md").write_text(zwei, encoding="utf-8")
    return inhalte


def _md_dateien(wurzel):
    return {p.relative_to(wurzel).as_posix(): p.read_bytes()
            for p in wurzel.rglob("*.md")}


def test_rundreise_import_export_ergibt_die_quelldateien(s, inhalte_mehr, tmp_path):
    importieren(s, inhalte_mehr)
    ziel = tmp_path / "export"
    exportieren(s, KLASSE, ziel)
    assert _md_dateien(ziel) == _md_dateien(inhalte_mehr)


def test_rundreise_behaelt_zugang_klasse(s, inhalte, tmp_path):
    # the default is written too: otherwise the mirror drops the line
    datei = inhalte / "2026-27" / "5" / "5c" / "klasse.md"
    datei.write_text(datei.read_text(encoding="utf-8").replace(
        "zugang: familie", "zugang: klasse"), encoding="utf-8")
    importieren(s, inhalte)
    exportieren(s, KLASSE, tmp_path / "export")
    assert _md_dateien(tmp_path / "export") == _md_dateien(inhalte)


def test_rundreise_herkunft_und_ki(s, inhalte_mehr, tmp_path):
    """herkunft: and ki: go into the database and back out unchanged; without
    them nothing extra is written (the default comes from the header)."""
    from heftpilot_server.models import Dokument
    datei = inhalte_mehr / "2026-27" / "5" / "5c" / "biologie" / "2026-10-06-zellen.md"
    datei.write_text(datei.read_text(encoding="utf-8").replace(
        "quelle: tafel\n", "quelle: tafel\nherkunft: lehrkraft\nki: Claude\n"), encoding="utf-8")
    importieren(s, inhalte_mehr)
    d = s.query(Dokument).filter(Dokument.titel == "Zellen").one()
    assert (d.herkunft, d.ki_unterstuetzt, d.ki_modell) == ("lehrkraft", True, "Claude")
    andere = s.query(Dokument).filter(Dokument.titel != "Zellen").all()
    assert {x.herkunft for x in andere} == {"abschrift"} and not any(x.ki_unterstuetzt
                                                                      for x in andere)
    exportieren(s, KLASSE, tmp_path / "export")
    assert _md_dateien(tmp_path / "export") == _md_dateien(inhalte_mehr)


def test_herkunft_und_ki_werden_geprueft(inhalte):
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-02-luftbilder.md"
    original = datei.read_text(encoding="utf-8")
    for zeile, meldung in (("herkunft: geklaut", "herkunft: eins von"),
                           ("ki: " + "x" * 61, "ki: Name des KI-Programms"),
                           ("herkunft: ki-entwurf\nki: Claude", None)):
        datei.write_text(original.replace("\ntitel:", f"\n{zeile}\ntitel:", 1), encoding="utf-8")
        b = fmt.Bericht(inhalte)
        fmt.datei_lesen(inhalte, datei, b)
        if meldung:
            assert any(meldung in f for f in b.fehler), b.fehler
        else:
            assert not b.fehler, b.fehler


def test_export_unbekannte_klasse(s, inhalte, tmp_path):
    importieren(s, inhalte)
    with pytest.raises(LookupError):
        exportieren(s, "xyz-2026-27-5a", tmp_path)


def test_pakete_aus_der_datenbank_wie_aus_dem_markdown(s, inhalte_mehr, tmp_path):
    importieren(s, inhalte_mehr)
    b = fmt.Bericht(inhalte_mehr)
    fmt.pakete_bauen(inhalte_mehr, fmt.repo_lesen(inhalte_mehr, b), tmp_path / "md",
                     fmt.Bericht(inhalte_mehr), HEUTE)
    ordner = bauen(s, KLASSE, inhalte_mehr, tmp_path / "db", HEUTE, mit_gliederung=False)
    assert ordner == tmp_path / "db" / "2026-27" / "5c"
    assert sorted(p.name for p in ordner.iterdir()) == [
        "arbeitsblaetter.tsv", "biologie.json", "englisch.json", "geographie.json",
        "heftpilot-import.zip", "index.json", "katalog.json", "pakete"]
    assert vergleichen(tmp_path / "md" / "2026-27" / "5c", ordner) == []


def test_vergleich_findet_unterschiede(s, inhalte_mehr, tmp_path):
    importieren(s, inhalte_mehr)
    vorher = bauen(s, KLASSE, inhalte_mehr, tmp_path / "a", HEUTE)
    karte = s.query(Karte).filter_by(schluessel="lebewesen").one()
    karte.extra = {"falsch": karte.extra["falsch"], "luecken": karte.extra["luecken"]}
    s.commit()
    gleich = bauen(s, KLASSE, inhalte_mehr, tmp_path / "b", HEUTE)
    assert vergleichen(vorher, gleich) == []          # key order does not matter
    karte.antwort = "Aus Zellen!"
    s.commit()
    anders = bauen(s, KLASSE, inhalte_mehr, tmp_path / "c", HEUTE)
    u = vergleichen(vorher, anders)
    assert "pakete/biologie.zip: biologie-2026-10-06.json unterscheidet sich" in u
    # the package version changes too, but the comparison looks at the content
    assert not any("englisch" in z for z in u)


def test_stand_ist_die_letzte_aenderung_nicht_der_bautag(s, inhalte_mehr, tmp_path):
    """A rebuild days later changes nothing for unchanged content: the
    „Stand“ of each list and the version of each package stay (the app
    showed the day of the build on every notebook before)."""
    import json
    from datetime import timedelta
    importieren(s, inhalte_mehr)
    a = bauen(s, KLASSE, inhalte_mehr, tmp_path / "a", HEUTE)
    b = bauen(s, KLASSE, inhalte_mehr, tmp_path / "b", HEUTE + timedelta(days=5))
    ka, kb = (json.loads((x / "katalog.json").read_text(encoding="utf-8")) for x in (a, b))
    assert [(p["id"], p["stand"], p["version"]) for p in ka["pakete"]] == \
        [(p["id"], p["stand"], p["version"]) for p in kb["pakete"]]
    heute_de = (HEUTE + timedelta(days=5)).strftime("%d.%m.%Y")
    import zipfile
    with zipfile.ZipFile(b / "pakete" / "englisch.zip") as z:
        texte = [z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".json")]
    assert texte and not any(f"Stand {heute_de}" in t for t in texte)


def test_katalog_mit_kontakt(s, inhalte_mehr, tmp_path, monkeypatch):
    """The public contact for „Problem melden“ in the app: HEFTPILOT_KONTAKT,
    else the reply address of the mails; added field, format unchanged."""
    import json
    importieren(s, inhalte_mehr)
    ordner = bauen(s, KLASSE, inhalte_mehr, tmp_path / "a", HEUTE)
    katalog = json.loads((ordner / "katalog.json").read_text(encoding="utf-8"))
    assert katalog["kontakt"] == "info@heftpilot.de" and katalog["format"] == fmt.KATALOG_FORMAT
    monkeypatch.setenv("HEFTPILOT_KONTAKT", "hilfe@example.org")
    ordner = bauen(s, KLASSE, inhalte_mehr, tmp_path / "b", HEUTE)
    assert json.loads((ordner / "katalog.json").read_text(encoding="utf-8"))["kontakt"] == \
        "hilfe@example.org"
    # the comparison with a build from the Markdown ignores it
    assert vergleichen(tmp_path / "a" / "2026-27" / "5c", ordner) == []


# ----------------------------------------------------- older repo states

def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                    "-C", str(repo), *args], check=True, capture_output=True)


def _kopf(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(inhalte):
    _git(inhalte, "init", "-q", "-b", "main")
    _git(inhalte, "add", "-A")
    _git(inhalte, "commit", "-q", "-m", "erster Stand")
    return inhalte


def test_import_merkt_sich_den_commit(s, repo):
    importieren(s, repo)
    k = s.query(Klasse).filter_by(ordner=KLASSE).one()
    assert k.letzter_import_commit == _kopf(repo)
    assert k.rumpf_markdown.startswith("# Klasse 5c")


def test_import_verweigert_aelteren_stand(s, repo):
    alt = _kopf(repo)
    datei = repo / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    datei.write_text(datei.read_text(encoding="utf-8") + "| yes | ja |  |\n",
                     encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "neues Wort")
    importieren(s, repo)
    _git(repo, "checkout", "-q", alt)
    with pytest.raises(ImportFehler) as f:
        importieren(s, repo)
    assert "älter als" in f.value.fehler[0]
    # nothing changed: the new word is still there
    k = s.query(Klasse).filter_by(ordner=KLASSE).one()
    assert k.letzter_import_commit != alt
    # on purpose it goes
    importieren(s, repo, erzwingen=True)
    assert s.query(Klasse).filter_by(ordner=KLASSE).one().letzter_import_commit == alt


def test_import_verweigert_fremden_stand(s, repo, tmp_path):
    importieren(s, repo)
    _git(repo, "checkout", "-q", "--orphan", "anders")
    _git(repo, "commit", "-q", "-m", "ohne gemeinsame Geschichte")
    with pytest.raises(ImportFehler) as f:
        importieren(s, repo)
    assert "nicht der Nachfolger" in f.value.fehler[0]


def test_import_neuerer_stand_geht(s, repo):
    importieren(s, repo)
    (repo / "notiz.txt").write_text("x", encoding="utf-8")
    _git(repo, "add", "notiz.txt")
    _git(repo, "commit", "-q", "-m", "weiter")
    e = importieren(s, repo)
    assert e.unveraendert == 2
