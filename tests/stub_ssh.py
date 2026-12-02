"""A stand-in for the ``ssh`` client, for tests/test_runner.py. It never opens a connection.

Run as ``[sys.executable, this file, <ssh's argv>...]`` (``SshRunner(settings, ssh=...)``), so it works the
same on Linux, macOS, and Windows without being on PATH. It appends one JSON line per event to the file named
by ``STUB_SSH_LOG``: ``{"event": "start", "pid": ..., "argv": [...]}`` when it starts and
``{"event": "end", "pid": ...}`` when it is about to exit. ``STUB_SSH_PLAN`` (JSON) says what to do:
``sleep`` (seconds, before answering), ``stdout``, ``stderr``, and ``exit``. The default answers ``null``
with exit 0, as a method that returns nothing (``Exec.stop``) does on a real NAS; ``System.noop`` answers a JSON
string there (assumption O-RPC-CLI).
"""

from __future__ import annotations

import json
import os
import sys
import time


def record(event: dict[str, object]) -> None:
    with open(os.environ["STUB_SSH_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(event) + "\n")


def main() -> int:
    plan = json.loads(os.environ.get("STUB_SSH_PLAN") or "{}")
    record({"event": "start", "pid": os.getpid(), "argv": sys.argv[1:]})
    time.sleep(float(plan.get("sleep", 0)))
    sys.stdout.write(plan.get("stdout", "null\n"))
    sys.stderr.write(plan.get("stderr", ""))
    sys.stdout.flush()
    sys.stderr.flush()
    record({"event": "end", "pid": os.getpid()})
    return int(plan.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
