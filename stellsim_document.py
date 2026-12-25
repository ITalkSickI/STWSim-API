"""GUI-unabhängiges Dateimodell für alle Stellwerke.

Editor, Simulator und künftige Server verwenden dieselben JSON/XML-Dateien,
Defaults und Normalisierungen. Bestehende Felder und zusätzliche Konfiguration
bleiben erhalten; hier wird keine stellwerksspezifische Betriebslogik ergänzt.
"""

import ast
import copy
import json
import math
import os
import re
import xml.etree.ElementTree as ET

from stellsim_blocks import normalize_block
from stellsim_elements import is_block_arrow, normalize_element_types
from stellsim_frame import DEFAULT_FRAME, normalize_frame
from stellsim_portals import normalize_portals


FORMAT_NAME = "stellsim-stellwerk"
DEFAULT_ASSETS_PATH = "Tischfelder"
BOOL_WORDS = {"true": True, "false": False}

# Physische Längen bleiben bewusst vom Zeichenraster getrennt: Ein Feld kann
# auf dem Tisch gleich groß dargestellt werden und trotzdem eine andere
# Gleislänge repräsentieren.  Diese Werte sind die dokumentweiten Defaults für
# neue Anlagen bzw. Felder ohne eigene Längenangabe.
DEFAULT_SECTION_LENGTH_M = 100.0
DEFAULT_TRAIN_LENGTH_M = 160.0
LENGTH_ELEMENT_TYPES = frozenset({"track", "diag_track", "switch", "signal"})

ASSET_ALIASES = {
    "Allgemeiner Aufbau.png": "uebersicht_aufbau.png",
    "blinker_0.png": "blinker_aus.png",
    "blinker_1.png": "blinker_an.png",
    "erl-test.png": "erlaubnis_test.png",
    "erl.png": "erlaubnis.png",
    "fmA_0.png": "festlegemelder_aus.png",
    "fmA_1.png": "festlegemelder_an.png",
    "gea.png": "gleisabschluss.png",
    "gla.png": "gleis.png",
    "gla_1.png": "gleis_frei.png",
    "gla_2.png": "gleis_fahrstrasse.png",
    "gla_3.png": "gleis_belegt.png",
    "gur.png": "gleis_diagonal_frei.png",
    "gur_2.png": "gleis_diagonal_fahrstrasse.png",
    "gur_3.png": "gleis_diagonal_belegt.png",
    "hvbl.png": "hilfsvorblock.png",
    "lw358_0.png": "weichenlaufmelder_aus.png",
    "lw358_1.png": "weichenlaufmelder_an.png",
    "rbm_0.png": "rueckblockmelder_aus.png",
    "rbm_1.png": "rueckblockmelder_an.png",
    "rückblock_0.png": "Endfeld.png",
    "rückblock_1.png": "Endfeld_mit_Erlaubnis_beim_Nachbar.png",
    "rückblock_2.png": "Endfeld_Geblockt.png",
    "rueckblock_0.png": "Endfeld.png",
    "rueckblock_1.png": "Endfeld_mit_Erlaubnis_beim_Nachbar.png",
    "rueckblock_2.png": "Endfeld_Geblockt.png",
    "rangier_signal_an.png": "rangiersignal_an.png",
    "rangier_signal_aus.png": "rangiersignal_aus.png",
    "rangiersignal_1.png": "rangiersignal_an.png",
    "rangiersignal_0.png": "rangiersignal_aus.png",
    "schild1.png": "schild_1.png",
    "schild2.png": "schild_2.png",
    "sh.png": "sh_taste.png",
    "siga_0.png": "signal_a_halt.png",
    "siga_00.png": "signal_a_halt_alt.png",
    "siga_01.png": "signal_a_fahrt.png",
    "siga_02.png": "signal_a_ersatz.png",
    "siga_03.png": "signal_a_aus.png",
    "strwsp_0.png": "streckenwiederholungssperre_aus.png",
    "strwsp_1.png": "streckenwiederholungssperre_an.png",
    "va0.png": "vorsignal_halt_erwarten.png",
    "va1.png": "vorsignal_fahrt_erwarten.png",
    "va2.png": "vorsignal_aus.png",
    "vorblock_0.png": "Anfangsfeld.png",
    "vorblock_1.png": "Anfangsfeld_mit_Erlaubnis.png",
    "vorblock_2.png": "Anfangsfeld_vorgeblockt.png",
    "vorblock_ohne_erlaubnis.png": "Anfangsfeld.png",
    "vorblock_mit_erlaubnis.png": "Anfangsfeld_mit_Erlaubnis.png",
    "vorblock_vorgeblockt.png": "Anfangsfeld_vorgeblockt.png",
    "w358_0.png": "weiche_laeuft.png",
    "w358_1.png": "weiche_rechts.png",
    "w358_2.png": "weiche_links.png",
    "w358_3.png": "weiche_rechts_belegt.png",
    "w358_4.png": "weiche_links_belegt.png",
    "wg.png": "weichengruppentaste.png",
    "zaa79_0.png": "zustimmung_a79_aus.png",
    "zaa79_1.png": "zustimmung_a79_an.png",
    "zaa80_0.png": "zustimmung_a80_aus.png",
    "zaa80_1.png": "zustimmung_a80_an.png",
    "ziel79.png": "ziel_gleis_79.png",
    "ziel80.png": "ziel_gleis_80.png",
}


