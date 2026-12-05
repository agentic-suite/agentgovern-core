"""Consent-first ``init`` and byte-for-byte ``uninstall`` (0.14, X-2, design base §12.3 and §8.3).

Flow: ``plan_init`` (pure, reads only) -> ``render_plan`` (what will be written, where, with diffs) ->
``apply_init`` (consent gate, then write). ``plan_uninstall`` / ``apply_uninstall`` mirror it.

Consent (PRD 19 §1): ``--dry-run`` writes nothing and wins over everything; with no TTY and no ``--yes``
nothing is written and ``confirmation_required`` (exit 4) is raised; with a TTY and no ``--yes`` the
``confirm`` callback decides; ``--yes`` skips the question. The caller prints ``render_plan`` first.

Backup (§8.3): before any target is touched the prior state of every path is saved to
``<store>/install/manifest.json`` (path, prior digest, prior mode, ``existed``) and the prior bytes to
``<store>/install/files/<n>`` (0600). A later ``init`` never rewrites an existing entry, so ``uninstall``
always restores the pre-agentgovern bytes. Writes are atomic and owner-only (0600; directories 0700).

Uninstall end state: every touched file is restored byte for byte with its prior mode, every file init
created is removed, then the manifest is removed, then the backups (the manifest goes first, so a run
that stopped before it can be repeated), then every directory init created, deepest first, but only if
empty. A non-empty directory (for example ``logs/`` after the log file was written) is kept and reported
in ``Result.kept``. A store directory that existed before ``init`` is never removed.

Policy files in the store's policy root that the plan did not write (``policy init --from-tools``, or the
owner's own) are the owner's policy. A policy file is a name the loader reads (``policy.toml``,
``tools.toml``, ``*.cedar``) or the marker a stopped ``policy init`` leaves; a README or ``.DS_Store`` is
not one. Uninstall keeps them, and it also keeps the files the plan wrote into that root (the ``init
--posture`` scaffold), neither removed nor restored from their saved copies, because the owner's files
load only with its ``policy.toml``. The plan names the policy root and each of init's files it keeps in
one line (design/decide.md §14). A root that holds no such file is undone like any other. The consent
prompt can wait, so the root is checked again before anything changes: if the keep decision would differ
now, nothing is changed (``init_conflict``). A policy root that cannot be read stops the plan with
``policy_unavailable``, never a traceback.

Profiles (PRD 05 X-2 names them; no PRD defines their settings, so M0 keeps the differences minimal and
they are config presets only, design §12.3). Order of precedence: profile < ``--posture`` < ``--set``.

=========== ================================================================
solo        ``policy.posture = balanced``
team        ``policy.posture = balanced``, ``retention.activity_days = 90``
compliance  ``policy.posture = strict``, ``retention.activity_days = 365``,
            ``retention.evidence_days = 365``
ci          ``policy.posture = strict``, ``log.level = WARNING``,
            ``retention.activity_days = 7``
=========== ================================================================

Policy scaffold (design/decide.md §12, Q29): with ``--posture`` init also writes ``policy.toml`` and
``posture.cedar`` (the preset) into ``<store>/policy/``, through this same plan. A policy file already
there with different bytes is the owner's: the plan is refused with ``init_conflict``. So is a scaffold
the engine would never read, because ``AGENTGOVERN_POLICY_PATH`` names another root (§9.1).

Extension point: harness hook installation is M2. Register a planner in ``HARNESS_PLANNERS``; it gets
``(project_dir, profile, enforce)`` and returns more ``PlannedWrite`` items, which then go through the same
plan, consent, backup and uninstall path with no other change.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from agentgovern.canonical import sorted_json
from agentgovern.clock import SystemClock
from agentgovern.config import load_config
from agentgovern.errors import AgentgovernError
from agentgovern.layout import (
    M0_DIRS,
    create_file,
    ensure_dir,
    ensure_store,
    make_private_dir,
    safe_identifier,
    write_file_atomic,
)
from agentgovern.record.sign.checkpoints import store_has_ledger_key
from agentgovern.record.sign.keys import generate_key
from agentgovern.redact import redact_text

SCHEMA = "agentgovern.install.v1"
STORE_NAME = ".agentgovern"
#: The store's policy root, where ``init --posture`` writes the scaffold (design/decide.md §9.1, §12).
POLICY_DIR = "policy"

Profile = Literal["solo", "team", "compliance", "ci"]

PROFILES: dict[str, dict[str, Any]] = {
    "solo": {"policy.posture": "balanced"},
    "team": {"policy.posture": "balanced", "retention.activity_days": 90},
    "compliance": {
        "policy.posture": "strict",
        "retention.activity_days": 365,
        "retention.evidence_days": 365,
    },
    "ci": {"policy.posture": "strict", "log.level": "WARNING", "retention.activity_days": 7},
}


@dataclass(frozen=True)
class PlannedWrite:
    path: Path
    action: Literal["create", "modify"]
    new_bytes: bytes
    old_bytes: bytes | None
    diff: str


@dataclass(frozen=True)
class Plan:
    project_dir: Path
    store: Path
    profile: str
    writes: tuple[PlannedWrite, ...]
    #: Directories init will create (the store and M0 dirs that do not exist yet).
    new_dirs: tuple[Path, ...]
    #: True when init will create the installation's ``ledger`` signing key (design ledger §11.2, Q22).
    creates_ledger_key: bool = False


@dataclass(frozen=True)
class PlannedUndo:
    path: Path
    action: Literal["restore", "remove"]
    #: Bytes to restore (``None`` for ``remove``).
    prior_bytes: bytes | None
    prior_mode: int | None
    current_bytes: bytes | None
    diff: str
    backup: Path | None


@dataclass(frozen=True)
class UninstallPlan:
    project_dir: Path
    store: Path
    undo: tuple[PlannedUndo, ...]
    created_dirs: tuple[Path, ...]
    manifest: Path
    #: The store's policy root when it holds policy files the install plan did not write (``policy init
    #: --from-tools``, or the owner's own): they are the owner's policy, so uninstall leaves the root
    #: and those files in place and says so (design/decide.md §14, owner decision 2026-12-04).
    policy_kept: Path | None = None
    #: What the install plan wrote into a kept policy root (the ``init --posture`` scaffold). The
    #: owner's files there load only with it, so uninstall neither removes these nor restores a saved
    #: copy over them; their saved copies go with the install record (owner decision 2026-12-04).
    policy_kept_files: tuple[PlannedUndo, ...] = ()


@dataclass(frozen=True)
class Result:
    action: Literal["init", "uninstall"]
    dry_run: bool
    applied: bool
    #: Paths written (init) or restored/removed (uninstall).
    paths: tuple[Path, ...] = ()
    #: Directories uninstall left in place because they were not empty.
    kept: tuple[Path, ...] = ()


#: ``(project_dir, profile, enforce)``; ``enforce`` is the resolved ``[capture] enforce``.
HarnessPlanner = Callable[[Path, str, bool], list[PlannedWrite]]


def _claude_code_planner(project_dir: Path, profile: str, enforce: bool = False) -> list[PlannedWrite]:
    from agentgovern.intake.claude_code.install import plan_claude_code  # noqa: PLC0415 - avoids a cycle

    return plan_claude_code(project_dir, profile, enforce)


def _claude_code_paths(project_dir: Path) -> list[Path]:
    from agentgovern.intake.claude_code.install import settings_path  # noqa: PLC0415 - avoids a cycle

    return [settings_path(project_dir)]


#: Harness hook planners (design/intake.md §9.3). Claude Code's plans nothing unless the project uses it.
HARNESS_PLANNERS: list[HarnessPlanner] = [_claude_code_planner]

#: Paths a harness planner may write, known without reading the project (so ``uninstall`` still checks
#: the install record when a settings file was since edited, broken or deleted).
HARNESS_PATHS: list[Callable[[Path], list[Path]]] = [_claude_code_paths]

# ---------------------------------------------------------------------------- helpers


def _fail(reason: str, what: str, now: str, next_step: str) -> AgentgovernError:
    return AgentgovernError(reason, what=what, now=now, next_step=next_step)


def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _text(data: bytes | None) -> list[str]:
    return [] if data is None else data.decode("utf-8", errors="replace").splitlines(keepends=True)


def _diff(path: Path, old: bytes | None, new: bytes | None) -> str:
    return "".join(
        difflib.unified_diff(
            _text(old),
            _text(new),
            fromfile="/dev/null" if old is None else f"a/{path}",
            tofile="/dev/null" if new is None else f"b/{path}",
        )
    )


def _key(project_dir: Path, path: Path) -> str:
    try:
        return path.relative_to(project_dir).as_posix()
    except ValueError:
        raise _fail(
            "init_conflict",
            f"{path} is outside the project {project_dir}",
            "Nothing was written",
            "Install only writes inside the project directory",
        ) from None


def _from_key(project_dir: Path, key: str) -> Path:
    path = Path(key)
    if (
        not key
        or path.is_absolute()
        or ".." in path.parts
        or not (project_dir / path).resolve().is_relative_to(project_dir.resolve())
    ):
        raise _bad_manifest("an entry points outside the project")
    return project_dir / path


def _bad_manifest(why: str) -> AgentgovernError:
    return _fail(
        "init_conflict",
        f"The install record cannot be trusted ({why})",
        "Nothing was changed",
        "Restore .agentgovern/install from a backup, or remove it by hand once you have checked the files",
    )


def _no_link(path: Path, *, store: bool = False) -> None:
    """Refuse a symbolic link at ``path`` (``lstat``, so a link is never followed)."""
    if path.is_symlink():
        raise _fail(
            "init_conflict" if not store else "store_unwritable",
            f"{path} is a symbolic link",
            "Nothing was written",
            "Remove the link or replace it with a real directory or file, then run the command again",
        )


def _inside(project_dir: Path, path: Path) -> None:
    """The real location of ``path`` (links resolved) must stay inside the project."""
    if not path.resolve().is_relative_to(project_dir.resolve()):
        raise _fail(
            "init_conflict",
            f"{path} resolves to a location outside the project {project_dir}",
            "Nothing was written",
            "Remove the symbolic link in that path, then run the command again",
        )


def _check_store_tree(project_dir: Path, store: Path) -> None:
    """No link in the store, in the directories init creates, or in ``install/files``."""
    for path in (store, *(store / n for n in M0_DIRS), store / "install" / "files"):
        _no_link(path, store=True)
    _inside(project_dir, store)


_DIGEST = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_BACKUP = re.compile(r"files/[0-9]{1,9}", re.ASCII)
_MAX_MODE = 0o777
_LOOSE_BITS = 0o022  # group/other write
_EXEC_BITS = 0o111
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _allowed_outside_store(project_dir: Path) -> set[str]:
    """Paths a registered harness planner could plan for this project (any profile)."""
    keys: set[str] = set()
    for paths in HARNESS_PATHS:
        keys.update(_key(project_dir, p) for p in paths(project_dir))
    for planner in HARNESS_PLANNERS:
        for profile in PROFILES:
            try:
                keys.update(_key(project_dir, w.path) for w in planner(project_dir, profile, False))
            except AgentgovernError:
                continue  # a settings file that cannot be planned is no reason to distrust the record
    return keys


def _is_ident(part: str) -> bool:
    try:
        safe_identifier(part)
    except AgentgovernError:
        return False
    return True


def _is_store_path(key: str) -> bool:
    parts = Path(key).parts
    return len(parts) >= 2 and parts[0] == STORE_NAME and parts[1] != "install"


def _mode_ok(key: str, mode: int) -> bool:
    """Group/other write is never restored; execute is restored only outside the store (a hook file)."""
    return not mode & (_LOOSE_BITS | (_EXEC_BITS if _is_store_path(key) else 0))


def _entry_fields(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) != {"path", "existed", "digest", "mode", "backup"}:
        raise _bad_manifest("an entry has missing or unknown fields")
    if not isinstance(raw["path"], str) or not isinstance(raw["existed"], bool):
        raise _bad_manifest("an entry has a wrong field type")
    return raw


def _validate_entry(project_dir: Path, raw: object, allowed: set[str]) -> dict[str, Any]:
    entry = _entry_fields(raw)
    key = entry["path"]
    _from_key(project_dir, key)
    if not _is_store_path(key) and key not in allowed:
        raise _bad_manifest("an entry names a path init never writes")
    if not entry["existed"]:
        if entry["digest"] is not None or entry["mode"] is not None or entry["backup"] is not None:
            raise _bad_manifest("an entry for a created file carries prior state")
        return entry
    digest, mode, backup = entry["digest"], entry["mode"], entry["backup"]
    if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
        raise _bad_manifest("an entry has a malformed digest")
    if not isinstance(backup, str) or _BACKUP.fullmatch(backup) is None:
        raise _bad_manifest("an entry has a backup path outside install/files")
    if isinstance(mode, bool) or not isinstance(mode, int) or not 0 <= mode <= _MAX_MODE:
        raise _bad_manifest("an entry has a malformed mode")
    if not _mode_ok(key, mode):
        raise _bad_manifest("an entry has an executable or group/other-writable mode")
    return entry


def _validate_manifest(project_dir: Path, data: dict[str, Any]) -> list[dict[str, Any]]:
    allowed = _allowed_outside_store(project_dir)
    harness_dirs = {Path(k).parent.as_posix() for k in allowed if Path(k).parent != Path()}
    entries = [_validate_entry(project_dir, e, allowed) for e in data["entries"]]
    if len({e["path"] for e in entries}) != len(entries):
        raise _bad_manifest("a path is listed twice")
    for d in data["created_dirs"]:
        if not isinstance(d, str):
            raise _bad_manifest("a directory entry has a wrong type")
        parts = Path(d).parts
        if d in harness_dirs:
            continue
        if not parts or parts[0] != STORE_NAME or not all(_is_ident(p) for p in parts[1:]):
            raise _bad_manifest("a directory entry is outside the store")
        _from_key(project_dir, d)
    return entries


# ---------------------------------------------------------------------------- config text


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return "[" + ", ".join(json.dumps(v, ensure_ascii=True) for v in value) + "]"
    raise _fail(
        "config_invalid",
        f"The value {value!r} cannot be written to config",
        "Nothing was written",
        "Use a string, integer, boolean or list of strings",
    )


def _render_config(profile: str, settings: Mapping[str, Any]) -> bytes:
    sections: dict[tuple[str, ...], dict[str, Any]] = {}
    for dotted, value in settings.items():
        parts = dotted.split(".")
        if not all(_is_ident(p) for p in parts):
            raise _fail(
                "config_invalid",
                f"The config key {dotted!r} is not valid",
                "Nothing was written",
                "Use keys made of letters, digits, underscore and hyphen, joined by dots",
            )
        sections.setdefault(tuple(parts[:-1]), {})[parts[-1]] = value
    lines = [
        "# agentgovern config, written by `agentgovern init`.",
        f"# profile: {profile}",
        "# Strict: an unknown key or a secret literal is refused. Edit freely; `agentgovern config explain`",
        "# shows where each value comes from. `agentgovern uninstall` restores what was here before.",
    ]
    for parent in sorted(sections):
        lines.append("")
        if parent:
            lines.append("[" + ".".join(parent) + "]")
        for name in sorted(sections[parent]):
            lines.append(f"{name} = {_toml_value(sections[parent][name])}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _validate(data: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp) / "config.toml"
        candidate.write_bytes(data)
        load_config(system=None, user=None, project=candidate, env={}, flags={})


def _prior(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise _fail(
            "init_conflict",
            f"{path} exists and is not a regular file",
            "Nothing was written",
            "Move it aside or remove it, then run init again",
        )
    return path.read_bytes()


def _policy_scaffold(store: Path, posture: str, env: Mapping[str, str]) -> list[tuple[Path, bytes]]:
    """``policy.toml`` and ``posture.cedar`` for ``init --posture`` (design/decide.md §12, Q29).

    They go into the store's policy root. A file that is already there with the same bytes is planned
    like any other (uninstall then restores it); one with different bytes is the owner's policy, so the
    plan is refused with ``init_conflict`` and nothing is written. When ``AGENTGOVERN_POLICY_PATH``
    names another root, the engine reads that one (§9.1) and never this scaffold, and the plan writes
    only inside the project, so the plan is refused with ``init_conflict`` too.
    """
    from agentgovern.decide.policy.root import POLICY_PATH_ENV  # noqa: PLC0415 - lazy, as below
    from agentgovern.decide.posture import scaffold  # noqa: PLC0415 - lazy: plain init never needs it

    root = store / POLICY_DIR
    named = env.get(POLICY_PATH_ENV, "")
    if named and _elsewhere(Path(named), root, store.parent):
        raise _fail(
            "init_conflict",
            f"{POLICY_PATH_ENV} is set to {named}, so agentgovern reads the policy there and never the "
            f"{posture} scaffold init --posture would write in {root}",
            "Nothing was written",
            f"Unset {POLICY_PATH_ENV} and run init --posture again, or run init without --posture and "
            f"keep the policy in {named}",
        )
    _no_link(root, store=True)
    out: list[tuple[Path, bytes]] = []
    for name, data in scaffold(posture).items():
        path = root / name
        old = _prior(path)
        if old is not None and old != data:
            raise _fail(
                "init_conflict",
                f"{path} already exists and differs from the {posture} preset scaffold",
                "Nothing was written",
                "Keep your policy and run init without --posture, or move the file aside and run init "
                "again; agentgovern posture diff compares your rules with the preset",
            )
        out.append((path, data))
    return out


def _elsewhere(named: Path, root: Path, project_dir: Path) -> bool:
    """Whether ``named`` (relative to the project, as the CLI runs there) is another path than
    ``root``, compared with links resolved (a missing tail is kept as written)."""
    named = named if named.is_absolute() else project_dir / named
    return named.resolve() != root.resolve()


# ---------------------------------------------------------------------------- init


def plan_init(  # noqa: PLR0913 - one keyword per init input, keyword-only
    *,
    project_dir: Path,
    profile: str,
    posture: str | None = None,
    overrides: Mapping[str, Any],
    ledger_key: bool = False,
    env: Mapping[str, str] | None = None,
) -> Plan:
    """Build the plan. Reads the project, writes nothing. Config is validated before it is planned.

    ``ledger_key`` (the ``init`` command sets it, Q22) adds the creation of the ``ledger`` signing key
    when the store has none; uninstall never removes a key. ``env`` (default: the process environment)
    is read for ``AGENTGOVERN_POLICY_PATH`` when ``posture`` asks for the policy scaffold.
    """
    if profile not in PROFILES:
        raise _fail(
            "config_invalid",
            f"The profile {profile!r} is not known",
            "Nothing was written",
            "Use one of: " + ", ".join(PROFILES),
        )
    settings: dict[str, Any] = dict(PROFILES[profile])
    if posture is not None:
        settings["policy.posture"] = posture
    settings.update(overrides)
    store = project_dir / STORE_NAME
    _check_store_tree(project_dir, store)
    config_bytes = _render_config(profile, settings)
    _validate(config_bytes)
    targets = [(store / "config.toml", config_bytes)]
    enforce = settings.get("capture.enforce") is True
    for planner in HARNESS_PLANNERS:
        targets.extend((w.path, w.new_bytes) for w in planner(project_dir, profile, enforce))
    if posture is not None:  # the config validated it above
        targets.extend(_policy_scaffold(store, posture, os.environ if env is None else env))
    writes = []
    for path, new in targets:
        _key(project_dir, path)
        _inside(project_dir, path.parent)
        old = _prior(path)
        writes.append(
            PlannedWrite(path, "create" if old is None else "modify", new, old, _diff(path, old, new))
        )
    wanted = [store, *(store / name for name in M0_DIRS)]
    if posture is not None:
        wanted.append(store / POLICY_DIR)
    for path, _ in targets:  # a harness file may sit in a directory the project does not have yet
        for parent in reversed(path.parents):
            inside = parent != project_dir and parent.is_relative_to(project_dir)
            if inside and not parent.is_relative_to(store) and parent not in wanted:
                wanted.append(parent)
    return Plan(
        project_dir,
        store,
        profile,
        tuple(writes),
        tuple(d for d in wanted if not d.exists() and not d.is_symlink()),
        creates_ledger_key=ledger_key and not store_has_ledger_key(store),
    )


def render_plan(plan: Plan | UninstallPlan) -> str:
    """Every path, the action and the diffs, redacted, with control characters shown as ``\\xNN``."""
    lines: list[str] = []
    if isinstance(plan, Plan):
        lines.append(f"agentgovern init (profile {plan.profile}) will write:")
        lines += [f"  create directory {d}" for d in plan.new_dirs]
        for w in plan.writes:
            lines.append(f"  {w.action} {w.path}")
        lines.append(f"  save prior state under {plan.store / 'install'}")
        if plan.creates_ledger_key:
            lines.append(
                f"  create the ledger signing key under {plan.store / 'secrets'} (0600, never printed)"
            )
        for w in plan.writes:
            lines += ["", w.diff.rstrip("\n") if w.diff else f"(no changes to {w.path})"]
    else:
        lines.append("agentgovern uninstall will:")
        for u in plan.undo:
            lines.append(f"  {u.action} {u.path}")
        lines += [f"  remove directory {d} if empty" for d in plan.created_dirs]
        lines.append(f"  remove {plan.manifest} last")
        if plan.policy_kept is not None:
            lines.append(_keep_line(plan.policy_kept, plan.policy_kept_files))
        for u in plan.undo:
            lines += ["", u.diff.rstrip("\n") if u.diff else f"(no changes to {u.path})"]
    text = redact_text("\n".join(lines) + "\n")
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def _keep_line(root: Path, files: tuple[PlannedUndo, ...]) -> str:
    """The one line naming the kept policy root and each file of init's that stays in it."""
    line = f"  keep {root}: it holds policy files agentgovern init did not write"
    names = [u.path.relative_to(root).as_posix() for u in files if u.current_bytes is not None]
    if not names:
        return line
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    verb = "stays" if len(names) == 1 else "stay"
    return f"{line}; init's {listed} {verb} with them so that policy still loads"


