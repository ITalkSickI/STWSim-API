"""Serverseitiger Zugriff auf die vorhandene Datenbank stwsim_einfach.

Keine SQL-Dumps ausführen, keine Tabellen beim Programmstart ändern und keine
DB-Zugangsdaten an Desktop-Clients übertragen. Eine Verbindung pro Transaktion.
"""
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import hashlib
import json
import os
import re
import ssl


CATALOG_TABLES = ("betriebsstellen", "gleise", "zuege", "fahrplan", "verkehrsregeln")


class DatabaseUnavailable(RuntimeError):
    pass


class Conflict(ValueError):
    pass


def json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, timedelta):
        seconds = int(value.total_seconds())
        return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    raise TypeError("Nicht unterstützter Datenbankwert")


def revision(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     default=json_value).encode()).hexdigest()


def connect_from_environment():
    """TLS mit CA- UND Namensprüfung; ausdrücklich kein insecure-Schalter."""
    try:
        import pymysql
    except ImportError:
        raise DatabaseUnavailable("Serverabhängigkeit fehlt: pip install -r requirements-server.txt") from None
    password = os.environ.get("STWSIM_DB_PASSWORD")
    user = os.environ.get("STWSIM_DB_USER")
    if not password or not user:
        raise DatabaseUnavailable("STWSIM_DB_USER und STWSIM_DB_PASSWORD am Server setzen")
    try:
        context = ssl.create_default_context(cafile=os.environ.get("STWSIM_DB_CA") or None)
        return pymysql.connect(
            host=os.environ.get("STWSIM_DB_HOST", "localhost"),
            port=int(os.environ.get("STWSIM_DB_PORT", "3306")),
            database=os.environ.get("STWSIM_DB_NAME", "stwsim_einfach"),
            user=user, password=password, ssl=context, charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor, autocommit=False,
            connect_timeout=5, read_timeout=10, write_timeout=10, local_infile=False,
        )
    except Exception:
        # Treiberfehler können Benutzer, Host oder SQL enthalten. Kein Durchreichen.
        raise DatabaseUnavailable("Datenbankverbindung fehlgeschlagen: Zugang, CA-Zertifikat und Servername prüfen") from None


def project_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("Projekt-ID: 1–64 Buchstaben, Ziffern, Unterstriche oder Bindestriche")
    return value


