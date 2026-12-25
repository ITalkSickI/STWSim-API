"""Datenorientierter Fahrplan ohne zweite Zug-Simulation.

Der Fahrplan erzeugt nur konkrete, eindeutig identifizierbare Soll-Fahrten.
Er legt keine Fahrstraße und erzeugt keinen Zug selbst; diese Arbeit bleibt
beim Simulator.  Dadurch kann der Simulator einen fälligen Lauf erst prüfen
und anschließend mit :meth:`TimetableScheduler.mark_spawned` atomar als
gestartet markieren.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import math
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

from stellsim_clock import SECONDS_PER_DAY, format_clock_time, parse_clock_time


DEFAULT_TRAIN_TYPES = (
    "ICE",
    "IC",
    "RE",
    "RB",
    "S-Bahn",
    "Güterzug",
    "Sonderzug",
)
REPEAT_PRESETS = (0, 15, 30, 60)
RUN_PENDING = "pending"
RUN_DISPATCHING = "dispatching"
RUN_SPAWNED = "spawned"
RUN_BLOCKED = "blocked"
RUN_FINISHED = "finished"
RUN_CANCELLED = "cancelled"
RUN_PAST = "past"
TERMINAL_RUN_STATUSES = frozenset({RUN_FINISHED, RUN_CANCELLED, RUN_PAST})
MAX_RUNS_PER_TEMPLATE = 10000


@dataclass(frozen=True)
class ValidationIssue:
    """Ein verständlicher Fehler oder Hinweis für eine Fahrplanvorlage."""

    code: str
    message: str
    entry_id: str = ""
    field: str = ""
    severity: str = "error"

    @property
    def is_error(self) -> bool:
        return self.severity == "error"


@dataclass
class ScheduledRun:
    """Eine konkrete Wiederholung einer Fahrplanvorlage.

    ``key`` bleibt über erneute Scheduler-Aufbauten stabil: ``<template-id>:
    <Betriebssekunde>``.  Der Simulator darf deshalb einen Zug zuverlässig
    genau einer Soll-Fahrt zuordnen.
    """

    key: str
    entry: dict[str, Any]
    scheduled_seconds: float
    status: str = RUN_PENDING
    train_id: Optional[str] = None
    attempts: int = 0
    blocked_reason: str = ""
    retry_not_before_seconds: Optional[float] = None
    last_attempt_seconds: Optional[float] = None
    spawned_seconds: Optional[float] = None
    finished_seconds: Optional[float] = None
    cancelled_seconds: Optional[float] = None

    @property
    def occurrence_seconds(self) -> float:
        """Alias, der die Bedeutung der geplanten Uhrzeit hervorhebt."""

        return self.scheduled_seconds

    @property
    def template_id(self) -> str:
        return str(self.entry.get("id", ""))

    @property
    def number(self) -> str:
        return str(self.entry.get("number", ""))

    @property
    def train_type(self) -> str:
        return str(self.entry.get("train_type", ""))

    @property
    def length_m(self) -> Optional[float]:
        value = self.entry.get("length_m")
        try:
            return float(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    @property
    def scheduled_time(self) -> str:
        return format_clock_time(self.scheduled_seconds)

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_RUN_STATUSES

    @property
    def status_label(self) -> str:
        labels = {
            RUN_PENDING: "geplant",
            RUN_DISPATCHING: "fällig",
            RUN_SPAWNED: "gestartet",
            RUN_BLOCKED: "blockiert",
            RUN_FINISHED: "beendet",
            RUN_CANCELLED: "abgesagt",
            RUN_PAST: "vor Simulationsstart",
            "running": "unterwegs",
            "holds": "hält",
            "ready": "bereit",
            "delayed": "verspätet",
            "departed": "abgefahren",
            "in_block": "auf der Strecke",
            "signalsicht": "Signalsichtzeit",
            "annaeherung": "Annäherung",
        }
        return labels.get(self.status, self.status)

    def as_dict(self) -> dict[str, Any]:
        """Kleine, serialisierbare Laufzeitaufnahme für einen optionalen Save."""

        return {
            "key": self.key,
            "scheduled_seconds": self.scheduled_seconds,
            "status": self.status,
            "train_id": self.train_id,
            "attempts": self.attempts,
            "blocked_reason": self.blocked_reason,
            "retry_not_before_seconds": self.retry_not_before_seconds,
            "last_attempt_seconds": self.last_attempt_seconds,
            "spawned_seconds": self.spawned_seconds,
            "finished_seconds": self.finished_seconds,
            "cancelled_seconds": self.cancelled_seconds,
        }


def default_timetable() -> dict[str, Any]:
    return {"start_time": "00:00:00", "entries": []}


def normalize_timetable(value: Any) -> dict[str, Any]:
    """Normalisiert eine Fahrplantabelle, ohne das Original zu mutieren."""

    source = value if isinstance(value, Mapping) else {}
    result = deepcopy(dict(source))
    start_time = result.get("start_time") or "00:00:00"
    result["start_time"] = str(start_time)
    entries = result.get("entries", [])
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes, bytearray)):
        entries = []
    result["entries"] = [deepcopy(dict(entry)) for entry in entries if isinstance(entry, Mapping)]
    return result


def timetable_from_document(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """Liest die Tabelle mit dem geforderten Zeitstart-Fallback aus einem Dokument."""

    document = document or {}
    raw_timetable = document.get("timetable")
    timetable = normalize_timetable(raw_timetable)
    # ``00:00:00`` ist ein legitimer, ausdrücklich gewählter Tagesstart. Die
    # Fallback-Zeit darf deshalb nur greifen, wenn das Feld wirklich fehlt.
    has_explicit_start = isinstance(raw_timetable, Mapping) and raw_timetable.get("start_time") not in (None, "")
    if not has_explicit_start:
        fallback = document.get("simulation_start_time")
        if fallback:
            timetable["start_time"] = str(fallback)
    return timetable


def make_entry_id(entries: Iterable[Mapping[str, Any]], prefix: str = "zug") -> str:
    existing = {str(entry.get("id", "")) for entry in entries}
    index = 1
    while f"{prefix}_{index}" in existing:
        index += 1
    return f"{prefix}_{index}"


def new_timetable_entry(entries: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Erzeugt eine bearbeitbare, vollständige Standardvorlage."""

    return {
        "id": make_entry_id(entries),
        "number": "",
        "train_type": "RE",
        "length_m": 100,
        "start_time": "00:00:00",
        "entry_signal": "",
        "entry_block": "",
        "destination": "",
        "exit_signal": "",
        "exit_target": "",
        "direction": "",
        "speed_kmh": 80,
        "repeat_minutes": 0,
        "end_time": "",
        "stops": [],
    }


