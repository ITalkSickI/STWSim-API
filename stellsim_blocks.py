"""Gemeinsame, datenorientierte Regeln für Streckenblöcke.

Die Editoren und der Simulator verwenden dieselben JSON-Dateien. Dieses Modul
hält deshalb die Namensbildung und die Unterscheidung ein-/zweigleisig an
einer Stelle, ohne eine Tk-Abhängigkeit einzuführen.
"""

BLOCK_STATE_SUFFIXES = {
    "train_state": "train",
    "strwsp_state": "strwsp",
    "permission_state": "permission",
    "preblock_state": "preblock",
    "end_field_state": "endfield",
    # Der Rückblockmelder ist ebenfalls blockbezogen. Ein globales ``rbm``
    # kann bei mehreren Strecken sonst versehentlich das Endfeld eines
    # anderen Blocks bedienen.
    "rbm_state": "rbm",
    "outbound_train_state": "outbound_train",
    "anschalter_state": "anschalter",
    "rbe_first_state": "rbe_first",
}

SUPPORTED_RELAY_TYPES = frozenset({"relay", "relay_single_field"})


def is_single_field(block):
    return block.get("block_type", "relay") == "relay_single_field"


def is_supported_relay(block):
    return block.get("block_type", "relay") in SUPPORTED_RELAY_TYPES


def automatic_block_action(block, name):
    """Alte Relaisblöcke behalten ihre vorhandenen automatischen Abläufe."""
    if not is_single_field(block):
        return True
    value = block.get(name, True)
    return value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "ja", "on"}


def clearance_circuits_for_direction(block, direction="incoming"):
    """Getrennte Streckengleise ausdrücklich projektieren; nie Kreise erraten."""
    if direction == "outgoing" and block.get("outgoing_track_clearance_circuits"):
        return block["outgoing_track_clearance_circuits"]
    return block.get("track_clearance_circuits", [])


def track_mode(block):
    """Gibt ``single`` oder ``double`` zurück; alte Dateien bleiben gültig."""
    mode = str(block.get("track_mode", "")).lower()
    if mode in {"single", "double"}:
        return mode
    return "double" if str(block.get("track_count", "")) == "2" else "single"


def is_two_track(block):
    return track_mode(block) == "double"


def state_key(block, block_id, field):
    """Liefert den konfigurierten oder stabil abgeleiteten Blockzustands-Key."""
    suffix = BLOCK_STATE_SUFFIXES[field]
    return block.get(field) or f"block:{block_id}:{suffix}"


