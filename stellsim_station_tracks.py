"""Bahnhofsgleise: mehrere Tischfelder, eine betriebliche/DB-Gleisidentität.

Keine zusätzliche Belegtmeldung oder exklusive Reservierung: Die vorhandene
Fahrweg- und Achszähllogik bleibt zuständig. Halte prüfen den realen Meterweg.
"""
from copy import deepcopy

from stellsim_occupancy import OCCUPANCY_ELEMENT_TYPES


TRACK_TYPES = {"HAUPTGLEIS": "Hauptgleis", "ABSTELLGLEIS": "Nebengleis / Abstellgleis"}


class StationTrackRegistry:
    def __init__(self, document):
        self.tracks = {}
        self.by_database_key = {}
        definitions = document.get("station_tracks", [])
        if not isinstance(definitions, list):
            raise ValueError("Bahnhofsgleise müssen eine Liste sein")
        elements = {}
        for element in document.get("elements", []):
            elements.setdefault(element.get("id"), []).append(element)
        membership = {}
        for raw in definitions:
            if not isinstance(raw, dict):
                raise ValueError("Bahnhofsgleis muss ein Objekt sein")
            track = deepcopy(raw)
            for key in ("id", "station", "number", "type"):
                if not isinstance(track.get(key), str) or not track[key].strip():
                    raise ValueError(f"Bahnhofsgleis: {key} fehlt")
                if track[key] != track[key].strip():
                    raise ValueError(f"Bahnhofsgleis: {key} enthält äußere Leerzeichen")
            tid = track["id"]
            if tid in self.tracks:
                raise ValueError(f"Doppelte Bahnhofsgleis-ID: {tid}")
            if track["type"] not in TRACK_TYPES:
                raise ValueError(f"Gleis {tid}: Typ muss HAUPTGLEIS oder ABSTELLGLEIS sein")
            key = (track["station"], track["number"])
            if key in self.by_database_key:
                raise ValueError(f"Doppelte Zuordnung für {key[0]}, Gleis {key[1]}")
            members = track.get("elements")
            if (not isinstance(members, list) or not members
                    or any(not isinstance(eid, str) or not eid for eid in members)):
                raise ValueError(f"Gleis {tid}: Tischfelder fehlen")
            if len(set(members)) != len(members):
                raise ValueError(f"Gleis {tid}: doppelte Tischfelder")
            for eid in members:
                candidates = elements.get(eid, [])
                if len(candidates) != 1 or candidates[0].get("type") not in OCCUPANCY_ELEMENT_TYPES:
                    raise ValueError(f"Gleis {tid}: {eid} ist kein eindeutiges befahrbares Tischfeld")
                if eid in membership:
                    raise ValueError(f"Tischfeld {eid} gehört bereits zu Gleis {membership[eid]}")
                membership[eid] = tid
            self.tracks[tid] = track
            self.by_database_key[key] = tid

    def get(self, track_id):
        try:
            return self.tracks[track_id]
        except (KeyError, TypeError):
            raise ValueError(f"Bahnhofsgleis {track_id!r} ist nicht projektiert") from None

    def database_track(self, station, number, catalog):
        tid = self.by_database_key.get((station, str(number)))
        if tid is None:
            raise ValueError(f"Tischfeld-Zuordnung fehlt: {station}, Gleis {number} (Bahnhofsgleis-Editor)")
        track = self.get(tid)
        rows = [row for row in catalog.get("gleise", [])
                if row["betriebsstelle"] == station and str(row["gleis"]) == str(number)]
        if len(rows) != 1:
            raise ValueError(f"Datenbankgleis nicht eindeutig vorhanden: {station}, {number}")
        if rows[0]["typ"] != track["type"]:
            raise ValueError(f"Gleis {number}: Haupt-/Nebengleis-Typ widerspricht der Datenbank")
        return track

    def require_train_inside(self, track_id, train):
        """Jeder Meter zwischen Zugschluss und Zugspitze muss zum Gleis gehören.

        Ein Treffer in occupied_ids reicht nicht: unbekannte Restlänge vor dem
        ersten Segment, Lücken und nur teilweise eingefahrene Züge zählen nicht.
        Überlagerte Rasterfelder werden nicht anhand ihrer Koordinaten addiert.
        """
        track = self.get(track_id)
        members = set(track["elements"])
        cursor = train.tail_m
        for eid, start, end in sorted(train.segments, key=lambda segment: segment[1]):
            if end <= cursor or start >= train.head_m:
                continue
            if start > cursor + 1e-7 or eid not in members:
                break
            cursor = max(cursor, min(end, train.head_m))
            if cursor >= train.head_m - 1e-7:
                return
        raise ValueError(f"Zug steht nicht vollständig in {track['station']}, Gleis {track['number']} ({track_id})")
