"""Zentraler Konfigurations-/Fahrplandienst. Keine öffentliche DB im Desktop."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import ssl
from urllib.parse import unquote, urlsplit, parse_qs

from stellsim_database import DatabaseRepository, DatabaseUnavailable, Conflict, json_value
from stellsim_database_timetable import build_timetable

MAX_BODY = 16 * 1024 * 1024


class DatabaseServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, repository, token):
        if not isinstance(token, str) or len(token) < 32:
            raise ValueError("Server-API-Token muss mindestens 32 Zeichen besitzen")
        self.repository, self.token = repository, token
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_args):
        # Keine Tokens, SQL, Zugangsdaten oder Requests in Standardlogs.
        pass

    def reply(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False, default=json_value, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("Transfer-Encoding wird nicht unterstützt")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= MAX_BODY:
            raise ValueError("Ungültige Nachrichtengröße")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("Unvollständige Nachricht")
        result = json.loads(data, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Ungültige Zahl")))
        if not isinstance(result, dict):
            raise ValueError("JSON-Objekt erwartet")
        return result

    def handle_request(self, method):
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), ("Bearer " + self.server.token).encode()):
            return self.reply(401, {"error": "Anmeldung erforderlich"})
        parts = [unquote(p) for p in urlsplit(self.path).path.split("/") if p]
        repo = self.server.repository
        try:
            if method == "GET" and parts == ["v1", "catalog"]:
                result = repo.catalog()
            elif method == "GET" and parts == ["v1", "projects"]:
                result = {"projects": repo.projects()}
            elif len(parts) == 3 and parts[:2] == ["v1", "projects"]:
                if method == "GET":
                    result = repo.get_project(parts[2])
                elif method == "PUT":
                    data = self.body()
                    result = repo.put_project(parts[2], data["document"], data["configuration"], data["revision"])
                else:
                    return self.reply(405, {"error": "Methode nicht erlaubt"})
            elif method == "GET" and len(parts) == 4 and parts[:2] == ["v1", "projects"] and parts[3] == "timetable":
                day = parse_qs(urlsplit(self.path).query).get("date", [""])[0]
                project = repo.get_project(parts[2])
                result = build_timetable(repo.catalog(), project["document"], project["configuration"], day)
                result["project_revision"] = project["revision"]
            elif method == "PUT" and len(parts) == 3 and parts[:2] == ["v1", "stops"]:
                data = self.body()
                result = repo.update_stop(int(parts[2]), data["revision"], data["changes"])
            else:
                return self.reply(404, {"error": "Endpunkt nicht vorhanden"})
            self.reply(200, result)
        except Conflict:
            self.reply(409, {"error": "Datensatz wurde inzwischen geändert. Bitte neu laden."})
        except KeyError:
            self.reply(404, {"error": "Datensatz oder Pflichtfeld fehlt"})
        except (ValueError, TypeError):
            self.reply(400, {"error": "Ungültige Anfrage oder unvollständige Projektierung"})
        except DatabaseUnavailable:
            self.reply(503, {"error": "Dienst nicht verfügbar. Serverkonfiguration prüfen."})
        except Exception:
            self.reply(500, {"error": "Serverfehler; keine internen Details werden übertragen"})

    def do_GET(self):
        self.handle_request("GET")

    def do_PUT(self):
        self.handle_request("PUT")


def main():
    # Alter Dateiname bleibt als Einstieg erhalten, aber kein gemeinsames
    # schreibberechtigtes Token und kein http.server im normalen Betrieb mehr.
    from stellsim_api import main as secure_main
    secure_main()


if __name__ == "__main__":
    main()
