"""Mirror of a db class into its class repo (MCP part M3c)."""
import subprocess

import pytest
from sqlalchemy import select

from heftpilot_server import entwuerfe, konten, spiegel
from heftpilot_server.importer import importieren
from heftpilot_server.models import Klasse, Person

from test_entwuerfe import NEU

KLASSE = "gap-2026-27-5c"
MAIL = "elternteil@example.org"
AUTOR = "Michael Steigemann <6681516+buhao75@users.noreply.github.com>"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout


@pytest.fixture
def klon(s, inhalte, tmp_path):
    """The class repo as a remote (bare) and a writable clone of it."""
    importieren(s, inhalte)
    konten.anlegen(s, MAIL, "Elternteil", KLASSE)
    konten.moderator(s, MAIL, KLASSE)
    quelle = tmp_path / "quelle"
    subprocess.run(["cp", "-r", str(inhalte), str(quelle)], check=True)
    git(quelle, "init", "-q", "-b", "main")
    git(quelle, "-c", "user.name=T", "-c", "user.email=t@example.org", "add", "-A")
    git(quelle, "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-q", "-m", "x")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(quelle), str(bare)], check=True)
    wurzel = tmp_path / "spiegel"
    wurzel.mkdir()
    subprocess.run(["git", "clone", "-q", str(bare), str(wurzel / "heftpilot_klasse")],
                   check=True)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"
    s.commit()
    return k, wurzel / "heftpilot_klasse", bare


def test_spiegeln_schreibt_committet_pusht(s, klon, inhalte):
    k, repo, bare = klon
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    assert spiegel.spiegeln(s, k, repo, AUTOR) is None          # same as the repo
    e, _ = entwuerfe.speichern(s, pid, k, inhalte, "englisch/vokabeln-s02.md", NEU)
    entwuerfe.freigeben(s, pid, e, inhalte, ohne_scan_bestaetigt=True)
    s.commit()
    zeile = spiegel.spiegeln(s, k, repo, AUTOR)
    assert "1 Datei(en): englisch/vokabeln-s02.md" in zeile
    assert (repo / "2026-27/5/5c/englisch/vokabeln-s02.md").read_text(encoding="utf-8") == NEU
    log = git(bare, "log", "-1", "--format=%an <%ae>|%s")
    assert log.strip() == f"{AUTOR}|Heftpilot: Stand aus der Datenbank (1 Datei(en))"
    assert (repo / "2026-27/5/5c/geographie/medien/bild.jpg").exists()   # media untouched


def test_entfernter_eintrag_verschwindet_und_nur_der_klassenordner(s, klon):
    k, repo, bare = klon
    from heftpilot_server.models import Dokument
    d = s.scalar(select(Dokument).where(Dokument.schluessel == "englisch/vokabeln-s01"))
    s.delete(d)
    s.commit()
    (repo / "NOTIZ.md").write_text("bleibt\n", encoding="utf-8")
    zeile = spiegel.spiegeln(s, k, repo, AUTOR, push=False)
    assert "englisch/vokabeln-s01.md" in zeile
    assert not (repo / "2026-27/5/5c/englisch/vokabeln-s01.md").exists()
    assert "?? NOTIZ.md" in git(repo, "status", "--porcelain")    # not committed


def test_nur_db_klassen_und_autor_noetig(s, klon, tmp_path):
    k, repo, _ = klon
    with pytest.raises(spiegel.SpiegelFehler, match="Vorname Nachname"):
        spiegel.spiegeln(s, k, repo, "niemand")
    k.quelle = "git"
    s.commit()
    with pytest.raises(spiegel.SpiegelFehler, match="Quelle git"):
        spiegel.spiegeln(s, k, repo, AUTOR)
    k.quelle = "db"
    s.commit()
    assert spiegel.alle(s, tmp_path / "leer", AUTOR) == [
        f"{KLASSE}: kein Klon unter {tmp_path / 'leer'} – übersprungen"]
