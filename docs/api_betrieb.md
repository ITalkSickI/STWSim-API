# STWSim unter Linux installieren

Die Weboberfläche und die API laufen gemeinsam auf `http://127.0.0.1:8766/`.
Die API verwaltet Stellwerksprojekte, Signalzuordnungen und Fahrplandaten.
Züge und Fahrstraßen werden auf dem Desktop simuliert. Zwei Clients, die
dieselbe Anlage öffnen, führen getrennte Simulationen aus.

## Neuinstallation auf Debian oder Ubuntu

Vorausgesetzt sind ein vertrauenswürdiger Checkout dieses Projekts, systemd,
Python ab 3.10 aus den Paketquellen und Internetzugang für APT und pip.
Im Hauptverzeichnis des Projekts reicht folgender Befehl.

```bash
sudo bash deploy/install.sh
```

Der Installer prüft auf vorhandene Verzeichnisse, Dienst und Systemkonto.
Bei einer bestehenden Installation folge der [Update-Anleitung](server_update.md).
Wer vorab nur Dateien und Schema prüfen möchte, kann mit vorhandenem
Python `bash deploy/install.sh --check` ausführen. Dabei entsteht eine temporäre
Testdatenbank. Die Dienstinstallation und das Netzwerk bleiben unberührt.

Der Installer installiert Python, venv und CA-Zertifikate, kopiert die
Serverdateien nach `/opt/stwsim` und richtet den Dienst `stwsim-api` mit
eigenem Systemkonto `stwsim` ein. Nach erfolgreicher Prüfung von Weboberfläche
und API gibt er **einmalig** den Admin-Token aus. Er gilt 90 Tage.
Direkt im Passwortmanager sichern und die Ausgabe aus Protokollen fernhalten.

| Pfad | Inhalt |
| --- | --- |
| `/opt/stwsim/.venv-server` | Python-Umgebung des Dienstes |
| `/etc/stwsim/server.env` | Datenbankkonfiguration, nur für root lesbar |
| `/etc/stwsim/access.json` | Token-Hashes und Zugriffsrechte, root und Gruppe stwsim |
| `/var/lib/stwsim/stwsim.sqlite3` | Projekte und Fahrpläne |
| `/etc/systemd/system/stwsim-api.service` | Systemdienst mit automatischem Start |

## Im Browser öffnen und im Simulator spielen

Bei einem entfernten Linux-Server kann ein SSH-Tunnel die lokale Adresse
zum eigenen Rechner weiterleiten. Den Beispielhost und Benutzernamen ersetzen
und das Terminal während der Nutzung geöffnet lassen.

```bash
ssh -N -L 127.0.0.1:8766:127.0.0.1:8766 benutzer@stellwerk.example.org
```

