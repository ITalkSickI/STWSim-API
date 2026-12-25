"""WSGI-API hinter lokalem HTTPS-Reverse-Proxy; keine DB-Geheimnisse im Client."""
import argparse
from datetime import datetime, timezone
import hashlib
import hmac
from http import HTTPStatus
import json
import logging
import os
from pathlib import Path
import re
import stat
from urllib.parse import parse_qs

from stellsim_database import CATALOG_TABLES, DatabaseRepository, DatabaseUnavailable, Conflict, json_value
from stellsim_database_timetable import build_timetable

MAX_BODY = 16 * 1024 * 1024
SCOPES = {"read", "projects:write", "timetable:write", "monitor:read", "live:write"}
LOG = logging.getLogger("stwsim.audit")
API_VERSION = "v1"
ROOT = Path(__file__).resolve().parent
WEB_FILES = {"/": ("admin.html", "text/html"), "/admin.js": ("admin.js", "text/javascript"),
             "/admin.css": ("admin.css", "text/css")}


def web_response(path, method, start_response):
    name, mime = WEB_FILES[path]
    body = (ROOT / "web" / name).read_bytes()
    start_response("200 OK", [
        ("Content-Type", mime + "; charset=utf-8"), ("Content-Length", str(len(body))),
        ("Cache-Control", "no-cache"), ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
        ("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; "
         "form-action 'none'; frame-ancestors 'none'"),
    ])
    return [] if method == "HEAD" else [body]


def project_model_status():
    """Gleichen Modellpfad wie Projektspeichern ohne Datenbankänderung prüfen."""
    try:
        from stellsim_document import normalize_document
        normalize_document({})
    except FileNotFoundError as exc:
        code = ("timing_defaults_missing" if Path(exc.filename or "").name == "timing_defaults.json"
                else "project_model_assets_unavailable")
    except ImportError:
        code = "project_model_dependency_missing"
    except OSError:
        code = "project_model_assets_unavailable"
    except Exception:
        code = "project_model_unavailable"
    else:
        return {"status": "ready", "error_code": None}
    LOG.warning("component=project_model error_code=%s", code)
    return {"status": "unavailable", "error_code": code}


def server_status(repo, *, public_read=True):
    """Öffentliche Betriebsdaten mit festen Fehlercodes statt interner Details."""
    model = project_model_status()
    try:
        database = repo.status()
    except Exception:
        # Auch alternative Repository-Implementierungen müssen geheimnisfreie
        # Diagnosen liefern, wenn ihr Statuszugriff selbst fehlschlägt.
        database = {"status": "unavailable", "error_code": "database_unavailable",
                    "catalog": {"status": "unavailable", "error_code": "database_unavailable",
                                "counts": {table: None for table in CATALOG_TABLES}},
                    "projects": {"status": "unavailable", "error_code": "database_unavailable", "count": None}}
    return {"service": "stwsim-api", "api_version": API_VERSION,
            "status": "ready" if database["status"] == model["status"] == "ready" else "degraded",
            "public_read": public_read,
            "capabilities": {"catalog": True, "projects": True, "compiled_timetable": True,
                             "scoped_writes": True, "live_simulation": False},
            "database": database, "project_model": model}


class AccessFile:
    """Bei jeder Anfrage neu lesen: Sperren wirken ohne Server-Neustart.

    Nur SHA-256 zufälliger 256-Bit-Tokens speichern, niemals Benutzerpasswörter.
    Ungültige/fehlende Konfiguration sperrt geschützte Zugriffe.
    """
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        with self.path.open(encoding="utf-8") as handle:
            if os.name == "posix" and stat.S_IMODE(os.fstat(handle.fileno()).st_mode) & 0o027:
                raise ValueError("Zugangsdatei benötigt Rechte 0600 oder 0640")
            data = json.load(handle)
        if not isinstance(data, list):
            raise ValueError("Zugangsdatei muss eine Liste sein")
        seen, hashes = set(), set()
        for account in data:
            if not isinstance(account, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(account.get("id", ""))):
                raise ValueError("Ungültige Zugangs-ID")
            digest = account.get("sha256", "")
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Ungültiger Token-Hash")
            scopes = account.get("scopes")
            if not isinstance(scopes, list) or any(not isinstance(s, str) or s not in SCOPES for s in scopes):
                raise ValueError("Ungültige Zugriffsrechte")
            if account["id"] in seen or digest in hashes or type(account.get("enabled")) is not bool:
                raise ValueError("Doppelter oder ungültiger Zugang")
            expires = datetime.fromisoformat(account["expires_at"])
            if expires.tzinfo is None:
                raise ValueError("Ablaufzeit benötigt Zeitzone")
            seen.add(account["id"])
            hashes.add(digest)
        return data

    def authenticate(self, header):
        accounts = self.load()
        if not header.startswith("Bearer "):
            return None
        token = header[7:]
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        for account in accounts:
            if hmac.compare_digest(digest, account["sha256"]):
                if account["enabled"] and datetime.fromisoformat(account["expires_at"]) > datetime.now(timezone.utc):
                    return account
        return None


