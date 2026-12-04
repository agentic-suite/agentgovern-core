"""Read-only facts for the ``doctor`` Claude Code checks (2.21, design/intake.md §23, Q22).

Nothing here writes. Every path and the version probe are arguments, so tests use fixture directories
and a fake probe; the defaults point at the system managed-settings locations and run a read-only
``claude --version`` (argument list, no shell, 2 s timeout). A version that cannot be read is ``None``,
never a guess.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentgovern.intake.claude_code.events import EVENTS, GUARDABLE
from agentgovern.intake.claude_code.install import MARKER

__all__ = [
    "KNOWN_INPUT_FIELDS",
    "InstallReport",
    "ManagedReport",
    "default_managed_dirs",
    "drift_fields",
    "inspect_install",
    "managed_report",
    "parse_version",
    "probe_claude_version",
]

PROBE_TIMEOUT_S = 2
DRIFT_WINDOW = 100
#: Managed settings keys that stop user, project and local hooks (hooks reference, design §3).
BLOCKING_KEYS = ("allowManagedHooksOnly", "disableAllHooks")
MANAGED_FILE = "managed-settings.json"
MANAGED_DROPIN_DIR = "managed-settings.d"

#: Hook input fields the adapter reads or knowingly ignores (design §3, adapter ``classify``).
KNOWN_INPUT_FIELDS: frozenset[str] = frozenset(
    {
        "session_id", "transcript_path", "cwd", "permission_mode", "hook_event_name", "agent_id",
        "agent_type", "tool_name", "tool_input", "tool_use_id", "mcp_server", "tool_response", "error",
        "is_interrupt", "duration_ms", "reason", "permission_suggestions", "prompt", "source", "model",
        "agent_transcript_path", "stop_hook_active", "last_assistant_message", "trigger",
        "custom_instructions", "compact_summary", "message", "title", "notification_type",
    }
)  # fmt: skip

_VERSION = re.compile(r"\d+\.\d+\.\d+")


def default_managed_dirs(platform: str) -> tuple[Path, ...]:
    """Where Claude Code reads managed settings (design §3): macOS and Linux directories."""
    if platform == "darwin":
        return (Path("/Library/Application Support/ClaudeCode"),)
    if platform.startswith("linux"):
        return (Path("/etc/claude-code"),)
    return ()


def parse_version(text: str) -> str | None:
    """The first ``MAJOR.MINOR.PATCH`` in ``text``, or ``None``."""
    found = _VERSION.search(text)
    return found.group(0) if found else None


def probe_claude_version() -> str | None:
    """Run ``claude --version`` read-only. ``None`` when it is missing, slow, fails or is unreadable."""
    exe = shutil.which("claude")
    if exe is None:
        return None
    try:
        done = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_version(done.stdout) if done.returncode == 0 else None


def _load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


@dataclass(frozen=True)
class ManagedReport:
    #: The blocking keys that are true in a local managed file, each with the file name.
    blocking: tuple[str, ...]
    #: A managed file exists but could not be parsed, so its policy is not known.
    unreadable: bool


def managed_report(dirs: Iterable[Path]) -> ManagedReport:
    blocking: list[str] = []
    unreadable = False
    for base in dirs:
        files = [base / MANAGED_FILE]
        dropins = base / MANAGED_DROPIN_DIR
        if dropins.is_dir():
            files += sorted(dropins.glob("*.json"))
        for file in files:
            if not file.is_file():
                continue
            data = _load(file)
            if data is None:
                unreadable = True
                continue
            blocking += [f"{key} ({file.name})" for key in BLOCKING_KEYS if data.get(key) is True]
    return ManagedReport(tuple(blocking), unreadable)


@dataclass(frozen=True)
class InstallReport:
    #: Settings files that hold at least one agentgovern hook entry.
    files: tuple[Path, ...]
    missing_events: tuple[str, ...]
    guard_ok: bool


def _ours(settings: Mapping[str, Any], event: str) -> list[dict[str, Any]]:
    hooks = settings.get("hooks")
    groups = hooks.get(event) if isinstance(hooks, dict) else None
    found: list[dict[str, Any]] = []
    for group in groups if isinstance(groups, list) else []:
        inner = group.get("hooks") if isinstance(group, dict) else None
        for entry in inner if isinstance(inner, list) else []:
            if isinstance(entry, dict) and MARKER in str(entry.get("command", "")):
                found.append(entry)
    return found


def _is_guard(entry: Mapping[str, Any]) -> bool:
    return "guard" in str(entry.get("command", "")).split() and entry.get("onFailure") == "block"


def inspect_install(paths: Iterable[Path], *, enforce: bool) -> InstallReport:
    """Union of agentgovern entries across the settings files ``init`` may have written."""
    files: list[Path] = []
    present: dict[str, list[dict[str, Any]]] = {name: [] for name in EVENTS}
    for path in paths:
        data = _load(path) if path.is_file() else None
        if data is None:
            continue
        mine = {name: _ours(data, name) for name in EVENTS}
        if any(mine.values()):
            files.append(path)
            for name, entries in mine.items():
                present[name] += entries
    missing = tuple(name for name, entries in present.items() if not entries)
    guard_ok = not enforce or any(_is_guard(e) for name in GUARDABLE for e in present[name])
    return InstallReport(tuple(files), missing, guard_ok)


def drift_fields(spool: Path, *, window: int = DRIFT_WINDOW) -> tuple[int, tuple[str, ...]]:
    """Frames examined, and the unknown input fields seen in the newest ``window`` spooled frames."""
    if not spool.is_dir():
        return 0, ()
    names = sorted(p.name for p in spool.iterdir() if p.name.endswith(".frame") and p.is_file())
    seen: set[str] = set()
    examined = 0
    for name in names[-window:]:
        try:
            raw = json.loads((spool / name).read_text(encoding="utf-8"))["payload"]["raw"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not isinstance(raw, dict):
            continue
        examined += 1
        seen |= {str(k) for k in raw} - KNOWN_INPUT_FIELDS
    return examined, tuple(sorted(seen))
