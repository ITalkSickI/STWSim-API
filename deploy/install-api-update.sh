#!/usr/bin/env bash
# Vorhandene /opt/stwsim-Installation aktualisieren; keine DB-/Nginx-Änderungen.
set -euo pipefail

if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--check" ) ]]; then
    printf 'Aufruf: bash install-api-update.sh [--check]\n' >&2
    exit 2
fi
stwsim_update_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
stwsim_target_dir=/opt/stwsim
stwsim_files=(
    stellsim_api.py stellsim_database.py stellsim_database_server.py stellsim_sqlite.py
    stellsim_database_timetable.py stellsim_document.py stellsim_blocks.py
    stellsim_elements.py stellsim_frame.py stellsim_portals.py
    stellsim_station_tracks.py stellsim_occupancy.py stellsim_timing.py
    stellsim_timetable.py stellsim_clock.py timing_defaults.json
    requirements-server.txt tools/manage_api_access.py stellsim_monitor.py
    web/admin.html web/admin.css web/admin.js
)
if [[ ! -x "$stwsim_target_dir/.venv-server/bin/python" || ! -f "$stwsim_target_dir/stellsim_api.py" ]]; then
    printf 'Vorhandene API-Installation /opt/stwsim mit .venv-server erforderlich.\n' >&2
    exit 1
fi
for stwsim_parent in . tools web database; do
    if [[ -L "$stwsim_target_dir" || -L "$stwsim_target_dir/$stwsim_parent" || -L "$stwsim_update_dir/$stwsim_parent" ]]; then
        printf 'Installationsverzeichnisse dürfen keine symbolischen Verknüpfungen sein.\n' >&2
        exit 1
    fi
done
cd -- "$stwsim_update_dir"
sha256sum --strict --check SHA256SUMS
for stwsim_relative in "${stwsim_files[@]}"; do
    if [[ ! -f "$stwsim_relative" || -L "$stwsim_relative" || -L "$stwsim_target_dir/$stwsim_relative" ||
          ( -e "$stwsim_target_dir/$stwsim_relative" && ! -f "$stwsim_target_dir/$stwsim_relative" ) ]]; then
        printf 'Keine reguläre Quelldatei oder unsicheres Ziel: %s\n' "$stwsim_relative" >&2
        exit 1
    fi
done
"$stwsim_target_dir/.venv-server/bin/python" -B -c '
import sys
sys.path.insert(0, sys.argv[1])
import waitress, pymysql
from stellsim_api import Application
from stellsim_document import normalize_document
from stellsim_sqlite import SQLiteRepository
normalize_document({})
print("API-Module und Projektmodell OK; kein Datenbankzugriff")
' "$stwsim_update_dir"
if [[ "${1:-}" == "--check" ]]; then
    printf 'Nur geprüft; Installation und Dienst unverändert.\n'
    exit 0
fi
if [[ "$EUID" -ne 0 ]]; then
    printf 'Für Installation erneut mit sudo aufrufen; --check benötigt keine Schreibrechte.\n' >&2
    exit 1
fi
stwsim_backup_dir="$(mktemp -d /opt/stwsim-api-backup.XXXXXX)"
printf 'Wiederherstellbare Sicherung der vorhandenen API-Dateien: %s\n' "$stwsim_backup_dir"
for stwsim_relative in "${stwsim_files[@]}"; do
    if [[ -f "$stwsim_target_dir/$stwsim_relative" ]]; then
        install -D -o root -g root -m 0644 "$stwsim_target_dir/$stwsim_relative" "$stwsim_backup_dir/$stwsim_relative"
    fi
done
for stwsim_relative in "${stwsim_files[@]}"; do
    install -D -o root -g root -m 0644 "$stwsim_update_dir/$stwsim_relative" "$stwsim_target_dir/$stwsim_relative"
done
systemctl restart stwsim-api
systemctl is-active --quiet stwsim-api
printf 'API aktualisiert. Datenbank, server.env, Zugangstokens, Zertifikate und Nginx unverändert.\n'
