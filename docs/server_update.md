# Bestehende STWSim-API aktualisieren

Für eine Neuinstallation gilt die [Linux-Anleitung](api_betrieb.md).
Das Update benötigt eine vorhandene Installation unter `/opt/stwsim`,
die dort eingerichtete `.venv-server` mit Waitress und PyMySQL sowie den
systemd-Dienst `stwsim-api`. Die Datenbank, laufende Serverkonfiguration,
Zugänge und Zertifikate bleiben erhalten. Vorher die Datenbank sichern.

## Paket erstellen und übertragen

Im vertrauenswürdigen Quellverzeichnis einen bisher unbenutzten Dateinamen
wählen. Der Paketbau überschreibt keine vorhandene Datei. Benutzernamen und
Host anpassen.

```bash
python3 tools/package_api_update.py --output output/stwsim-api-update.tar.gz
scp output/stwsim-api-update.tar.gz benutzer@stellwerk.example.org:
```

Der Paketinhalt umfasst die Servermodule, Weboberfläche, das Zugangsprogramm,
Zeitvorgaben und ein Prüfsummenverzeichnis.
Lokale Projekte, echte Datenbanken, Zertifikate und Zugänge gehören nicht zum
Paket. Die Prüfsummen erkennen Übertragungsfehler. Für die Herkunft des Pakets
ist eine vertrauenswürdige Übertragung erforderlich.

## Auf dem Linux-Server prüfen und installieren

```bash
update_dir=$(mktemp -d)
tar -xzf "$HOME/stwsim-api-update.tar.gz" -C "$update_dir"
bash "$update_dir/install-api-update.sh" --check
sudo bash "$update_dir/install-api-update.sh"
sudo systemctl status stwsim-api --no-pager
```

`--check` prüft die Prüfsummen, Dateipfade, Python-Abhängigkeiten und das
Projektmodell. Es führt weder Datenbankzugriffe noch einen Neustart aus.
Bei der Installation gibt das Skript den neuen Sicherungsordner unter
`/opt/stwsim-api-backup.XXXXXX` aus. Es sichert die vorhandenen betroffenen
Dateien und startet nach dem Austausch nur `stwsim-api` neu.

Die Weboberfläche ist jetzt lokal unter `http://127.0.0.1:8766/` erreichbar.
Der alte Nginx-Stand mit Freigabe ausschließlich für `/v1/` kann die Oberfläche
weiterhin mit HTTP 404 blockieren. In diesem Fall die [neue
Vorlage](../deploy/nginx-stwsim.conf.example) mit der bestehenden Konfiguration
abgleichen und die [Lesezugriffe prüfen](api_betrieb.md#zugriff-über-https).

Bei vorhandenen MySQL-Installationen ist kein Datenbankwechsel nötig.
Wer eine ältere Unit mit
`ProtectSystem=strict` nachträglich auf SQLite umstellt, ergänzt über
`sudo systemctl edit stwsim-api` zuerst die folgenden Zeilen und startet
den Dienst nach dem Ändern der `server.env` neu.

```ini
[Service]
StateDirectory=stwsim
StateDirectoryMode=0700
```

Bei einer Störung `sudo journalctl -u stwsim-api -n 40 --no-pager` prüfen.
Für die Rückkehr zur vorherigen Version den angezeigten Sicherungspfad
kontrollieren, die gesicherten Dateien mit unveränderten relativen Pfaden
nach `/opt/stwsim` zurückkopieren und den Dienst erneut starten.
