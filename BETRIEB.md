# Eine Heftpilot-Instanz betreiben

Für alle, die einen eigenen Heftpilot-Server für Klassen aufsetzen – eine
Elterninitiative, ein Förderverein, eine Schule. Die App ist für alle
Instanzen dieselbe; sie verbindet sich per QR-Code mit dem Server, der im
Code steht.

Am Ende prüft `heftpilot pruefen`, ob alles Nötige eingerichtet ist.

## 0. Was der Betreiber verantwortet

Wer eine Instanz betreibt, ist **Verantwortlicher** im Sinne der DSGVO für
die Daten der Familien (Konten, Fotos von Heftseiten, Protokoll). Dazu
gehört:

- **Impressum und Datenschutzerklärung** unter der eigenen Adresse
  (Schritt 7) – passend zu dem, was die Instanz tut.
- **Auftragsverarbeitung**: Verträge mit dem Hoster des Servers und dem
  Mailanbieter (bei großen Anbietern meist online abzuschließen).
- **Sicherungen** verschlüsselt und begrenzt aufbewahren (Schritt 11).
- **Löschfristen**: laufen automatisch im Nachtlauf (Schritt 10) – nur,
  wenn er wirklich jede Nacht läuft.
- **Auskunft**: Jede Person lädt ihre Daten im Konto selbst herunter
  („Meine Daten herunterladen“).
- **Datenpanne**: innerhalb von 72 Stunden der Aufsichtsbehörde melden
  (Art. 33 DSGVO), Betroffene informieren.
- Ein kurzes **Verzeichnis der Verarbeitungstätigkeiten** (Art. 30) – die
  Datenschutzerklärung von heftpilot.de taugt als Gerüst.

Moderatoren laden Familien ein, geben Abschriften frei und verbinden auf
Wunsch ihr eigenes KI-Programm (MCP); der Betreiber legt nur Klassen und
ihre ersten Moderatoren an.

## 1. Voraussetzungen

- Linux-Server mit Docker und Docker Compose (ein Raspberry Pi 5 reicht),
  erreichbar aus dem Internet unter einer eigenen Domain.