class DatabaseRepository:
    parameter = "%s"
    lock_clause = " FOR UPDATE"

    def __init__(self, connect=connect_from_environment):
        self.connect = connect

    @contextmanager
    def transaction(self, *, write=False, snapshot=False):
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                if snapshot:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
                yield cursor
            connection.commit()
        except (ValueError, KeyError):
            connection.rollback()
            raise
        except Exception:
            connection.rollback()
            raise DatabaseUnavailable("Datenbankzugriff fehlgeschlagen; Schema, Berechtigungen und Verbindung prüfen") from None
        finally:
            connection.close()

    def catalog(self):
        # Zusammenhängender Lesesnapshot, einschließlich inaktiver Züge und
        # unverstandener Regeln: Diese dürfen nicht stillschweigend verschwinden.
        result = {}
        with self.transaction(snapshot=True) as cursor:
            for table, order in (("betriebsstellen", "id"), ("gleise", "id"),
                                 ("zuege", "zugnummer"), ("fahrplan", "zugnummer, reihenfolge"),
                                 ("verkehrsregeln", "id")):
                cursor.execute(f"SELECT * FROM `{table}` ORDER BY {order}")
                result[table] = cursor.fetchall()
        # TIME wird von MySQL-Treibern häufig als timedelta zurückgegeben.
        result = json.loads(json.dumps(result, default=json_value, ensure_ascii=False))
        result["revision"] = revision(result)
        return result

    def status(self):
        """Nur feste Tabellen zählen; weder Inhalte noch Treiberfehler ausgeben.

        Eine fehlende Projekttabelle darf einen lesbaren Fahrplankatalog nicht
        verdecken. Die Prüfung bestätigt Lesezugriff, keine Schreibberechtigung
        oder Vollständigkeit einer individuellen Stellwerksprojektierung.
        """
        counts = {table: None for table in CATALOG_TABLES}
        project_count = None
        database_error = None
        try:
            with self.transaction(snapshot=True) as cursor:
                for table in (*CATALOG_TABLES, "stwsim_projekte"):
                    try:
                        cursor.execute(f"SELECT COUNT(*) AS row_count FROM `{table}`")
                        count = cursor.fetchone()["row_count"]
                        if type(count) is not int or count < 0:
                            raise ValueError("Ungültige Tabellenanzahl")
                    except Exception:
                        # Einzelne Tabellen können fehlen oder nicht lesbar
                        # sein; SQL/Host/Benutzer gehören nicht in die Antwort.
                        continue
                    if table == "stwsim_projekte":
                        project_count = count
                    else:
                        counts[table] = count
        except Exception:
            counts = {table: None for table in CATALOG_TABLES}
            project_count = None
            database_error = "database_unavailable"
        catalog_ready = all(value is not None for value in counts.values())
        projects_ready = project_count is not None
        any_ready = projects_ready or any(value is not None for value in counts.values())
        state = "ready" if catalog_ready and projects_ready else ("degraded" if any_ready else "unavailable")
        return {"status": state, "error_code": database_error,
                "catalog": {"status": "ready" if catalog_ready else "unavailable",
                            "error_code": None if catalog_ready else (database_error or "catalog_unavailable"),
                            "counts": counts},
                "projects": {"status": "ready" if projects_ready else "unavailable",
                             "error_code": None if projects_ready else (database_error or "projects_unavailable"),
                             "count": project_count}}

    def projects(self):
        with self.transaction() as cursor:
            cursor.execute("SELECT id, revision FROM stwsim_projekte ORDER BY id")
            return cursor.fetchall()

    def get_project(self, identifier):
        identifier = project_id(identifier)
        with self.transaction() as cursor:
            cursor.execute(f"SELECT revision, dokument, projektierung FROM stwsim_projekte WHERE id={self.parameter}",
                           (identifier,))
            row = cursor.fetchone()
        if not row:
            raise KeyError(identifier)
        return {"id": identifier, "revision": row["revision"],
                "document": json.loads(row["dokument"]), "configuration": json.loads(row["projektierung"])}

    def put_project(self, identifier, document, configuration, expected_revision):
        payload = self._project_payload(identifier, document, configuration, expected_revision)
        with self.transaction(write=True) as cursor:
            return self._write_project(cursor, identifier, expected_revision, payload)

    @staticmethod
    def _project_payload(identifier, document, configuration, expected_revision):
        identifier = project_id(identifier)
        if not isinstance(document, dict) or not isinstance(configuration, dict):
            raise ValueError("Anlage und Projektierung müssen Objekte sein")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("Gültige erwartete Revision fehlt")
        # Niemals einen zweiten Fahrplan neben fahrplan/zuege anlegen.
        timetable = document.get("timetable", {})
        if not isinstance(timetable, dict):
            raise ValueError("Ungültiger alter Fahrplan")
        if timetable.get("entries"):
            raise ValueError("Lokale Fahrplaneinträge zuerst separat migrieren; sie werden nicht als Projekt gespeichert")
        document = dict(document)
        document.pop("timetable", None)
        from stellsim_document import normalize_document
        try:
            document = normalize_document(document)
        except (AttributeError, TypeError, KeyError, OverflowError) as exc:
            raise ValueError("Ungültige Struktur des Stellwerksdokuments") from exc
        document.pop("timetable", None)
        bindings = configuration.get("bindings", [])
        if (not isinstance(bindings, list) or any(not isinstance(item, dict) for item in bindings)
                or not isinstance(configuration.get("calendar_overrides", {}), dict)
                or not isinstance(configuration.get("station", ""), str)):
            raise ValueError("Ungültige Betriebsstelle, Zuordnungen oder Verkehrstage")
        return (json.dumps(document, ensure_ascii=False, allow_nan=False),
                json.dumps(configuration, ensure_ascii=False, allow_nan=False))

    def _write_project(self, cursor, identifier, expected_revision, payload):
        p = self.parameter
        cursor.execute(f"SELECT revision FROM stwsim_projekte WHERE id={p}{self.lock_clause}", (identifier,))
        previous = cursor.fetchone()
        current = previous["revision"] if previous else 0
        if current != expected_revision:
            raise Conflict("Projekt wurde inzwischen geändert; zuerst neu laden")
        if previous:
            cursor.execute(f"UPDATE stwsim_projekte SET dokument={p}, projektierung={p}, revision=revision+1 WHERE id={p}",
                           (*payload, identifier))
        else:
            cursor.execute(f"INSERT INTO stwsim_projekte (id, dokument, projektierung, revision) VALUES ({p},{p},{p},1)",
                           (identifier, *payload))
        return {"id": identifier, "revision": current + 1}

    def update_stop(self, identifier, expected_revision, changes):
        """Eine vorhandene Fahrplanzeile ändern, keine Fahrten löschen/duplizieren."""
        if type(identifier) is not int or not 0 < identifier <= 2**63 - 1 or not isinstance(changes, dict):
            raise ValueError("Ungültige Fahrplanzeile")
        allowed = {"gleis", "ankunft", "abfahrt", "durchfahrt", "tag_offset"}
        if set(changes) != allowed:
            raise ValueError("Gleis, Ankunft, Abfahrt, Durchfahrt und Tag-Offset gemeinsam angeben")
        if type(changes["tag_offset"]) is not int or not 0 <= changes["tag_offset"] <= 255:
            raise ValueError("Tag-Offset muss zwischen 0 und 255 liegen")
        for key in ("ankunft", "abfahrt", "durchfahrt"):
            value = changes[key]
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d", value)):
                raise ValueError("Uhrzeiten als HH:MM:SS oder null angeben")
        if not any(changes[k] for k in ("ankunft", "abfahrt", "durchfahrt")):
            raise ValueError("Mindestens eine Fahrplanzeit ist erforderlich")
        if changes["durchfahrt"] and (changes["ankunft"] or changes["abfahrt"]):
            raise ValueError("Durchfahrt und Halt schließen sich aus")
        if not isinstance(changes["gleis"], str) or not changes["gleis"].strip():
            raise ValueError("Gleis fehlt")
        p = self.parameter
        with self.transaction(write=True) as cursor:
            cursor.execute(f"SELECT * FROM fahrplan WHERE id={p}{self.lock_clause}", (identifier,))
            row = cursor.fetchone()
            if not row:
                raise KeyError(identifier)
            if revision(row) != expected_revision:
                raise Conflict("Fahrplanzeile wurde inzwischen geändert; zuerst neu laden")
            cursor.execute(f"SELECT id FROM gleise WHERE betriebsstelle={p} AND gleis={p}",
                           (row["betriebsstelle"], changes["gleis"]))
            if not cursor.fetchone():
                raise ValueError("Dieses Gleis ist für die Betriebsstelle nicht projektiert")
            cursor.execute(f"UPDATE fahrplan SET gleis={p}, ankunft={p}, abfahrt={p}, durchfahrt={p}, tag_offset={p} WHERE id={p}",
                           tuple(changes[k] for k in ("gleis", "ankunft", "abfahrt", "durchfahrt", "tag_offset")) + (identifier,))
        return {"id": identifier}
