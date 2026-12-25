"""Betriebsprotokoll und kurzlebige, bestätigte Meldungen aus dem Simulator."""
from datetime import datetime, timezone
import logging
import math
from pathlib import Path
import sqlite3
import threading
import time

from stellsim_clock import parse_clock_time
from stellsim_database import Conflict
from stellsim_database_timetable import build_timetable


STATES = {
    "halt_am_signal": "Halt", "wartend": "Wartet", "fahrstrasse_erwartet": "Wartet auf Fahrstraße",
    "abfahrbereit": "Abfahrbereit", "signalsicht": "Signalsicht", "annaeherung": "Annäherung",
    "fahrend": "Unterwegs", "im_streckenblock": "Im Streckenblock", "ziel_erreicht": "Angekommen",
}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ServerLogHandler(logging.Handler):
    """Waitress meldet Fehler auch außerhalb von WSGI. Keine Requestdaten übernehmen."""
    def __init__(self, monitor):
        super().__init__()
        self.monitor = monitor

    def emit(self, record):
        if record.levelno >= logging.ERROR:
            level = "Fehler"
        elif record.levelno >= logging.WARNING:
            level = "Warnung"
        else:
            level = "Info"
        message = str(record.msg)
        if message.startswith("Serving on "):
            message = "HTTP-Server nimmt Verbindungen an"
        elif "queue depth" in message.lower():
            message = "Anfragen warten auf freie API-Threads"
        elif "connection limit" in message.lower():
            message = "Verbindungslimit erreicht"
        elif record.exc_info:
            message = "HTTP-Anfrage fehlgeschlagen · " + record.exc_info[0].__name__
        else:
            message = "HTTP-Server · " + record.funcName + " · " + record.levelname
        try:
            self.monitor.log("Server", message, level=level)
        except sqlite3.Error:
            self.handleError(record)