Für eine Installation im Browser statt des Terminalinstallers
`sudo python3 -I deploy/setup.py` ausführen. Im SSH-Tunnel zusätzlich
`-L 8767:127.0.0.1:8767` angeben. Auf [der Installationsseite](http://127.0.0.1:8767/install)
mit dem einmaligen Token aus dem Serverterminal anmelden. Die Installation muss
innerhalb von 15 Minuten gestartet werden. Der Fortschritt zeigt die abgeschlossenen
Schritte. Der temporäre Dienst endet drei Minuten nach Abschluss. Bei einem Fehler
enthält das Terminal die Ausgabe des fehlgeschlagenen Schritts.

Die [Serververwaltung](http://127.0.0.1:8766/) benötigt einen Admin-Token.
Sie aktualisiert die Messwerte und Tabellen alle drei Sekunden. Die Laufzeit
beginnt mit dem Start des API-Prozesses. Die Erreichbarkeit misst der Browser
über eine Anfrage an die API. Die Protokolle enthalten keine Anfragetexte oder
Tokens. Bei der Dienstinstallation liegen die Server- und API-Ereignisse unter
`/var/lib/stwsim/monitor.sqlite3`. Bei einem älteren Dienst diese Datei über
`STWSIM_MONITOR_PATH` konfigurieren und das Datenverzeichnis für den Dienst
freigeben. Ohne Pfad verwendet der Server bei SQLite eine Datei neben der DB,
sonst den Arbeitsspeicher. Frühere Systemprotokolle werden nicht importiert.

Die Simulation sendet nach einer echten Ankunft auf dem projektierten Gleis
oder dem Befahren des Durchfahrgleises alle zwei Sekunden den aktuellen
Betriebszustand. Die API verknüpft diesen mit der Fahrt und den Betriebsstellen
im Katalog. Verspätungen beziehen sich auf die erreichte Ankunft, Durchfahrt
oder Abfahrt. Nach überschrittener Abfahrtszeit zählt die Wartezeit weiter.
Ein negativer Wert bedeutet eine frühere Ankunft. Eine nicht mehr gemeldete
Fahrt verfällt nach 15 Sekunden. Während der Offline-Simulation, beim bloßen
Laden des Fahrplans oder ohne Melderecht findet keine Übertragung statt.

## Datenbank wählen und sichern

Die Voreinstellung in [server.env.example](../deploy/server.env.example)
verwendet `STWSIM_SQLITE_PATH=/var/lib/stwsim/stwsim.sqlite3`. Sie enthält beim
ersten Start keine Anlagen oder Züge. Für einen eigenen JSON-Import in eine
**neue** Datei den neuen Startbestand für das Systemkonto lesbar unter
`/var/lib/stwsim/start.json` ablegen.

```bash
cd /opt/stwsim
sudo -u stwsim .venv-server/bin/python -B -m stellsim_sqlite \
  --database /var/lib/stwsim/eigen.sqlite3 --seed /var/lib/stwsim/start.json
```

Anschließend `STWSIM_SQLITE_PATH` auf die neue Datei setzen und
`sudo systemctl restart stwsim-api` ausführen. Bei MySQL/MariaDB entfernt man
die Variable `STWSIM_SQLITE_PATH` und richtet den [vorhandenen Katalog](datenbank.md) ein.
Die Umschaltung kopiert keine Daten zwischen den Datenbanken.

Für eine Sicherung der laufenden SQLite-Datenbank die eingebaute Backup-Funktion
verwenden. Der Befehl erstellt eine neue Datei mit zufälligem Namen unter
`/var/backups`. Bei einem anderen Datenbankpfad die Quelle anpassen.

```bash
sudo python3 - <<'PY'
import os, sqlite3, tempfile
from contextlib import closing
fd, name = tempfile.mkstemp(prefix="stwsim-", suffix=".sqlite3", dir="/var/backups")
os.close(fd)
with closing(sqlite3.connect("file:/var/lib/stwsim/stwsim.sqlite3?mode=ro", uri=True)) as src:
    with closing(sqlite3.connect(name)) as dest:
        src.backup(dest)
print(name)
PY
```

Zusätzlich `/etc/stwsim` getrennt und zugriffsgeschützt sichern. Für MySQL
die Sicherungsverfahren des Datenbankservers verwenden.

## Berechtigungen verwalten

Neue Zugänge mit einer eindeutigen ID anlegen. Ein Account hat genau die
beim Ausstellen gewählten Rechte. Ein gesperrter Token wird ab der nächsten
Anfrage abgelehnt. Die Beispiele zeigen Ausstellung und spätere Sperrung.

```bash
cd /opt/stwsim
sudo .venv-server/bin/python -B tools/manage_api_access.py issue fahrplan-team --role dispatcher --days 90
sudo .venv-server/bin/python -B tools/manage_api_access.py revoke fahrplan-team
```

| Rolle | Rechte |
| --- | --- |
| `reader` | Projekte, Status, Katalog und Fahrpläne lesen |
| `builder` | Zusätzlich Projekte speichern |
| `dispatcher` | Zusätzlich vorhandene Fahrplanhalte ändern |
| `simulator` | Lesen und laufende Zugfahrten melden |
| `admin` | Serververwaltung lesen, Zugfahrten melden, Projekte speichern und Fahrplanhalte ändern |

Für die Webverwaltung benötigen ältere Zugänge einen neu ausgestellten Admin-Token.
Ein verlorener oder abgelaufener Token lässt sich durch einen neuen mit
anderer ID ersetzen. Erst den neuen Zugang testen, danach den alten sperren.
Bei abgebrochener Erstinstallation ohne Admin-Token zunächst den Dienst prüfen.
Danach lässt sich der erste Zugang so ausstellen.

```bash
cd /opt/stwsim
sudo .venv-server/bin/python -B tools/manage_api_access.py issue admin --role admin --days 90
```

## Zugriff über HTTPS

Für den direkten Fernzugriff eine eigene Domain und ein gültiges Zertifikat
einrichten. [Die Nginx-Vorlage](../deploy/nginx-stwsim.conf.example) verwendet
`stellwerk.example.org` als Platzhalter. Den Servernamen und beide
Zertifikatspfade anpassen. Die Ratenbegrenzung gehört in den HTTP-Kontext.
Die Vorlage leitet die Weboberfläche und `/v1/` an denselben lokalen Dienst.
Der Installer verändert keine Nginx-Konfiguration und öffnet keine Firewall-Ports.

**Vor einer Freigabe prüfen, wer die Anlagen und Fahrpläne lesen darf.**
Die Standardeinstellung macht diese Daten für jeden erreichbar, der den
Reverse-Proxy erreicht. Für private Projekte mit `sudo systemctl edit stwsim-api`
die folgenden Zeilen als Drop-in ergänzen.

```ini
[Service]
ExecStart=
ExecStart=/opt/stwsim/.venv-server/bin/python /opt/stwsim/stellsim_api.py --access-file /etc/stwsim/access.json --private-read
```

Dann Dienst neu starten und erst nach erfolgreicher Prüfung die angepasste
Nginx-Konfiguration aktivieren.

```bash
sudo systemctl restart stwsim-api
sudo nginx -t
sudo systemctl reload nginx
```

Bei `--private-read` ist für API-Daten ein Token erforderlich. Die Anmeldeseite
bleibt erreichbar. Im Client die URL `https://stellwerk.example.org` mit dem
eigenen Host verwenden. Neue Nutzer erhalten nur die benötigten Rechte.

## Betrieb prüfen

```bash
sudo systemctl status stwsim-api --no-pager
sudo journalctl -u stwsim-api -n 40 --no-pager
curl -fsS http://127.0.0.1:8766/v1/status
```

Bei privatem Lesezugriff erwartet der Statusaufruf ebenfalls einen Zugang.
Die Weboberfläche kann die Prüfung nach der Anmeldung durchführen.
`ready` bedeutet, dass Projektmodell und Datenbank lesbar sind. Bei
`degraded` die Angaben zu Katalog, Projekttabelle und Modell prüfen. Der Status
sagt nichts über Schreibrechte oder die fachliche Vollständigkeit einzelner
Stellwerke aus. HTTP 401 weist auf fehlenden, abgelaufenen oder ungültigen
Zugang hin, 403 auf fehlende Rechte und 409 auf eine zwischenzeitliche Änderung.
In letzterem Fall den Datensatz neu laden und die Änderung erneut prüfen.
