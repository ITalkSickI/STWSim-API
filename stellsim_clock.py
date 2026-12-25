"""Deterministische Betriebsuhr für StellSim.

Dieses Modul kennt bewusst weder Tk noch einen echten Timer.  Die Anwendung
liefert in ihrem UI-Heartbeat die verstrichene Echtzeit an :meth:`advance`.
Damit laufen Weichen, Rangierzeitgeber und Blinkfunktionen auf derselben
skalierbaren Simulationszeit und lassen sich ohne GUI reproduzierbar testen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import heapq
import math
from typing import Any, Callable, Iterable, Optional


SECONDS_PER_DAY = 24 * 60 * 60
ALLOWED_FACTORS = (1.0, 2.0, 5.0, 10.0)


def parse_clock_time(value: Any, *, allow_day_offset: bool = True) -> float:
    """Parst ``HH:MM[:SS]`` in Sekunden.

    Ein vorangestellter Tagesanteil ist absichtlich erlaubt (zum Beispiel
    ``"1+00:10:00"`` oder ``"24:10:00"``).  Dadurch bleibt ein Fahrplan bei
    Mitternacht eindeutig.  Sekunden dürfen Nachkommastellen haben, was für
    Tests und kurze Schaltzeiten hilfreich ist.
    """

    if isinstance(value, bool):
        raise ValueError("Zeit darf kein boolescher Wert sein")
    if isinstance(value, (int, float)):
        result = float(value)
        if not math.isfinite(result) or result < 0:
            raise ValueError("Zeit muss eine endliche, nichtnegative Sekundenangabe sein")
        return result
    if value is None:
        raise ValueError("Zeit fehlt")

    text = str(value).strip()
    if not text:
        raise ValueError("Zeit fehlt")

    day_offset = 0
    if allow_day_offset and "+" in text:
        day_text, text = text.split("+", 1)
        try:
            day_offset = int(day_text.strip())
        except ValueError as exc:
            raise ValueError(f"Ungültiger Tagesanteil: {value!r}") from exc
        if day_offset < 0:
            raise ValueError("Tagesanteil darf nicht negativ sein")

    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise ValueError("Zeit muss HH:MM oder HH:MM:SS sein")
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
        seconds = float(parts[2]) if len(parts) == 3 else 0.0
    except ValueError as exc:
        raise ValueError(f"Ungültige Zeit: {value!r}") from exc

    if hours < 0 or minutes < 0 or minutes >= 60 or seconds < 0 or seconds >= 60:
        raise ValueError(f"Ungültige Zeit: {value!r}")
    if not math.isfinite(seconds):
        raise ValueError(f"Ungültige Zeit: {value!r}")
    return day_offset * SECONDS_PER_DAY + hours * 3600 + minutes * 60 + seconds


def current_clock_seconds() -> float:
    """Aktuelle lokale Uhrzeit als Sekunden seit Mitternacht."""

    now = datetime.now().astimezone()
    return now.hour * 3600 + now.minute * 60 + now.second


def format_clock_time(seconds: Any, *, include_seconds: bool = True, show_days: bool = False) -> str:
    """Formatiert Simulationssekunden als lesbare Uhrzeit.

    Ohne ``show_days`` wird die Uhrzeit wie bei einer Bahnhofsuhr modulo 24 h
    dargestellt.  Mit ``show_days`` ist ein Mitternachtsüberlauf eindeutig.
    """

    value = parse_clock_time(seconds)
    whole = int(math.floor(value + 1e-9))
    days, whole = divmod(whole, SECONDS_PER_DAY)
    hours, remainder = divmod(whole, 3600)
    minutes, secs = divmod(remainder, 60)
    text = f"{hours:02d}:{minutes:02d}:{secs:02d}" if include_seconds else f"{hours:02d}:{minutes:02d}"
    return f"{days}+{text}" if show_days and days else text


@dataclass(order=True)
class ScheduledCallback:
    """Ein geplanter Callback der Betriebsuhr.

    Die Sortierfelder sichern FIFO-Reihenfolge bei identischem Zeitpunkt.  Der
    Rest ist absichtlich öffentlich, damit Debug-Ansichten den Zeitgeber ohne
    Kenntnisse der Heap-Implementierung darstellen können.
    """

    due_seconds: float
    sequence: int
    callback: Callable[..., Any] = field(compare=False, repr=False)
    args: tuple[Any, ...] = field(default_factory=tuple, compare=False, repr=False)
    kwargs: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)
    cancelled: bool = field(default=False, compare=False)
    executed: bool = field(default=False, compare=False)
    result: Any = field(default=None, compare=False, repr=False)
    error: Optional[BaseException] = field(default=None, compare=False, repr=False)
    tag: Optional[str] = field(default=None, compare=False)

    @property
    def handle(self) -> "ScheduledCallback":
        """Kompatibler, expliziter Name für das Rückgabeobjekt."""

        return self


class SimulationClock:
    """Eine durch den Aufrufer getaktete, deterministische Simulationsuhr.

    Beispiel::

        clock = SimulationClock("05:00:00", factor=5)
        clock.call_later(30, set_switch, "101", 2)
        clock.advance(6)  # sechs reale Sekunden entsprechen 30 Betriebssekunden

    Die Uhr selbst startet *keinen* Tk-Job.  Der Simulator soll lediglich
    regelmäßig ``clock.advance(monotonic_delta)`` aufrufen.
    """

    allowed_factors = ALLOWED_FACTORS

    def __init__(
        self,
        start_time: Any = "00:00:00",
        *,
        sim_seconds: Any | None = None,
        factor: float = 1.0,
        paused: bool = False,
        on_callback_error: Optional[Callable[[ScheduledCallback, BaseException], Any]] = None,
    ) -> None:
        self.start_seconds = parse_clock_time(start_time)
        self.sim_seconds = parse_clock_time(sim_seconds) if sim_seconds is not None else self.start_seconds
        self.paused = bool(paused)
        self.factor = 1.0
        self.set_factor(factor)
        self._queue: list[ScheduledCallback] = []
        self._sequence = 0
        self._listeners: list[Callable[["SimulationClock", float, list[ScheduledCallback]], Any]] = []
        self.callback_errors: list[tuple[ScheduledCallback, BaseException]] = []
        self.on_callback_error = on_callback_error

    @classmethod
    def from_document(cls, document: dict[str, Any] | None) -> "SimulationClock":
        """Erstellt eine Uhr aus einem Stellwerksdokument ohne es zu ändern."""

        document = document or {}
        timetable = document.get("timetable") if isinstance(document.get("timetable"), dict) else {}
        start = timetable.get("start_time") or document.get("simulation_start_time") or "00:00:00"
        if str(start).strip() in {"", "00:00", "00:00:00"}:
            return cls(current_clock_seconds())
        return cls(start)

    @property
    def seconds(self) -> float:
        """Alias für die absolute Simulationszeit in Sekunden."""

        return self.sim_seconds

    @seconds.setter
    def seconds(self, value: Any) -> None:
        self.set_seconds(value)

    @property
    def elapsed_seconds(self) -> float:
        return self.sim_seconds - self.start_seconds

    @property
    def time_text(self) -> str:
        return format_clock_time(self.sim_seconds)

    @property
    def is_paused(self) -> bool:
        return self.paused

    def set_seconds(self, value: Any, *, run_due: bool = False) -> list[ScheduledCallback]:
        """Setzt die absolute Betriebszeit.

        Rückwärtsstellen führt niemals alte Callbacks erneut aus.  Beim
        Vorwärtsstellen kann ``run_due`` verwendet werden, um dieselbe
        Abarbeitung wie bei :meth:`advance` zu erhalten.
        """

        target = parse_clock_time(value)
        if run_due and target >= self.sim_seconds:
            return self._advance_to(target)
        previous = self.sim_seconds
        self.sim_seconds = target
        self._notify_listeners(target - previous, [])
        return []

    def set_factor(self, factor: Any) -> float:
        try:
            value = float(factor)
        except (TypeError, ValueError) as exc:
            raise ValueError("Zeitfaktor muss 1, 2, 5 oder 10 sein") from exc
        if value not in self.allowed_factors:
            allowed = ", ".join(str(int(item)) for item in self.allowed_factors)
            raise ValueError(f"Zeitfaktor muss einer von {allowed} sein")
        self.factor = value
        return self.factor

    def set_paused(self, paused: bool = True) -> bool:
        self.paused = bool(paused)
        return self.paused

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def toggle_paused(self) -> bool:
        self.paused = not self.paused
        return self.paused

    def call_later(
        self,
        delay_seconds: Any = None,
        callback: Optional[Callable[..., Any]] = None,
        *args: Any,
        tag: Optional[str] = None,
        sim_delay_seconds: Any = None,
        simdelayseconds: Any = None,
        **kwargs: Any,
    ) -> ScheduledCallback:
        """Plant ``callback`` nach Betriebssekunden ein und gibt ein Handle zurück."""

        aliases = [value for value in (sim_delay_seconds, simdelayseconds) if value is not None]
        if delay_seconds is None and aliases:
            delay_seconds = aliases[0]
        elif delay_seconds is not None and aliases:
            raise ValueError("Simulationsverzögerung wurde mehrfach angegeben")
        if not callable(callback):
            raise TypeError("callback muss aufrufbar sein")
        delay = parse_clock_time(delay_seconds)
        self._sequence += 1
        scheduled = ScheduledCallback(
            due_seconds=self.sim_seconds + delay,
            sequence=self._sequence,
            callback=callback,
            args=args,
            kwargs=dict(kwargs),
            tag=tag,
        )
        heapq.heappush(self._queue, scheduled)
        return scheduled

    # Naheliegende Namen für die Umstellung bisheriger root.after-Aufrufe.
    after = call_later

    def call_at(
        self,
        due_seconds: Any,
        callback: Callable[..., Any],
        *args: Any,
        tag: Optional[str] = None,
        **kwargs: Any,
    ) -> ScheduledCallback:
        """Plant einen Callback zu einer absoluten Betriebszeit ein."""

        due = parse_clock_time(due_seconds)
        if not callable(callback):
            raise TypeError("callback muss aufrufbar sein")
        self._sequence += 1
        scheduled = ScheduledCallback(
            due_seconds=due,
            sequence=self._sequence,
            callback=callback,
            args=args,
            kwargs=dict(kwargs),
            tag=tag,
        )
        heapq.heappush(self._queue, scheduled)
        return scheduled

    schedule_at = call_at

    def cancel(self, handle: ScheduledCallback | None) -> bool:
        """Bricht einen noch nicht ausgeführten Callback ab."""

        if not isinstance(handle, ScheduledCallback) or handle.executed or handle.cancelled:
            return False
        handle.cancelled = True
        return True

    after_cancel = cancel

    def cancel_tag(self, tag: str) -> int:
        """Bricht alle offenen Callbacks mit einer Kennzeichnung ab."""

        cancelled = 0
        for scheduled in self._queue:
            if scheduled.tag == tag and self.cancel(scheduled):
                cancelled += 1
        return cancelled

    def clear_callbacks(self) -> int:
        cancelled = 0
        for scheduled in self._queue:
            if self.cancel(scheduled):
                cancelled += 1
        self._discard_cancelled_head()
        return cancelled

    def pending_callbacks(self) -> tuple[ScheduledCallback, ...]:
        """Liefert offene Callbacks in Abarbeitungsreihenfolge."""

        return tuple(sorted(item for item in self._queue if not item.cancelled and not item.executed))

    @property
    def next_callback_seconds(self) -> Optional[float]:
        self._discard_cancelled_head()
        return self._queue[0].due_seconds if self._queue else None

    def add_listener(self, listener: Callable[["SimulationClock", float, list[ScheduledCallback]], Any]) -> Callable[..., Any]:
        if not callable(listener):
            raise TypeError("listener muss aufrufbar sein")
        if listener not in self._listeners:
            self._listeners.append(listener)
        return listener

    def remove_listener(self, listener: Callable[..., Any]) -> bool:
        try:
            self._listeners.remove(listener)
            return True
        except ValueError:
            return False

    def advance(self, real_delta: Any) -> list[ScheduledCallback]:
        """Lässt die Uhr um skalierte Echtzeit vorwärtslaufen.

        Fällige Callbacks werden während dieses Aufrufs zeitlich korrekt
        ausgeführt.  Ein Callback darf wiederum ``call_later`` verwenden; ein
        dadurch noch innerhalb des Zielintervalls fälliger Callback wird in
        derselben Abarbeitung berücksichtigt.
        """

        if isinstance(real_delta, bool):
            raise ValueError("Echtzeitdelta darf kein boolescher Wert sein")
        try:
            delta = float(real_delta)
        except (TypeError, ValueError) as exc:
            raise ValueError("Echtzeitdelta muss eine Zahl sein") from exc
        if not math.isfinite(delta) or delta < 0:
            raise ValueError("Echtzeitdelta muss endlich und nichtnegativ sein")
        if self.paused:
            self._notify_listeners(0.0, [])
            return []
        if delta == 0:
            # Nullverzögerte Callbacks sind nützlich, um einen betrieblichen
            # Zustandswechsel geordnet hinter dem auslösenden Klick auszuführen.
            return self._advance_to(self.sim_seconds)
        return self._advance_to(self.sim_seconds + delta * self.factor)

    tick = advance

    def _advance_to(self, target_seconds: float) -> list[ScheduledCallback]:
        if target_seconds < self.sim_seconds:
            raise ValueError("Die Simulationszeit kann mit advance nicht zurücklaufen")
        start_seconds = self.sim_seconds
        executed: list[ScheduledCallback] = []

        # Wegen call_later(0, ...) kann die Queue während der Schleife wachsen.
        # Jede Ausführung entfernt aber genau ein Handle; daher bleibt die
        # Reihenfolge deterministisch. Ein absichtlicher Endlos-Callback ist
        # ein Programmfehler und wird nicht durch eine willkürliche Grenze
        # verschleiert.
        while True:
            self._discard_cancelled_head()
            if not self._queue or self._queue[0].due_seconds > target_seconds:
                break
            scheduled = heapq.heappop(self._queue)
            if scheduled.cancelled or scheduled.executed:
                continue
            self.sim_seconds = max(self.sim_seconds, scheduled.due_seconds)
            scheduled.executed = True
            try:
                scheduled.result = scheduled.callback(*scheduled.args, **scheduled.kwargs)
            except BaseException as exc:  # UI-Heartbeat darf nicht still sterben.
                scheduled.error = exc
                self.callback_errors.append((scheduled, exc))
                if self.on_callback_error is not None:
                    self.on_callback_error(scheduled, exc)
            executed.append(scheduled)

        self.sim_seconds = target_seconds
        self._notify_listeners(target_seconds - start_seconds, executed)
        return executed

    def _discard_cancelled_head(self) -> None:
        while self._queue and (self._queue[0].cancelled or self._queue[0].executed):
            heapq.heappop(self._queue)

    def _notify_listeners(self, sim_delta: float, executed: list[ScheduledCallback]) -> None:
        for listener in tuple(self._listeners):
            listener(self, sim_delta, executed)


__all__ = [
    "ALLOWED_FACTORS",
    "SECONDS_PER_DAY",
    "ScheduledCallback",
    "SimulationClock",
    "format_clock_time",
    "current_clock_seconds",
    "parse_clock_time",
]
