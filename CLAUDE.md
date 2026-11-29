# CLAUDE.md – heftpilot-server

Server für Heftpilot (Lerninhalte aus dem eigenen Heft). Konzept: privates
Notiz-Repo des Betreibers (`para-notizen`), Projektordner der Lern-App unter
`1 Projects/`, Datei `konzept-plattform.md`.

## Regeln

- **Öffentlichkeitsfähig halten:** keine Namen von Kindern, Lehrkräften,
  Schulen, keine Adressen, Passwörter, Server-Pfade mit Namen. Beispiele
  neutral und erfunden (`gap-2026-27-5c`, „Gesamtschule am Park“); das
  Kürzel der echten Testschule gehört nicht ins Repo (öffentlich auf GitHub).
- **Phase 0: das Klassen-Repo ist die Quelle.** Die Datenbank wird daraus
  importiert. Parser, Prüfregeln und Paketbau stehen nur in
  `src/heftpilot_format` (nur Standardbibliothek);
  `heftpilot-inhalte/tools/bauen.py` und `heftpilot bauen` nutzen dasselbe
  Paket. Fehler im Repo brechen den Import ab.
- **Kein Code aus dem Klassen-Repo ausführen** (kein `exec_module`, kein
  `import` aus `/inhalte`): das Repo liefert nur Daten, Beiträge kommen
  später von Eltern per Pull Request. Test:
  `test_code_aus_dem_klassen_repo_wird_nicht_ausgefuehrt`.
- **Formatänderungen** in `heftpilot_format` laufen sofort in `bauen.py`
  mit: danach im Inhalte-Repo `python tools/bauen.py --bauen` und die
  Ausgabe vergleichen; bei Brüchen `FORMAT_VERSION` erhöhen.
- **Kinderdaten:** Lernhilfe-Schalter und Fehlerprofile gehören nie auf den
  Server (Art. 9 DSGVO, Konzept Abschnitt 9). Lehrkräfte sehen keine Werte
  je Kind.
- **Scans:** Was Eltern hochladen, liegt im Scan-Archiv auf dem Server
  (`scans.py`, `HEFTPILOT_SCANS`, außerhalb des Webordners), nur für
  Moderatoren der Klasse und wer hochgeladen hat, nie in der App; Bilder
  und PDFs ohne Metadaten. Private Belege im NAS bleiben dort – nie ins NAS
  schreiben.
- **Schema:** `0001_startschema.py` ist eingefroren; Änderungen als neue
  Alembic-Migration (gegen echte PostgreSQL erzeugen und prüfen).
- Tests: `python -m pytest` (SQLite im Speicher). Neue Funktionen mit Test.
- **Commits veröffentlichungsfähig:** Autor
  `Michael Steigemann <6681516+buhao75@users.noreply.github.com>` (im Klon
  per `git config user.name/user.email`), als Trailer **nur**
  `Co-Authored-By: …` – keine Sitzungs-, Verzeichnis-, Rechner- oder
  Session-Zeilen, keine Firmen- oder Privatadressen. Gilt ebenso für
  `heftpilot` (App) und `heftpilot-inhalte`. Push auf `origin` (Gitea) und
  `github`.
- **Commit-Nachrichten auf Englisch** (seit 12.10.2026, öffentliches Repo):
  Betreff und Text englisch, deutsche Fachbegriffe aus dem Code dürfen
  stehen (`Heftstelle`, `pruefen`) – das Glossar `GLOSSARY.md` erklärt sie.
  Gilt für `heftpilot`, `heftpilot-server`, `heftpilot-inhalte`; private
  Repos (Klassen-Repos, homelab-config, para-notizen) bleiben deutsch.
