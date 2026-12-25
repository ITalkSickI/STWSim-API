"""Konfigurierbare Achszählkreise, unabhängig von GUI und Zugbewegung.

Die Registry enthält ausschließlich die statische Zuordnung. Die Zugbewegung
liefert die *physisch* belegten Feld-IDs; ``expand`` leitet daraus die gemeinsame
Besetztausleuchtung ab. Ihre Ausgabe darf nicht als neue physische Belegung
zurückgeführt werden, sonst würde sich ein Kreis selbst besetzt halten.
"""

from collections import Counter
from collections.abc import Mapping


OCCUPANCY_ELEMENT_TYPES = frozenset({"track", "diag_track", "switch", "signal"})
LEGACY_PREFIX = "legacy:"


def _valid_id(value):
    return isinstance(value, str) and bool(value.strip())


def _read_circuits(document):
    """Liefert geprüfte Kopien, ohne Quelldaten zu ergänzen oder zu verändern."""
    errors = []
    if not isinstance(document, Mapping):
        return {}, {}, ["Die Stellwerkskonfiguration muss ein Objekt sein."]

    elements = document.get("elements", [])
    if not isinstance(elements, list):
        return {}, {}, ["Die Tischfelder unter 'elements' müssen eine Liste sein."]
    candidates = [element for element in elements
                  if isinstance(element, Mapping) and _valid_id(element.get("id"))]
    id_counts = Counter(element["id"] for element in candidates)
    elements_by_id = {element["id"]: element for element in candidates}

    configured = document.get("axle_counter_circuits", [])
    if not isinstance(configured, list):
        return {}, {}, ["Die Achszählkreise unter 'axle_counter_circuits' müssen eine Liste sein."]

    circuits = {}
    membership = {}
    seen_ids = set()
    for number, raw in enumerate(configured, 1):
        context = f"Achszählkreis {number}"
        if not isinstance(raw, Mapping):
            errors.append(f"{context}: Die Konfiguration muss ein Objekt sein.")
            continue
        circuit_id = raw.get("id")
        if not _valid_id(circuit_id):
            errors.append(f"{context}: Eine nichtleere ID ist erforderlich.")
            continue
        context = f"Achszählkreis '{circuit_id}'"
        if circuit_id in seen_ids:
            errors.append(f"{context}: Die ID ist mehrfach vergeben.")
            continue
        seen_ids.add(circuit_id)
        if circuit_id.startswith(LEGACY_PREFIX):
            errors.append(f"{context}: Das Präfix '{LEGACY_PREFIX}' ist für bestehende Belegungsgruppen reserviert.")
        if "name" in raw and not isinstance(raw["name"], str):
            errors.append(f"{context}: Der Name muss ein Text sein.")
        initial = raw.get("initial_occupied", False)
        if not isinstance(initial, bool):
            errors.append(f"{context}: 'initial_occupied' muss true oder false sein.")
        fields = raw.get("elements")
        if not isinstance(fields, list) or not fields:
            errors.append(f"{context}: Mindestens ein Tischfeld muss als Liste unter 'elements' angegeben sein.")
            continue

        members = set()
        for element_id in fields:
            if not _valid_id(element_id):
                errors.append(f"{context}: Jede Tischfeld-ID muss ein nichtleerer Text sein.")
                continue
            if element_id in members:
                errors.append(f"{context}: Tischfeld '{element_id}' ist mehrfach eingetragen.")
                continue
            members.add(element_id)
            element = elements_by_id.get(element_id)
            if element is None:
                errors.append(f"{context}: Tischfeld '{element_id}' existiert nicht.")
                continue
            if id_counts[element_id] != 1:
                errors.append(f"{context}: Tischfeld-ID '{element_id}' ist im Stellwerk nicht eindeutig.")
            if element.get("type") not in OCCUPANCY_ELEMENT_TYPES:
                errors.append(f"{context}: Tischfeld '{element_id}' ist kein Gleis-, Weichen- oder Signalfeld.")
            owner = membership.get(element_id)
            if owner is not None:
                errors.append(f"{context}: Tischfeld '{element_id}' gehört bereits zum Achszählkreis '{owner}'.")
            else:
                membership[element_id] = circuit_id
        circuits[circuit_id] = {
            "id": circuit_id,
            "name": raw.get("name") or circuit_id,
            "elements": frozenset(members),
            "initial_occupied": initial is True,
            "legacy": False,
        }

    # Explizite Kreise haben Vorrang. Auch bei zwei alten Gruppenattributen
    # bekommt ein Feld nur einen Eigentümer (occupancy_group vor occupy_group).
    legacy_members = {}
    for element_id, element in elements_by_id.items():
        if element_id in membership or element.get("type") not in OCCUPANCY_ELEMENT_TYPES:
            continue
        group = element.get("occupancy_group") or element.get("occupy_group")
        if not group:
            continue
        if id_counts[element_id] != 1:
            errors.append(f"Belegungsgruppe '{group}': Tischfeld-ID '{element_id}' ist im Stellwerk nicht eindeutig.")
            continue
        circuit_id = f"{LEGACY_PREFIX}{group}"
        legacy_members.setdefault(circuit_id, set()).add(element_id)
        membership[element_id] = circuit_id
    for circuit_id, members in legacy_members.items():
        circuits[circuit_id] = {
            "id": circuit_id,
            "name": circuit_id[len(LEGACY_PREFIX):],
            "elements": frozenset(members),
            "initial_occupied": False,
            "legacy": True,
        }
    return circuits, membership, errors