def dispatch(repo, method, parts, query, body, *, public_read=True):
    """Gemeinsame Endpunkte; Rechteprüfung muss vor diesem Aufruf erfolgen."""
    if method == "GET" and parts == ["v1", "status"]:
        return server_status(repo, public_read=public_read)
    if method == "GET" and parts == ["v1", "catalog"]:
        return repo.catalog()
    if method == "GET" and parts == ["v1", "projects"]:
        return {"projects": repo.projects()}
    if len(parts) == 3 and parts[:2] == ["v1", "projects"]:
        if method == "GET":
            return repo.get_project(parts[2])
        if method == "PUT":
            data = body()
            return repo.put_project(parts[2], data["document"], data["configuration"], data["revision"])
    if method == "GET" and len(parts) == 4 and parts[:2] == ["v1", "projects"] and parts[3] == "timetable":
        day = parse_qs(query).get("date", [""])[0]
        project = repo.get_project(parts[2])
        result = build_timetable(repo.catalog(), project["document"], project["configuration"], day)
        result["project_revision"] = project["revision"]
        return result
    if method == "PUT" and len(parts) == 3 and parts[:2] == ["v1", "stops"]:
        data = body()
        return repo.update_stop(int(parts[2]), data["revision"], data["changes"])
    raise KeyError("Unbekannter Endpunkt")


def public_read_endpoint(method, parts):
    """Explizite Freigabe: neue Endpunkte werden nicht automatisch öffentlich."""
    return method == "GET" and (
        parts in (["v1", "status"], ["v1", "catalog"], ["v1", "projects"])
        or (len(parts) == 3 and parts[:2] == ["v1", "projects"] and bool(parts[2]))
        or (len(parts) == 4 and parts[:2] == ["v1", "projects"]
            and bool(parts[2]) and parts[3] == "timetable"))