class Monitor:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.start = time.monotonic()
        self.started_at = timestamp()
        self.records = sqlite3.connect(path or ":memory:", check_same_thread=False, timeout=2)
        self.records.row_factory = sqlite3.Row
        self.records.executescript("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, created TEXT NOT NULL, source TEXT NOT NULL,
                level TEXT NOT NULL, description TEXT NOT NULL, code INTEGER
            );
            CREATE INDEX IF NOT EXISTS levels ON events(level, id);
        """)
        self.sources = {}
        self.database_state = None
        self.log("Server", "API-Prozess gestartet")

    def log(self, source, description, code=None, level=None):
        level = level or ("Fehler" if code and code >= 400 else "Info")
        with self.lock, self.records:
            self.records.execute("INSERT INTO events(created,source,level,description,code) VALUES (?,?,?,?,?)",
                                 (timestamp(), source, level, description, code))

    def observe(self, status):
        with self.lock:
            current = (status["database"]["status"], status["project_model"]["status"])
            for idx, (name, value) in enumerate(zip(("Datenbank", "Projektmodell"), current)):
                if self.database_state and self.database_state[idx] == value:
                    continue
                message = {"ready": "bereit", "degraded": "eingeschränkt verfügbar"}.get(value, "nicht verfügbar")
                try:
                    self.log("Server", name + " " + message, level="Info" if value == "ready" else "Fehler")
                except sqlite3.Error:
                    logging.getLogger("stwsim.audit").error("component=monitor error_code=log_unavailable")
            self.database_state = current
        status["uptime_seconds"] = int(time.monotonic() - self.start)
        status["started_at"] = self.started_at
        return status

    def events(self, query):
        where, values = [], []
        for field in ("level", "source"):
            value = query.get(field, [""])[0]
            if value:
                where.append(field + "=?")
                values.append(value)
        search = query.get("q", [""])[0].strip()
        if search:
            where.append("instr(lower(description),lower(?)) > 0")
            values.append(search)
        before = int(query.get("before", ["0"])[0])
        if not 0 <= before < 2**63:
            raise ValueError("Ungültige Protokollposition")
        if before:
            where.append("id < ?")
            values.append(before)
        clause = " WHERE " + " AND ".join(where) if where else ""
        with self.lock:
            rows = self.records.execute("SELECT * FROM events" + clause + " ORDER BY id DESC LIMIT 101",
                                        values).fetchall()
        return {"events": [dict(row) for row in rows[:100]], "more": len(rows) > 100}

    def status(self, root):
        root = Path(root)
        service = Path("/etc/systemd/system/stwsim-api.service")
        checks = [("API-Code", (root / "stellsim_api.py").is_file()),
                  ("Verwaltungsoberfläche", all((root / "web" / f).is_file()
                                               for f in ("admin.html", "admin.css", "admin.js"))),
                  ("Python-Umgebung", (root / ".venv-server/bin/python").is_file()),
                  ("systemd-Dienst", root == Path("/opt/stwsim") and service.is_file())]
        return {"installed": all(ok for _, ok in checks), "checks": checks}

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            self.sources = {key: pair for key, pair in self.sources.items() if now - pair[0] < 15}
            latest = {}
            for _, rows in sorted(self.sources.values(), key=lambda item: item[0]):
                for row in rows:
                    latest[(row["project"], row["date"], row["stop"])] = row
            return {"trains": sorted(latest.values(), key=lambda row: (row["number"], row["station"]))}

    def receive(self, repo, identity, session, data):
        key = (identity, session)
        reports = data["trains"]
        if not isinstance(reports, list) or len(reports) > 2048:
            raise ValueError("Ungültige Zugliste")
        if not reports:
            with self.lock:
                self.sources.pop(key, None)
            return {"accepted": 0}
        now = seconds(data["now"])
        if type(data["paused"]) is not bool:
            raise ValueError("Ungültiger Betriebszustand")
        project = repo.get_project(data["project"])
        if data["revision"] != project["revision"]:
            raise Conflict("Projekt geändert")
        catalog = repo.catalog()
        plan = build_timetable(catalog, project["document"], project["configuration"], data["date"])
        entries = {item["database_stop_id"]: item for item in plan["entries"]}
        routes = {}
        for stop in catalog["fahrplan"]:
            routes.setdefault(stop["zugnummer"], []).append(stop)
        result = []
        for report in reports:
            entry = entries[report["stop"]]
            journey = routes[entry["number"]]
            idx = next(i for i, stop in enumerate(journey) if stop["id"] == report["stop"])
            result.append(train_row(project, plan, entry, journey, idx, report, now, data["paused"]))
        with self.lock:
            self.snapshot()
            self.sources[key] = (time.monotonic(), result)
        return {"accepted": len(result)}


def seconds(number):
    if type(number) not in (int, float) or not math.isfinite(number) or not 0 <= number < 10**9:
        raise ValueError("Ungültige Betriebszeit")
    return number


def train_row(project, plan, entry, journey, idx, report, now, paused):
    state = report["state"]
    arrival = seconds(report["arrival"])
    departure = report.get("departure")
    if arrival > now or (departure is not None and not arrival <= seconds(departure) <= now):
        raise ValueError("Station noch nicht erreicht")
    stop = entry["stops"][0] if entry["stops"] else {}
    if report["track"] != (stop.get("station_track_id") or entry.get("pass_track")):
        raise ValueError("Bahnhofsgleis stimmt nicht überein")
    if (state not in STATES or (state in ("im_streckenblock", "fahrend") and departure is None)
            or (not stop and departure != arrival)):
        raise ValueError("Unvollständige Stationsmeldung")
    station = journey[idx]["betriebsstelle"]
    next_station = journey[idx + 1]["betriebsstelle"] if idx + 1 < len(journey) else None
    location = station + " · Gleis " + str(journey[idx]["gleis"])
    planned = parse_clock_time(stop.get("arrival_time") or entry["pass_time"])
    delay = arrival - planned
    if stop.get("departure_time"):
        departure_plan = parse_clock_time(stop["departure_time"])
        if departure is not None:
            delay = departure - departure_plan
        elif now >= departure_plan:
            delay = now - departure_plan
    if state == "im_streckenblock":
        location = station + " → " + next_station if next_station else "Streckenblock ab " + station
    elif departure is not None:
        for field, label in (("signal", "Signal"), ("circuit", "Abschnitt"), ("element", "Tischfeld")):
            value = report.get(field)
            if isinstance(value, str) and value:
                location = label + " " + value[:100]
                break
    return {"number": str(entry["number"]), "type": entry["train_type"],
            "origin": journey[0]["betriebsstelle"], "destination": journey[-1]["betriebsstelle"],
            "location": location, "station": station, "next": next_station, "delay": round(delay),
            "status": "Pausiert" if paused else STATES[state], "project": project["id"],
            "date": plan["operating_date"], "stop": report["stop"]}
