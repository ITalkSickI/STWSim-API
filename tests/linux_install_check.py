"""Nur im frischen Linux-CI-System ausführen. Echte Erstinstallation über HTTP."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

ROOT = Path(__file__).resolve().parents[1]
client = build_opener(ProxyHandler({}))


def request(path, token, *, method="GET", port=8767):
    req = Request(f"http://127.0.0.1:{port}/v1/{path}", method=method,
                  headers={"Authorization": "Bearer " + token})
    with client.open(req, timeout=5) as response:
        return json.load(response)


def rejected_start(token, expected):
    try:
        request("installation", token, method="POST")
    except HTTPError as error:
        with error:
            assert error.code == expected, error.code
        return
    raise AssertionError("Ungültiger Installationsstart wurde akzeptiert")


def main():
    if os.geteuid() != 0 or Path("/opt/stwsim").exists():
        sys.exit("Nur für einen frischen Linux-Testrechner.")
    process = subprocess.Popen([sys.executable, "-I", "deploy/setup.py"], cwd=ROOT, text=True,
                               stdout=subprocess.PIPE)
    try:
        assert process.stdout.readline().strip().endswith("/install")
        token = process.stdout.readline().strip().split()[-1]
        rejected_start("", 401)
        assert request("installation", token)["status"] == "ready"
        assert request("installation", token, method="POST")["status"] in ("running", "installed")
        rejected_start(token, 409)
        import collections
        import threading
        output = collections.deque(maxlen=1)
        def drain():
            for line in process.stdout:
                output.append(line.strip())
        thread = threading.Thread(target=drain, daemon=True)
        thread.start()
        for _ in range(360):
            info = request("installation", token)
            if info["status"] != "running":
                break
            time.sleep(1)
        assert info["status"] == "installed", info["events"]
        assert info["phase"] == len(info["steps"])
        assert len(info["events"]) == info["phase"] + 2
        admin = output[-1]
        assert len(admin) == 43
        health = request("monitor", admin, port=8766)
        assert health["status"] == "ready" and health["installation"]["installed"]
        assert health["database"]["projects"]["count"] == 0
        assert request("trains", admin, port=8766) == {"trains": []}
        assert request("logs", admin, port=8766)["events"]
        print("Webinstallation, Dienst, Zugliste und Protokoll geprüft.")
    finally:
        process.terminate()
        process.wait(timeout=5)


if __name__ == "__main__":
    main()
