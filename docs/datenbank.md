# Zentrale Projekte und Fahrpläne

Die [Linux-Installation](api_betrieb.md) verwendet standardmäßig eine
leere SQLite-Datei. Für vorhandene Kataloge kann
stattdessen die Datenbank `stwsim_einfach` auf MySQL oder MariaDB angebunden
werden. Beide Varianten verwenden dieselben API-Endpunkte und Modellprüfungen.

## Datenmodell

| Tabelle | Daten |
| --- | --- |
| `betriebsstellen` | Betriebsstellennamen und Kürzel |
| `gleise` | Gleisnummern und Gleisarten je Betriebsstelle |
| `zuege` | Zugnummer, Linie, Gültigkeit und Aktivstatus |
| `fahrplan` | Reihenfolge, Betriebsstelle, Gleis, Zeiten und Tag-Offset |
| `verkehrsregeln` | Abschnittsbezogene Verkehrstage und Zeitversätze |
| `stwsim_projekte` | Versionierte Infrastruktur und Signal-/Gleiszuordnungen |

Der Server lädt den Katalog und erstellt für ein Projekt und einen Betriebstag
einen Fahrplan. Die Simulation, die Fahrtstellung der Signale und die
Belegtmeldungen laufen auf dem jeweiligen Desktop. Das Öffnen desselben
Projekts auf mehreren Rechnern erzeugt voneinander unabhängige Sitzungen.

Für den SQLite-Erstimport eine JSON-Datei mit zwei Schlüsseln erstellen.
Unter `catalog` stehen die ersten
fünf Tabellen als Listen von Zeilen. Unter `projects` steht für jede Anlage
ein Objekt mit `id`, `document` und `configuration`. Der Import erfolgt in
einer Transaktion. Bereits gefüllte Tabellen verhindern einen erneuten Import.
Die Serverkonfiguration und der Import eigener Daten sind in der
[Installationsanleitung](api_betrieb.md#datenbank-wählen-und-sichern) beschrieben.

## Vorhandenen MySQL- oder MariaDB-Katalog anbinden

Nur der Serverprozess benötigt die Datenbankzugangsdaten. Die folgenden
Schritte setzen die fünf vorhandenen Katalogtabellen voraus.

1. Datenbank sichern und als Administrator
   [database/001_projekte.sql](../database/001_projekte.sql) für die zusätzliche
   Projekttabelle ausführen. Bestehende Tabellen bleiben unangetastet.
2. Für den eingeschränkten API-Benutzer die Zugriffsrechte aus
   [database/002_api_project_permissions.sql](../database/002_api_project_permissions.sql)
   an die tatsächlichen Konto- und Hostnamen anpassen und vergeben.
3. In `/etc/stwsim/server.env` die Variable `STWSIM_SQLITE_PATH` entfernen und die folgenden Werte setzen.
4. `sudo systemctl restart stwsim-api` ausführen und den Status prüfen.

| Variable | Bedeutung |
| --- | --- |
| `STWSIM_DB_HOST` | Servername gemäß TLS-Zertifikat, Standard `localhost` |
| `STWSIM_DB_PORT` | Standard `3306` |
| `STWSIM_DB_NAME` | Standard `stwsim_einfach` |
| `STWSIM_DB_USER` | Eingeschränktes Datenbankkonto |
| `STWSIM_DB_PASSWORD` | Passwort aus der geschützten Serverkonfiguration |
| `STWSIM_DB_CA` | Für das Dienstkonto lesbare CA-Datei, falls die Zertifizierungsstelle im System fehlt |

Die TLS-Prüfung kontrolliert Zertifikatskette und Servernamen.
