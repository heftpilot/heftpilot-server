import shutil

import pytest
from sqlalchemy import select

from heftpilot_server import cli, quellen
from heftpilot_server.models import Dokument, Klasse

DEMO_KLASSE = """---
art: klasse
schuljahr: 2026/27
jahrgang: 5
klasse: 5x
schule: demo
zugang: klasse
---

# Demo-Klasse 5x
"""
DEMO_VOKABELN = """---
fach: englisch
art: vokabeln
schuljahr: 2026/27
jahrgang: 5
klasse: 5x
heftseite: 1
titel: Farben
---

| Englisch | Deutsch | Hinweis |
|---|---|---|
| red | rot |  |
"""


@pytest.fixture
def wurzel(inhalte, tmp_path):
    """/srv/heftpilot/inhalte as on the Pi: the template repo (rules, demo
    class) and one private repo per class side by side."""
    w = tmp_path / "alle"
    w.mkdir()
    shutil.move(str(inhalte), w / "heftpilot_gap-2026-27-5c")
    vorlage = w / "heftpilot-inhalte"
    k = vorlage / "2026-27" / "5" / "5x"
    (k / "englisch").mkdir(parents=True)
    (k / "klasse.md").write_text(DEMO_KLASSE, encoding="utf-8")
    (k / "englisch" / "vokabeln-s01.md").write_text(DEMO_VOKABELN, encoding="utf-8")
    (vorlage / "MITMACHEN.md").write_text("# Mitmachen\n", encoding="utf-8")
    (w / "notizen").mkdir()                                   # no repo, ignored
    return w


def test_repos_klassen_regeln(wurzel, inhalte):
    assert [r.name for r in quellen.repos(wurzel)] == ["heftpilot-inhalte",
                                                      "heftpilot_gap-2026-27-5c"]
    assert quellen.repo_fuer("gap-2026-27-5c", wurzel).name == "heftpilot_gap-2026-27-5c"
    assert quellen.repo_fuer("demo-2026-27-5x", wurzel).name == "heftpilot-inhalte"
    assert quellen.repo_fuer("gap-2026-27-5a", wurzel) is None
    assert quellen.regeln(wurzel).name == "heftpilot-inhalte"
    # one repo directly still works (local development, tests)
    einzeln = wurzel / "heftpilot_gap-2026-27-5c"
    assert quellen.repos(einzeln) == [einzeln.resolve()]


def test_import_aller_repos(wurzel, s, monkeypatch, capsys):
    monkeypatch.setattr(cli, "sitzung", lambda: s)
    cli.main(["import", "--inhalte", str(wurzel)])
    aus = capsys.readouterr().out
    assert "== heftpilot-inhalte" in aus and "== heftpilot_gap-2026-27-5c" in aus
    assert {k.ordner for k in s.scalars(select(Klasse))} == {"demo-2026-27-5x",
                                                             "gap-2026-27-5c"}
    assert s.scalar(select(Dokument).where(Dokument.schluessel == "englisch/vokabeln-s01",
                                           Dokument.klasse.has(ordner="demo-2026-27-5x")))


def test_fehler_in_einem_repo_haelt_die_anderen_nicht_auf(wurzel, s, monkeypatch, capsys):
    monkeypatch.setattr(cli, "sitzung", lambda: s)
    kaputt = wurzel / "heftpilot-inhalte" / "2026-27" / "5" / "5x" / "englisch" / "x.md"
    kaputt.write_text("kein Kopf\n", encoding="utf-8")
    with pytest.raises(SystemExit) as ende:
        cli.main(["import", "--inhalte", str(wurzel)])
    assert ende.value.code == 1
    assert {k.ordner for k in s.scalars(select(Klasse))} == {"gap-2026-27-5c"}
    assert "Abbruch: 1 Fehler in heftpilot-inhalte" in capsys.readouterr().err


def test_mcp_prueft_im_klassen_repo_und_liest_regeln_aus_der_vorlage(wurzel, s, monkeypatch):
    from heftpilot_server import konten, mcp_dienst
    from heftpilot_server.importer import importieren
    for repo in quellen.repos(wurzel):
        importieren(s, repo)
    p, _ = konten.anlegen(s, "mod@example.org", "Moderator", "gap-2026-27-5c")
    konten.moderator(s, "mod@example.org", "gap-2026-27-5c")
    monkeypatch.setenv("HEFTPILOT_INHALTE", str(wurzel))
    text = (wurzel / "heftpilot_gap-2026-27-5c" / "2026-27" / "5" / "5c" / "englisch"
            / "vokabeln-s01.md").read_text(encoding="utf-8")
    e = mcp_dienst.pruefen_text(s, p.id, wurzel, "gap-2026-27-5c", "englisch/vokabeln-s01.md",
                                text)
    assert e["ok"] and not e["neu"]
    assert "MITMACHEN.md" in mcp_dienst.anleitung_text(quellen.regeln())


def test_repo_nur_mit_medien_wird_ueber_den_namen_gefunden(wurzel):
    # quelle db: the class repo keeps only media – no Markdown, no klasse.md
    repo = wurzel / "heftpilot_gap-2026-27-5c"
    for md in repo.rglob("*.md"):
        md.unlink()
    assert (repo / "2026-27" / "5" / "5c" / "geographie" / "medien" / "bild.jpg").exists()
    assert quellen.repo_fuer("gap-2026-27-5c", wurzel) == repo.resolve()
