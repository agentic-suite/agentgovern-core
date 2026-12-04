"""Hook install planner for Claude Code (2.5, design/intake.md §9.3, Q4, Q5, Q21).

Registered in ``install.HARNESS_PLANNERS``. It plans one write: the hook entries in
``<project>/.claude/settings.local.json`` (not committed; Q21). The write goes through the one init
plan, consent, backup and uninstall path, so ``uninstall`` restores the file byte for byte. The planner
reads the project and writes nothing. It plans nothing unless the project already uses Claude Code (a
``.claude/`` directory or ``CLAUDE.md``), so ``init`` never creates settings for a harness that is not
in use. Every other key in an existing settings file is kept.

Record mode: one ``async: true`` entry per event of the capability table (Q4). Guard mode (``enforce``):
``PreToolUse`` gets the sync guard command with ``timeout: 5`` and ``onFailure: "block"`` (Q5).
Nothing here touches ``~/.claude`` unless ``scope="user"`` is asked for.
"""

from __future__ import annotations

import json
import shlex
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from agentgovern.config import Capture
from agentgovern.errors import AgentgovernError
from agentgovern.install import STORE_NAME, PlannedWrite
from agentgovern.intake.claude_code.events import EVENTS

__all__ = [
    "MARKER",
    "build_settings",
    "hook_command",
    "plan_claude_code",
    "plan_hooks",
    "record_installed",
    "record_uninstalled",
    "settings_path",
    "wrote_hooks",
]

#: Identifies an entry agentgovern wrote, so a later init replaces it instead of duplicating it.
MARKER = "agentgovern.intake.hookclient"
#: The guard hook's own backstop for a hook process that fails to start or hangs (Q5, §6.4).
GUARD_TIMEOUT_S = 5

Scope = Literal["project", "user"]


def settings_path(project_dir: Path, scope: Scope = "project") -> Path:
    if scope == "user":
        return Path.home() / ".claude" / "settings.json"
    return project_dir / ".claude" / "settings.local.json"


def hook_command(store: Path, mode: str, *, python: str | None = None) -> str:
    """The hook command line: absolute Python, isolated mode, the client module and its baked options."""
    capture = Capture()
    parts = [
        python or sys.executable,
        "-I",
        "-m",
        MARKER,
        "claude_code",
        mode,
        "--store",
        str(store),
        "--deadline-ms",
        str(capture.hook_deadline_ms),
        "--spool-max-bytes",
        str(capture.spool_max_bytes),
    ]
    return " ".join(shlex.quote(p) for p in parts)


def _conflict(path: Path, why: str) -> AgentgovernError:
    return AgentgovernError(
        "init_conflict",
        what=f"{path} {why}",
        now="Nothing was written",
        next_step="Fix or move the file, then run init again",
    )


def _is_ours_entry(entry: object) -> bool:
    return isinstance(entry, dict) and MARKER in str(entry.get("command", ""))


def _is_ours(group: object) -> bool:
    if not isinstance(group, dict):
        return False
    hooks = group.get("hooks")
    return isinstance(hooks, list) and any(_is_ours_entry(h) for h in hooks)


def _without_ours(groups: list[Any]) -> list[Any]:
    """``groups`` minus agentgovern's entries. A group that also holds someone else's hook keeps it."""
    kept: list[Any] = []
    for group in groups:
        if not _is_ours(group):
            kept.append(group)
            continue
        others = [h for h in group["hooks"] if not _is_ours_entry(h)]
        if others:
            kept.append({**group, "hooks": others})
    return kept


def build_settings(existing: bytes | None, *, store: Path, enforce: bool, path: Path) -> bytes:
    """The settings file with agentgovern's hook entries added (or replaced). Pure."""
    if existing is None or not existing.strip():
        data: dict[str, Any] = {}
    else:
        try:
            loaded = json.loads(existing)
        except ValueError as exc:
            raise _conflict(path, "is not valid JSON") from exc
        if not isinstance(loaded, dict):
            raise _conflict(path, "is not a JSON object")
        data = loaded
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        raise _conflict(path, "has a 'hooks' value that is not an object")
    for name in EVENTS:
        groups = hooks.get(name, [])
        if not isinstance(groups, list):
            raise _conflict(path, f"has a 'hooks.{name}' value that is not a list")
        kept = _without_ours(groups)
        entry: dict[str, Any] = {"type": "command", "command": hook_command(store, "record"), "async": True}
        if enforce and name == "PreToolUse":
            entry = {
                "type": "command",
                "command": hook_command(store, "guard"),
                "timeout": GUARD_TIMEOUT_S,
                "onFailure": "block",
            }
        hooks[name] = [*kept, {"hooks": [entry]}]
    data["hooks"] = hooks
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _in_use(project_dir: Path) -> bool:
    return (project_dir / ".claude").is_dir() or (project_dir / "CLAUDE.md").is_file()


