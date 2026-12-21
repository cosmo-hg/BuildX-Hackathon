"""Runs SQL that an AI wrote, for evaluation only. The web app never imports this.

Each statement gets its own process with no network, no writes, no child processes, no secrets in the
environment, and no view of the user's files beyond the one database. If that box can't be built on this
machine, we refuse to run. There is no weaker fallback.
"""

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

WORKER = Path(__file__).with_name("sandbox_worker.py").resolve()


class IsolationUnavailable(RuntimeError):
    pass


def available() -> bool:
    return platform.system() == "Darwin" and shutil.which("sandbox-exec") is not None


def _quote(path: str | Path) -> str:
    return json.dumps(str(path))


def _profile(database: Path) -> str:
    readable = {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()}
    folders = " ".join(f"(subpath {_quote(p)})" for p in sorted(readable))
    python = Path(sys.executable).resolve()
    return f"""(version 1)
(deny default)
(allow file-read-metadata)
(allow sysctl-read)
(allow file-read-data (literal "/") (subpath "/usr/lib") (subpath "/usr/share/zoneinfo") (subpath "/System/Library")
  (subpath "/System/Volumes/Preboot/Cryptexes") (subpath "/private/var/db/dyld") (literal "/dev/null")
  (literal "/dev/urandom") (literal "/dev/random"))
(allow file-write-data (literal "/dev/null"))
(allow process-exec* (literal {_quote(python)}) (literal {_quote(sys.executable)}))
(allow file-read-data {folders} (literal {_quote(WORKER)}) (literal {_quote(database)}))
"""


def run(database: str | Path, sql: str, timeout: float = 15) -> dict:
    """Return {"columns": [...], "rows": [...]} or {"error": "..."}."""
    if not available():
        raise IsolationUnavailable("AI-written SQL needs macOS sandbox-exec on this version")
    database = Path(database).resolve()
    command = ["sandbox-exec", "-p", _profile(database), sys.executable, "-I", str(WORKER), str(database)]
    try:
        done = subprocess.run(
            command, input=sql, capture_output=True, text=True, timeout=timeout, cwd="/", env={"PATH": os.defpath}
        )
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {timeout:g} seconds"}
    if done.returncode != 0:
        return {"error": f"worker stopped (exit {done.returncode}): {done.stderr.strip()[-300:]}"}
    return json.loads(done.stdout)
