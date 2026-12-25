"""Persistenter SQLite-Katalog für eigenständige STWSim-Installationen."""
import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3

from stellsim_database import CATALOG_TABLES, DatabaseRepository, DatabaseUnavailable


_SCHEMA = """
CREATE TABLE IF NOT EXISTS betriebsstellen (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kuerzel TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS gleise (
    id INTEGER PRIMARY KEY, betriebsstelle TEXT NOT NULL REFERENCES betriebsstellen(name),
    gleis TEXT NOT NULL, typ TEXT NOT NULL CHECK(typ IN ('HAUPTGLEIS','ABSTELLGLEIS')),
    UNIQUE (betriebsstelle, gleis)
);
CREATE TABLE IF NOT EXISTS zuege (
    zugnummer TEXT PRIMARY KEY NOT NULL, linie TEXT NOT NULL,
    aktiv INTEGER NOT NULL CHECK(aktiv IN (0,1)),
    gueltig_von TEXT NOT NULL, gueltig_bis TEXT NOT NULL CHECK(gueltig_bis >= gueltig_von)
);
CREATE TABLE IF NOT EXISTS fahrplan (
    id INTEGER PRIMARY KEY, zugnummer TEXT NOT NULL REFERENCES zuege(zugnummer),
    reihenfolge INTEGER NOT NULL, betriebsstelle TEXT NOT NULL, gleis TEXT NOT NULL,
    ankunft TEXT, abfahrt TEXT, durchfahrt TEXT, tag_offset INTEGER NOT NULL CHECK(tag_offset BETWEEN 0 AND 255),
    UNIQUE (zugnummer, reihenfolge),
    FOREIGN KEY (betriebsstelle, gleis) REFERENCES gleise(betriebsstelle, gleis)
);
CREATE TABLE IF NOT EXISTS verkehrsregeln (
    id INTEGER PRIMARY KEY, zugnummer TEXT NOT NULL REFERENCES zuege(zugnummer),
    von_reihenfolge INTEGER NOT NULL, bis_reihenfolge INTEGER NOT NULL,
    regel TEXT NOT NULL, zeitversatz_min INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stwsim_projekte (
    id TEXT PRIMARY KEY NOT NULL, revision INTEGER NOT NULL,
    dokument TEXT NOT NULL, projektierung TEXT NOT NULL
);
"""


def _row_dict(cursor, row):
    return {col[0]: value for col, value in zip(cursor.description, row)}


class SQLiteRepository(DatabaseRepository):
    """Ein Snapshot pro Anfrage, Schreibsperre vor der Revisionsprüfung."""

    parameter = "?"
    lock_clause = ""

    def __init__(self, path):
        if not path or str(path) == ":memory:":
            raise ValueError("Für SQLite ist ein persistenter Dateipfad erforderlich.")
        self.path = Path(path).resolve()
        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\nCOMMIT;")
        except sqlite3.Error as exc:
            raise DatabaseUnavailable("Die SQLite-Datenbank konnte nicht eingerichtet werden.") from exc

    @contextmanager
    def transaction(self, *, write=False, snapshot=False):
        try:
            # Ohne mode=rw würde eine im Betrieb verschobene DB als neue,
            # leere Datei wieder auftauchen.
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db, db:
                db.row_factory = _row_dict
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                with closing(db.cursor()) as cursor:
                    yield cursor
        except sqlite3.Error as exc:
            raise DatabaseUnavailable("Zugriff auf die SQLite-Datenbank fehlgeschlagen.") from exc

    def seed_if_empty(self, path):
        """Importiert einen lokalen Startbestand nur in eine vollständig leere Datenbank."""
        with self.transaction(write=True) as cursor:
            for table in (*CATALOG_TABLES, "stwsim_projekte"):
                if cursor.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                    return False
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            try:
                for table in CATALOG_TABLES:
                    rows = data["catalog"][table]
                    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                        raise ValueError(f"{table} muss eine Liste von Datensätzen sein.")
                    # Spalten ausschließlich aus dem lokalen Schema übernehmen.
                    columns = [row["name"] for row in cursor.execute(f"PRAGMA table_info({table})")]
                    params = ", ".join("?" for _ in columns)
                    cursor.executemany(
                        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({params})",
                        (tuple(row[name] for name in columns) for row in rows),
                    )
                projects = data["projects"]
                if not isinstance(projects, list) or not projects:
                    raise ValueError("Der Startbestand benötigt mindestens ein Projekt.")
                for project in projects:
                    identifier = project["id"]
                    payload = self._project_payload(identifier, project["document"], project["configuration"], 0)
                    self._write_project(cursor, identifier, 0, payload)
            except (KeyError, TypeError, sqlite3.IntegrityError) as exc:
                raise ValueError("Startbestand unvollständig oder ungültig.") from exc
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="Pfad zur SQLite-Datei")
    parser.add_argument("--seed", type=Path, help="JSON-Startbestand bei leerer Datenbank")
    args = parser.parse_args()
    try:
        repo = SQLiteRepository(args.database)
        if args.seed:
            if repo.seed_if_empty(args.seed):
                print("Startbestand importiert.")
            else:
                print("Vorhandener Datenbestand bleibt unverändert.")
        print(f"SQLite bereit. Projekte: {len(repo.projects())}")
    except (ValueError, OSError, DatabaseUnavailable) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
