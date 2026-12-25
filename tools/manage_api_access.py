"""Lokal auf dem Server Zugänge ausstellen/sperren; Token nur einmal anzeigen."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stellsim_api import AccessFile

ROLES = {"reader": ["read"], "builder": ["read", "projects:write"],
         "dispatcher": ["read", "timetable:write"],
         "simulator": ["read", "live:write"],
         "admin": ["read", "projects:write", "timetable:write", "monitor:read", "live:write"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["issue", "revoke"])
    parser.add_argument("id")
    parser.add_argument("--role", choices=ROLES, default="reader")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--file", default="/etc/stwsim/access.json")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.id) or not 1 <= args.days <= 365:
        parser.error("ID: 1–64 Buchstaben/Ziffern/_/-; Gültigkeit: 1–365 Tage")
    path = Path(args.file)
    # Serielle Admin-Änderungen, atomarer Austausch für parallele API-Leser.
    lock = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(lock, "w") as handle:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        rows = AccessFile(path).load() if path.exists() else []
        metadata = path.stat() if path.exists() else None
        existing = next((r for r in rows if r["id"] == args.id), None)
        if args.action == "issue":
            if existing:
                parser.error("ID existiert bereits. Für Rotation neue ID ausstellen und alte sperren.")
            token = secrets.token_urlsafe(32)
            rows.append({"id": args.id, "sha256": hashlib.sha256(token.encode()).hexdigest(),
                         "scopes": ROLES[args.role], "enabled": True,
                         "expires_at": (datetime.now(timezone.utc) + timedelta(days=args.days)).isoformat()})
        else:
            if existing is None:
                parser.error("Zugangs-ID nicht vorhanden")
            existing["enabled"] = False
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".access-")
        try:
            with os.fdopen(descriptor, "w") as output:
                if metadata and os.name == "posix":
                    os.fchown(output.fileno(), metadata.st_uid, metadata.st_gid)
                    os.fchmod(output.fileno(), metadata.st_mode & 0o777)
                json.dump(rows, output, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    if args.action == "issue":
        print("Token einmalig anzeigen. Sicher übergeben; nicht in Chats/Logs kopieren:")
        print(token)
    else:
        print("Zugang gesperrt; gilt ab der nächsten Anfrage.")


if __name__ == "__main__":
    main()