- PostgreSQL 16 (auf dem Server oder als Container, Schritt 2).
- nginx mit TLS-Zertifikat (Let's Encrypt, certbot).
- Ein Postfach der eigenen Domain mit SMTP für Anmelde-Links und
  Erinnerungen; **SPF, DKIM und DMARC** eingerichtet, sonst landen die
  Mails im Spam.
- `age` für verschlüsselte Sicherungen.

## 2. Datenbank

```bash
sudo -u postgres createuser --pwprompt heftpilot
sudo -u postgres createdb --owner heftpilot heftpilot
```

Ein `%` im Passwort ist erlaubt.

**Datenbank als Container** (wenn auf dem Server keine PostgreSQL läuft): in
`.env` `HEFTPILOT_PG_PASSWORT` setzen und `HEFTPILOT_DATENBANK` auf
`postgresql+psycopg://heftpilot:<passwort>@127.0.0.1:5432/heftpilot`, dann

```bash
docker compose --profile postgres up -d postgres
```

Die Daten liegen in `/srv/heftpilot/postgres` (`HEFTPILOT_PG_HOST`). Die
Sicherung läuft dann über
`docker compose exec -T postgres pg_dump -U heftpilot -Fc heftpilot`.

## 3. Ordner und Repos

```bash
sudo mkdir -p /srv/heftpilot/{inhalte,scans,medien,loeschliste,export} /var/www/heftpilot
sudo chown 1000:1000 /srv/heftpilot/{scans,medien,loeschliste,export}
sudo chmod 750 /srv/heftpilot/{scans,medien,loeschliste}
sudo chown "$USER":www-data /var/www/heftpilot
cd /srv/heftpilot
git clone <adresse-von-heftpilot-server> heftpilot-server
git clone <adresse-von-heftpilot-inhalte> inhalte/heftpilot-inhalte
```

Die Repos sind (Stand Oktober 2026) noch nicht öffentlich – Zugang beim
Projekt erfragen.

Die Ordner **vor** dem ersten `docker compose up` anlegen, sonst legt Docker
sie mit root als Besitzer an und der Dienst (uid 1000) kann nicht
schreiben. `heftpilot-inhalte` bringt die Regeln (`MITMACHEN.md`, nach
denen KI und Prüfung abschreiben) und die Demo-Klasse mit.

## 4. Einstellungen

```bash
cd /srv/heftpilot/heftpilot-server
cp .env.example .env && cp mail.env.example mail.env
chmod 600 .env mail.env
```

In `.env` mindestens:

| Einstellung | Wofür |
|---|---|
| `HEFTPILOT_DATENBANK` | Verbindung aus Schritt 2 |
| `HEFTPILOT_BASIS_URL`, `HEFTPILOT_HOSTS` | eigene Adresse – steht in Mails, QR-Codes und der App |
| `HEFTPILOT_PFAD` | leer, wenn Heftpilot in der Wurzel der Domain liegt |
| `HEFTPILOT_BETREIBER` | wer betreibt (Fußzeile, Zustimmung für KI-Programme) |
| `HEFTPILOT_APP_ZUGANG=true` | Familien verbinden die App per QR-Code |
| `HEFTPILOT_MCP_NUR` | optional: nur diese Adressen dürfen KI-Programme verbinden |

In `mail.env` SMTP-Zugang, Absender und `HEFTPILOT_MAIL_BETRIEB` (wer
Fehler und Alarme bekommt). Testen:
`docker compose run --rm werkzeug mail-test`.

## 5. Starten

```bash
docker compose build
docker compose run --rm werkzeug datenbank          # Schema anlegen
docker compose up -d api mcp
curl -s http://127.0.0.1:8096/v1/healthcheck
```

## 6. nginx und TLS

Vorlage: [`tools/betrieb/nginx-heftpilot.conf`](tools/betrieb/nginx-heftpilot.conf)
– `<host>` ersetzen, die Zeilen für den http-Kontext (Kopf der Datei) nach
`/etc/nginx/conf.d/heftpilot.conf`. Zertifikat mit
`certbot certonly --webroot -w /var/www/html -d <host>`.

Wichtig an der Vorlage: nginx prüft keine Passwortdateien, sondern fragt
für jede Anfrage an eine Klasse den Server (`auth_request`); `/konto/`,
`/mcp` und die OAuth-Adressen gehen ohne Anmeldung an den Dienst, der selbst
prüft; Zugriffsprotokolle sind aus.

## 7. Startseite, Impressum, Datenschutz

Unter `/var/www/heftpilot/` liegen `index.html`, `impressum.html` und
`datenschutz.html` – die schreibt der Betreiber selbst. Die Seiten von
<https://www.heftpilot.de> zeigen, was hineingehört; die
Datenschutzerklärung muss zu den eigenen Angaben passen (Verantwortlicher,
Hoster, Mailanbieter, Fristen). Kurz prüfen lassen lohnt sich.

## 8. Erste Klasse und erster Moderator

```bash
docker compose run --rm werkzeug klasse-neu --schule gap --schuljahr 2026/27 \
    --jahrgang 5 --name 5c --moderator eltern@example.org --moderator-name "Name"
docker compose run --rm werkzeug schule gap --name "Name der Schule" --webseite https://…
```

Der Moderator bekommt seinen Anmelde-Link über
`https://<host>/konto/anmelden` (Mailadresse eingeben) und lädt von dort
alle weiteren Familien, Moderatoren und Lehrkräfte ein. Die Klasse heißt
ab dann `gap-2026-27-5c`; Inhalte kommen als Abschriften, die im Browser
freigegeben werden.

**Demo-Klasse** (zum Ausprobieren ohne Konto, optional):

```bash
docker compose run --rm werkzeug import
docker compose run --rm werkzeug bauen demo-2026-27-5x --veroeffentlichen
docker compose run --rm werkzeug app-zugang neu demo-2026-27-5x --benutzer demo \
    --bezeichnung "Demo öffentlich"
```

Benutzer und Passwort des Demo-Zugangs dürfen öffentlich auf der Startseite
stehen.

## 9. App

Familien installieren die Heftpilot-App und verbinden sie im Konto unter
„App verbinden“ per QR-Code – Adresse, Benutzer und Passwort trägt die App
selbst ein, je Gerät ein eigener Zugang. Wird ein Gerät verloren, meldet
die Familie es dort einzeln ab.

**Vorschau im Browser** (für Moderatoren und Lehrkräfte, „In der App ansehen“
an Entwürfen und Einträgen): die Web-Version der App, gebaut mit
`flutter build web --release --no-web-resources-cdn --pwa-strategy=none
--base-href /konto/app-vorschau/`. `build/web` als ZIP auf den Server kopieren
und einspielen:

```bash
sudo mkdir -p /srv/heftpilot/einspielen      # einmal; die ZIP darf root gehören
scp app-web.zip pi:/srv/heftpilot/einspielen/
docker compose run --rm werkzeug app-web /einspielen/app-web.zip
```

Der Befehl prüft den Build und schaltet erst danach um. Der vorige Stand
bleibt einmal unter `/var/www/heftpilot/app-web.alt`. Die Vorschau speichert
nichts im Browser; Inhalte kommen nur mit der Anmeldung des Kontos.

**Prüfkonto für die App-Prüfung** (Apple, Google): Die Prüfer bekommen keine
Anmelde-Mail. Für die Dauer der Prüfung gibt es deshalb ein Konto mit
Benutzer und Passwort – ohne Mail, nur Eltern und Moderator der Demo-Klasse,
befristet; Mitglieder, Einladungen, KI-Verbindungen, App-Zugänge, Stundenplan
und WebUntis sind gesperrt, 10 Fehlversuche sperren 15 Minuten.

```bash
# .env: HEFTPILOT_PRUEFZUGANG=true, dann api neu starten
docker compose run --rm werkzeug pruefkonto neu        # zeigt das Passwort einmal
docker compose run --rm werkzeug pruefkonto zeigen     # Ablauf, letzte Anmeldung
docker compose run --rm werkzeug pruefkonto entfernen  # nach der Freigabe
```

Benutzer und Passwort kommen in die Notizen für die Prüfer, Anmeldung unter
`/konto/pruefung` (nirgends verlinkt). Nach der Freigabe das Konto entfernen
und den Schalter wieder herausnehmen. „Konto löschen“ löscht es wirklich; für
eine zweite Prüfung `pruefkonto neu`.

## 10. Nachtlauf

Löschfristen, Kalender-Abos (Stundenpläne) und Erinnerungen der Heftcrew
laufen mit einem Befehl, jede Nacht per cron des Benutzers, der Docker
bedienen darf:

```cron
30 4 * * * cd /srv/heftpilot/heftpilot-server && docker compose run --rm -T werkzeug nachtlauf >> /var/log/heftpilot-nachtlauf.log 2>&1
```

Schlägt ein Schritt fehl, laufen die anderen weiter und der Befehl endet
mit Fehlercode 1. `heftpilot pruefen` warnt, wenn der letzte Nachtlauf
älter als 26 Stunden ist.

## 11. Sicherung

Jede Nacht, verschlüsselt mit `age` (öffentlicher Schlüssel auf dem Server,
privater Schlüssel nur offline beim Betreiber):

| Was | Wie |
|---|---|
| Datenbank | `pg_dump -Fc heftpilot \| age -R schluessel.pub > heftpilot.backup.age` |
| Scan-Archiv `/srv/heftpilot/scans` | jede Datei einzeln mit `age` (Namen sind Prüfsummen, ändern sich nie) |
| Medienablage `/srv/heftpilot/medien` | wie das Scan-Archiv (eigene Fotos und Aufnahmen der Moderatoren) |
| `.env`, `mail.env` | mit `age` |
| `/var/www/heftpilot` | Pakete, Medien, App-Dateien – keine personenbezogenen Daten |

**Aufbewahrung**: höchstens etwa einen Monat – so lange, wie die
Datenschutzerklärung sagt; gelöschte Daten müssen danach auch aus den
Sicherungen verschwinden. **Wiederherstellen** einmal ausprobieren
(Dump in eine Prüf-Datenbank, Scans gegen ihre Prüfsummen).

Nach dem Einspielen einer Datenbank-Sicherung die Löschungen seit dem Dump
nachholen – der Server merkt sie sich außerhalb der Datenbank:

```bash
docker compose run --rm werkzeug loeschliste anwenden --seit 2026-10-18T04:30
docker compose run --rm werkzeug fristen --ohne-mail
```

Ein Alarm, wenn die Sicherung ausbleibt, geht über
`echo "Text" | docker compose run --rm -T werkzeug melden "Betreff"` an
`HEFTPILOT_MAIL_BETRIEB`.

## 12. Prüfen

```bash
docker compose run --rm werkzeug pruefen
```

Zeigt je Punkt OK, FEHLT oder HINWEIS: Datenbank-Version, Adresse,
Betreiber, Mail, beschreibbare Ordner, Löschliste, Regeln, App-Zugang,
Moderatoren je Klasse, letzter Nachtlauf. Endet mit Fehlercode 1, solange
etwas fehlt.

## 13. Aktualisieren

Vorher prüfen, ob gerade jemand arbeitet – das Neustarten von `api` und
`mcp` dauert nur Sekunden, ein laufender Upload müsste aber wiederholt
werden. `heftpilot aktiv` zeigt nur Zahlen (Aktionen und Uploads der letzten
15 Minuten, Anmeldungen der letzten Stunde) und endet mit Fehlercode 1, wenn
gerade etwas los ist; Zugriffsprotokolle schreibt nginx bewusst nicht.

```bash
cd /srv/heftpilot/heftpilot-server && docker compose run --rm werkzeug aktiv
```

```bash
cd /srv/heftpilot/heftpilot-server && git pull
git -C /srv/heftpilot/inhalte/heftpilot-inhalte pull
docker compose build --pull                         # mit Sicherheits-Updates des Basisimages
docker compose run --rm werkzeug datenbank          # neue Migrationen
docker compose up -d --force-recreate api mcp
docker compose run --rm werkzeug pruefen
```
