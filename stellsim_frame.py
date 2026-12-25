"""Gemeinsame Konfiguration fuer die sichtbare Stellwerk-Umrahmung.

Die Umrahmung ist reine Darstellung. Raster- und Elementkoordinaten bleiben
im Dokument unveraendert; die Ansichten legen beim Zeichnen nur einen
skalierbaren Rand um den nutzbaren Rasterbereich.
"""

import re


DEFAULT_FRAME = {
    "enabled": False,
    "thickness": 12,
    "padding": 18,
    "color": "#6A421E",
    "inner_color": "#25211F",
}

_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?")


def _non_negative_int(value, default):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _color(value, default):
    """Liefert eine von Tk sicher darstellbare Hex-Farbe.

    Nur Hex-Farben werden gespeichert, damit eine fehlerhafte externe Datei
    den Canvas nicht mit einer Tcl-Farbfehlermeldung abbrechen kann.
    """

    value = str(value or "").strip()
    return value if is_hex_color(value) else default


def is_hex_color(value):
    """Prueft eine dreistellige oder sechsstellige CSS-/Tk-Hex-Farbe."""

    return bool(_HEX_COLOR.fullmatch(str(value or "").strip()))


def normalize_frame(config):
    """Normalisiert eine optionale Dokument-Umrahmung ohne Seiteneffekte."""

    config = config if isinstance(config, dict) else {}
    enabled = config.get("enabled", DEFAULT_FRAME["enabled"])
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() in {"1", "true", "yes", "ja", "on"}
    return {
        "enabled": bool(enabled),
        "thickness": _non_negative_int(config.get("thickness"), DEFAULT_FRAME["thickness"]),
        "padding": _non_negative_int(config.get("padding"), DEFAULT_FRAME["padding"]),
        "color": _color(config.get("color"), DEFAULT_FRAME["color"]),
        "inner_color": _color(config.get("inner_color"), DEFAULT_FRAME["inner_color"]),
    }
