"""Safety harness shared by every bulk test module. Import this FIRST.

- No .pyc files are written (keeps the repo clean).
- MIRI_HOME points into tests/bulk/_miri_home, so nothing touches ~/.miri or ~/.miri/settings.json.
- tools.registry.ToolRegistry.execute is replaced by a recorder that returns {"ok": True}; no real action runs.
- subprocess, os.system and socket connections raise unless a test explicitly allows them (harness tests mock them).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
MIRI_HOME = HERE / "_miri_home"
MIRI_HOME.mkdir(exist_ok=True)
os.environ["MIRI_HOME"] = str(MIRI_HOME)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TOOL_CALLS: list[tuple[str, dict]] = []   # every stubbed tool call is recorded here
_ALLOW = {"subprocess": False}


class GuardError(AssertionError):
    pass


def _deny(name: str):
    def _f(*a, **k):
        if not _ALLOW["subprocess"]:
            raise GuardError(f"blocked by test guard: {name}")
        raise GuardError(f"{name} used without an explicit mock")
    return _f


subprocess.Popen = _deny("subprocess.Popen")  # type: ignore[assignment]
subprocess.run = _deny("subprocess.run")  # type: ignore[assignment]
subprocess.call = _deny("subprocess.call")  # type: ignore[assignment]
subprocess.check_output = _deny("subprocess.check_output")  # type: ignore[assignment]
os.system = _deny("os.system")  # type: ignore[assignment]


def _no_connect(self, *a, **k):  # no network from tests
    raise GuardError("blocked by test guard: socket.connect")


socket.socket.connect = _no_connect  # type: ignore[assignment]

import tools.registry as _registry  # noqa: E402


def _fake_execute(self, tool_name: str, args: dict) -> dict:
    TOOL_CALLS.append((tool_name, dict(args or {})))
    return {"ok": True}


_registry.ToolRegistry.execute = _fake_execute  # type: ignore[method-assign]

from config import settings  # noqa: E402

PERSISTED_SNAPSHOT_KEYS = None
