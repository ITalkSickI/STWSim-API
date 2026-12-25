"""Explizite Übersetzung des Bestandsfahrplans in den vorhandenen Scheduler.

Gleisnummern sind KEINE Element-IDs. Unvollständige Projektierung, ungeklärte
Verkehrstage und in der Betriebsstelle beginnende Züge erzeugen keine Züge.
"""
from datetime import date
import math

from stellsim_clock import parse_clock_time
from stellsim_timetable import TimetableScheduler
from stellsim_station_tracks import StationTrackRegistry


def seconds(value):
    if not isinstance(value, str):
        raise ValueError("Ungültige Uhrzeit")
    h, m, s = map(int, value.split(":"))
    if not 0 <= h <= 23 or not 0 <= m <= 59 or not 0 <= s <= 59:
        raise ValueError("Ungültige Uhrzeit")
    return h * 3600 + m * 60 + s


def clock_text(value):
    value = int(value)
    return f"{value // 3600:02d}:{value % 3600 // 60:02d}:{value % 60:02d}"


def rule_applies(rule, day, overrides):
    text = str(rule.get("regel", "")).strip()
    if text == "täglich":
        return True
    calendar = overrides.get(str(rule["id"]))
    if calendar is None:
        raise ValueError(f"Verkehrsregel {rule['id']} nicht aufgelöst: {text}")
    if not isinstance(calendar, dict):
        raise ValueError("Kalenderprojektierung muss ein Objekt sein")
    # Explizite Betriebstage sind eine fachlich überprüfte Projektierung,
    # keine aus 'veröffentlichte Ausnahmen' geratenen Feiertage.
    dates = calendar.get("dates")
    if not isinstance(dates, list):
        raise ValueError(f"Verkehrsregel {rule['id']}: explizite dates-Liste fehlt")
    return day in {date.fromisoformat(value) for value in dates}