def make_state_value(value):
    if isinstance(value, (bool, int, float)):
        return value
    if value is None:
        return None

    text = str(value).strip()
    lower = text.lower()
    if lower in BOOL_WORDS:
        return BOOL_WORDS[lower]
    if lower in {"none", "null"}:
        return None
    try:
        return int(text)
    except ValueError:
        return text


def state_to_xml_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    return str(value)


def parse_positive_length_m(value, field_name="Länge"):
    """Liest eine endliche, positive Meterangabe einheitlich ein.

    JSON/XML und Formulare validieren dieselben Dokumentwerte bereits vor
    einem Laufzeit-Reset, auch ohne einen gestarteten Editor.
    """

    if isinstance(value, bool):
        raise ValueError(f"{field_name} muss eine positive Meterzahl sein.")
    try:
        length = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} muss eine positive Meterzahl sein.") from exc
    if not math.isfinite(length) or length <= 0:
        raise ValueError(f"{field_name} muss eine endliche positive Meterzahl sein.")
    return length


def format_length_m(value):
    """Kompakte, aber verlustfreie Textdarstellung einer Meterzahl."""

    try:
        length = float(value)
    except (TypeError, ValueError):
        return ""
    return format(length, ".12g")


def element_length_value(element):
    """Kanonischer Feldwert mit rückwärtskompatiblem ``lengthMeters``-Alias."""

    if not isinstance(element, dict):
        return None
    if element.get("length_m") not in (None, ""):
        return element["length_m"]
    return element.get("lengthMeters")


def clean_dict(data):
    return {key: value for key, value in data.items() if value not in ("", None)}


def merge_preserving_extra_fields(existing, edited, editable_keys):
    merged = dict(existing)
    for key in editable_keys:
        merged.pop(key, None)
    merged.update(edited)
    return merged


def xml_attr_value(value):
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False)
    return str(value)


def parse_xml_attr_value(value):
    text = str(value).strip()
    if not text or text[0] not in "[{":
        return value
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            return ast.literal_eval(text)
        except (SyntaxError, ValueError):
            return value


def parse_images_text(text):
    text = text.strip()
    if not text:
        return None
    if text.startswith("{"):
        return json.loads(text)

    images = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError("Bilder bitte als 0=datei.png,1=datei.png oder JSON eintragen.")
        key, value = part.split("=", 1)
        images[key.strip()] = value.strip()
    return images


def images_to_text(images):
    if not images:
        return ""
    return ",".join(f"{key}={value}" for key, value in images.items())


