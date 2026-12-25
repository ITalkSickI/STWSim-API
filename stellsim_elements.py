"""GUI-freier Katalog der Tischfeldfunktionen und Migration alter Anlagen.

Ein Typ bezeichnet genau eine Funktion. Freie Statuslampen bleiben
``indicator``; Rückblock- und Fahrstraßenfestlegemelder haben eigene Typen.
Die Migration arbeitet auf der bereits kopierten Anlagenkonfiguration und
wertet ausschließlich Zustandsbindungen und explizite Zuordnungen aus.
Nur die Übernahme alter Bildvorgaben kennt frühere Namenskonventionen; der
laufende Simulator benötigt diese Konventionen nicht mehr.
"""

from dataclasses import dataclass
from types import MappingProxyType

from stellsim_blocks import state_key as block_state_key


@dataclass(frozen=True)
class ElementType:
    label: str
    category: str


ELEMENT_CATALOG = MappingProxyType({
    "blinker": ElementType("Blinker", "display"),
    "block_start": ElementType("Anfangsfeld", "block"),
    "block_end": ElementType("Endfeld", "block"),
    "rbm": ElementType("Rückblockmelder", "block"),
    "pre_signal": ElementType("Vorsignal", "signal"),
    "signal": ElementType("Hauptsignal", "signal"),
    "switch": ElementType("Weiche", "track"),
    "switch_group": ElementType("Weichengruppentaste", "control"),
    "rs": ElementType("Rangiersignaltaste", "control"),
    "sh": ElementType("Signalhalttaste", "control"),
    "rangier_signal": ElementType("Rangiersignal", "signal"),
    "permission": ElementType("Erlaubnis", "block"),
    "strwsp": ElementType("Streckenwiederholungssperre", "block"),
    "hvbl": ElementType("Hilfsvorblocktaste", "block"),
    "track": ElementType("Gleis", "track"),
    "diag_track": ElementType("Diagonales Gleis", "track"),
    "target": ElementType("Fahrstraßenziel", "control"),
    "indicator": ElementType("Freie Statuslampe", "display"),
    "route_indicator": ElementType("Fahrstraßenfestlegemelder", "display"),
    "approval_indicator": ElementType("Zustimmungsmelder", "display"),
    "switch_running_indicator": ElementType("Weichenlaufmelder", "display"),
    "switch_lock_indicator": ElementType("Weichenverschlussmelder", "display"),
    "text": ElementType("Beschriftung", "decoration"),
    "static": ElementType("Statisches Bild", "decoration"),
})
ELEMENT_TYPES = tuple(ELEMENT_CATALOG)


def _lamp_images(off, on):
    return {"0": off, "1": on, "off": off, "on": on}


_DEFAULT_IMAGES = {
    "blinker": _lamp_images("blinker_aus.png", "blinker_an.png"),
    "block_start": {
        "0": "Anfangsfeld.png", "1": "Anfangsfeld_mit_Erlaubnis.png",
        "2": "Anfangsfeld_vorgeblockt.png",
    },
    "block_end": {
        "0": "Endfeld.png", "1": "Endfeld_mit_Erlaubnis_beim_Nachbar.png",
        "2": "Endfeld_Geblockt.png",
    },
    "rbm": _lamp_images("rueckblockmelder_aus.png", "rueckblockmelder_an.png"),
    "pre_signal": {
        "0": "vorsignal_halt_erwarten.png", "1": "vorsignal_fahrt_erwarten.png",
        "2": "vorsignal_halt_erwarten.png", "3": "vorsignal_aus.png",
    },
    "signal": {
        "0": "signal_a_halt.png", "1": "signal_a_fahrt.png",
        "2": "signal_a_ersatz.png", "3": "signal_a_aus.png",
    },
    "switch": {
        "0": "weiche_laeuft.png", "1": "weiche_rechts.png", "2": "weiche_links.png",
        "occupied_1": "weiche_rechts_belegt.png", "occupied_2": "weiche_links_belegt.png",
    },
    "switch_group": {"static": "weichengruppentaste.png"},
    "rangier_signal": _lamp_images("rangiersignal_aus.png", "rangiersignal_an.png"),
    "sh": {"static": "sh_taste.png"},
    "permission": {"static": "erlaubnis.png"},
    "strwsp": _lamp_images("streckenwiederholungssperre_aus.png", "streckenwiederholungssperre_an.png"),
    "hvbl": {"static": "hilfsvorblock.png"},
    "track": {"off": "gleis_frei.png", "on": "gleis_fahrstrasse.png", "occupied": "gleis_belegt.png"},
    "diag_track": {
        "off": "gleis_diagonal_frei.png", "on": "gleis_diagonal_fahrstrasse.png",
        "occupied": "gleis_diagonal_belegt.png",
    },
    "route_indicator": _lamp_images("festlegemelder_aus.png", "festlegemelder_an.png"),
    # Der Dateiname des vorhandenen Standard-Sprites bezeichnet nur das
    # Bildmaterial, niemals eine Fahrstraßen- oder Signalzuordnung.
    "approval_indicator": _lamp_images("zustimmung_a80_aus.png", "zustimmung_a80_an.png"),
    "switch_running_indicator": _lamp_images("weichenlaufmelder_aus.png", "weichenlaufmelder_an.png"),
    "switch_lock_indicator": _lamp_images("festlegemelder_aus.png", "festlegemelder_an.png"),
    #blockpfeil": _lamp_images("blockpfeil_0.png", "blockpfeil_1.png", "blockpfeil_2.png"),
}


