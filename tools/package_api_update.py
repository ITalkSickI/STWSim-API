#!/usr/bin/env python3
"""API-Update mit Serververwaltung und ohne lokale Nutzerdaten packen."""
import argparse
import ast
import hashlib
import io
import json
from pathlib import Path
import tarfile


API_FILES = (
    "stellsim_api.py", "stellsim_database.py", "stellsim_database_server.py", "stellsim_sqlite.py",
    "stellsim_database_timetable.py", "stellsim_document.py", "stellsim_blocks.py",
    "stellsim_elements.py", "stellsim_frame.py", "stellsim_portals.py",
    "stellsim_station_tracks.py", "stellsim_occupancy.py", "stellsim_timing.py",
    "stellsim_timetable.py", "stellsim_clock.py", "timing_defaults.json",
    "requirements-server.txt", "tools/manage_api_access.py", "stellsim_monitor.py",
    "web/admin.html", "web/admin.css", "web/admin.js",
)


def build_bundle(root, output):
    root, output = Path(root).resolve(), Path(output)
    sources = {name: root / name for name in API_FILES}
    sources["install-api-update.sh"] = root / "deploy/install-api-update.sh"
    contents = {}
    modules = {Path(name).stem for name in API_FILES if name.endswith(".py")}
    for name, path in sources.items():
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f"Erforderliche reguläre Datei fehlt: {name}")
        data = path.read_bytes()
        if name.endswith(".sh"):
            data = data.replace(b"\r\n", b"\n")
        if name.endswith(".py"):
            tree = ast.parse(data.decode("utf-8"), filename=name, feature_version=(3, 10))
            for node in ast.walk(tree):
                imports = ([node.module] if isinstance(node, ast.ImportFrom) else
                           [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
                for module in imports:
                    if module and module.startswith("stellsim_") and module.split(".")[0] not in modules:
                        raise ValueError(f"API-Abhängigkeit fehlt im Paket: {module}")
        contents[name] = data
    json.loads(contents["timing_defaults.json"])
    contents["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in contents.items()
    ).encode("utf-8")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in contents.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name == "install-api-update.sh" else 0o644
            archive.addfile(info, io.BytesIO(data))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as handle:
        handle.write(buffer.getvalue())
    return list(contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-files", action="store_true", help="Dateiliste für die Erstinstallation ausgeben")
    parser.add_argument("--output", type=Path, default=Path("output/stwsim-api-update.tar.gz"))
    args = parser.parse_args()
    if args.list_files:
        print(*API_FILES, sep="\n")
        return
    try:
        names = build_bundle(Path(__file__).resolve().parents[1], args.output)
    except (OSError, ValueError, SyntaxError) as error:
        parser.exit(2, f"Paket nicht erstellt: {error}\n")
    print(f"API-Update: {args.output.resolve()} ({len(names)} Dateien; keine Zugangsdaten)")


if __name__ == "__main__":
    main()