def _as_number(value: Any, *, minimum: float | None = None) -> float:
    if isinstance(value, bool):
        raise ValueError("Boolescher Wert ist keine Zahl")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Zahl muss endlich sein")
    if minimum is not None and number < minimum:
        raise ValueError(f"Zahl muss mindestens {minimum} sein")
    return number


def _stable_seconds_text(value: float) -> str:
    rounded = round(value)
    if abs(value - rounded) < 1e-9:
        return str(int(rounded))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def run_key(template_id: Any, occurrence_seconds: Any) -> str:
    return f"{str(template_id)}:{_stable_seconds_text(parse_clock_time(occurrence_seconds))}"


class TimetableScheduler:
    """Expandiert Fahrplanvorlagen und verwaltet ihren einmaligen Startstatus.

    ``next_due`` *beansprucht* die zurückgegebenen Läufe und setzt sie auf
    ``dispatching``. Das verhindert doppelte Züge bei mehrfachen UI-Ticks.
    Der Simulator muss danach genau einen Abschluss melden:

    * ``mark_spawned`` nach erfolgreicher Zuganlage;
    * ``mark_blocked`` wenn die Einfahrt noch nicht möglich ist;
    * ``mark_cancelled`` für eine bewusst verworfene Fahrt.

    Ein blockierter Lauf bleibt wiederholbar, erzeugt aber nie selbst einen
    zweiten Zug.
    """

    def __init__(
        self,
        document_or_timetable: Mapping[str, Any] | None = None,
        element_lookup: Any = None,
        *,
        horizon_seconds: Any | None = None,
        not_before_seconds: Any | None = None,
    ) -> None:
        self.document: dict[str, Any] = {}
        self.timetable: dict[str, Any] = default_timetable()
        self.element_lookup = element_lookup
        self.horizon_seconds = parse_clock_time(horizon_seconds) if horizon_seconds is not None else None
        self.runs: dict[str, ScheduledRun] = {}
        self.validation_issues: list[ValidationIssue] = []
        self.current_seconds: float = 0.0
        self.not_before_seconds = parse_clock_time(not_before_seconds) if not_before_seconds is not None else None
        self.set_source(document_or_timetable or {}, preserve_runtime=False)

    @property
    def entries(self) -> list[dict[str, Any]]:
        return self.timetable["entries"]

    @property
    def start_seconds(self) -> float:
        return parse_clock_time(self.timetable.get("start_time", "00:00:00"))

    @property
    def run_list(self) -> list[ScheduledRun]:
        return sorted(self.runs.values(), key=lambda item: (item.scheduled_seconds, item.key))

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.validation_issues if issue.is_error]

    @property
    def is_valid(self) -> bool:
        return not self.errors

    def set_source(self, document_or_timetable: Mapping[str, Any], *, preserve_runtime: bool = True) -> None:
        """Übernimmt ein Dokument oder direkt ein ``timetable``-Objekt."""

        source = document_or_timetable if isinstance(document_or_timetable, Mapping) else {}
        is_document = "timetable" in source or "elements" in source or "blocks" in source
        self.document = deepcopy(dict(source)) if is_document else {"timetable": deepcopy(dict(source))}
        self.timetable = timetable_from_document(self.document) if is_document else normalize_timetable(source)
        self.rebuild(preserve_runtime=preserve_runtime)

    def set_entries(self, entries: Sequence[Mapping[str, Any]], *, preserve_runtime: bool = True) -> None:
        self.timetable["entries"] = [deepcopy(dict(entry)) for entry in entries if isinstance(entry, Mapping)]
        self.document["timetable"] = deepcopy(self.timetable)
        self.rebuild(preserve_runtime=preserve_runtime)

    def export_timetable(self) -> dict[str, Any]:
        return deepcopy(self.timetable)

    def rebuild(self, *, preserve_runtime: bool = True) -> None:
        old_runs = self.runs if preserve_runtime else {}
        self.validation_issues = self.validate()
        invalid_entries = {issue.entry_id for issue in self.validation_issues if issue.is_error and issue.entry_id}
        # Ein abgefahrener Zug gehört zu seiner ursprünglichen Soll-Fahrt,
        # nicht zur gerade bearbeiteten Vorlage. Das Run-Objekt und sein Entry
        # bleiben deshalb auch nach Löschung oder Zeitverschiebung erreichbar.
        # Beendete/abgesagte Läufe bleiben als Einmaligkeitsnachweis erhalten.
        committed = {key: run for key, run in old_runs.items() if self._run_committed(run)}
        committed_slots = {self._occurrence_slot(run) for run in committed.values()}
        new_runs: dict[str, ScheduledRun] = dict(committed)
        for entry in self.entries:
            entry_id = str(entry.get("id", ""))
            if not entry_id or entry_id in invalid_entries:
                continue
            for index, scheduled_seconds in enumerate(self.occurrences_for(entry)):
                key = run_key(entry_id, scheduled_seconds)
                # Beim Verschieben einer laufenden Einzel- oder Taktfahrt
                # darf deren Wiederholungsnummer nicht nochmals entstehen.
                # Eine ausdrücklich neue Vorlage (neue ID) bleibt unabhängig.
                if key in committed or (entry_id, index) in committed_slots:
                    continue
                run = ScheduledRun(key=key, entry=deepcopy(entry), scheduled_seconds=scheduled_seconds)
                previous = old_runs.get(key)
                if previous is not None:
                    self._copy_runtime(previous, run)
                if (run.status == RUN_PENDING and self.not_before_seconds is not None
                        and scheduled_seconds < self.not_before_seconds - 1e-7):
                    run.status = RUN_PAST
                new_runs[key] = run
        self.runs = new_runs

    @staticmethod
    def _run_committed(run: ScheduledRun) -> bool:
        return bool(run.train_id is not None or run.status in {
            RUN_DISPATCHING, RUN_SPAWNED, RUN_FINISHED, RUN_CANCELLED, RUN_PAST, "running", "holds"})

    @staticmethod
    def _occurrence_slot(run: ScheduledRun) -> tuple[str, int]:
        """Stabile Wiederholungsnummer aus dem ursprünglichen Entry-Snapshot."""
        repeat = float(run.entry.get("repeat_minutes", 0) or 0)
        start = parse_clock_time(run.entry.get("start_time"))
        index = round((run.scheduled_seconds - start) / (repeat * 60)) if repeat > 0 else 0
        return run.template_id, max(0, index)

    @staticmethod
    def _copy_runtime(source: ScheduledRun, target: ScheduledRun) -> None:
        for field_name in (
            "status",
            "train_id",
            "attempts",
            "blocked_reason",
            "retry_not_before_seconds",
            "last_attempt_seconds",
            "spawned_seconds",
            "finished_seconds",
            "cancelled_seconds",
        ):
            setattr(target, field_name, getattr(source, field_name))

    def validate(self, entries: Optional[Sequence[Mapping[str, Any]]] = None) -> list[ValidationIssue]:
        entries = entries if entries is not None else self.entries
        issues: list[ValidationIssue] = []
        try:
            parse_clock_time(self.timetable.get("start_time", "00:00:00"))
        except ValueError as exc:
            issues.append(ValidationIssue("invalid_start_time", f"Fahrplanstart: {exc}", field="start_time"))

        references = self._reference_index()
        seen_ids: set[str] = set()
        for raw_entry in entries:
            if not isinstance(raw_entry, Mapping):
                issues.append(ValidationIssue("invalid_entry", "Fahrplaneintrag ist kein Objekt"))
                continue
            entry = raw_entry
            entry_id = str(entry.get("id", "")).strip()
            if not entry_id:
                issues.append(ValidationIssue("missing_id", "Der Fahrplaneintrag braucht eine ID", field="id"))
            elif entry_id in seen_ids:
                issues.append(ValidationIssue("duplicate_id", f"ID {entry_id!r} kommt mehrfach vor", entry_id, "id"))
            seen_ids.add(entry_id)
            self._validate_entry(entry, entry_id, references, issues)
        return issues

    def _validate_entry(
        self,
        entry: Mapping[str, Any],
        entry_id: str,
        references: dict[str, set[str]],
        issues: list[ValidationIssue],
    ) -> None:
        def error(code: str, message: str, field_name: str) -> None:
            issues.append(ValidationIssue(code, message, entry_id, field_name))

        if not str(entry.get("number", "")).strip():
            error("missing_number", "Zugnummer fehlt", "number")
        if not str(entry.get("train_type", "")).strip():
            error("missing_train_type", "Zugart fehlt", "train_type")
        try:
            _as_number(entry.get("length_m"), minimum=0.01)
        except (TypeError, ValueError):
            error("invalid_length", "Zuglänge muss größer als 0 sein", "length_m")
        try:
            parse_clock_time(entry.get("start_time"))
        except ValueError as exc:
            error("invalid_entry_time", f"Startzeit: {exc}", "start_time")
        try:
            _as_number(entry.get("speed_kmh", 0), minimum=0.01)
        except (TypeError, ValueError):
            error("invalid_speed", "Geschwindigkeit muss größer als 0 sein", "speed_kmh")
        if not str(entry.get("direction", "")).strip():
            error("missing_direction", "Fahrtrichtung fehlt", "direction")

        entry_signal = str(entry.get("entry_signal", "")).strip()
        if not entry_signal:
            error("missing_entry_signal", "Einfahrsignal fehlt", "entry_signal")
        elif not self._reference_exists(entry_signal, "signals", references):
            error("unknown_entry_signal", f"Einfahrsignal {entry_signal!r} existiert nicht", "entry_signal")
        elif entry_signal in references.get("exit_signals", set()):
            error("invalid_spawn_signal", "An einem Ausfahrsignal dürfen keine Züge erzeugt werden", "entry_signal")

        entry_block = str(entry.get("entry_block", "")).strip()
        if entry_block and not self._reference_exists(entry_block, "blocks", references):
            error("unknown_entry_block", f"Einfahrblock {entry_block!r} existiert nicht", "entry_block")

        destination = str(entry.get("destination", "")).strip()
        if not destination:
            error("missing_destination", "Ziel fehlt", "destination")
        elif not (
            self._reference_exists(destination, "targets", references)
            or self._reference_exists(destination, "signals", references)
        ):
            error("unknown_destination", f"Ziel {destination!r} existiert nicht", "destination")

        exit_signal = str(entry.get("exit_signal", "")).strip()
        if exit_signal and not self._reference_exists(exit_signal, "signals", references):
            error("unknown_exit_signal", f"Ausfahrsignal {exit_signal!r} existiert nicht", "exit_signal")
        exit_target = str(entry.get("exit_target", "")).strip()
        if exit_target and not (
            self._reference_exists(exit_target, "targets", references)
            or self._reference_exists(exit_target, "signals", references)
        ):
            error("unknown_exit_target", f"Ausfahrziel {exit_target!r} existiert nicht", "exit_target")

        repeat_value = entry.get("repeat_minutes", 0)
        try:
            repeat = _as_number(repeat_value, minimum=0)
        except (TypeError, ValueError):
            repeat = 0
            error("invalid_repeat", "Wiederholung muss eine nichtnegative Minutenzahl sein", "repeat_minutes")
        end_time = entry.get("end_time")
        if end_time not in (None, ""):
            try:
                parse_clock_time(end_time)
            except ValueError as exc:
                error("invalid_end_time", f"Endzeit: {exc}", "end_time")
        elif repeat > 0:
            error("missing_repeat_end", "Wiederholungen benötigen eine Endzeit", "end_time")
        if repeat > 0 and end_time not in (None, ""):
            try:
                start = parse_clock_time(entry.get("start_time"))
                end = parse_clock_time(end_time)
                if end < start:
                    end += math.ceil((start - end) / SECONDS_PER_DAY) * SECONDS_PER_DAY
                if (end - start) / (repeat * 60) >= MAX_RUNS_PER_TEMPLATE:
                    error("too_many_runs", f"Eine Vorlage darf höchstens {MAX_RUNS_PER_TEMPLATE} Fahrten erzeugen. "
                          "Intervall vergrößern oder Endzeit verkürzen.", "repeat_minutes")
            except (ValueError, OverflowError, ZeroDivisionError):
                error("invalid_repeat_range", "Ungültiger Zeitraum für Wiederholungen", "repeat_minutes")

        stops = entry.get("stops", [])
        if stops in (None, ""):
            stops = []
        if not isinstance(stops, Sequence) or isinstance(stops, (str, bytes, bytearray)):
            error("invalid_stops", "Halte müssen eine Liste sein", "stops")
            return
        for index, stop in enumerate(stops):
            field_prefix = f"stops[{index}]"
            if not isinstance(stop, Mapping):
                error("invalid_stop", "Halt ist kein Objekt", field_prefix)
                continue
            signal_id = str(stop.get("signal_id", "")).strip()
            if not signal_id:
                error("missing_stop_signal", "Halt braucht ein Signal", f"{field_prefix}.signal_id")
            elif not self._reference_exists(signal_id, "signals", references):
                error("unknown_stop_signal", f"Haltsignal {signal_id!r} existiert nicht", f"{field_prefix}.signal_id")
            if "reverse" in stop and not isinstance(stop["reverse"], bool):
                error("invalid_reversal", "Richtungswechsel muss true oder false sein", f"{field_prefix}.reverse")
            station_track_id = stop.get("station_track_id")
            if station_track_id is not None:
                try:
                    from stellsim_station_tracks import StationTrackRegistry
                    StationTrackRegistry(self.document).get(station_track_id)
                except ValueError as exc:
                    error("invalid_station_track", str(exc), f"{field_prefix}.station_track_id")
            if stop.get("reverse") is True:
                track_id = str(stop.get("track_id", "")).strip()
                reverse_signal = str(stop.get("reverse_signal_id", "")).strip()
                if station_track_id is None and (not track_id or not self._reference_exists(track_id, "tracks", references)):
                    error("invalid_reversal_track", "Richtungswechsel braucht ein vorhandenes Gleisfeld", f"{field_prefix}.track_id")
                if (not reverse_signal or reverse_signal == signal_id
                        or not self._reference_exists(reverse_signal, "signals", references)):
                    error("invalid_reversal_signal", "Richtungswechsel braucht ein anderes vorhandenes Abfahrsignal", f"{field_prefix}.reverse_signal_id")
            for time_name in ("arrival_time", "departure_time"):
                value = stop.get(time_name)
                if value not in (None, ""):
                    try:
                        parse_clock_time(value)
                    except ValueError as exc:
                        error("invalid_stop_time", f"{time_name}: {exc}", f"{field_prefix}.{time_name}")
            if stop.get("dwell_seconds") not in (None, ""):
                try:
                    _as_number(stop.get("dwell_seconds"), minimum=0)
                except (TypeError, ValueError):
                    error("invalid_dwell", "Haltezeit muss nichtnegativ sein", f"{field_prefix}.dwell_seconds")

    def _reference_index(self) -> dict[str, set[str]]:
        elements: list[Mapping[str, Any]] = []
        doc_elements = self.document.get("elements", [])
        if isinstance(doc_elements, Sequence) and not isinstance(doc_elements, (str, bytes, bytearray)):
            elements.extend(item for item in doc_elements if isinstance(item, Mapping))

        lookup = self.element_lookup
        if isinstance(lookup, Mapping):
            elements.extend(item for item in lookup.values() if isinstance(item, Mapping))
        elif isinstance(lookup, Sequence) and not isinstance(lookup, (str, bytes, bytearray)):
            elements.extend(item for item in lookup if isinstance(item, Mapping))

        signals: set[str] = set()
        exit_signals: set[str] = set()
        targets: set[str] = set()
        tracks: set[str] = set()
        for element in elements:
            element_id = str(element.get("id", "")).strip()
            if not element_id:
                continue
            typ = str(element.get("type", "")).strip().lower()
            if typ in {"signal", "rangier_signal"}:
                signals.add(element_id)
                role = str(element.get("signal_role") or element.get("signal_type") or element.get("role") or "").lower()
                if role == "asig" or element.get("is_asig") is True:
                    exit_signals.add(element_id)
            if typ == "target":
                targets.add(element_id)
            if typ in {"track", "diag_track"}:
                tracks.add(element_id)

        blocks = self.document.get("blocks", [])
        block_ids = {
            str(block.get("id", "")).strip()
            for block in blocks
            if isinstance(block, Mapping) and str(block.get("id", "")).strip()
        }
        return {"signals": signals, "exit_signals": exit_signals, "targets": targets, "tracks": tracks, "blocks": block_ids}

    def _reference_exists(self, identifier: str, category: str, references: dict[str, set[str]]) -> bool:
        """Prüft auch einen optionalen ``find_element_by_id``-Callback.

        Der Simulator kann seine Elemente effizienter per Funktion nachschlagen
        als sie erneut zu kopieren.  Ein Callback ist nicht enumerierbar,
        deshalb ergänzt er den normalen Dokumentindex nur bei Bedarf.
        """

        if identifier in references.get(category, set()):
            return True
        if category == "blocks":
            return False
        lookup = self.element_lookup
        if not callable(lookup):
            return False
        try:
            element = lookup(identifier)
        except Exception:
            return False
        if not isinstance(element, Mapping):
            return False
        typ = str(element.get("type", "")).lower()
        if category == "signals":
            return typ in {"signal", "rangier_signal"}
        if category == "targets":
            return typ == "target"
        if category == "tracks":
            return typ in {"track", "diag_track"}
        return False

    def occurrences_for(self, entry: Mapping[str, Any], *, horizon_seconds: Any | None = None) -> list[float]:
        """Expandiert eine Vorlage; Mitternachtsüberlauf bleibt eindeutig."""

        try:
            start = parse_clock_time(entry.get("start_time"))
        except ValueError:
            return []
        try:
            repeat_minutes = _as_number(entry.get("repeat_minutes", 0), minimum=0)
        except (TypeError, ValueError):
            return []
        if repeat_minutes == 0:
            return [start]

        end_raw = entry.get("end_time")
        explicit_horizon = horizon_seconds if horizon_seconds is not None else self.horizon_seconds
        if end_raw in (None, "") and explicit_horizon is None:
            # Der Validator meldet die fehlende Endzeit. Für eine robust
            # bedienbare Liste zeigen wir dennoch die erste Fahrt an.
            return [start]
        try:
            end = parse_clock_time(end_raw) if end_raw not in (None, "") else parse_clock_time(explicit_horizon)
        except ValueError:
            return [start]
        if end < start:
            end += math.ceil((start - end) / SECONDS_PER_DAY) * SECONDS_PER_DAY
        interval = repeat_minutes * 60
        if interval <= 0:
            return [start]
        if (end - start) / interval >= MAX_RUNS_PER_TEMPLATE:
            return []  # Validator meldet die Grenze; keine unvollständige Liste.
        occurrences: list[float] = []
        current = start
        # Endzeit zählt bewusst mit: 06:00/30/07:00 erzeugt 07:00 noch.
        while current <= end + 1e-9:
            occurrences.append(current)
            current += interval
        return occurrences

    def next_due(self, now: Any | None = None) -> list[ScheduledRun]:
        """Beansprucht alle fälligen, noch nicht gestarteten Fahrten.

        Ein erneuter Aufruf mit derselben Zeit liefert keinen gerade bereits
        beanspruchten Lauf.  ``mark_blocked`` macht ihn gezielt wieder
        versuchbar; ``mark_spawned`` macht ihn endgültig einmalig.
        """

        current = self._coerce_now(now)
        self.current_seconds = current
        result: list[ScheduledRun] = []
        for run in self.run_list:
            if run.train_id is not None or run.status not in {RUN_PENDING, RUN_BLOCKED}:
                continue
            if run.scheduled_seconds > current + 1e-9:
                continue
            if run.retry_not_before_seconds is not None and run.retry_not_before_seconds > current + 1e-9:
                continue
            # Ein blockierter Lauf darf bei demselben Herzschlag nicht sofort
            # erneut ausgeliefert werden. Sonst kann ein fehlgeschlagener
            # Eintrittsversuch eine Endlosschleife oder Doppelanlage auslösen.
            if (
                run.status == RUN_BLOCKED
                and run.last_attempt_seconds is not None
                and current <= run.last_attempt_seconds + 1e-9
            ):
                continue
            run.status = RUN_DISPATCHING
            run.attempts += 1
            run.last_attempt_seconds = current
            result.append(run)
        return result

    claim_due = next_due

    def peek_due(self, now: Any | None = None) -> list[ScheduledRun]:
        current = self._coerce_now(now)
        return [
            run
            for run in self.run_list
            if run.train_id is None and run.status in {RUN_PENDING, RUN_BLOCKED}
            and run.scheduled_seconds <= current + 1e-9
            and (run.retry_not_before_seconds is None or run.retry_not_before_seconds <= current + 1e-9)
        ]

    def mark_spawned(self, run_or_key: ScheduledRun | str, train_id: Any = None, *, now: Any | None = None) -> ScheduledRun:
        run = self._run(run_or_key)
        train_text = str(train_id).strip() if train_id not in (None, "") else None
        if run.status in TERMINAL_RUN_STATUSES:
            raise ValueError(f"Fahrt {run.key} ist bereits {run.status}")
        if run.train_id is not None or run.status == RUN_SPAWNED:
            if train_text and run.train_id and train_text != run.train_id:
                raise ValueError(f"Fahrt {run.key} wurde bereits als Zug {run.train_id} gestartet")
            return run
        run.status = RUN_SPAWNED
        run.train_id = train_text or run.train_id or run.key
        run.blocked_reason = ""
        run.retry_not_before_seconds = None
        run.spawned_seconds = self._coerce_now(now) if now is not None else self.current_seconds
        return run

    def mark_blocked(
        self,
        run_or_key: ScheduledRun | str,
        reason: str = "",
        *,
        retry_after_seconds: Any = 0,
        now: Any | None = None,
    ) -> ScheduledRun:
        run = self._run(run_or_key)
        if run.train_id is not None or run.status in TERMINAL_RUN_STATUSES:
            raise ValueError(f"Fahrt {run.key} kann nicht mehr blockiert werden ({run.status})")
        current = self._coerce_now(now) if now is not None else self.current_seconds
        delay = parse_clock_time(retry_after_seconds)
        run.status = RUN_BLOCKED
        run.blocked_reason = str(reason or "Einfahrt noch nicht möglich")
        run.retry_not_before_seconds = current + delay
        return run

    def mark_pending(self, run_or_key: ScheduledRun | str, *, retry_at_seconds: Any | None = None) -> ScheduledRun:
        run = self._run(run_or_key)
        if run.train_id is not None or run.status in TERMINAL_RUN_STATUSES:
            raise ValueError(f"Fahrt {run.key} kann nicht erneut geplant werden ({run.status})")
        run.status = RUN_PENDING
        run.blocked_reason = ""
        run.retry_not_before_seconds = parse_clock_time(retry_at_seconds) if retry_at_seconds is not None else None
        return run

    def mark_finished(self, run_or_key: ScheduledRun | str, *, now: Any | None = None) -> ScheduledRun:
        run = self._run(run_or_key)
        if run.status == RUN_CANCELLED:
            raise ValueError(f"Fahrt {run.key} wurde abgesagt")
        run.status = RUN_FINISHED
        run.finished_seconds = self._coerce_now(now) if now is not None else self.current_seconds
        return run

    def mark_cancelled(self, run_or_key: ScheduledRun | str, reason: str = "", *, now: Any | None = None) -> ScheduledRun:
        run = self._run(run_or_key)
        if run.train_id is not None or run.status == RUN_SPAWNED:
            raise ValueError(f"Zug {run.train_id or run.key} läuft bereits und kann nicht als Vorlage abgesagt werden")
        run.status = RUN_CANCELLED
        run.blocked_reason = str(reason)
        run.cancelled_seconds = self._coerce_now(now) if now is not None else self.current_seconds
        return run

    def runtime_snapshot(self) -> dict[str, dict[str, Any]]:
        return {key: run.as_dict() for key, run in self.runs.items()}

    def restore_runtime_snapshot(self, snapshot: Mapping[str, Mapping[str, Any]]) -> None:
        for key, values in snapshot.items():
            run = self.runs.get(str(key))
            if run is None or not isinstance(values, Mapping):
                continue
            for field_name in (
                "status",
                "train_id",
                "attempts",
                "blocked_reason",
                "retry_not_before_seconds",
                "last_attempt_seconds",
                "spawned_seconds",
                "finished_seconds",
                "cancelled_seconds",
            ):
                if field_name in values:
                    setattr(run, field_name, values[field_name])

    def duplicate_entry(self, entry_id: str, *, new_id: Optional[str] = None) -> dict[str, Any]:
        source = next((entry for entry in self.entries if str(entry.get("id")) == str(entry_id)), None)
        if source is None:
            raise KeyError(f"Fahrplanvorlage {entry_id!r} existiert nicht")
        duplicate = deepcopy(source)
        duplicate["id"] = new_id or make_entry_id(self.entries, prefix=str(entry_id) or "zug")
        duplicate["number"] = f"{duplicate.get('number', '')}".strip()
        return duplicate

    def _run(self, run_or_key: ScheduledRun | str) -> ScheduledRun:
        key = run_or_key.key if isinstance(run_or_key, ScheduledRun) else str(run_or_key)
        try:
            return self.runs[key]
        except KeyError as exc:
            raise KeyError(f"Unbekannte Soll-Fahrt {key!r}") from exc

    def _coerce_now(self, now: Any | None) -> float:
        if now is None:
            return self.current_seconds
        if hasattr(now, "sim_seconds"):
            return parse_clock_time(getattr(now, "sim_seconds"))
        if hasattr(now, "seconds") and not isinstance(now, (str, bytes, bytearray)):
            return parse_clock_time(getattr(now, "seconds"))
        return parse_clock_time(now)


__all__ = [
    "DEFAULT_TRAIN_TYPES",
    "REPEAT_PRESETS",
    "RUN_BLOCKED",
    "RUN_CANCELLED",
    "RUN_DISPATCHING",
    "RUN_FINISHED",
    "RUN_PENDING",
    "RUN_SPAWNED",
    "ScheduledRun",
    "TERMINAL_RUN_STATUSES",
    "TimetableScheduler",
    "ValidationIssue",
    "default_timetable",
    "make_entry_id",
    "new_timetable_entry",
    "normalize_timetable",
    "run_key",
    "timetable_from_document",
]