def default_images_for_element(element):
    """Frische Bildvorgaben ausschließlich für die Funktion des Elements."""
    if is_block_arrow(element):
        return {str(state): f"blockpfeil_{state}.png" for state in range(3)}
    return dict(_DEFAULT_IMAGES.get(element.get("type", "static"), {}))


def is_block_arrow(element):
    """Ein Pfeil ist eine Darstellung der bestehenden Blockfeldfunktion."""
    return element.get("type") in {"block_start", "block_end"} and element.get("block_display") == "arrow"


def _records(document, field):
    records = document.get(field, [])
    return [record for record in records if isinstance(record, dict)] if isinstance(records, list) else []


def _text(value):
    return str(value).strip() if value is not None else ""


def _legacy_images(element):
    """Materialisiert bisher implizite Layoutvorgaben als Anlagendaten.

    Diese Kompatibilitätsregeln bestimmen keinerlei betriebliche Funktion.
    Benutzerdefinierte Bilder haben weiterhin Vorrang.
    """
    typ = element.get("type")
    element_id = _text(element.get("id")).lower()
    label = _text(element.get("label")).lower()
    routes = element.get("route", "")
    if not isinstance(routes, (list, tuple)):
        routes = _text(routes).replace(";", ",").split(",")
    route_ids = {_text(route).upper() for route in routes}
    images = {}
    if typ == "target":
        if "A80" in route_ids or "80" in element_id or "80" in label:
            images = {"static": "ziel_gleis_80.png"}
        elif "A79" in route_ids or "79" in element_id or "79" in label:
            images = {"static": "ziel_gleis_79.png"}
    elif typ == "static":
        if "gea" in element_id:
            images = {"static": "gleisabschluss.png"}
        elif "schild2" in element_id:
            images = {"static": "schild_2.png"}
        elif "schild" in element_id:
            images = {"static": "schild_1.png"}
        elif "gur" in element_id or "f_sig" in element_id:
            images = {"static": "gleis_diagonal_frei.png"}
    elif typ == "approval_indicator" and "A79" in _text(element.get("state_key")):
        images = _lamp_images("zustimmung_a79_aus.png", "zustimmung_a79_an.png")
    if images and not element.get("image"):
        current = element.get("images")
        if current is None or isinstance(current, dict):
            element["images"] = {**images, **(current or {})}


_INDICATOR_TYPES = frozenset({
    "indicator", "rbm", "route_indicator", "approval_indicator",
    "switch_running_indicator", "switch_lock_indicator", "strwsp", "blinker",
})
_BLOCK_INDICATORS = {"rbm_state": "rbm", "strwsp_state": "strwsp"}


