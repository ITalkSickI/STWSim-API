#!/usr/bin/env bash
# Neuinstallation aus einem vertrauenswürdigen Checkout auf Debian/Ubuntu.
set -euo pipefail
umask 022

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--check" ) ]]; then
    fail 'Aufruf: sudo bash deploy/install.sh oder bash deploy/install.sh --check'
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
target=/opt/stwsim
config=/etc/stwsim
unit=/etc/systemd/system/stwsim-api.service
python="$target/.venv-server/bin/python"

if [[ "${1:-}" != "--check" ]]; then
    [[ "$EUID" -eq 0 ]] || fail 'Für die Installation bitte sudo bash deploy/install.sh verwenden.'
    [[ -d /run/systemd/system && -x /usr/bin/apt-get ]] || fail 'Debian/Ubuntu mit laufendem systemd benötigt.'
    for path in "$target" "$config" "$unit" /var/lib/stwsim; do
        if [[ -e "$path" || -L "$path" ]]; then
            fail "$path existiert bereits. Abbruch ohne Änderung. Für Updates siehe docs/server_update.md."
        fi
    done
    if getent passwd stwsim >/dev/null || getent group stwsim >/dev/null || systemctl cat stwsim-api.service >/dev/null 2>&1; then
        fail 'Benutzer, Gruppe oder Dienst stwsim existiert bereits. Bestehende Installation zuerst prüfen.'
    fi
    printf 'STWSIM_STEP 1\n'
    apt-get update
    apt-get install -y --no-install-recommends python3 python3-venv ca-certificates
fi

python3 -I -B -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || fail 'Python ab 3.10 erforderlich.'
printf 'STWSIM_STEP 2\n'
files="$(python3 -I -B tools/package_api_update.py --list-files | tr -d '\r')"
[[ -n "$files" ]] || fail 'API-Dateiliste fehlt.'
for path in tools database web deploy; do
    [[ -d "$path" && ! -L "$path" ]] || fail "Kein reguläres Verzeichnis: $path"
done
check_source() {
    [[ -f "$1" && ! -L "$1" ]] || fail "Keine reguläre Quelldatei: $1"
}
check_source deploy/server.env.example
check_source deploy/stwsim-api.service
while IFS= read -r path; do
    check_source "$path"
done <<< "$files"
python3 -I -B - <<'PY'
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path.cwd()))
from stellsim_api import project_model_status
from stellsim_sqlite import SQLiteRepository

with tempfile.TemporaryDirectory() as work:
    db = SQLiteRepository(Path(work) / "check.sqlite3")
    if db.status()["status"] != "ready" or db.projects() or project_model_status()["status"] != "ready":
        sys.exit("Prüfung des Projektmodells oder der Datenbank fehlgeschlagen.")
print("API-Dateien, Projektmodell und SQLite geprüft.")
PY
if [[ "${1:-}" == "--check" ]]; then
    exit 0
fi

python3 -I -B -c 'import socket; socket.socket().bind(("127.0.0.1", 8766))' || fail 'Port 8766 ist belegt.'
printf 'STWSIM_STEP 3\n'
install -d -o root -g root -m 0755 "$target"
while IFS= read -r path; do
    install -D -o root -g root -m 0644 "$path" "$target/$path"
done <<< "$files"
printf 'STWSIM_STEP 4\n'
python3 -m venv "$target/.venv-server"
"$python" -m pip install --disable-pip-version-check -r "$target/requirements-server.txt"

printf 'STWSIM_STEP 5\n'
useradd --system --user-group --home-dir /var/lib/stwsim --no-create-home --shell /usr/sbin/nologin stwsim
install -d -o root -g stwsim -m 0750 "$config"
install -o root -g root -m 0600 deploy/server.env.example "$config/server.env"
install -o root -g stwsim -m 0640 /dev/null "$config/access.json"
printf '[]\n' > "$config/access.json"
install -o root -g root -m 0644 deploy/stwsim-api.service "$unit"
printf 'STWSIM_STEP 6\n'
systemctl daemon-reload
systemctl enable --now stwsim-api.service
printf 'STWSIM_STEP 7\n'
"$python" -I -B - <<'PY'
import json
import sys
import time
from urllib.request import build_opener, ProxyHandler

client = build_opener(ProxyHandler({}))
for attempt in range(20):
    try:
        with client.open("http://127.0.0.1:8766/", timeout=2) as page:
            page_ok = page.headers.get_content_type() == "text/html"
        with client.open("http://127.0.0.1:8766/v1/status", timeout=2) as response:
            result = json.load(response)
        if page_ok and result.get("service") == "stwsim-api" and result.get("status") == "ready":
            break
    except (OSError, ValueError):
        pass
    time.sleep(0.5)
else:
    sys.exit("Dienst noch nicht bereit. Mit journalctl -u stwsim-api prüfen und Admin-Zugang gemäß docs/api_betrieb.md ausstellen.")
PY

printf 'STWSim läuft auf http://127.0.0.1:8766/\n'
printf 'STWSIM_STEP 8\n'
"$python" -I -B "$target/tools/manage_api_access.py" issue admin --role admin --days 90 --file "$config/access.json"