class Application:
    def __init__(self, repository, access, *, public_read=True, monitor_path=None):
        from stellsim_monitor import Monitor
        self.monitor = Monitor(monitor_path)
        self.repository, self.access = repository, access
        self.public_read = public_read

    def __call__(self, environ, start_response):
        identity, category = "anonymous", "unknown"
        try:
            method = environ.get("REQUEST_METHOD", "")
            path = environ.get("PATH_INFO", "")
            if path == "/favicon.ico" and method in {"GET", "HEAD"}:
                start_response("204 No Content", [("Cache-Control", "public, max-age=86400")])
                return []
            if method in {"GET", "HEAD"} and path in WEB_FILES:
                return web_response(path, method, start_response)
            parts = path.strip("/").split("/")
            category = parts[1] if len(parts) > 1 and parts[1] in {"projects", "stops", "catalog", "status"} else "unknown"
            admin = parts in (["v1", "monitor"], ["v1", "logs"], ["v1", "trains"])
            live = (len(parts) == 3 and parts[:2] == ["v1", "live"]
                    and re.fullmatch(r"[a-f0-9]{32}", parts[2]))
            if admin or live:
                category = parts[1]
            required = "monitor:read" if admin and method == "GET" else "read" if method == "GET" else (
                "live:write" if method == "PUT" and live else
                "projects:write" if method == "PUT" and category == "projects" else
                "timetable:write" if method == "PUT" and category == "stops" else None)
            if required is None:
                return self.reply(start_response, 405, {"error": "Methode nicht erlaubt"}, identity, category)
            if not (self.public_read and public_read_endpoint(method, parts)):
                header = environ.get("HTTP_AUTHORIZATION", "")
                if not header:
                    return self.reply(start_response, 401, {"error": "Für diesen Zugriff ist ein Zugang erforderlich"}, identity, category)
                try:
                    account = self.access.authenticate(header)
                except (OSError, ValueError, KeyError, TypeError):
                    raise DatabaseUnavailable("Zugangsverwaltung nicht verfügbar") from None
                if account is None:
                    return self.reply(start_response, 401, {"error": "Anmeldung erforderlich"}, identity, category)
                identity = account["id"]
                if required not in account["scopes"]:
                    return self.reply(start_response, 403, {"error": "Berechtigung fehlt"}, identity, category)

            def body():
                if environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
                    raise ValueError("Content-Type application/json erforderlich")
                length = int(environ.get("CONTENT_LENGTH") or 0)
                if not 0 < length <= MAX_BODY:
                    raise ValueError("Ungültige Nachrichtengröße")
                raw = environ["wsgi.input"].read(length)
                if len(raw) != length:
                    raise ValueError("Unvollständige Nachricht")
                data = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Ungültige Zahl")))
                if not isinstance(data, dict):
                    raise ValueError("JSON-Objekt erwartet")
                return data

            query = environ.get("QUERY_STRING", "")
            if admin and parts[1] == "monitor":
                result = self.monitor.observe(server_status(self.repository, public_read=self.public_read))
                result["installation"] = self.monitor.status(ROOT)
            elif admin and parts[1] == "logs":
                result = self.monitor.events(parse_qs(query))
            elif admin and parts[1] == "trains":
                result = self.monitor.snapshot()
            elif live and method == "PUT":
                result = self.monitor.receive(self.repository, identity, parts[2], body())
            else:
                result = dispatch(self.repository, method, parts, query, body, public_read=self.public_read)
                if parts == ["v1", "status"]:
                    self.monitor.observe(result)
            return self.reply(start_response, 200, result, identity, category)
        except Conflict:
            code, message = 409, "Daten inzwischen geändert; neu laden"
        except KeyError:
            code, message = 404, "Endpunkt, Datensatz oder Pflichtfeld fehlt"
        except (ValueError, TypeError, OverflowError):
            code, message = 400, "Ungültige Anfrage oder Projektierung"
        except DatabaseUnavailable:
            code, message = 503, "Dienst nicht verfügbar; Serverkonfiguration prüfen"
        except Exception:
            LOG.warning("component=api resource=%s error_code=internal_error", category)
            code, message = 500, "Interner Serverfehler"
        return self.reply(start_response, code, {"error": message}, identity, category)

    def reply(self, start_response, code, payload, identity, category):
        body = json.dumps(payload, ensure_ascii=False, default=json_value, allow_nan=False).encode()
        headers = [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body))),
                   ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
        if code == 401:
            headers.append(("WWW-Authenticate", 'Bearer realm="stwsim"'))
        # Keine URLs, Bodies, Header, Tokens oder DB-Fehlermeldungen protokollieren.
        LOG.info("account=%s resource=%s status=%s", identity, category, code)
        if code >= 400 or category not in {"logs", "monitor", "trains"}:
            resource = {"projects": "Projekte", "stops": "Fahrplanhalte", "catalog": "Katalog",
                        "status": "Status", "trains": "Zugübersicht", "live": "Zugmeldung",
                        "logs": "Protokoll", "monitor": "Serververwaltung"}.get(category, "Unbekannter Endpunkt")
            description = f"{resource} · HTTP {code}"
            if code >= 400:
                description += " · " + payload["error"]
            try:
                self.monitor.log("API", description, code)
            except Exception:
                LOG.error("component=monitor error_code=log_unavailable")
        start_response(f"{code} {HTTPStatus(code).phrase}", headers)
        return [body]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--access-file", default="/etc/stwsim/access.json")
    parser.add_argument("--sqlite", default=os.environ.get("STWSIM_SQLITE_PATH"),
                        help="Lokale SQLite-Datei anstelle von MariaDB")
    parser.add_argument("--monitor-db", default=os.environ.get("STWSIM_MONITOR_PATH"),
                        help="Datei für den Verlauf von Server- und API-Ereignissen")
    parser.add_argument("--private-read", action="store_true", help="Auch Laden nur mit gültigem Lesezugang erlauben")
    args = parser.parse_args()
    access = AccessFile(args.access_file)
    if args.private_read:
        access.load()
    if args.sqlite:
        from stellsim_sqlite import SQLiteRepository
        repository = SQLiteRepository(args.sqlite)
    else:
        repository = DatabaseRepository()
    from waitress import serve
    logging.basicConfig(level=logging.INFO)
    log_path = args.monitor_db or (args.sqlite + ".monitor.sqlite3" if args.sqlite else None)
    app = Application(repository, access, public_read=not args.private_read, monitor_path=log_path)
    from stellsim_monitor import ServerLogHandler
    logging.getLogger("waitress").addHandler(ServerLogHandler(app.monitor))
    app.monitor.observe(server_status(repository, public_read=not args.private_read))
    serve(app, host="127.0.0.1", port=args.port,
          threads=4, connection_limit=64, channel_timeout=30,
          max_request_header_size=16384, max_request_body_size=MAX_BODY,
          expose_tracebacks=False, clear_untrusted_proxy_headers=True)


if __name__ == "__main__":
    main()