def _gate(*, is_tty: bool, yes: bool, dry_run: bool, confirm: Callable[[str], bool], question: str) -> bool:
    """True when the caller may write. Raises ``confirmation_required`` without a TTY or ``--yes``."""
    if dry_run:
        return False
    if yes:
        return True
    if not is_tty:
        raise _fail(
            "confirmation_required",
            "No terminal is attached and --yes was not given",
            "Nothing was written",
            "Run it in a terminal, or add --yes after checking the plan with --dry-run",
        )
    return confirm(question)


def _load_manifest(store: Path) -> dict[str, Any] | None:
    path = store / "install" / "manifest.json"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise _bad_manifest("it is not a regular file")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise _bad_manifest("it is not valid JSON") from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise _bad_manifest("its schema is not recognised")
    if not isinstance(data.get("entries"), list) or not isinstance(data.get("created_dirs"), list):
        raise _bad_manifest("it is missing entries")
    return data


def _make_harness_dirs(plan: Plan) -> None:
    """Create the directories a harness file needs outside the store (``.claude/``), shallowest first."""
    for directory in plan.new_dirs:
        if not directory.is_relative_to(plan.store):
            _no_link(directory)
            directory.mkdir(exist_ok=True)  # the harness's own directory: default modes, like the harness