def build_timetable(catalog, document, configuration, operating_date):
    day = date.fromisoformat(operating_date)
    track_registry = StationTrackRegistry(document)
    if not isinstance(configuration, dict) or not isinstance(configuration.get("calendar_overrides", {}), dict):
        raise ValueError("Projektierung und Verkehrstage müssen Objekte sein")
    station = configuration.get("station")
    station_names = {b["name"] for b in catalog["betriebsstellen"]}
    if not isinstance(station, str) or station not in station_names:
        raise ValueError("Betriebsstelle der Projektierung fehlt in der Datenbank")
    bindings = configuration.get("bindings", [])
    if not isinstance(bindings, list) or any(not isinstance(b, dict) for b in bindings):
        raise ValueError("bindings muss eine Liste von Zuordnungen sein")
    # Das Anlagendokument nur einmal kopieren, auch bei großen Bahnhöfen.
    # Jede Fahrt lässt sich separat prüfen, ohne dafür einen Lauf zu starten.
    scheduler = TimetableScheduler(dict(document, timetable={"entries": []}))
    trains = {z["zugnummer"]: z for z in catalog["zuege"]}
    rules_by_train = {}
    for rule in catalog["verkehrsregeln"]:
        rules_by_train.setdefault(rule["zugnummer"], []).append(rule)
    paths = {}
    for row in catalog["fahrplan"]:
        paths.setdefault(row["zugnummer"], []).append(row)
    entries, issues = [], []
    for number, rows in paths.items():
        rows = sorted(rows, key=lambda r: r["reihenfolge"])
        visits = [i for i, r in enumerate(rows) if r["betriebsstelle"] == station]
        if not visits:
            continue
        train = trains.get(number)
        if not train or not train["aktiv"]:
            continue
        try:
            if not date.fromisoformat(train["gueltig_von"]) <= day <= date.fromisoformat(train["gueltig_bis"]):
                continue
            if len(visits) != 1:
                raise ValueError("Mehrfachbesuch der Betriebsstelle braucht eine durchgehende Zuglaufprojektierung")
            index = visits[0]
            row = rows[index]
            if index == 0:
                raise ValueError("Zug beginnt im Bahnhof; keine Erzeugung an einem Ausfahrsignal")
            previous = rows[index - 1]
            following = rows[index + 1] if index + 1 < len(rows) else None
            rules = [r for r in rules_by_train.get(number, ())
                     if r["von_reihenfolge"] <= previous["reihenfolge"]
                     and r["bis_reihenfolge"] >= row["reihenfolge"]]
            if not rules:
                raise ValueError("Keine Verkehrsregel für den Einfahrabschnitt vorhanden")
            if not all(rule_applies(r, day, configuration.get("calendar_overrides", {})) for r in rules):
                continue
            shifts = {int(r["zeitversatz_min"]) for r in rules}
            if len(shifts) != 1:
                raise ValueError("Widersprüchliche Zeitversätze im Einfahrabschnitt")
            matching = [b for b in bindings if str(b.get("track", "")) == str(row["gleis"])
                        and b.get("previous_station") == previous["betriebsstelle"]
                        and b.get("next_station", "") == (following["betriebsstelle"] if following else "")]
            if len(matching) != 1:
                raise ValueError(f"Eindeutige Signalzuordnung fehlt: Gleis {row['gleis']}, "
                                 f"von {previous['betriebsstelle']}, nach {following['betriebsstelle'] if following else 'Zugende'}")
            binding = matching[0]
            station_track = track_registry.database_track(station, row["gleis"], catalog)
            if binding.get("station_track_id", station_track["id"]) != station_track["id"]:
                raise ValueError("Signalzuordnung verweist auf ein anderes Bahnhofsgleis als der Datenbankhalt")
            for key in ("entry_signal", "halt_signal", "direction", "length_m", "speed_kmh", "entry_lead_seconds"):
                if key not in binding:
                    raise ValueError(f"Projektierungswert fehlt: {key}")
            if binding["direction"] not in ("right", "left", "up", "down"):
                raise ValueError("Ungültige Einfahrtrichtung")
            if not isinstance(binding.get("reverse", False), bool):
                raise ValueError("Richtungswechsel muss true oder false sein")
            lead = float(binding["entry_lead_seconds"])
            if isinstance(binding["entry_lead_seconds"], bool) or not math.isfinite(lead) or lead < 0:
                raise ValueError("Einfahrvorlauf muss endlich und nichtnegativ sein")
            if row["durchfahrt"] and (row["ankunft"] or row["abfahrt"]):
                raise ValueError("Durchfahrt und Halt schließen sich aus")
            arrival = row["ankunft"] or row["durchfahrt"]
            if not arrival:
                raise ValueError("Ankunft/Durchfahrt fehlt")
            offset = int(row["tag_offset"]) * 86400 + shifts.pop() * 60
            arrival_seconds = seconds(arrival) + offset
            start = arrival_seconds - lead
            if start < 0:
                raise ValueError("Einfahrt vor Beginn dieses Betriebstages; Vortagslauf gesondert projektieren")
            dwell = binding.get("dwell_seconds")
            stop = {"signal_id": binding["halt_signal"], "dwell_seconds": 0 if dwell in (None, "") else dwell,
                    "arrival_time": clock_text(arrival_seconds),
                    "station_track_id": station_track["id"]}
            if row["abfahrt"]:
                departure = seconds(row["abfahrt"]) + offset
                if departure < arrival_seconds:
                    departure += 86400
                stop["departure_time"] = clock_text(departure)
            if binding.get("reverse"):
                if not row["abfahrt"]:
                    raise ValueError("Richtungswechsel ohne geplante Abfahrt")
                stop.update(reverse=True,
                            reverse_signal_id=binding.get("reverse_signal_id", ""))
            entry = {"id": f"db_{row['id']}", "number": number,
                     "train_type": train["linie"], "length_m": binding["length_m"],
                     "speed_kmh": binding["speed_kmh"], "direction": binding["direction"],
                     "start_time": clock_text(start), "entry_signal": binding["entry_signal"],
                     "entry_block": binding.get("entry_block", ""),
                     "destination": binding["halt_signal"], "exit_signal": binding.get("exit_signal", ""),
                     "exit_target": binding.get("exit_target", ""), "repeat_minutes": 0,
                     "stops": [] if row["durchfahrt"] else [stop],
                     "database_stop_id": row["id"]}
            if row["durchfahrt"]:
                entry["pass_time"] = clock_text(arrival_seconds)
                entry["pass_track"] = station_track["id"]
                entry["pass_elements"] = station_track["elements"]
            errors = [issue for issue in scheduler.validate([entry]) if issue.is_error]
            if errors:
                raise ValueError(errors[0].message)
            entries.append(entry)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            issues.append({"train": number, "message": str(exc)})
    entries.sort(key=lambda entry: parse_clock_time(entry["start_time"]))
    return {"entries": entries, "source": "database", "operating_date": day.isoformat(),
            "catalog_revision": catalog["revision"], "issues": issues}
