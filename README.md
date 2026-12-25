# STWSim API-Server

Eigenständiger API-Server mit Webverwaltung für STWSim. Enthält weder den Desktop-Client noch Spielstände. Die Datenbank ist bei der Erstinstallation leer.

## Installation unter Debian oder Ubuntu

Voraussetzungen: systemd, Python ab 3.10 und Git.

```bash
git clone https://github.com/ITalkSickI/STWSim-API.git
cd STWSim-API
sudo python3 -I deploy/setup.py
```

Auf dem eigenen PC in einem zweiten Terminal einen SSH-Tunnel öffnen und den SSH-Zugang anpassen:

```bash
ssh -N -L 8767:127.0.0.1:8767 -L 8766:127.0.0.1:8766 benutzer@server
```

1. [Installation öffnen](http://127.0.0.1:8767/install), temporären Token aus dem Serverterminal eingeben und Installation starten.
2. Admin-Token aus dem Terminal sichern und die [Serververwaltung](http://127.0.0.1:8766/) öffnen.
3. Der Dienst startet automatisch. Status prüfen: `sudo systemctl status stwsim-api`.

Alternativ zur Webinstallation direkt im geklonten Verzeichnis `sudo bash deploy/install.sh` ausführen. Für die Verwaltung genügt dann der Tunnel auf Port 8766.

[Serverbetrieb und Zugänge](docs/api_betrieb.md) · [Datenbank](docs/datenbank.md) · [Bestehende Installation aktualisieren](docs/server_update.md)