def _make_store_dirs(plan: Plan) -> None:
    """Create the store directories a planned file sits in (``policy/`` for the scaffold), 0700.

    ``ensure_dir`` refuses a symbolic link, so a link made after the plan is still never written through.
    """
    for w in plan.writes:
        parent = w.path.parent
        if parent != plan.store and parent.parent == plan.store:
            ensure_dir(plan.store, parent.name)


def apply_init(
    plan: Plan,
    *,
    is_tty: bool,
    yes: bool,
    dry_run: bool,
    confirm: Callable[[str], bool],
) -> Result:
    if not _gate(is_tty=is_tty, yes=yes, dry_run=dry_run, confirm=confirm, question="Write these files?"):
        return Result("init", dry_run, False)
    _check_store_tree(plan.project_dir, plan.store)
    modes: dict[Path, int] = {}
    for w in plan.writes:
        _inside(plan.project_dir, w.path.parent)
        if (
            _prior(w.path) != w.old_bytes
        ):  # the consent prompt can wait; an edit made meanwhile must not be lost
            raise _fail(
                "init_conflict",
                f"{w.path} changed after the plan was made",
                "Nothing was written",
                "Run init again to see the current plan",
            )
        if w.old_bytes is not None:
            modes[w.path] = stat.S_IMODE(w.path.lstat().st_mode)
            if not _mode_ok(_key(plan.project_dir, w.path), modes[w.path]):
                raise _fail(
                    "init_conflict",
                    f"{w.path} has a mode that uninstall could not restore safely",
                    "Nothing was written",
                    "Run chmod 644 on it, then run init again",
                )
    existing = _load_manifest(plan.store)
    if existing is not None:
        _validate_manifest(plan.project_dir, existing)
    ensure_store(plan.store)
    _make_store_dirs(plan)
    _make_harness_dirs(plan)
    install_dir = plan.store / "install"
    files_dir = install_dir / "files"
    created = [_key(plan.project_dir, d) for d in plan.new_dirs]
    if not files_dir.is_dir():
        make_private_dir(files_dir)
        created.append(_key(plan.project_dir, files_dir))
    manifest: dict[str, Any] = existing or {"schema": SCHEMA, "created_dirs": [], "entries": []}
    manifest["created_dirs"] = sorted({*manifest["created_dirs"], *created})
    known = {e["path"] for e in manifest["entries"]}
    number = len(manifest["entries"])
    for w in plan.writes:
        key = _key(plan.project_dir, w.path)
        if key in known:
            continue  # the ORIGINAL prior state stays; a later init never overwrites it
        number += 1
        entry: dict[str, Any] = {
            "path": key,
            "existed": w.old_bytes is not None,
            "digest": None,
            "mode": None,
            "backup": None,
        }
        if w.old_bytes is not None:
            name = f"files/{number}"
            create_file(install_dir / name, w.old_bytes)
            entry.update(digest=_sha(w.old_bytes), mode=modes[w.path], backup=name)
        manifest["entries"].append(entry)
    write_file_atomic(install_dir / "manifest.json", (sorted_json(manifest, indent=2) + "\n").encode())
    for w in plan.writes:
        write_file_atomic(w.path, w.new_bytes)
    if plan.creates_ledger_key and not store_has_ledger_key(plan.store):
        generate_key(plan.store, "ledger", SystemClock())  # self-attested; uninstall never removes it
    return Result("init", False, True, tuple(w.path for w in plan.writes))