class StreckenwiederholungMixin:
    """Gemeinsamer Blockablauf für Simulator und Editor-Betriebsmodus.

    Die StrWsp bleibt vom ersten Fahrtbegriff bis zum Rückblock gesetzt.
    Ein Laufzeit-Merker erlaubt ausschließlich das Beibehalten dieses einen
    Fahrtbegriffs. Halt und Fahrstraßenauflösung verbrauchen diese Freigabe,
    löschen aber niemals die StrWsp. Es wird die Variante mit bis zum
    Rückblock anstehender Wiederholungssperre modelliert.
    """

    def reset_block_fahrt_memory(self):
        self.block_fahrt_owners = {}
        self.block_fahrt_consumed_routes = set()
        self.single_field_block_diagnostics = {}
        for block in self.doc.get("blocks", []):
            for field in ("outbound_train_state", "anschalter_state", "rbe_first_state"):
                self.state.setdefault(self.block_runtime_key(block.get("id"), field), False)

    def route_is_entry_route(self, route):
        if self.route_starts_at_exit_signal(route):
            return False
        signal = self.signal_element_for_route(route) or {}
        role = str(signal.get("signal_role") or signal.get("signal_type") or "").lower()
        return role in {"esig", "einfahrsignal", "entry"} or bool(route.get("start_block") or route.get("from_block"))

    def route_entry_block_id(self, route):
        signal = self.signal_element_for_route(route) or {}
        block_id = route.get("start_block") or route.get("from_block") or signal.get("block_id")
        if block_id:
            return block_id
        for block in self.doc.get("blocks", []):
            if str(signal.get("id")) in self.route_ids(block.get("local_entry_signals", [])):
                return block.get("id")
        return None

    def route_starts_at_exit_signal(self, route):
        """Nur die Startsignalrolle prüfen, unabhängig vom Zielblock."""
        if not route:
            return False
        signal = self.signal_element_for_route(route)
        if signal and self.signal_is_asig(signal):
            return True
        role = str(route.get("signal_role") or route.get("signal_type") or route.get("role") or "").strip().lower()
        if role in {"asig", "ausfahrsignal", "exit", "exit_signal"}:
            return True
        if str(route.get("is_asig", "")).lower() in {"true", "1"}:
            return True
        signal_id = str(signal.get("id")) if signal else None
        return bool(signal_id and any(
            signal_id in self.route_ids(block.get("local_exit_signals", []))
            for block in self.doc.get("blocks", [])
        ))

    def route_is_asig(self, route):
        """Auch eine Durchfahrt ab Esig muss den Ausfahrblock sichern."""
        return bool(route and (route.get("outbound_block_id") or route.get("protection_block_id")
                               or route.get("strwsp_state") or self.route_starts_at_exit_signal(route)))

    def route_has_current_block_fahrt(self, route):
        key = self.signal_strwsp_key(self.signal_element_for_route(route), route)
        return bool(
            getattr(self, "block_fahrt_owners", {}).get(key) == route.get("id")
            and self.state.get(self.route_key(route.get("id")))
            and self.state.get(self.route_signal_key(route)) == int(route.get("signal_go", 1))
        )

    def remember_route_fahrt(self, route):
        if self.route_is_entry_route(route):
            block_id = self.route_entry_block_id(route)
            if block_id and self.block_state(block_id, "end_field_state"):
                self.set_block_state(block_id, "anschalter_state", True)
        if not self.route_is_asig(route):
            return
        key = self.signal_strwsp_key(self.signal_element_for_route(route), route)
        if self.state.get(key):
            return
        if not hasattr(self, "block_fahrt_owners"):
            self.reset_block_fahrt_memory()
        self.block_fahrt_owners[key] = route.get("id")
        block_id = self.route_protection_block_id(route)
        self.state[key] = True
        if block_id:
            self.set_block_state(block_id, "strwsp_state", True)

    def consume_route_fahrt(self, route):
        for key, route_id in list(getattr(self, "block_fahrt_owners", {}).items()):
            if route_id == route.get("id"):
                self.block_fahrt_owners.pop(key, None)
                self.block_fahrt_consumed_routes.add(route_id)

    def consume_signal_fahrt(self, signal_key):
        for route in self.doc.get("routes", []):
            if self.route_signal_key(route) == signal_key:
                self.consume_route_fahrt(route)

    def prune_block_fahrt_memory(self):
        for key, route_id in list(getattr(self, "block_fahrt_owners", {}).items()):
            route = self.route_by_id(route_id)
            if not route or not self.route_has_current_block_fahrt(route):
                self.block_fahrt_owners.pop(key, None)
                self.block_fahrt_consumed_routes.add(route_id)

    def outbound_block_reason(self, route):
        if not self.route_is_asig(route):
            return None
        if (
            route.get("id") in getattr(self, "block_fahrt_consumed_routes", set())
            and self.state.get(self.route_key(route.get("id")))
        ):
            return "Fahrtbegriff verbraucht; Fahrstraße lösen und neu einstellen"
        block_id = self.route_protection_block_id(route)
        key = self.signal_strwsp_key(self.signal_element_for_route(route), route)
        if block_id and not is_supported_relay(self.block_by_id(block_id)):
            return "Nicht unterstützte Blockbauform: nur Relaisblock ohne Gleiswechselbetrieb"
        suffix = f" im Block {block_id}" if block_id else ""
        # Vorblock und Belegung sichern eigenständig, auch bei zweigleisigen
        # Strecken und bei importierten Zuständen mit StrWsp = 0.
        if self.block_state(block_id, "preblock_state"):
            return f"Vorblock{suffix} aktiv; Rückblock der Gegenstelle fehlt"
        if self.block_state(block_id, "outbound_train_state"):
            return f"Streckenblock {block_id or ''} ist belegt"
        if self.block_state(block_id, "train_state") and not self.block_is_two_track(block_id):
            return f"Gegenzug im Streckenblock {block_id or ''}"
        if self.block_state(block_id, "end_field_state") and not self.block_is_two_track(block_id):
            return f"Endfeld{suffix} ist noch belegt"
        if self.state.get(key) and not self.route_has_current_block_fahrt(route):
            return f"StrWsp{suffix}: Fahrt bereits zugelassen; Blockablauf erforderlich"
        if self.route_requires_permission(route) and not self.state.get(self.route_permission_key(route)):
            return f"Erlaubnis für Block {block_id or ''} fehlt"
        return None

    def block_has_fahrt_signal(self, block_id):
        return any(
            self.route_is_asig(route)
            and self.state.get(self.route_key(route.get("id")))
            and self.route_protection_block_id(route) == block_id
            and self.state.get(self.route_signal_key(route)) == int(route.get("signal_go", 1))
            for route in self.doc.get("routes", [])
        )

    def block_has_running_train(self, block_id):
        route_id = getattr(self, "active_train_route", None)
        route = self.route_by_id(route_id) if route_id else None
        return bool(route and (
            (self.route_is_asig(route) and self.route_protection_block_id(route) == block_id)
            or (route.get("end_block") or route.get("to_block")) == block_id
        ))

    def perform_vorblock(self, block_id):
        if self.block_requires_permission(block_id) and not self.block_state(block_id, "permission_state"):
            return "Vorblock nicht möglich: Erlaubnis fehlt"
        if self.block_state(block_id, "end_field_state") and not self.block_is_two_track(block_id):
            return "Vorblock nicht möglich: lokales Endfeld ist noch belegt"
        if self.block_state(block_id, "preblock_state"):
            return "Streckenblock ist bereits vorgeblockt"
        if not self.block_state(block_id, "strwsp_state") and not self.block_state(block_id, "outbound_train_state"):
            return "Vorblock nicht möglich: weder Fahrtstellung noch ausgefahrener Zug vorhanden"
        if self.block_has_fahrt_signal(block_id):
            return "Vorblock nicht möglich: Ausfahrsignal zeigt noch Fahrt"
        if self.block_has_running_train(block_id):
            return "Vorblock nicht möglich: Zug befährt noch den Bahnhof"
        self.set_block_state(block_id, "preblock_state", True)
        self.set_block_state(block_id, "strwsp_state", True)
        if is_single_field(self.block_by_id(block_id)):
            # Bei ausgeschalteter Vorblockautomatik bestätigt Bh dieselbe
            # vorhandene Zugfahrt; es entsteht kein neuer Zug.
            for train_id, contexts in getattr(self, "train_contexts", {}).items():
                train = self.trains.get(train_id)
                for context in reversed(contexts):
                    outbound = context.get("outbound")
                    if (outbound and outbound["block_id"] == block_id
                            and not outbound["triggered"]
                            and self.single_field_return_context_valid(train, context)):
                        outbound["triggered"] = True
                        self.start_outbound_timing(train, context)
                        break
        return f"Block {block_id}: Hilfsvorblock ausgeführt; Rückblock der Gegenstelle erforderlich"

    def initialize_relay_state(self):
        """Alte Ausfahrbelegung nur bei eindeutigem Vorblockzustand migrieren."""
        initial = self.doc.get("initial_state", {})
        for block in self.doc.get("blocks", []):
            block_id = block.get("id")
            out_key = self.block_runtime_key(block_id, "outbound_train_state")
            if (out_key not in initial and self.block_state(block_id, "preblock_state")
                    and self.block_state(block_id, "train_state")
                    and not self.block_state(block_id, "end_field_state")):
                self.state[out_key] = True
                self.state[self.block_train_key(block_id)] = False
            for field in ("anschalter_state", "rbe_first_state"):
                key = self.block_runtime_key(block_id, field)
                if key not in initial and self.block_state(block_id, "rbm_state"):
                    self.state[key] = True

    def perform_nachbar_rueckblock(self, block_id):
        if not self.block_state(block_id, "preblock_state"):
            return "Rückblock der Gegenstelle nicht möglich: zuerst vorblocken"
        if self.block_has_fahrt_signal(block_id) or self.block_has_running_train(block_id):
            return "Rückblock der Gegenstelle nicht möglich: Ausfahrt läuft noch"
        # Das lokale Endfeld und sein RBM gehören zur Einfahrt. Diese Taste
        # bestätigt ausschließlich den Rückblock der ausgefahrenen Zugfahrt.
        if self.block_state(block_id, "end_field_state") and not self.block_is_two_track(block_id):
            return "Rückblock der Gegenstelle nicht möglich: lokales Endfeld ist belegt"
        self.set_block_state(block_id, "preblock_state", False)
        self.set_block_state(block_id, "outbound_train_state", False)
        self.set_block_state(block_id, "strwsp_state", False)
        getattr(self, "block_fahrt_owners", {}).pop(self.block_strwsp_key(block_id), None)
        return f"Nachbar hat zurückgeblockt: Block {block_id} und StrWsp wieder frei"

    def block_cycle_idle(self, block_id):
        return not any(self.block_state(block_id, field) for field in (
            "train_state", "outbound_train_state", "end_field_state",
            "preblock_state", "strwsp_state", "anschalter_state", "rbe_first_state", "rbm_state",
        ))

    def perform_permission_change(self, block_id, to_local):
        if not self.block_requires_permission(block_id):
            return "Diese Strecke hat keine Erlaubnis (kein Gleiswechselbetrieb)"
        if not self.block_cycle_idle(block_id):
            return "Erlaubniswechsel nicht möglich: Streckenblock oder StrWsp nicht in Grundstellung"
        if self.block_state(block_id, "permission_state") == to_local:
            return "Erlaubnis befindet sich bereits bei der gewünschten Stelle"
        direction = "outgoing" if to_local else "incoming"
        if not any(self.accepted_train_report(block_id, direction, report["train_key"])
                   for report in self.train_reports.values() if report["block_id"] == block_id):
            return "Erlaubniswechsel nicht möglich: zuerst Zug für diese Richtung anbieten und annehmen"
        self.set_block_state(block_id, "permission_state", to_local)
        return f"Nachbar gibt Erlaubnis für {block_id}" if to_local else f"Erlaubnis für {block_id} an Nachbar abgegeben"

    def perform_nachbar_anfangsfeld(self, block_id, *, report_key=None):
        reason = self.train_admission_reason(block_id, "incoming", report_key)
        if reason:
            return reason
        if not self.block_is_two_track(block_id) and report_key is None:
            report = self.accepted_train_report(block_id, "incoming")
            if report and not report["train_key"].startswith("manual:"):
                return "Fahrplanzug fährt nach Annahme und Erlaubnis zur Sollzeit automatisch ab"
        if self.block_state(block_id, "train_state") or self.block_state(block_id, "end_field_state"):
            return "Nachbar-Anfangsfeld nicht möglich: Einfahrblock noch belegt"
        if not self.block_is_two_track(block_id) and (
            (self.block_requires_permission(block_id) and self.block_state(block_id, "permission_state"))
            or not self.block_cycle_idle(block_id)
        ):
            return "Nachbar-Anfangsfeld nicht möglich: Gegenrichtung nicht frei"
        self.set_block_state(block_id, "train_state", True)
        self.set_block_state(block_id, "end_field_state", True)
        for field in ("anschalter_state", "rbe_first_state", "rbm_state"):
            self.set_block_state(block_id, field, False)
        self.consume_train_acceptance(block_id, "incoming", report_key)
        return f"Nachbar: Zug fährt zu dir ({block_id}); Endfeld erwartet"

    def perform_local_rueckblock(self, block_id):
        if not self.block_state(block_id, "end_field_state"):
            return f"Rückblock nicht möglich: Endfeld von {block_id} ist bereits frei"
        if not self.block_state(block_id, "rbm_state"):
            return f"Rückblock nicht möglich: Rückblockmelder von {block_id} ist aus"
        block = self.block_by_id(block_id)
        clearance_problem = self.single_field_clearance_problem(
            block_id, require_configured=automatic_block_action(block, "automatic_rueckblock")
        )
        if clearance_problem:
            return f"Rückblock nicht möglich: {clearance_problem}"
        if is_single_field(block):
            for signal_id in block.get("local_entry_signals", []):
                signal = self.find_element_by_id(signal_id)
                if not signal or signal.get("type") != "signal":
                    return f"Rückblock nicht möglich: Einfahrsignal {signal_id} von Block {block_id} ist ungültig"
                if self.state.get(signal.get("state_key") or f"signal:{signal_id}", 0):
                    return f"Rückblock nicht möglich: Einfahrsignal für {block_id} zeigt noch Fahrt"
        for route in self.doc.get("routes", []):
            if (self.route_is_entry_route(route) and self.route_entry_block_id(route) == block_id
                    and self.state.get(self.route_signal_key(route), 0)):
                return f"Rückblock nicht möglich: Einfahrsignal für {block_id} zeigt noch Fahrt"
        context = getattr(self, "train_rbm_context", None)
        if (context and context.get("block_id") == block_id
                and context.get("route_id") == getattr(self, "active_train_route", None)):
            context["rueckblock_completed"] = True
        for contexts in getattr(self, "train_contexts", {}).values():
            for route_context in contexts:
                rbm = route_context.get("rbm")
                if rbm and rbm.get("block_id") == block_id and rbm.get("activated"):
                    rbm["rueckblock_completed"] = True
        # Erlaubnis und Ausfahrblock sind unabhängig vom lokalen Rückblock.
        for field in ("train_state", "end_field_state", "rbm_state", "rbe_first_state", "anschalter_state"):
            self.set_block_state(block_id, field, False)
        if is_single_field(block):
            self.report_single_field_block_problem(block_id, "incoming", None)
        return f"Rückblock ausgeführt: Endfeld von {block_id} ist frei"

    def single_field_clearance_problem(self, block_id, *, require_configured=False, direction="incoming"):
        """Sichere globale Freiprüfung, ohne eigene Achszählung einzuführen."""
        block = self.block_by_id(block_id)
        if not is_single_field(block):
            return None
        configured = clearance_circuits_for_direction(block, direction)
        if not isinstance(configured, (list, tuple)) or any(
            not isinstance(value, str) or not value.strip() for value in configured
        ):
            return f"Block {block_id}: ungültige Gleisfreimelde-Achszählkreise"
        if not configured:
            return (f"Block {block_id}: keine Gleisfreimelde-Achszählkreise für automatischen Rückblock projektiert"
                    if require_configured else None)
        registry = self.occupancy_registry()
        if self.occupancy_problem:
            return f"Block {block_id}: Gleisfreimeldung gestört ({self.occupancy_problem})"
        unknown = set(configured) - set(registry.circuit_ids())
        if unknown:
            return f"Block {block_id}: unbekannte Gleisfreimelde-Achszählkreise: {', '.join(sorted(unknown))}"
        occupied = set(configured) & registry.occupied_circuit_ids(self.all_occupied_sections())
        if occupied:
            return f"Block {block_id}: Gleisfreimeldung besetzt oder gestört: {', '.join(sorted(occupied))}"
        return None

    def make_single_field_clearance_context(self, block_id, *, direction="incoming"):
        block = self.block_by_id(block_id)
        if not is_single_field(block):
            return None
        configured = clearance_circuits_for_direction(block, direction)
        return {"circuits": tuple(configured) if isinstance(configured, (list, tuple)) else (),
                "direction": direction, "seen_by_train": set()}

    def record_single_field_train_clearance(self, train, context):
        """Nur dieser Zug kann den Befahrnachweis seines Blockumlaufs erbringen."""
        for role in ("rbm", "outbound"):
            movement = context.get(role)
            clearance = movement.get("clearance") if movement else None
            if clearance is not None:
                clearance["seen_by_train"].update(
                    set(clearance["circuits"]) & train.occupied_circuit_ids
                )

    def single_field_train_clearance_problem(self, block_id, movement, *, direction="incoming"):
        problem = self.single_field_clearance_problem(block_id, require_configured=True, direction=direction)
        if problem:
            return problem
        clearance = movement.get("clearance") if movement else None
        configured = tuple(clearance_circuits_for_direction(self.block_by_id(block_id), direction))
        if (not clearance or clearance["circuits"] != configured
                or clearance.get("direction", "incoming") != direction):
            return f"Block {block_id}: keine gültige zugbezogene Gleisfreimeldung; Konfiguration neu laden"
        unseen = set(configured) - clearance["seen_by_train"]
        if unseen:
            return f"Block {block_id}: Befahrnachweis des Zuges fehlt für {', '.join(sorted(unseen))}"
        return None

    def single_field_return_context_valid(self, train, context):
        cycle = context.get("timing")
        return bool(train and not context.get("aborted") and not (cycle and cycle.cancelled))

    def report_single_field_block_problem(self, block_id, direction, message):
        key = (block_id, direction)
        previous = self.single_field_block_diagnostics.get(key)
        self.single_field_block_diagnostics[key] = message
        if message and message != previous:
            self.set_status(message)

    def update_single_field_automatic_returns(self):
        for train_id, contexts in getattr(self, "train_contexts", {}).items():
            train = self.trains.get(train_id)
            for context in contexts:
                rbm = context.get("rbm")
                if not rbm or rbm.get("rueckblock_completed"):
                    continue
                block_id = rbm["block_id"]
                block = self.block_by_id(block_id)
                if not is_single_field(block) or not automatic_block_action(block, "automatic_rueckblock"):
                    continue
                if not self.single_field_return_context_valid(train, context):
                    continue
                # Ein importierter RBM-Zustand ist kein Befahrnachweis. Die
                # Anschaltung und Entsperrung müssen zu genau dieser Fahrt gehören.
                if not rbm.get("activated") or not rbm.get("seen_occupied"):
                    continue
                problem = self.single_field_train_clearance_problem(block_id, rbm)
                if problem:
                    self.report_single_field_block_problem(block_id, "incoming", problem)
                    continue
                message = self.perform_local_rueckblock(block_id)
                if rbm.get("rueckblock_completed"):
                    self.report_single_field_block_problem(block_id, "incoming", None)
                    self.set_status(f"Automatischer Rückblock: Endfeld von {block_id} frei; Zugschluss und Gleisfreimeldung geprüft")
                else:
                    self.report_single_field_block_problem(block_id, "incoming", message)

    def single_field_neighbour_return_problem(self, block_id):
        """Zeitablauf ersetzt bei GFM nie die reale Belegt/Frei-Meldung."""
        block = self.block_by_id(block_id)
        if not is_single_field(block):
            return None
        configured = clearance_circuits_for_direction(block, "outgoing")
        if not configured and not automatic_block_action(block, "automatic_rueckblock"):
            return None  # Bewusst manuell projektierter Block ohne GFM.
        journey = getattr(self, "block_journeys", {}).get((block_id, "outgoing"))
        train = getattr(self, "trains", {}).get(journey.train_id) if journey else None
        for context in reversed(getattr(self, "train_contexts", {}).get(train.id, []) if train else []):
            outbound = context.get("outbound")
            if not outbound or outbound["block_id"] != block_id or not outbound.get("triggered"):
                continue
            if not self.single_field_return_context_valid(train, context):
                return f"Block {block_id}: Rückblock nach abgebrochener Zugfahrt gesperrt"
            return self.single_field_train_clearance_problem(block_id, outbound, direction="outgoing")
        return (self.single_field_clearance_problem(block_id, require_configured=True, direction="outgoing")
                or f"Block {block_id}: Rückmeldung der Gleisfreimeldung vom Nachbarn fehlt")

    def simulate_rbe_event(self, block_id):
        """Zweistufige Übungseingabe ohne simulierte Zugbewegung, kein Freischalter."""
        if getattr(self, "active_train_route", None):
            return "Zugeinwirkung wird vom fahrenden Zug ausgelöst; manuelle RBM-Änderung gesperrt"
        if not self.block_state(block_id, "end_field_state"):
            return "Zugeinwirkung nicht möglich: kein Zug im Einfahrblock erwartet"
        if self.block_state(block_id, "rbm_state"):
            return "Rückblockungsentsperrer ausgelöst; Rückblock mit Br erforderlich"
        if not self.block_state(block_id, "rbe_first_state"):
            self.set_block_state(block_id, "anschalter_state", True)
            self.set_block_state(block_id, "rbe_first_state", True)
            return f"Übung {block_id}: Anschaltung und erste Achse an der Zugeinwirkung simuliert"
        self.set_block_state(block_id, "rbm_state", True)
        return f"Übung {block_id}: letzte Achse räumt Zugeinwirkung; RBM an"

    def manually_set_strwsp(self, element=None):
        block_id = self.block_id_for(element)
        key = self.strwsp_key_for_element(element) if element else self.block_strwsp_key(block_id)
        if self.state.get(key):
            return f"StrWsp für {block_id}: Fahrt gespeichert; Freigabe erst nach Vorblock und Rückblock"
        self.state[key] = True
        self.set_block_state(block_id, "strwsp_state", True)
        getattr(self, "block_fahrt_owners", {}).pop(key, None)
        return f"StrWsp für {block_id} in Sperrstellung"


