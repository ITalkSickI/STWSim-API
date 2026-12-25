"""Einmalige Installation auf dem Linux-Server aus einem geprüften Checkout."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
PHASES = ["Systempakete installieren", "Serverdateien und Datenbank prüfen",
          "Dateien nach /opt/stwsim kopieren", "Python-Umgebung einrichten",
          "Dienstkonto und Rechte einrichten", "systemd-Dienst starten",
          "API und Weboberfläche prüfen", "Admin-Zugang ausstellen"]


class Setup:
    def __init__(self):
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(32)
        self.until = time.monotonic() + 900
        self.status = "ready"
        self.phase = 0
        self.events = []
        if any(Path(p).exists() for p in ("/opt/stwsim", "/etc/stwsim", "/var/lib/stwsim",
                                          "/etc/systemd/system/stwsim-api.service")):
            self.status = "existing"
            self.event("Vorhandene Installation oder Konfiguration erkannt. Keine Änderungen durchgeführt.")

    def info(self):
        with self.lock:
            return dict(status=self.status, phase=self.phase, steps=PHASES, events=list(self.events))

    def event(self, description, error=False):
        self.events.insert(0, {"created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "description": description, "source": "Installation",
                               "level": "Fehler" if error else "Info"})

    def start(self):
        with self.lock:
            if self.status != "ready" or time.monotonic() >= self.until:
                return False
            self.status = "running"
            self.event("Installation gestartet")
            threading.Thread(target=self.install).start()
            return True

    def install(self):
        # Ausschließlich das fest vorgegebene Skript. Keine Pfade oder Argumente
        # aus HTTP-Anfragen übernehmen und keine Token-Ausgabe an den Browser senden.
        try:
            with subprocess.Popen(["/bin/bash", str(ROOT / "deploy/install.sh")],
                                  cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, text=True, errors="replace") as proc:
                for line in proc.stdout:
                    if line.startswith("STWSIM_STEP ") and line.strip().split()[-1].isdigit():
                        phase = int(line.strip().split()[-1])
                        with self.lock:
                            if phase == self.phase + 1 and phase <= len(PHASES):
                                self.phase = phase
                                self.event(PHASES[phase - 1])
                    else:
                        print(line, end="", flush=True)
                result = proc.wait()
        except OSError:
            result = 1
        with self.lock:
            self.status = "failed" if result else "installed"
            if result:
                stage = PHASES[self.phase - 1] if self.phase else "Voraussetzungen prüfen"
                self.event(f"{stage} fehlgeschlagen (Exit {result}). Details im Installationsterminal.", True)
            else:
                self.event("Dienst gestartet und API-Antwort geprüft")
            self.until = time.monotonic() + 180


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, code, payload, mime="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def authenticated(self):
        token = self.headers.get("Authorization", "")
        return hmac.compare_digest(token.encode(), ("Bearer " + self.server.setup.token).encode())

    def do_GET(self):
        files = {"/install": ("admin.html", "text/html"), "/admin.css": ("admin.css", "text/css"),
                 "/admin.js": ("admin.js", "text/javascript")}
        if self.path in files:
            name, mime = files[self.path]
            return self.respond(200, (ROOT / "web" / name).read_bytes(), mime)
        if self.path != "/v1/installation":
            return self.respond(404, {})
        if not self.authenticated():
            return self.respond(401, {"error": "Installations-Token erforderlich"})
        return self.respond(200, self.server.setup.info())

    def do_POST(self):
        if self.path != "/v1/installation":
            return self.respond(404, {})
        if not self.authenticated():
            return self.respond(401, {"error": "Installations-Token erforderlich"})
        if not self.server.setup.start():
            return self.respond(409, {"error": "Installation läuft oder wurde bereits ausgeführt"})
        return self.respond(202, self.server.setup.info())


def main():
    if os.name != "posix" or os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise SystemExit("Auf dem Zielsystem mit sudo python3 -I deploy/setup.py starten. systemd erforderlich.")
    with ThreadingHTTPServer(("127.0.0.1", 8767), Handler) as server:
        server.setup = Setup()
        server.timeout = 1
        print("http://127.0.0.1:8767/install")
        print("Temporärer Installations-Token (15 Minuten zum Starten)", server.setup.token, flush=True)
        while time.monotonic() < server.setup.until or server.setup.status == "running":
            server.handle_request()


if __name__ == "__main__":
    main()