# ---------------------------------------------------------------------------- uninstall


def plan_uninstall(project_dir: Path) -> UninstallPlan:
    """Read the manifest and the backups; refuses if there is nothing to restore or the record is altered."""
    store = project_dir / STORE_NAME
    manifest = _load_manifest(store)
    if manifest is None:
        raise _fail(
            "uninstall_nothing_to_restore",
            f"There is no install record under {store}",
            "Nothing was changed",
            "Run uninstall in the project where init was run",
        )
    _check_store_tree(project_dir, store)
    entries = _validate_manifest(project_dir, manifest)
    root = store / POLICY_DIR
    undo: list[PlannedUndo] = []
    for entry in entries:
        path = _from_key(project_dir, entry["path"])
        reading: AbstractContextManager[None] = (
            _reading_policy_root(root) if path.is_relative_to(root) else nullcontext()
        )
        with reading:
            _no_link(path)
            _inside(project_dir, path.parent)
            current = path.read_bytes() if path.is_file() else None
        if entry["existed"]:
            backup = store / "install" / entry["backup"]
            if backup.is_symlink() or not backup.is_file():
                raise _bad_manifest(f"the saved copy of {path} is missing")
            prior = backup.read_bytes()
            if _sha(prior) != entry["digest"]:
                raise _bad_manifest(f"the saved copy of {path} does not match its digest")
            undo.append(
                PlannedUndo(
                    path, "restore", prior, entry["mode"], current, _diff(path, current, prior), backup
                )
            )
        else:
            undo.append(PlannedUndo(path, "remove", None, None, current, _diff(path, current, None), None))
    dirs = tuple(_from_key(project_dir, d) for d in manifest["created_dirs"])
    kept = _policy_kept(store, {u.path for u in undo})
    held: list[PlannedUndo] = []
    if kept is not None:  # the owner's policy there loads only with init's files, so they stay too
        held = [u for u in undo if u.path.is_relative_to(kept)]
        undo = [u for u in undo if not u.path.is_relative_to(kept)]
    manifest_path = store / "install" / "manifest.json"
    return UninstallPlan(project_dir, store, tuple(undo), dirs, manifest_path, kept, tuple(held))