def normalize_block(block, parse_id_list):
    """Ergänzt sichere Standards in einer Blockdefinition.

    Richtungen bleiben optional: Ein Block kann bereits angelegt werden, bevor
    die Signale der Nachbarbetriebsstelle bekannt sind.
    """
    block_id = str(block.get("id", "")).strip()
    mode = track_mode(block)
    block["track_mode"] = mode
    block["track_count"] = 2 if mode == "double" else 1
    block.setdefault("block_type", "relay")
    if is_single_field(block):
        for option in ("automatic_vorblock", "automatic_rueckblock"):
            block[option] = automatic_block_action(block, option)
        block["track_clearance_circuits"] = parse_id_list(block.get("track_clearance_circuits", []))
        block["outgoing_track_clearance_circuits"] = parse_id_list(block.get("outgoing_track_clearance_circuits", []))
        block["vorblock_indicator"] = str(block.get("vorblock_indicator") or "").strip()
        indicators = block.get("additional_indicators", [])
        if not isinstance(indicators, list):
            raise ValueError(f"Block {block_id}: zusätzliche Melder müssen eine Liste sein")
        normalized_indicators = []
        for number, indicator in enumerate(indicators, 1):
            if not isinstance(indicator, dict):
                raise ValueError(f"Block {block_id}: zusätzlicher Melder {number} muss ein Objekt sein")
            element_id = indicator.get("element_id")
            field = indicator.get("state")
            if not isinstance(element_id, str) or not element_id.strip():
                raise ValueError(f"Block {block_id}: zusätzlicher Melder {number} benötigt eine Tischfeld-ID")
            if not isinstance(field, str) or field.strip() not in BLOCK_STATE_SUFFIXES:
                raise ValueError(f"Block {block_id}: zusätzlicher Melder {number} hat einen unbekannten Blockzustand")
            normalized_indicators.append(dict(indicator, element_id=element_id.strip(), state=field.strip()))
        block["additional_indicators"] = normalized_indicators
    block.setdefault("rbm_section", "")
    block.setdefault("vorblock_section", "")
    # ``sections`` war die alte Bezeichnung. Inhaltlich sind es die am
    # Stellwerk sichtbaren Blockgrenzen, nicht alle Gleisabschnitte zwischen
    # zwei Betriebsstellen. Beide Namen bleiben lesbar, damit alte Dateien
    # ohne Verlust weiter funktionieren.
    boundary_elements = block.get("boundary_elements", block.get("sections", []))
    block["boundary_elements"] = parse_id_list(boundary_elements)
    block["sections"] = list(block["boundary_elements"])
    # Alte Dateien verwendeten gelegentlich ``exit_signals`` bzw.
    # ``entry_signals``. Die neuen Namen machen deutlich, dass nur die
    # Signale dieser Betriebsstelle gemeint sind; externe Gegenstellen
    # bleiben optionale Richtungsdokumentation.
    block["local_exit_signals"] = parse_id_list(
        block.get("local_exit_signals", block.get("exit_signals", []))
    )
    block["local_entry_signals"] = parse_id_list(
        block.get("local_entry_signals", block.get("entry_signals", []))
    )
    block.setdefault("strwsp_element", "")
    block.setdefault("permission_mode", "none" if mode == "double" else "required")
    if mode == "double":
        block["permission_mode"] = "none"
    else:
        block["permission_mode"] = "required"
    if block_id:
        for field in BLOCK_STATE_SUFFIXES:
            block.setdefault(field, state_key(block, block_id, field))
    return block
