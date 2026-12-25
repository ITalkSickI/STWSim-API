"""Zeitparameter und Sperrzeitdaten, ohne Tk und ohne eigenen Zeitgeber."""
from dataclasses import dataclass, field
import json
import math
from pathlib import Path

DEFAULTS = json.loads(Path(__file__).with_name("timing_defaults.json").read_text(encoding="utf-8"))
ROUTE_FIELDS = {"sight_seconds": "Signalsichtzeit [s]",
                "approach_distance_m": "Annäherungsweg [m]",
                "headway_seconds": "Mindest-Zugfolgezeit [s]"}
BLOCK_FIELDS = {"travel_seconds": "Grundfahrzeit [s]", "random_min_seconds": "Zusatzzeit Minimum [s]",
                "random_max_seconds": "Zusatzzeit Maximum [s]"}


def remove_obsolete_route_times(document):
    """Alte Bilde-/Auflösetimer beim Laden und Speichern ausmustern."""
    for owner in [document, *document.get("routes", [])]:
        settings = owner.get("timing")
        if isinstance(settings, dict):
            settings.pop("formation_seconds", None)
            settings.pop("release_seconds", None)
    return document


def nonnegative(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label}: endliche, nichtnegative Zahl erforderlich") from None
    if isinstance(value, bool) or not math.isfinite(number) or number < 0:
        raise ValueError(f"{label}: endliche, nichtnegative Zahl erforderlich")
    return number


def route_timing(document, route=None):
    settings = {**DEFAULTS["route"], **document.get("timing", {}), **(route or {}).get("timing", {})}
    return {key: nonnegative(settings[key], label) for key, label in ROUTE_FIELDS.items()}


def block_timing(block):
    settings = {**DEFAULTS["new_block"], **(block or {}).get("timing", {})}
    result = {key: nonnegative(settings[key], label) for key, label in BLOCK_FIELDS.items()}
    if not isinstance(settings["random_enabled"], bool):
        raise ValueError("Zufallsabweichung muss true oder false sein")
    result["random_enabled"] = settings["random_enabled"]
    if result["random_max_seconds"] < result["random_min_seconds"]:
        raise ValueError("Zusatzzeit: Maximum darf nicht kleiner als Minimum sein")
    return result


def travel_seconds(distance_m, speed_kmh):
    distance = nonnegative(distance_m, "Entfernung")
    speed = nonnegative(speed_kmh, "Geschwindigkeit")
    if speed == 0:
        if distance == 0:
            return 0.0
        raise ValueError("Für einen Fahrweg muss die Geschwindigkeit größer als null sein")
    return distance / (speed / 3.6)


def planned_chain(settings, path_m, length_m, speed_kmh):
    stages = {"sight": settings["sight_seconds"],
              "approach": travel_seconds(settings["approach_distance_m"], speed_kmh),
              "running": travel_seconds(path_m, speed_kmh), "clearing": travel_seconds(length_m, speed_kmh)}
    return {**stages, "blocking": sum(stages.values())}


@dataclass
class RouteTiming:
    route_id: str
    requested_at: float
    settings: dict
    locked_at: float | None = None
    signal_go_at: float | None = None
    entered_at: float | None = None
    head_exited_at: float | None = None
    cleared_at: float | None = None
    released_at: float | None = None
    train_id: str | None = None
    observed_headway_seconds: float | None = None
    cancelled: bool = False
    planned: dict = field(default_factory=dict)
    sections: list = field(default_factory=list)
    events: list = field(default_factory=list)

    @property
    def actual_blocking_seconds(self):
        return None if self.released_at is None else self.released_at - self.requested_at


@dataclass
class BlockJourney:
    block_id: str
    direction: str
    entered_at: float
    base_seconds: float
    extra_seconds: float
    train_id: str | None = None
    entry_signal_id: str | None = None
    completed_at: float | None = None
    cancelled: bool = False

    @property
    def due_at(self):
        return self.entered_at + self.base_seconds + self.extra_seconds

    def remaining(self, now):
        return max(0, self.due_at - now)