@contextmanager
def _reading_policy_root(root: Path) -> Iterator[None]:
    """An OSError while the policy root is read stops uninstall with an X-9 error, before any change."""
    try:
        yield
    except OSError as exc:
        raise _fail(
            "policy_unavailable",
            f"The policy root {root} could not be read ({type(exc).__name__})",
            "Nothing was changed",
            "Check that the directory and its files can be read, then run agentgovern uninstall again",
        ) from None


def _policy_kept(store: Path, planned: set[Path]) -> Path | None:
    """The store's policy root when it holds a policy file the install plan did not write, else None.

    A policy file is a name the loader reads (``policy.toml``, ``tools.toml``, ``*.cedar``) or the
    marker a stopped ``policy init`` leaves; a README or ``.DS_Store`` does not keep the root.
    """
    from agentgovern.decide.generate import PENDING  # noqa: PLC0415 - lazy: only uninstall needs it
    from agentgovern.decide.policy.load import policy_name  # noqa: PLC0415

    root = store / POLICY_DIR
    with _reading_policy_root(root):
        if root.is_symlink() or not root.is_dir():
            return None
        names = [p.name for p in root.iterdir() if p not in planned]
    return root if any(policy_name(n) or n == PENDING for n in names) else None


def apply_uninstall(
    plan: UninstallPlan,
    *,
    is_tty: bool,
    yes: bool,
    dry_run: bool,
    confirm: Callable[[str], bool],
) -> Result:
    if not _gate(is_tty=is_tty, yes=yes, dry_run=dry_run, confirm=confirm, question="Restore these files?"):
        return Result("uninstall", dry_run, False)
    planned = {u.path for u in (*plan.undo, *plan.policy_kept_files)}
    if _policy_kept(plan.store, planned) != plan.policy_kept:  # policy init may have run during the prompt
        raise _fail(
            "init_conflict",
            f"The policy root {plan.store / POLICY_DIR} changed after the plan was made",
            "Nothing was changed",
            "Run agentgovern uninstall again to see the current plan",
        )
    done: list[Path] = []
    for u in plan.undo:
        if u.prior_bytes is None or u.prior_mode is None:
            u.path.unlink(missing_ok=True)
        else:
            write_file_atomic(u.path, u.prior_bytes)
            os.chmod(u.path, u.prior_mode)
        done.append(u.path)
    plan.manifest.unlink()  # the manifest goes before the backups: an interrupted run can be repeated
    for u in (*plan.undo, *plan.policy_kept_files):
        if u.backup is not None:
            u.backup.unlink(missing_ok=True)
    kept: list[Path] = []
    for directory in sorted(plan.created_dirs, key=lambda d: len(d.parts), reverse=True):
        try:
            directory.rmdir()
        except FileNotFoundError:
            continue
        except OSError:
            kept.append(directory)
    return Result("uninstall", False, True, tuple(done), tuple(kept))


__all__ = [
    "HARNESS_PLANNERS",
    "PROFILES",
    "Plan",
    "PlannedUndo",
    "PlannedWrite",
    "Result",
    "UninstallPlan",
    "apply_init",
    "apply_uninstall",
    "plan_init",
    "plan_uninstall",
    "render_plan",
]