def normalize_document(doc):
    from stellsim_timing import remove_obsolete_route_times
    doc = copy.deepcopy(doc)
    if "database" in doc:
        link = doc["database"]
        if not isinstance(link, dict):
            raise ValueError("database muss ein Objekt mit project_id sein")
        identifier = link.get("project_id", "")
        if not isinstance(identifier, str) or (identifier and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", identifier)):
            raise ValueError("Ungültige Datenbank-Projekt-ID")
    remove_obsolete_route_times(doc)
    doc.setdefault("format", FORMAT_NAME)
    doc.setdefault("version", 1)
    doc.setdefault("name", "Neues Stellwerk")
    doc.setdefault("assets_path", DEFAULT_ASSETS_PATH)
    doc.setdefault("grid", {})
    doc["grid"].setdefault("rows", 10)
    doc["grid"].setdefault("cols", 15)
    doc["grid"].setdefault("cell_size", 100)
    doc["grid"].setdefault("small_cell", 20)
    doc["default_section_length_m"] = parse_positive_length_m(
        doc.get("default_section_length_m", DEFAULT_SECTION_LENGTH_M),
        "Normallänge je Gleisfeld",
    )
    # Alte Anlagen haben nur ``train_length_sections``.  Dessen Fall-back
    # bleibt absichtlich erhalten; wir ergänzen hier keinen Meterwert, damit
    # der Editor den bisherigen Wert als Meteräquivalent anbieten kann.
    if doc.get("default_train_length_m") not in (None, ""):
        doc["default_train_length_m"] = parse_positive_length_m(
            doc["default_train_length_m"], "Standard-Zuglänge"
        )
    doc["frame"] = normalize_frame(doc.get("frame"))
    doc.setdefault("serial", {})
    doc["serial"].setdefault("enabled", False)
    doc["serial"].setdefault("port", "COM3")
    doc["serial"].setdefault("baud", 9600)
    doc.setdefault("switch_delay_ms", 10000)
    doc.setdefault("initial_state", {})
    doc.setdefault("elements", [])
    doc.setdefault("routes", [])
    doc.setdefault("blocks", [])
    doc.setdefault("portals", [])
    normalize_element_types(doc)
    normalize_portals(doc)

    for circuit in doc.get("axle_counter_circuits", []):
        if not isinstance(circuit, dict):
            continue
        raw_length = element_length_value(circuit)
        if raw_length not in (None, ""):
            circuit["length_m"] = parse_positive_length_m(raw_length, "Achszählkreis-Länge")
        # Fehlender Modus bleibt für Bestandsdateien absichtlich fehlend:
        # LengthModel liest ihn kompatibel als auto bzw. bei vorhandener
        # Kreis-Länge als manual. Der Editor materialisiert ihn erst, wenn
        # der Anwender die Längensteuerung tatsächlich ändert.
        if circuit.get("length_mode") not in (None, ""):
            mode = str(circuit["length_mode"]).strip().lower()
            if mode not in {"auto", "manual"}:
                raise ValueError("Achszählkreis-Längenmodus muss auto oder manual sein.")
            circuit["length_mode"] = mode

    for route in doc["routes"]:
        if not isinstance(route, dict):
            continue
        if not route.get("releaseAxleCounterId") and route.get("release_axle_counter_id"):
            route["releaseAxleCounterId"] = str(route["release_axle_counter_id"])
        route.pop("release_axle_counter_id", None)
        # Dieser Wert ist eine Belegt-Flanke der laufenden Simulation und darf
        # nach einem Neustart nicht aus der Anlagendatei übernommen werden.
        route.pop("releaseAxleCounterWasOccupied", None)
        if "signal_go" in route:
            try:
                route["signal_go"] = int(route["signal_go"])
            except (TypeError, ValueError):
                pass

    for block in doc["blocks"]:
        if not isinstance(block, dict):
            continue
        normalize_block(block, parse_id_list)
        directions = block.get("directions", [])
        if isinstance(directions, str):
            directions = parse_xml_attr_value(directions)
        if isinstance(directions, dict):
            directions = [directions]
        if isinstance(directions, list):
            block["directions"] = [
                {key: value for key, value in direction.items() if value not in (None, "")}
                for direction in directions
                if isinstance(direction, dict)
            ]

    for element in doc["elements"]:
        element.setdefault("layer", "cell")
        element.setdefault("label", element.get("id", element.get("type", "")))
        element["row"] = int(element.get("row", 0))
        element["col"] = int(element.get("col", 0))
        if "mirror" in element:
            element["mirror"] = bool(make_state_value(element["mirror"]))
        if "flankenschutz" in element:
            element["flankenschutz"] = bool(make_state_value(element["flankenschutz"]))
        if "route_start" in element:
            element["route_start"] = bool(make_state_value(element["route_start"]))
        if "text_size" in element:
            element["text_size"] = int(element["text_size"])
        raw_length = element_length_value(element)
        if raw_length not in (None, "") and element.get("type") in LENGTH_ELEMENT_TYPES:
            element["length_m"] = parse_positive_length_m(
                raw_length,
                f"Länge des Tischfelds {element.get('id') or '<ohne ID>'}",
            )
        for key in ("connections", "route_targets", "route_sources", "permission_targets"):
            if key in element:
                element[key] = parse_id_list(element[key])
        if "switch_paths" in element and isinstance(element["switch_paths"], str):
            element["switch_paths"] = parse_xml_attr_value(element["switch_paths"])
        if is_block_arrow(element):
            # Pixelmitte gehört diesem Pfeil, nicht dem Feld am Rasterplatz.
            # Fehlende Werte dürfen deshalb nicht aus row/col rekonstruiert werden.
            for key in ("x", "y"):
                try:
                    value = float(element[key])
                except (KeyError, ValueError, TypeError):
                    raise ValueError(f"Blockpfeil {element.get('id', '')}: gültige Pixelposition {key.upper()} erforderlich.") from None
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f"Blockpfeil {element.get('id', '')}: Pixelposition {key.upper()} muss endlich und nicht negativ sein.")
        for key in ("x", "y"):
            if key in element and element[key] != "":
                value = float(element[key])
                element[key] = int(value) if value.is_integer() else value

    from stellsim_station_tracks import StationTrackRegistry
    StationTrackRegistry(doc)
    return doc


