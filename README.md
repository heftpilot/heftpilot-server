# heftpilot-server

> **In English:** Heftpilot is a learning app for pupils from grade 5 that
> practises the contents of their own school notebooks – vocabulary, notebook
> entries, flashcards. This is its server: parents photograph notebook pages,
> a class moderator transcribes them (with their own AI program over MCP, or
> with any AI chat and copy & paste), a second moderator approves, and the
> server builds the packages the app downloads. It also offers reading pages,
> parent accounts, a scan archive and a media store per class. It runs as a
> set of Docker containers behind nginx with PostgreSQL. Heftpilot is made for
> German schools; identifiers, database, API and tools use German domain
> terms on purpose, comments are in English – see the [glossary](GLOSSARY.md).
> Licence: AGPL-3.0-or-later for the server, Apache-2.0 for the format
> package `heftpilot_format`.

Server für **Heftpilot** – die Lern-App, mit der Kinder genau das üben, was
im eigenen Schulheft steht. Eltern fotografieren Heftseiten, Moderatoren der
Klasse schreiben sie ab (mit dem eigenen KI-Programm über MCP oder mit einem
beliebigen KI-Chat per Kopieren und Einfügen), ein zweiter Moderator gibt
frei, und der Server baut daraus die Pakete, die die App lädt.

**Eine eigene Instanz aufsetzen und betreiben:** [BETRIEB.md](BETRIEB.md) –
Pflichten des Betreibers (DSGVO), Einrichtung Schritt für Schritt, nginx,
Nachtlauf, Sicherung, Aktualisieren. Diese README gibt den Überblick und den
Schnellstart.

## Unterstützen

> **In English:** Heftpilot is free and without ads. If you like it, you can
> support its development with a voluntary contribution:
> https://www.heftpilot.de/unterstuetzen.html

Heftpilot ist kostenlos und ohne Werbung. Wer die Entwicklung unterstützen
möchte, kann das mit einem freiwilligen Beitrag tun:
https://www.heftpilot.de/unterstuetzen.html

## Was der Server kann

| Bereich | Kurz | Wo im Code |
|---|---|---|
| **Konten** | Anmelden per Link oder Code aus der Mail, kein Passwort; Einladungen durch Moderatoren; Rollen Eltern, Schüler ab 16, Moderator, Lehrkraft (je Fach), Klassenleitung; Anrede du/Sie je Person; Auskunft und Löschen selbst im Konto | `anmeldung.py`, `mitglieder.py`, `rollen.py`, `meine_daten.py` |
| **App-Zugang** | je Gerät ein eigener Zugang, verbunden per QR-Code; nginx fragt für jede Anfrage den Server (`auth_request`) | `app_zugang.py`, `zugang.py` |
| **Scannen** | Fotos und PDFs von Heftseiten hochladen (ohne Metadaten, ohne Doppelte), je Heft „Weiter scannen“, Seiten einer Stelle im Heft zuordnen, Heftcrew (wer wann fotografiert) | `scans.py`, `seiten.py`, `heftdienst.py` |
| **Abschreiben** | im Browser-Editor mit fertigem Prompt für jedes KI-Programm, oder direkt über MCP; Prüfung gegen das Format, Hinweise zu Videos und Medien | `konto_bearbeiten.py`, `prompt.py`, `mcp_dienst.py` |
| **Freigeben** | Entwürfe mit Vorschau der Karten, Unterschieden und Fotos; Vier-Augen-Prinzip; Versionen, Papierkorb; Pakete und Mail „neue Inhalte“ gleich nach der Freigabe | `entwuerfe.py`, `ausgabe.py`, `benachrichtigung.py` |
| **Hefte** | Themen, Reihenfolge, Hervorheben (z. B. vor einer Schulaufgabe), Dopplungen finden | `themen.py`, `hervorheben.py`, `dopplungen.py` |
| **Medien** | Medienablage je Klasse: Bilder, Ton, kurze Videos von Wikimedia Commons (Lizenz geprüft, Quelle automatisch) oder selbst gemacht; der Server verkleinert und wandelt um (ffmpeg) | `medien.py` |
| **Videos** | YouTube-Kanäle je Fach in Rangfolge, Videoliste der Klasse, Prüfung von Titel und Kanal über oEmbed | `videos.py` |
| **Stundenplan** | Raster, einmalige Änderungen (Ausfall, Vertretung), Kalender-Abo; Grundlage der Heftcrew | `heftdienst.py`, `webuntis.py` |
| **Lesen** | Leseseiten im Browser ohne JavaScript; Vorschau der echten App im Browser (Flutter Web) für Moderatoren | `lesen.py`, `vorschau.py`, `konto_vorschau.py` |
| **Export** | Anki-Stapel (`.apkg`); Datenbank → Markdown; Spiegel ins Klassen-Repo | `anki.py`, `export.py`, `spiegel.py` |
| **Betrieb** | Nachtlauf (Löschfristen, Kalender, Erinnerungen, Aufräumen), `pruefen`, `aktiv`, Löschliste für das Einspielen von Sicherungen | `betrieb.py`, `fristen.py`, `loeschliste.py` |

