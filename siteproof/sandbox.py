"""The wall around AI-written SQL. Two versions, and no third: if neither can be verified, live questions are off.

MacSandbox   macOS seals each worker process: no network, no writes, no other programs, no user files.
WorkerClient On Linux, workers live in their own container with no network and no secrets, reached by a socket file.
"""

import json
import logging
import os
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Protocol

PACKAGE = Path(__file__).parent.resolve()
TIMEOUT = 15.0
log = logging.getLogger("siteproof")


class IsolationUnavailable(RuntimeError):
    """There is no verified wall here, so nothing was run."""


class Runner(Protocol):
    def run(self, sql: str, max_rows: int = 500, steps: bool = False) -> dict: ...


def _quote(path: str | Path) -> str:
    return json.dumps(str(path))


def mac_profile(database: Path) -> str:
    folders = {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve(), PACKAGE}
    readable = " ".join(f"(subpath {_quote(p)})" for p in sorted(folders))
    python = Path(sys.executable).resolve()
    # PACKAGE.parent is one folder listing, so Python can find the package. The files beside it stay unreadable.
    return f"""(version 1)
(deny default)
(allow file-read-metadata)
(allow sysctl-read)
(allow file-read-data (literal "/") (subpath "/usr/lib") (subpath "/usr/share/zoneinfo") (subpath "/System/Library")
  (subpath "/System/Volumes/Preboot/Cryptexes") (subpath "/private/var/db/dyld") (literal "/dev/null")
  (literal "/dev/urandom") (literal "/dev/random"))
(allow file-write-data (literal "/dev/null"))
(allow process-exec* (literal {_quote(python)}) (literal {_quote(sys.executable)}))
(allow file-read-data {readable} (literal {_quote(PACKAGE.parent)}) (literal {_quote(database)}))
"""


def start_worker(prefix: list[str], database: Path, request: dict, timeout: float, *flags: str) -> dict:
    command = [*prefix, sys.executable, "-I", "-m", "siteproof.worker", str(database), *flags]
    try:
        done = subprocess.run(
            command,
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd="/",
            env={"PATH": os.defpath},
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {timeout:g} seconds"}
    if done.returncode == 1:  # a crash in our own code, not a limit doing its job
        raise RuntimeError(f"the worker crashed: {done.stderr.strip()[-500:]}")
    if done.returncode != 0:
        return {"error": f"stopped: the query used too much time or memory (exit {done.returncode})"}
    return json.loads(done.stdout)


class MacSandbox:
    def __init__(self, database: str | Path, checked: bool = True):
        if not self.available():
            raise IsolationUnavailable("this needs macOS sandbox-exec")
        self.database = Path(database).resolve()
        self.flags = () if checked else ("--unchecked",)
        self._prove()

    def _prove(self) -> None:
        """Start one sealed process: Python must run, and the network must not."""
        code = (
            "import socket\ntry: socket.create_connection(('127.0.0.1', 9), 1)\nexcept PermissionError: print('sealed')"
        )
        command = ["sandbox-exec", "-p", mac_profile(self.database), sys.executable, "-I", "-c", code]
        done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT, cwd="/", env={}, check=False)
        if done.stdout != "sealed\n":
            hint = (
                " Homebrew's Python can't start inside it. Use uv's own: uv python install 3.12"
                if "Homebrew" in done.stderr or "homebrew" in done.stderr
                else ""
            )
            raise IsolationUnavailable(f"the macOS seal didn't hold or didn't start.{hint}")

    @staticmethod
    def available() -> bool:
        return platform.system() == "Darwin" and shutil.which("sandbox-exec") is not None

    def run(self, sql: str, max_rows: int = 500, steps: bool = False, timeout: float = TIMEOUT) -> dict:
        prefix = ["sandbox-exec", "-p", mac_profile(self.database)]
        return start_worker(
            prefix, self.database, {"sql": sql, "max_rows": max_rows, "steps": steps}, timeout, *self.flags
        )


class WorkerClient:
    def __init__(self, address: str | Path):
        self.address = str(address)
        state = self._send({"op": "verify"})
        if state.get("problems") != []:
            raise IsolationUnavailable(f"the worker is not sealed: {state.get('problems') or state}")

    def _send(self, request: dict) -> dict:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
                link.settimeout(TIMEOUT * 2)
                link.connect(self.address)
                link.sendall(json.dumps(request).encode() + b"\n")
                with link.makefile("rb") as reply:
                    return json.loads(reply.readline())
        except (OSError, ValueError) as error:
            raise IsolationUnavailable(f"the worker can't be reached: {type(error).__name__}") from error

    def run(self, sql: str, max_rows: int = 500, steps: bool = False) -> dict:
        return self._send({"op": "run", "sql": sql, "max_rows": max_rows, "steps": steps})


def find_runner(database: str | Path) -> Runner | None:
    """The verified wall for this machine, or None."""
    address = os.getenv("SITEPROOF_WORKER")
    try:
        if address:
            return WorkerClient(address)
        return MacSandbox(database) if MacSandbox.available() else None
    except IsolationUnavailable as error:
        log.warning("no verified wall: %s", error)
        return None
