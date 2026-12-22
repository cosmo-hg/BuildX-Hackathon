"""Runs inside the sealed worker container on Linux. Starts one short-lived process per query.

It reports honestly on its own surroundings, and the web app refuses live questions unless all is well.
"""

import json
import os
import re
import socketserver
import sys
import threading
from pathlib import Path

from siteproof.sandbox import TIMEOUT, start_worker
from siteproof.worker import MAX_ROWS

AT_ONCE = threading.BoundedSemaphore(2)
SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.I)


def problems() -> list[str]:
    found = []
    if sys.platform != "linux":
        return ["not a Linux container"]
    if {p.name for p in Path("/sys/class/net").iterdir()} - {"lo"}:
        found.append("a network is attached")
    if os.getuid() == 0:
        found.append("running as root")
    if any(SECRET.search(name) for name in os.environ if name != "GPG_KEY"):  # a public fingerprint in Python's image
        found.append("a secret is in the environment")
    try:
        Path("/app/.write-test").touch()
        found.append("the application folder is writable")
    except OSError:
        pass
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    if int(status["CapEff"], 16):
        found.append("the process holds system privileges")
    return found


def answer(request: dict, database: Path) -> dict:
    if request.get("op") == "verify":
        return {"problems": problems()}
    if request.get("op") != "run" or problems():
        return {"error": "refused"}
    wanted = {
        "sql": str(request["sql"])[:20_000],
        "max_rows": min(int(request["max_rows"]), MAX_ROWS),
        "steps": bool(request["steps"]),
    }
    with AT_ONCE:
        return start_worker([], database, wanted, TIMEOUT)


def serve(address: Path, database: Path) -> None:
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                reply = answer(json.loads(self.rfile.readline(100_000)), database)
            except (ValueError, KeyError, TypeError):
                reply = {"error": "bad request"}
            self.wfile.write(json.dumps(reply).encode() + b"\n")

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

    address.unlink(missing_ok=True)
    with Server(str(address), Handler) as server:
        server.serve_forever()