def normalize_element_types(document):
    """Vereinheitlicht nachweisbare Funktionsduplikate in-place, idempotent.

    Aufruf nur auf einer bereits kopierten Konfiguration. Unbekannte Typen,
    mehrdeutige Blockzuordnungen und frei benannte Zustände bleiben erhalten;
    der Dokumentvalidator kann sie melden, ohne dass hier geraten wird.
    """
    elements = _records(document, "elements")
    routes = _records(document, "routes")
    blocks = [block for block in _records(document, "blocks") if _text(block.get("id"))]
    block_keys = {}
    block_elements = {}
    for block in blocks:
        block_id = _text(block["id"])
        for field, typ in _BLOCK_INDICATORS.items():
            key = block_state_key(block, block_id, field)
            block_keys.setdefault(key, set()).add((typ, block_id))
            element_id = _text(block.get("rbm_element" if typ == "rbm" else "strwsp_element"))
            if element_id:
                block_elements.setdefault(element_id, set()).add((typ, block_id))
    fm_keys = {_text(route.get("fm_state")) for route in routes} - {""}
    approval_keys = {_text(route.get("approval_state")) for route in routes} - {""}
    blocks_by_id = {_text(block["id"]): block for block in blocks}

    for element in elements:
        _legacy_images(element)
        typ = element.get("type")
        # Frühere Anlagen konnten die technische Weichen-ID implizit aus
        # switch_<ID> ableiten. Im Betrieb gelten nur noch explizite IDs.
        if typ == "switch" and not element.get("switch_id"):
            old_id = _text(element.get("id"))
            if old_id.startswith("switch_") and old_id[7:]:
                element["switch_id"] = old_id[7:]
        if typ not in _INDICATOR_TYPES:
            continue
        key = _text(element.get("state_key"))
        explicit = block_elements.get(_text(element.get("id")), set())
        matches = explicit or block_keys.get(key, set())
        block_id = _text(element.get("block_id"))
        if len(matches) > 1 and block_id:
            matches = {match for match in matches if match[1] == block_id}
        if len(matches) == 1:
            typ, block_id = next(iter(matches))
            element["type"] = typ
            element["block_id"] = block_id
            field = "rbm_state" if typ == "rbm" else "strwsp_state"
            element["state_key"] = block_state_key(blocks_by_id[block_id], block_id, field)
            continue
        # Zwei widersprüchliche explizite Zuordnungen werden nicht durch
        # eine schwächere Präfixregel scheinbar repariert.
        if matches:
            continue

        if key in fm_keys or (key.startswith("fm:") and key[3:]):
            element["type"] = "route_indicator"
        elif key in approval_keys or (key.startswith("approval:") and key[9:]):
            element["type"] = "approval_indicator"
        elif key == "blinker":
            element["type"] = "blinker"
        elif key == "rbm" or (key.startswith("block:") and key.endswith(":rbm")):
            element["type"] = "rbm"
            if key.startswith("block:") and key[6:-4]:
                element.setdefault("block_id", key[6:-4])
        elif key.startswith("block:") and key.endswith(":strwsp"):
            element["type"] = "strwsp"
            if key[6:-7]:
                element.setdefault("block_id", key[6:-7])
        elif typ == "indicator" and key.startswith("running:") and key[8:]:
            element["type"] = "switch_running_indicator"
            element.setdefault("switch_id", key[8:])
        elif typ == "indicator" and key.startswith("lock:") and key[5:]:
            element["type"] = "switch_lock_indicator"
            element.setdefault("switch_id", key[5:])

        # Der historische globale RBM ist bei genau einem Block eindeutig.
        # Bei mehreren Blöcken bleibt er ohne Zuordnung (kein Primärblock-
        # Raten); der Konfigurator muss die gewünschte Strecke festlegen.
        if element.get("type") == "rbm":
            block_id = _text(element.get("block_id"))
            if not block_id and len(blocks) == 1 and key in {"", "rbm"}:
                block_id = _text(blocks[0]["id"])
                element["block_id"] = block_id
            if block_id in blocks_by_id:
                element["state_key"] = block_state_key(blocks_by_id[block_id], block_id, "rbm_state")
    # Auch eben migrierte Zustimmungsmelder erhalten ihre Altbilder sofort,
    # damit ein zweites Normalisieren keine weiteren Änderungen erzeugt.
    for element in elements:
        _legacy_images(element)
    return document


__all__ = [
    "ElementType", "ELEMENT_CATALOG", "ELEMENT_TYPES",
    "default_images_for_element", "normalize_element_types", "is_block_arrow",
]