def plan_hooks(
    project_dir: Path, profile: str, *, enforce: bool = False, scope: Scope = "project"
) -> list[PlannedWrite]:
    """Plan the hook entries. ``profile`` is accepted for the planner signature and not used."""
    del profile
    if scope == "project" and not _in_use(project_dir):
        return []
    path = settings_path(project_dir, scope)
    old = path.read_bytes() if path.is_file() else None
    new = build_settings(old, store=project_dir / STORE_NAME, enforce=enforce, path=path)
    return [PlannedWrite(path, "create" if old is None else "modify", new, old, "")]


def plan_claude_code(project_dir: Path, profile: str, enforce: bool = False) -> list[PlannedWrite]:
    """Record mode (guard with ``enforce``), project scope: the planner shape of ``install``."""
    return plan_hooks(project_dir, profile, enforce=enforce)


def wrote_hooks(project_dir: Path, writes: Iterable[PlannedWrite]) -> bool:
    """True when ``writes`` holds the project-scope Claude Code settings file."""
    target = settings_path(project_dir)
    return any(w.path == target for w in writes)


def record_installed(project_dir: Path, *, env: Mapping[str, str], home: Path, mode: str) -> None:
    """Write ``recorder-installed`` for ``claude_code`` to the store's ledger (design §9.3, M1 carry-over).

    Called by ``init`` after the files are written. Once per real change: a second ``init`` that
    changes nothing writes nothing (the ledger's state recorder compares with what it already holds).
    """
    from agentgovern.clock import SystemClock, TimeGuard  # noqa: PLC0415
    from agentgovern.config import load_default  # noqa: PLC0415
    from agentgovern.context import HarnessName  # noqa: PLC0415
    from agentgovern.doctor import HIGH_WATER_FILE  # noqa: PLC0415
    from agentgovern.record.ledger.state import emit_state_change  # noqa: PLC0415
    from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415

    store = project_dir / STORE_NAME
    config = load_default(cwd=project_dir, home=home, env=env, flags={}).config
    guard = TimeGuard(SystemClock(), store / HIGH_WATER_FILE)
    with open_ledger(store, config, guard=guard) as ledger:
        emit_state_change(ledger, "recorder-installed", HarnessName.CLAUDE_CODE.value, None, mode)


def removed_hooks(project_dir: Path, paths: Iterable[Path]) -> bool:
    """True when ``paths`` holds the project-scope Claude Code settings file (an uninstall restores it)."""
    target = settings_path(project_dir)
    return any(p == target for p in paths)


def record_uninstalled(project_dir: Path, *, env: Mapping[str, str], home: Path) -> None:
    """Write ``recorder-uninstalled`` for ``claude_code`` (mirrors :func:`record_installed`, M2-CR-CC-11).

    Called by ``uninstall`` after the files are restored. The store and its ledger stay behind.
    """
    from agentgovern.clock import SystemClock, TimeGuard  # noqa: PLC0415
    from agentgovern.config import load_default  # noqa: PLC0415
    from agentgovern.context import HarnessName  # noqa: PLC0415
    from agentgovern.doctor import HIGH_WATER_FILE  # noqa: PLC0415
    from agentgovern.record.ledger.state import emit_state_change  # noqa: PLC0415
    from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415

    store = project_dir / STORE_NAME
    config = load_default(cwd=project_dir, home=home, env=env, flags={}).config
    guard = TimeGuard(SystemClock(), store / HIGH_WATER_FILE)
    with open_ledger(store, config, guard=guard) as ledger:
        harness = HarnessName.CLAUDE_CODE.value
        emit_state_change(ledger, "recorder-uninstalled", harness, "installed", "absent")


def entries(settings: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Agentgovern's hook entries in a parsed settings object (used by tests and ``doctor``)."""
    found: list[dict[str, Any]] = []
    for groups in settings.get("hooks", {}).values():
        for group in groups:
            if _is_ours(group):
                found.extend(group["hooks"])
    return found