def validate_circuits(document):
    """Gibt verständliche Konfigurationsfehler zurück; [] bedeutet gültig."""
    return _read_circuits(document)[2]


def suggest_release_axle_counter_id(document, route):
    """Schlägt den letzten expliziten Achszählkreis im Fahrweg vor.

    Es werden nur gespeicherte Feldzuordnungen ausgewertet, niemals
    Raster-Nachbarschaft oder ein aktueller Zugzustand.
    """
    if not isinstance(document, Mapping) or not isinstance(route, Mapping):
        return None
    membership = {}
    circuits = document.get("axle_counter_circuits", [])
    if not isinstance(circuits, list):
        return None
    for circuit in circuits:
        if not isinstance(circuit, Mapping) or not _valid_id(circuit.get("id")):
            continue
        fields = circuit.get("elements", [])
        if not isinstance(fields, list):
            continue
        for element_id in fields:
            if _valid_id(element_id):
                membership.setdefault(element_id, circuit["id"])
    path = route.get("path", [])
    if not isinstance(path, (list, tuple)):
        return None
    return next((membership[element_id] for element_id in reversed(path)
                 if _valid_id(element_id) and element_id in membership), None)


class CircuitRegistry:
    """Unveränderlicher Zuordnungsstand einer geladenen Konfiguration.

    Ungültige Konfigurationen lösen ``ValueError`` aus. Für die Oberfläche ist
    ``validate_circuits`` ohne Ausnahme nutzbar. Änderungen am Dokument werden
    erst nach dem Aufbau einer neuen Registry wirksam.
    """

    def __init__(self, document):
        circuits, membership, errors = _read_circuits(document)
        if errors:
            raise ValueError("Ungültige Achszählkreis-Konfiguration:\n" + "\n".join(errors))
        self._circuits = circuits
        self._membership = membership
        self.diagnostics = []

    def circuit_for(self, element_id):
        """Kreis-ID eines Feldes oder None, wenn es keinem Kreis angehört."""
        return self._membership.get(element_id)

    def fields_for(self, circuit_id):
        """Unabhängige Kopie der Feld-IDs; unbekannte Kreise ergeben set()."""
        return set(self._circuits.get(circuit_id, {}).get("elements", ()))

    def circuit_ids(self):
        """Alle bekannten Kreis-IDs in Konfigurationsreihenfolge."""
        return tuple(self._circuits)

    def occupied_circuit_ids(self, physical_ids):
        """Alle Kreise, in denen sich wenigstens ein Teil eines Zuges befindet."""
        return {self._membership[element_id] for element_id in physical_ids
                if element_id in self._membership}

    def expand(self, physical_ids):
        """Physische Belegung auf vollständige Kreise erweitern.

        Nicht zugeordnete IDs bleiben erhalten; es gibt keine Raster- oder
        Nachbarschaftsheuristik. Eingabemengen werden nicht verändert.
        """
        result = set(physical_ids)
        for circuit_id in self.occupied_circuit_ids(result):
            result.update(self._circuits[circuit_id]["elements"])
        return result

    def route_circuits(self, path_ids):
        """Kreise in Fahrwegreihenfolge, nur unmittelbar wiederholte verdichtet.

        Ein erneutes Befahren nach einem anderen Kreis oder einem unzugeordneten
        Feld bleibt enthalten: A, A, B, A ergibt A, B, A.
        """
        result = []
        previous = None
        for element_id in path_ids:
            circuit_id = self.circuit_for(element_id)
            if circuit_id is not None and circuit_id != previous:
                result.append(circuit_id)
            previous = circuit_id
        return result

    def initial_occupied_ids(self):
        """Felder ausdrücklich als anfangs besetzt konfigurierter Kreise."""
        return {element_id for circuit in self._circuits.values()
                if circuit["initial_occupied"] for element_id in circuit["elements"]}