Inhalte einer Klasse liegen entweder **in der Datenbank** (Quelle `db`, der
Normalfall: Freigabe im Browser) oder in einem **Klassen-Repo** (Quelle
`git`, Markdown, Import mit `heftpilot import`). Parser, Prüfregeln und
Paketbau stehen in **`heftpilot_format`** (`src/heftpilot_format`, nur
Standardbibliothek); Server, Import und `heftpilot-inhalte/tools/bauen.py`
nutzen dieselbe Logik. Das Format und die Regeln für Abschriften beschreibt
`MITMACHEN.md` im Repo `heftpilot-inhalte`.

## Aufbau

```
                 Internet (HTTPS)
                        │
                  ┌─────▼─────┐   statisch: Startseite, Impressum, Pakete,
                  │   nginx   │   große Videos, Web-App  (/var/www/heftpilot)
                  └──┬─────┬──┘
     /konto, /lesen, │     │ /mcp, /authorize, /token, …
     auth_request    │     │
              ┌──────▼─┐ ┌─▼──────┐        ┌─────────────┐
              │  api   │ │  mcp   │◀──────▶│ PostgreSQL  │
              │ :8096  │ │ :8097  │        │  ≥ 15       │
              └────────┘ └────────┘        └─────────────┘
       werkzeug (Befehle, Nachtlauf per cron) – gleiches Image
```

Drei Dienste aus **einem Image** (`compose.yaml`):

| Dienst | Aufgabe |
|---|---|
| `api` | Konto-Seiten, Leseseiten, Freigabe, Paketbau, Prüfung des App-Zugangs für nginx; `127.0.0.1:8096` |
| `mcp` | MCP-Server für die KI-Programme der Moderatoren, mit eigenem OAuth 2.1; `127.0.0.1:8097` |
| `werkzeug` | Befehle `heftpilot …` (Schema, Klasse anlegen, Nachtlauf, Einspielen), nur bei Bedarf gestartet |

Daten liegen außerhalb der Container (Vorgaben, alle über `.env`
veränderbar):

| Ordner auf dem Server | im Container | Inhalt | Sicherung |
|---|---|---|---|
| PostgreSQL | – | Konten, Klassen, Abschriften, Protokoll | `pg_dump`, verschlüsselt |
| `/srv/heftpilot/scans` | `/scans` | Fotos der Heftseiten | verschlüsselt |
| `/srv/heftpilot/medien` | `/medien` | Medienablage der Klassen | verschlüsselt |
| `/var/www/heftpilot` | `/www` | Pakete, große Videos, Arbeitsblätter, Web-App, Startseite | ja |
| `/srv/heftpilot/inhalte` | `/inhalte` (nur lesen) | `heftpilot-inhalte` (Regeln, Demo-Klasse), ggf. Klassen-Repos | Git |
| `/srv/heftpilot/loeschliste` | `/loeschliste` | was gelöscht wurde (nur IDs), für das Einspielen von Sicherungen | neben der Datenbank |
| `/srv/heftpilot/export` | `/export` | nächtlicher Markdown-Export der Klassen | verschlüsselt |
| `/srv/heftpilot/einspielen` | `/einspielen` (nur lesen) | Dateien zum Einspielen, z. B. die Web-App | – |

