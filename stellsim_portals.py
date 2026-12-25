"""Unsichtbare, datengetriebene Übergänge zwischen befahrbaren Tischfeldern."""
from __future__ import annotations

from collections.abc import Mapping
from stellsim_elements import is_block_arrow


PORTAL_ENDPOINT_TYPES = frozenset({"track", "diag_track", "signal", "block_start", "block_end"})
PORTAL_DIRECTIONS = frozenset({"both", "a_to_b", "b_to_a"})


def _enabled(value):
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", "nein"}
    return bool(value)


def normalize_portals(document):
    """Normalisiert Portale und bricht bei unbrauchbarer Topologie verständlich ab."""
    raw_portals = document.setdefault("portals", [])
    if not isinstance(raw_portals, list):
        raise ValueError("Portale unter 'portals' müssen eine Liste sein.")
    elements = {str(item.get("id")): item for item in document.get("elements", [])
                if isinstance(item, Mapping) and item.get("id") not in (None, "")}
    result, ids, pairs = [], set(), set()
    for number, raw in enumerate(raw_portals, 1):
        if not isinstance(raw, Mapping):
            raise ValueError(f"Portal {number}: Die Konfiguration muss ein Objekt sein.")
        portal_id = str(raw.get("id", "")).strip()
        if not portal_id:
            raise ValueError(f"Portal {number}: Eine ID ist erforderlich.")
        if portal_id in ids:
            raise ValueError(f"Portal '{portal_id}': Die ID ist mehrfach vergeben.")
        ids.add(portal_id)
        endpoint_a = str(raw.get("endpoint_a", raw.get("from", ""))).strip()
        endpoint_b = str(raw.get("endpoint_b", raw.get("to", ""))).strip()
        if not endpoint_a or not endpoint_b or endpoint_a == endpoint_b:
            raise ValueError(f"Portal '{portal_id}': Zwei verschiedene Endpunkte sind erforderlich.")
        for endpoint in (endpoint_a, endpoint_b):
            element = elements.get(endpoint)
            if element is None:
                raise ValueError(f"Portal '{portal_id}': Endpunkt '{endpoint}' existiert nicht.")
            if element.get("type") not in PORTAL_ENDPOINT_TYPES or is_block_arrow(element):
                raise ValueError(
                    f"Portal '{portal_id}': '{endpoint}' ist kein zulässiges Gleis-, Signal- oder Blockendfeld."
                )
        pair = frozenset((endpoint_a, endpoint_b))
        if pair in pairs:
            raise ValueError(f"Portal '{portal_id}': Diese Endpunkte sind bereits durch ein Portal verbunden.")
        pairs.add(pair)
        direction = str(raw.get("direction", "both")).strip().lower() or "both"
        if direction not in PORTAL_DIRECTIONS:
            raise ValueError(f"Portal '{portal_id}': Richtung muss both, a_to_b oder b_to_a sein.")
        result.append({
            "id": portal_id,
            "name": str(raw.get("name") or portal_id),
            "endpoint_a": endpoint_a,
            "endpoint_b": endpoint_b,
            "direction": direction,
            "enabled": _enabled(raw.get("enabled", True)),
        })
    document["portals"] = result
    return result


def portal_arcs(document):
    """Gerichtete Kanten aller aktiven Portale; Portale selbst sind unsichtbar."""
    arcs = set()
    for portal in document.get("portals", []):
        if not isinstance(portal, Mapping) or portal.get("enabled", True) is False:
            continue
        a, b = str(portal.get("endpoint_a", "")), str(portal.get("endpoint_b", ""))
        direction = portal.get("direction", "both")
        if a and b and direction in {"both", "a_to_b"}:
            arcs.add((a, b))
        if a and b and direction in {"both", "b_to_a"}:
            arcs.add((b, a))
    return arcs


def portal_ids_for_element(document, element_id):
    return tuple(portal["id"] for portal in document.get("portals", [])
                 if portal.get("enabled", True) is not False
                 and element_id in {portal.get("endpoint_a"), portal.get("endpoint_b")})