def parse_id_list(value):
    """Liest eine Liste von Element-IDs aus JSON, Listen oder Kommatext."""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                pass
        if isinstance(value, str):
            return [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]
    if isinstance(value, dict):
        result = []
        for item in value.values():
            result.extend(parse_id_list(item))
        return result
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()]


def default_document():
    return normalize_document(
        {
            "format": FORMAT_NAME,
            "version": 1,
            "name": "Neues Stellwerk",
            "assets_path": DEFAULT_ASSETS_PATH,
            "grid": {"rows": 10, "cols": 15, "cell_size": 100, "small_cell": 20},
            "default_section_length_m": DEFAULT_SECTION_LENGTH_M,
            "default_train_length_m": DEFAULT_TRAIN_LENGTH_M,
            "frame": dict(DEFAULT_FRAME),
            "serial": {"enabled": False, "port": "COM3", "baud": 9600},
            "switch_delay_ms": 10000,
            "initial_state": {
                "Erl": False,
                "Zug_im_Block": False,
                "Endfeld_erwartet": False,
                "Vorblock": False,
                "StrWsp": False,
                "blinker": False,
                "rbm": False,
            },
            "elements": [],
            "routes": [],
            "blocks": [],
            "portals": [],
        }
    )


def load_document(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xml":
        return load_xml(path)
    with open(path, "r", encoding="utf-8") as handle:
        return normalize_document(json.load(handle))


def save_document(path, doc):
    doc = normalize_document(doc)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xml":
        save_xml(path, doc)
        return
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def load_xml(path):
    tree = ET.parse(path)
    root = tree.getroot()

    doc = {
        "format": root.attrib.get("format", FORMAT_NAME),
        "version": int(root.attrib.get("version", "1")),
        "name": root.attrib.get("name", "XML Stellwerk"),
        "assets_path": root.attrib.get("assets_path", DEFAULT_ASSETS_PATH),
        "grid": {},
        "frame": {},
        "serial": {},
        "initial_state": {},
        "elements": [],
        "routes": [],
        "blocks": [],
        "portals": [],
        "switch_delay_ms": int(root.attrib.get("switch_delay_ms", "10000")),
    }
    if root.attrib.get("train_step_ms") not in (None, ""):
        doc["train_step_ms"] = int(root.attrib["train_step_ms"])
    if root.attrib.get("train_length_sections") not in (None, ""):
        doc["train_length_sections"] = int(root.attrib["train_length_sections"])
    if root.attrib.get("default_section_length_m") not in (None, ""):
        doc["default_section_length_m"] = float(root.attrib["default_section_length_m"])
    if root.attrib.get("default_train_length_m") not in (None, ""):
        doc["default_train_length_m"] = float(root.attrib["default_train_length_m"])
    if root.attrib.get("simulation_start_time") not in (None, ""):
        # Die Betriebsuhr ist eine Textzeit (z. B. ``05:30:00``), keine
        # Sekundenanzahl. Sie wird absichtlich nicht in eine Zahl umgewandelt.
        doc["simulation_start_time"] = root.attrib["simulation_start_time"]
    if root.attrib.get("timing"):
        doc["timing"] = json.loads(root.attrib["timing"])
    if root.attrib.get("default_speed_kmh"):
        doc["default_speed_kmh"] = float(root.attrib["default_speed_kmh"])
    if root.attrib.get("timing_random_seed"):
        doc["timing_random_seed"] = json.loads(root.attrib["timing_random_seed"])

    grid = root.find("grid")
    if grid is not None:
        doc["grid"] = {
            "rows": int(grid.attrib.get("rows", "10")),
            "cols": int(grid.attrib.get("cols", "15")),
            "cell_size": int(grid.attrib.get("cell_size", "100")),
            "small_cell": int(grid.attrib.get("small_cell", "20")),
        }

    frame = root.find("frame")
    if frame is not None:
        doc["frame"] = dict(frame.attrib)

    serial_node = root.find("serial")
    if serial_node is not None:
        doc["serial"] = {
            "enabled": make_state_value(serial_node.attrib.get("enabled", "false")),
            "port": serial_node.attrib.get("port", "COM3"),
            "baud": int(serial_node.attrib.get("baud", "9600")),
        }

    state = root.find("initial_state")
    if state is not None:
        for item in state.findall("state"):
            key = item.attrib.get("key")
            if key:
                doc["initial_state"][key] = make_state_value(item.attrib.get("value", ""))

    timetable_node = root.find("timetable")
    if timetable_node is not None:
        # Metadaten wie ``start_time`` bleiben als Attribute lesbar. Die
        # Einträge selbst liegen verlustfrei als JSON pro Knoten vor, weil ein
        # Fahrplaneintrag verschachtelte Halte und numerische Werte enthalten
        # kann. Der Attribute-Fallback liest frühe, handgeschriebene XML-Dateien
        # ebenfalls ein.
        timetable = {
            key: parse_xml_attr_value(value)
            for key, value in timetable_node.attrib.items()
        }
        entries = []
        for entry_node in timetable_node.findall("entry"):
            encoded = entry_node.attrib.get("data")
            decoded = parse_xml_attr_value(encoded) if encoded is not None else None
            if isinstance(decoded, dict):
                entries.append(decoded)
            else:
                entries.append(
                    {
                        key: parse_xml_attr_value(value)
                        for key, value in entry_node.attrib.items()
                        if key != "data"
                    }
                )
        timetable["entries"] = entries
        doc["timetable"] = timetable

    blocks = root.find("blocks")
    if blocks is not None:
        for item in blocks.findall("block"):
            doc["blocks"].append({key: parse_xml_attr_value(value) for key, value in item.attrib.items()})

    portals = root.find("portals")
    if portals is not None:
        for item in portals.findall("portal"):
            doc["portals"].append({key: parse_xml_attr_value(value) for key, value in item.attrib.items()})

    station_tracks = root.find("station_tracks")
    if station_tracks is not None:
        doc["station_tracks"] = [
            {key: parse_xml_attr_value(value) for key, value in item.attrib.items()}
            for item in station_tracks.findall("track")]

    database = root.find("database")
    if database is not None:
        doc["database"] = {"project_id": database.get("project_id", "")}

    circuits = root.find("axle_counter_circuits")
    if circuits is not None:
        doc["axle_counter_circuits"] = []
        for item in circuits.findall("circuit"):
            circuit = {key: parse_xml_attr_value(value) for key, value in item.attrib.items()}
            if "initial_occupied" in circuit:
                circuit["initial_occupied"] = make_state_value(circuit["initial_occupied"])
            for key in ("length_m", "lengthMeters"):
                if circuit.get(key) not in (None, ""):
                    circuit[key] = float(circuit[key])
            doc["axle_counter_circuits"].append(circuit)

    elements = root.find("elements")
    if elements is not None:
        for item in elements.findall("element"):
            element = dict(item.attrib)
            if "images" in element:
                element["images"] = json.loads(element["images"])
            for key in ("connections", "route_targets", "route_sources", "permission_targets", "switch_paths"):
                if key in element:
                    element[key] = parse_xml_attr_value(element[key])
            if "row" in element:
                element["row"] = int(element["row"])
            if "col" in element:
                element["col"] = int(element["col"])
            for key in ("length_m", "lengthMeters"):
                if element.get(key) not in (None, ""):
                    element[key] = float(element[key])
            doc["elements"].append(element)

    routes = root.find("routes")
    if routes is not None:
        for route_node in routes.findall("route"):
            route = {key: parse_xml_attr_value(value) for key, value in route_node.attrib.items()}
            route["switches"] = {}
            route["locks"] = []
            for switch in route_node.findall("switch"):
                switch_id = switch.attrib.get("id")
                if switch_id:
                    route["switches"][switch_id] = int(switch.attrib.get("position", "1"))
            for lock in route_node.findall("lock"):
                switch_id = lock.attrib.get("switch")
                if switch_id:
                    route["locks"].append(switch_id)
            doc["routes"].append(route)

    return normalize_document(doc)


def save_xml(path, doc):
    doc = normalize_document(doc)
    root = ET.Element(
        "stellwerk",
        {
            "format": doc.get("format", FORMAT_NAME),
            "version": str(doc.get("version", 1)),
            "name": doc.get("name", "Stellwerk"),
            "assets_path": doc.get("assets_path", DEFAULT_ASSETS_PATH),
            "switch_delay_ms": str(doc.get("switch_delay_ms", 10000)),
        },
    )
    if doc.get("train_step_ms") not in (None, ""):
        root.set("train_step_ms", str(doc["train_step_ms"]))
    if doc.get("train_length_sections") not in (None, ""):
        root.set("train_length_sections", str(doc["train_length_sections"]))
    if doc.get("default_section_length_m") not in (None, ""):
        root.set("default_section_length_m", str(doc["default_section_length_m"]))
    if doc.get("default_train_length_m") not in (None, ""):
        root.set("default_train_length_m", str(doc["default_train_length_m"]))
    if doc.get("simulation_start_time") not in (None, ""):
        root.set("simulation_start_time", str(doc["simulation_start_time"]))
    if "timing" in doc:
        root.set("timing", json.dumps(doc["timing"], ensure_ascii=False))
    if "default_speed_kmh" in doc:
        root.set("default_speed_kmh", str(doc["default_speed_kmh"]))
    if "timing_random_seed" in doc:
        root.set("timing_random_seed", json.dumps(doc["timing_random_seed"]))

    grid = doc["grid"]
    ET.SubElement(
        root,
        "grid",
        {
            "rows": str(grid.get("rows", 10)),
            "cols": str(grid.get("cols", 15)),
            "cell_size": str(grid.get("cell_size", 100)),
            "small_cell": str(grid.get("small_cell", 20)),
        },
    )

    frame = doc["frame"]
    ET.SubElement(
        root,
        "frame",
        {
            "enabled": state_to_xml_text(frame.get("enabled", False)),
            "thickness": str(frame.get("thickness", DEFAULT_FRAME["thickness"])),
            "padding": str(frame.get("padding", DEFAULT_FRAME["padding"])),
            "color": frame.get("color", DEFAULT_FRAME["color"]),
            "inner_color": frame.get("inner_color", DEFAULT_FRAME["inner_color"]),
        },
    )

    serial_cfg = doc.get("serial", {})
    ET.SubElement(
        root,
        "serial",
        {
            "enabled": state_to_xml_text(serial_cfg.get("enabled", False)),
            "port": serial_cfg.get("port", "COM3"),
            "baud": str(serial_cfg.get("baud", 9600)),
        },
    )

    state = ET.SubElement(root, "initial_state")
    for key, value in sorted(doc.get("initial_state", {}).items()):
        ET.SubElement(state, "state", {"key": key, "value": state_to_xml_text(value)})

    timetable = doc.get("timetable")
    if isinstance(timetable, dict):
        timetable_attrs = {
            key: xml_attr_value(value)
            for key, value in timetable.items()
            if key != "entries" and value not in ("", None)
        }
        timetable_node = ET.SubElement(root, "timetable", timetable_attrs)
        entries = timetable.get("entries", [])
        if isinstance(entries, (list, tuple)):
            for entry in entries:
                if isinstance(entry, dict):
                    # ``xml_attr_value`` erzeugt bei Dictionaries JSON. Damit
                    # bleiben auch Floatwerte und die Halteliste beim XML-
                    # Roundtrip exakt erhalten.
                    ET.SubElement(timetable_node, "entry", {"data": xml_attr_value(entry)})

    blocks = ET.SubElement(root, "blocks")
    for block in doc.get("blocks", []):
        attrs = {key: xml_attr_value(value) for key, value in block.items() if value not in ("", None)}
        ET.SubElement(blocks, "block", attrs)

    portals = ET.SubElement(root, "portals")
    for portal in doc.get("portals", []):
        attrs = {key: xml_attr_value(value) for key, value in portal.items() if value not in ("", None)}
        ET.SubElement(portals, "portal", attrs)

    if "station_tracks" in doc:
        station_tracks = ET.SubElement(root, "station_tracks")
        for track in doc["station_tracks"]:
            ET.SubElement(station_tracks, "track", {
                key: xml_attr_value(value) for key, value in track.items()})

    if doc.get("database"):
        ET.SubElement(root, "database", {"project_id": doc["database"].get("project_id", "")})

    if "axle_counter_circuits" in doc:
        circuits = ET.SubElement(root, "axle_counter_circuits")
        for circuit in doc["axle_counter_circuits"]:
            attrs = {key: xml_attr_value(value) for key, value in circuit.items() if value not in ("", None)}
            ET.SubElement(circuits, "circuit", attrs)

    elements = ET.SubElement(root, "elements")
    for element in doc.get("elements", []):
        attrs = {}
        for key, value in element.items():
            if value in ("", None):
                continue
            if key in {"images", "connections", "route_targets", "route_sources", "permission_targets", "switch_paths"}:
                attrs[key] = json.dumps(value, ensure_ascii=False)
            else:
                attrs[key] = str(value)
        # Leer bedeutet bewusst ohne Beschriftung; fehlend bedeutet dagegen
        # „Beschriftung aus ID ableiten“.
        if element.get("label") == "":
            attrs["label"] = ""
        ET.SubElement(elements, "element", attrs)

    routes = ET.SubElement(root, "routes")
    for route in doc.get("routes", []):
        route_attrs = {
            key: xml_attr_value(value)
            for key, value in route.items()
            if key not in {"switches", "locks"} and value not in ("", None)
        }
        route_node = ET.SubElement(routes, "route", route_attrs)
        for switch_id, position in route.get("switches", {}).items():
            ET.SubElement(route_node, "switch", {"id": str(switch_id), "position": str(position)})
        for switch_id in route.get("locks", []):
            ET.SubElement(route_node, "lock", {"switch": str(switch_id)})

    ET.indent(root)
    tree = ET.ElementTree(root)
    tree.write(path, encoding="utf-8", xml_declaration=True)


__all__ = [
    "ASSET_ALIASES",
    "BOOL_WORDS",
    "DEFAULT_ASSETS_PATH",
    "DEFAULT_SECTION_LENGTH_M",
    "DEFAULT_TRAIN_LENGTH_M",
    "FORMAT_NAME",
    "LENGTH_ELEMENT_TYPES",
    "make_state_value",
    "state_to_xml_text",
    "parse_positive_length_m",
    "format_length_m",
    "element_length_value",
    "clean_dict",
    "merge_preserving_extra_fields",
    "xml_attr_value",
    "parse_xml_attr_value",
    "parse_images_text",
    "images_to_text",
    "normalize_document",
    "parse_id_list",
    "default_document",
    "load_document",
    "save_document",
    "load_xml",
    "save_xml"
]