Die Dienste laufen als uid 1000. Die Container nutzen `network_mode: host`
und lauschen nur auf `127.0.0.1`; von außen kommt man nur über nginx.

## Schnellstart auf einem Server mit Docker

Voraussetzungen: Linux-Server mit Docker und Docker Compose, eine Domain mit
TLS (nginx, certbot), ein Postfach mit SMTP (SPF, DKIM, DMARC). Die
Einzelheiten stehen in [BETRIEB.md](BETRIEB.md).

```bash
# 1. Ordner (vor dem ersten Start, sonst legt Docker sie als root an)
sudo mkdir -p /srv/heftpilot/{inhalte,scans,medien,loeschliste,export,einspielen} /var/www/heftpilot
sudo chown 1000:1000 /srv/heftpilot/{scans,medien,loeschliste,export}
sudo chmod 750 /srv/heftpilot/{scans,medien,loeschliste}

# 2. Quelltext und Regeln
cd /srv/heftpilot
git clone <adresse-von-heftpilot-server> heftpilot-server
git clone <adresse-von-heftpilot-inhalte> inhalte/heftpilot-inhalte

# 3. Einstellungen
cd heftpilot-server
cp .env.example .env && cp mail.env.example mail.env && chmod 600 .env mail.env
#    in .env: HEFTPILOT_DATENBANK, HEFTPILOT_BASIS_URL, HEFTPILOT_HOSTS,
#    HEFTPILOT_BETREIBER; in mail.env der SMTP-Zugang

# 4. Datenbank – entweder eine vorhandene PostgreSQL (Rolle und Datenbank
#    „heftpilot“ anlegen, siehe BETRIEB.md) oder als Container:
docker compose --profile postgres up -d postgres

# 5. Bauen, Schema, starten
docker compose build
docker compose run --rm werkzeug datenbank
docker compose up -d api mcp
curl -s http://127.0.0.1:8096/v1/healthcheck

# 6. Erste Klasse mit erstem Moderator
docker compose run --rm werkzeug klasse-neu --schule abc --schuljahr 2026/27 \
    --jahrgang 5 --name 5a --moderator moderator@example.org --moderator-name "Name"

# 7. nginx nach tools/betrieb/nginx-heftpilot.conf, dann prüfen
docker compose run --rm werkzeug pruefen
```

Danach meldet sich der Moderator unter `https://<host>/konto/anmelden` an und
lädt von dort Familien, weitere Moderatoren und Lehrkräfte ein. Den
**Nachtlauf** (Löschfristen gelten nur, wenn er läuft) und die
**Sicherung** richtet BETRIEB.md §10 und §11 ein.

### Aktualisieren

```bash
docker compose run --rm werkzeug aktiv        # ist gerade jemand angemeldet?
git pull && docker compose build
docker compose run --rm werkzeug datenbank    # Migrationen (schadet nie)
docker compose up -d --force-recreate api mcp
git -C /srv/heftpilot/inhalte/heftpilot-inhalte pull    # Regeln
```

## Befehle (`docker compose run --rm werkzeug …`)

| Befehl | wofür |
|---|---|
| `datenbank` | Schema anlegen bzw. migrieren (Alembic) |
| `klasse-neu`, `klasse`, `schule`, `moderator` | Klassen anlegen und einstellen, ersten Moderator ernennen |
| `pruefen`, `aktiv`, `uebersicht` | Einrichtung prüfen; vor dem Ausrollen: ist jemand aktiv?; Inhalt der Datenbank |
| `nachtlauf` | nächtlich per cron: Fristen, Kalender-Abos, Heftcrew-Erinnerungen, Medien aufräumen |
| `mail-test`, `melden` | Testmail; Meldung an den Betreiber |
| `bauen`, `sichern`, `export`, `spiegeln` | Pakete bauen/veröffentlichen; Markdown-Export; Spiegel ins Klassen-Repo |
| `import`, `vergleichen` | Klassen aus Klassen-Repos (Quelle `git`) |
| `medien-uebernehmen`, `videos-uebernehmen` | einmalig: Medien und Videos vorhandener Einträge in Ablage bzw. Liste |
| `app-web <zip>` | Web-Version der App für die Vorschau einspielen |
| `app-zugang`, `scans`, `loeschliste` | App-Zugänge ohne Person (Demo), Scan-Archiv pflegen, Löschungen nach dem Einspielen einer Sicherung |

`heftpilot <befehl> --help` zeigt die Optionen.

## MCP für Moderatoren

Moderatoren verbinden ihr **eigenes** KI-Programm (z. B. Claude als
Connector) mit `https://<host>/mcp`. Heftpilot ist selbst der OAuth-Server;
zugestimmt wird im Konto, jede Verbindung lässt sich dort trennen.
Heftpilot speichert keine fremden Schlüssel und sieht keine Prompts. Die
Regeln für die KI kommen aus `MITMACHEN.md` (Werkzeug `anleitung`).

Werkzeuge: `klassen`, `eintraege`, `eintrag_lesen`, `anleitung`, `pruefen`,
`entwurf_speichern`, `entwuerfe`, `versionen`, `scans`, `scan_ansehen`,
`scan_zuordnen`, `heftstelle`, `weiter_scannen`, `upload_link`,
`nicht_abschreiben`, `zusammenfassen`, `dopplungen`, `stundenplan`,
`stundenplan_setzen`, `stunde_hinzufuegen`, `stunde_aendern`,
`stunde_entfernen`, `aenderungen`, `aenderung_setzen`, `aenderung_entfernen`,
`einladen`, `abgleich`, `videos`, `videokanaele_setzen`, `medien`,
`medien_suchen`, `medium_holen`. Was Stundenplan, Änderungen oder
Videokanäle setzt, hat einen Trockenlauf; Abschriften landen nur als
Entwurf, freigegeben wird nur im Browser.

## Entwickeln

```bash
python -m venv .venv
.venv/bin/python -m pip install -e ".[test]"      # Windows: .venv\Scripts\python
.venv/bin/python -m pytest
```

Die Tests laufen mit SQLite im Speicher, kleinen Klassen-Repos im
Temp-Ordner und ohne Netz (Commons, YouTube und Mails sind ersetzt). Python
3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Jinja2 (Seiten ohne
JavaScript, wo es geht), Pillow, pypdf/pypdfium2, ffmpeg im Image.

**Schema ändern:** Modell in `models.py`, dann eine Migration unter
`src/heftpilot_server/migrationen/versions/` (fortlaufend nummeriert, in der
Art der vorhandenen). Die Migrationen setzen PostgreSQL voraus;
`0001_startschema.py` bleibt unverändert.

Die App selbst (Flutter) ist ein eigenes Repo. Die Schnittstelle zu ihr sind
`katalog.json` und die Paket-ZIPs; das Format beschreibt `heftpilot_format`
(`FORMAT_VERSION`), ältere App-Versionen ignorieren neue Felder.

## Lizenz

- **Server** (`src/heftpilot_server`): **GNU Affero General Public License,
  Version 3 oder später** (AGPL-3.0-or-later), siehe [LICENSE](LICENSE) –
  © 2026 Michael Steigemann. Wer den Server verändert und als Dienst
  betreibt, muss den Nutzern den Quelltext seiner Fassung anbieten
  (§ 13 AGPL): dafür `HEFTPILOT_QUELLTEXT_URL` setzen, dann zeigt jede Seite
  den Link „Quelltext“ im Fuß.
- **Format-Paket** (`src/heftpilot_format`, Parser, Prüfregeln, Paketbau):
  **Apache-2.0**, siehe [src/heftpilot_format/LICENSE](src/heftpilot_format/LICENSE) –
  damit `heftpilot-inhalte/tools/bauen.py` und andere Werkzeuge das Format
  frei nutzen können.

Die verwendeten Bibliotheken behalten ihre eigenen Lizenzen:
FastAPI, SQLAlchemy, Alembic, pydantic-settings, markdown-it-py, MCP-SDK MIT;
Starlette, uvicorn, Jinja2, pypdf BSD-3-Clause; python-multipart Apache-2.0;
Pillow MIT-CMU; pypdfium2 BSD-3-Clause/Apache-2.0 (PDFium BSD); psycopg
LGPL-3.0 (unverändert als Bibliothek genutzt); ffmpeg LGPL/GPL (als
eigenes Programm im Image aufgerufen).
