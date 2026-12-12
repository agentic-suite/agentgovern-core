"""``agentgovern doctor``: ordered, read-only health checks (0.13, X-3, design base §12.2).

A check is a function of a ``DoctorContext`` that returns ``(status, detail, fix)``. Checks run in
``order``; one that raises becomes a ``fail`` with a fixed message, so no traceback and no value from
the exception ever reaches output. Every detail and fix passes through the redactor.

``doctor`` never creates, writes or chmods anything: the store, the runtime directory and the
high-water file are only inspected. Exit code: 4 (``FAIL_CLOSED``) on any ``fail``; ``warn`` is 0.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal

from agentgovern.clock import Clock, SystemClock, TimeGuard
from agentgovern.config import SYSTEM_PATH, EffectiveConfig, load_default
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import OWN_STORE_FIX, StoreResolution, check_modes, resolve_store, store_owner_error
from agentgovern.redact import DEFAULT
from agentgovern.service.socket import runtime_dir_path

Status = Literal["ok", "warn", "fail"]
Outcome = tuple[Status, str, str | None]

SCHEMA = "agentgovern.doctor.v1"
#: Where the persisted wall-time high-water mark lives, relative to the store (design base §9).
HIGH_WATER_FILE = "high-water"
MIN_FREE_BYTES = 100 * 1024 * 1024
SUPPORTED_PYTHON = ((3, 11), (3, 13))
INTERNAL_DETAIL = "internal error in check"
INTERNAL_FIX = "Run agentgovern doctor again; if it repeats, report a bug and do not paste secrets"
#: Checks that read inside the store. They do not run when another OS user owns it (AP-79).
READS_STORE = frozenset(
    {"store.modes", "keys.files", "keys.ledger", "ledger.chain", "clock.skew", "hooks.claude_code.drift"}
)


@dataclass(frozen=True)
class CheckResult:
    id: str
    status: Status
    detail: str
    fix: str | None


@dataclass(frozen=True)
class Check:
    id: str
    order: int
    explain: str
    fn: Callable[[DoctorContext], Outcome]


def _no_probe() -> str | None:
    return None


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _installed_langgraph() -> Mapping[str, str | None]:
    from importlib import metadata  # noqa: PLC0415

    found: dict[str, str | None] = {}
    for dist in ("langgraph", "langgraph-prebuilt"):
        try:
            found[dist] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            found[dist] = None
    return found


@dataclass(frozen=True)
class DoctorContext:
    """Everything a check may look at, injected so checks run against tmp dirs and fakes."""

    store: StoreResolution
    env: Mapping[str, str]
    cwd: Path
    home: Path
    clock: Clock
    config: EffectiveConfig | None
    config_error: AgentgovernError | None
    runtime_dir: Path
    uid: int
    python: tuple[int, int]
    platform: str
    free_bytes: Callable[[Path], int] = _free_bytes
    #: Directories that may hold Claude Code managed settings (read-only). Empty: none are read.
    managed_dirs: tuple[Path, ...] = ()
    #: Harness version probe (Q22); ``None`` means "cannot be read". Inert unless the CLI injects it.
    claude_probe: Callable[[], str | None] = _no_probe
    #: Installed ``langgraph`` and ``langgraph-prebuilt`` versions (``None``: not installed). Read-only.
    langgraph_versions: Callable[[], Mapping[str, str | None]] = _installed_langgraph
    #: The system config file the config was loaded with; the ladder preview reads the same trusted layers.
    system_config: Path | None = None


def build_context(  # noqa: PLR0913 - every input is an injected fact about the environment
    *,
    env: Mapping[str, str],
    cwd: Path,
    home: Path,
    clock: Clock | None = None,
    flag: Path | None = None,
    system: Path | None = SYSTEM_PATH,
    managed_dirs: tuple[Path, ...] = (),
    claude_probe: Callable[[], str | None] = _no_probe,
    langgraph_versions: Callable[[], Mapping[str, str | None]] = _installed_langgraph,
) -> DoctorContext:
    """Resolve the store, load the config (keeping the error) and the runtime directory path."""
    store = resolve_store(flag=flag, env=env, cwd=cwd, home=home)
    uid = os.getuid()
    config: EffectiveConfig | None = None
    # AP-79: a store another user owns is not read, so its config is not loaded; ``store.owner`` says why.
    error: AgentgovernError | None = store_owner_error(store.path, uid)
    if error is None:
        try:
            config = load_default(cwd=cwd, home=home, env=env, flags={}, home_flag=flag, system=system)
        except AgentgovernError as exc:
            error = exc
    return DoctorContext(
        store=store,
        env=env,
        cwd=cwd,
        home=home,
        clock=clock or SystemClock(),
        config=config,
        config_error=error,
        runtime_dir=runtime_dir_path(dict(env)),
        uid=uid,
        python=(sys.version_info.major, sys.version_info.minor),
        platform=sys.platform,
        managed_dirs=managed_dirs,
        claude_probe=claude_probe,
        langgraph_versions=langgraph_versions,
        system_config=system,
    )


# --- helpers ---------------------------------------------------------------------------------


def _quote(path: Path) -> str:
    return shlex.quote(str(path))


def _nearest_existing(path: Path) -> Path:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return path  # pragma: no cover - the filesystem root always exists


# --- the checks ------------------------------------------------------------------------------


def check_config(ctx: DoctorContext) -> Outcome:
    if ctx.config_error is not None:
        if ctx.config_error.reason == "store_not_owned":
            return "fail", ctx.config_error.message, OWN_STORE_FIX
        return (
            "fail",
            ctx.config_error.message,
            "Correct the value named above, then run agentgovern doctor again",
        )
    assert ctx.config is not None  # noqa: S101 - build_context sets exactly one of the two
    return "ok", f"config loads (digest {ctx.config.digest})", None


def check_store_resolved(ctx: DoctorContext) -> Outcome:
    return "ok", f"{ctx.store.path} ({ctx.store.source})", None


def check_store_owned(ctx: DoctorContext) -> Outcome:
    """One store belongs to one OS user: the owner of its directory (AP-79, ``store_not_owned``)."""
    error = store_owner_error(ctx.store.path, ctx.uid)
    if error is not None:
        return "fail", f"store_not_owned: {error.message}", OWN_STORE_FIX
    if not ctx.store.path.is_dir():
        return "ok", "not created yet; the user who creates it owns it", None
    return "ok", f"{ctx.store.path} is owned by you (uid {ctx.uid})", None


def check_store_writable(ctx: DoctorContext) -> Outcome:
    store = ctx.store.path
    fix = "Pick a writable directory with --home or AGENTGOVERN_HOME"
    if store.exists():
        if not store.is_dir():
            return "fail", f"{store} exists and is not a directory", fix
        if not os.access(store, os.W_OK | os.X_OK):
            return "fail", f"{store} is not writable", fix
        return "ok", f"{store} is writable", None
    parent = _nearest_existing(store)
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        return "fail", f"{store} does not exist and {parent} is not writable", fix
    return "ok", f"not created yet; {parent} is writable, so init can create it", None


def check_store_modes(ctx: DoctorContext) -> Outcome:
    if not ctx.store.path.is_dir():
        return "ok", "not created yet", None
    findings = check_modes(ctx.store.path)
    if not findings:
        return "ok", "every entry is owner-only and owned by you", None
    shown = findings[:5]
    more = f" (+{len(findings) - len(shown)} more)" if len(findings) > len(shown) else ""
    detail = f"{len(findings)} entries are loose or not yours: " + ", ".join(
        f"{f.path.name} is {f.mode:o}" for f in shown
    )
    return "warn", detail + more, "; ".join(f.fix for f in shown) + more


def check_disk_free(ctx: DoctorContext) -> Outcome:
    where = _nearest_existing(ctx.store.path)
    free = ctx.free_bytes(where)
    mib = free // (1024 * 1024)
    if free < MIN_FREE_BYTES:
        return (
            "warn",
            f"{mib} MiB free, below the 100 MiB minimum",
            f"Free space on the disk that holds {where}",
        )
    return "ok", f"{mib} MiB free", None


def check_sockets(ctx: DoctorContext) -> Outcome:
    path = ctx.runtime_dir
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "ok", f"not created yet: {path}", None
    except PermissionError:
        # `sudo -u other` keeps XDG_RUNTIME_DIR, which then names another user's 0700 directory.
        return (
            "fail",
            f"runtime directory {path} cannot be read: a directory above it is not yours",
            "Point XDG_RUNTIME_DIR at a directory you own",
        )
    if not stat.S_ISDIR(info.st_mode):
        return "fail", f"runtime path is not a directory: {path}", f"Move {_quote(path)} aside"
    if info.st_uid != ctx.uid:
        return (
            "fail",
            f"runtime directory {path} is owned by uid {info.st_uid}, not {ctx.uid}",
            "Remove it as its owner, or point XDG_RUNTIME_DIR at a directory you own",
        )
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o077:
        return (
            "fail",
            f"runtime directory {path} has loose mode {mode:04o}",
            f"chmod 700 {_quote(path)}",
        )
    return "ok", f"{path} is owner-only", None


def check_clock(ctx: DoctorContext) -> Outcome:
    path = ctx.store.path / HIGH_WATER_FILE
    guard = TimeGuard(ctx.clock, path)  # loading only; now() is never called, so nothing is written
    if guard.load_error is not None:
        return (
            "warn",
            f"{guard.load_error}; the clock guard has no protection until the next write",
            f"Inspect {_quote(path)}; agentgovern replaces it on its next write",
        )
    high = guard.high_water
    if high is None:
        return "ok", "no high-water mark yet (first run)", None
    tolerance = ctx.config.config.clock.skew_tolerance_s if ctx.config is not None else 60
    behind = high - ctx.clock.now()
    if behind > timedelta(seconds=tolerance):
        return (
            "warn",
            f"wall clock is {int(behind.total_seconds())} s behind the high-water mark "
            f"(tolerance {tolerance} s)",
            "Correct the system clock; effective time never goes backward, so deadlines stay safe",
        )
    return "ok", f"wall clock is within {tolerance} s of the high-water mark", None


def check_python(ctx: DoctorContext) -> Outcome:
    low, high = SUPPORTED_PYTHON
    version = f"{ctx.python[0]}.{ctx.python[1]}"
    supported = f"{low[0]}.{low[1]} to {high[0]}.{high[1]}"
    if ctx.python < low:
        return "fail", f"Python {version} is too old (supported {supported})", f"Install Python {supported}"
    if ctx.python > high:
        return "warn", f"Python {version} is newer than tested ({supported})", f"Use Python {supported}"
    return "ok", f"Python {version}", None


def check_os(ctx: DoctorContext) -> Outcome:
    if ctx.platform == "darwin" or ctx.platform.startswith("linux"):
        return "ok", ctx.platform, None
    return (
        "fail",
        f"{ctx.platform} is not supported; agentgovern runs on macOS and Linux",
        "Use macOS or Linux (WSL2 counts as Linux)",
    )


def check_key_files(ctx: DoctorContext) -> Outcome:
    """Every key under ``secrets/`` has a readable record, a private file at 0600 that matches it."""
    from agentgovern.record.sign.keys import SECRETS_DIR, load_private, read_record  # noqa: PLC0415

    base = ctx.store.path / SECRETS_DIR
    if not base.is_dir():
        return "ok", "no keys yet", None
    bad: list[str] = []
    count = 0
    for meta in sorted(base.glob("key-*.json")):
        key_id = meta.stem.removeprefix("key-")
        count += 1
        try:
            read_record(ctx.store.path, key_id)
            load_private(ctx.store.path, key_id)
        except AgentgovernError:
            bad.append(meta.stem)
    for pem in sorted(base.glob("key-*.pem")):
        if not pem.with_suffix(".json").exists():
            bad.append(pem.stem)
    if bad:
        return (
            "fail",
            f"{len(bad)} signing key(s) are unusable: " + ", ".join(bad[:5]),
            f"Check mode 0600 and contents of those files under {_quote(base)}; restore from a backup",
        )
    return "ok", f"{count} signing key(s) are readable and owner-only", None


def check_ledger_key(ctx: DoctorContext) -> Outcome:
    """A usable ``ledger`` key must exist once the store exists (Q19); an unusable one is a failure."""
    from agentgovern.record.sign.keys import is_pending, load_private, scan_keys  # noqa: PLC0415

    if not ctx.store.path.is_dir():
        return "ok", "not created yet", None
    restore = "Restore the key from a backup; no second key is made while one is unreadable"
    try:
        found = scan_keys(ctx.store.path)
        if found.unreadable:
            names = ", ".join(f"key-{key_id}" for key_id in found.unreadable[:5])
            return "fail", f"unreadable signing key(s), so nothing is signed: {names}", restore
        made = [r for r in found.records if r.purpose == "ledger"]
        keys = [r for r in made if not is_pending(ctx.store.path, r.key_id)]
        if made and not keys:
            return "fail", "the only ledger key is pending an unfinished rotation", restore
        if not keys:
            return (
                "warn",
                "no ledger signing key; checkpoints are written unsigned",
                "Run agentgovern init to create the ledger key",
            )
        load_private(ctx.store.path, keys[-1].key_id)
    except AgentgovernError as exc:
        return "fail", f"the ledger key cannot be used: {exc.message}", restore
    return "ok", f"ledger key {keys[-1].key_id[:12]} (created {keys[-1].created_at})", None


def check_ledger_chain(ctx: DoctorContext) -> Outcome:
    """Read-only chain, checkpoint and segment-seal verification of the ledger (design §2.2, §8.3)."""
    from agentgovern.record.ledger import checkpoint  # noqa: PLC0415 - lazy: doctor stays cheap to import

    folder = ctx.store.path / "ledger"
    if not folder.is_dir():
        return "ok", "no ledger yet", None
    for name in (checkpoint.CHECKPOINT_DIR, "torn"):
        if (folder / name).is_symlink():
            return (
                "fail",
                f"ledger/{name} is a symbolic link, which the writer refuses",
                f"Replace {_quote(folder / name)} with a real 0700 directory",
            )
    found = checkpoint.check_directory(folder)
    if found.unreadable:
        return (
            "fail",
            f"the ledger cannot be read ({found.unreadable})",
            f"Check the files under {_quote(folder)}; agentgovern never repairs a ledger",
        )
    if found.breaks:
        return (
            "fail",
            "ledger chain is broken: " + checkpoint.describe(found.breaks),
            "Run agentgovern verify for the full report; the writer stops and never repairs a chain",
        )
    if found.kind == "none" or not found.records:
        return "ok", "the ledger is empty", None
    detail = (
        f"{found.records} records, {_count(found.checkpoints, 'checkpoint')}, "
        f"{_count(found.seals, 'sealed segment')}, chain intact"
    )
    return "ok", detail, None


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


# --- Claude Code intake checks (2.21, design/intake.md §23) ----------------------------------


def _enforce(ctx: DoctorContext) -> bool:
    return ctx.config is not None and ctx.config.config.capture.enforce


def check_hooks_installed(ctx: DoctorContext) -> Outcome:
    from agentgovern.intake.claude_code.health import inspect_install  # noqa: PLC0415

    paths = (ctx.cwd / ".claude" / "settings.local.json", ctx.home / ".claude" / "settings.json")
    report = inspect_install(paths, enforce=_enforce(ctx))
    if not report.files:
        return "warn", "no agentgovern hooks in the Claude Code settings files", "Run agentgovern init"
    problems: list[str] = []
    if report.missing_events:
        problems.append("missing events: " + ", ".join(report.missing_events))
    if not report.guard_ok:
        problems.append("the PreToolUse guard hook is missing or lacks onFailure block")
    if problems:
        return "fail", "; ".join(problems), "Run agentgovern init again"
    return "ok", "every hook event is installed in " + ", ".join(p.name for p in report.files), None


def check_hooks_effective(ctx: DoctorContext) -> Outcome:
    from agentgovern.intake.claude_code.health import managed_report  # noqa: PLC0415

    report = managed_report(ctx.managed_dirs)
    if report.blocking:
        return (
            "fail",
            "blocked by managed policy: " + ", ".join(report.blocking) + "; these hooks do not run",
            "Ask the administrator who owns the managed settings to allow agentgovern hooks",
        )
    if report.unreadable:
        return (
            "warn",
            "unknown: a managed settings file cannot be read; confirmed only when a hook frame arrives",
            None,
        )
    return (
        "ok",
        "no local managed policy blocks hooks; server-managed or MDM settings cannot be read here, "
        "so this is confirmed only when a hook frame arrives",
        None,
    )


def check_hooks_version(ctx: DoctorContext) -> Outcome:
    from packaging.specifiers import SpecifierSet  # noqa: PLC0415
    from packaging.version import InvalidVersion, Version  # noqa: PLC0415

    from agentgovern.intake.claude_code.adapter import ClaudeCodeAdapter  # noqa: PLC0415

    tested = ClaudeCodeAdapter.manifest.tested_versions
    raw = ctx.claude_probe()
    try:
        version = Version(raw) if raw else None
    except InvalidVersion:
        version = None
    if version is None:
        return "warn", f"unknown: the Claude Code version cannot be read (tested {tested})", None
    spec = SpecifierSet(tested)
    if version in spec:
        return "ok", f"Claude Code {version} is in the tested range {tested}", None
    detail = f"Claude Code {version} is outside the tested range {tested} (adapter_degraded)"
    below = any(s.operator in {">=", ">"} and version < Version(s.version) for s in spec)
    if below and _enforce(ctx):
        return "fail", detail + "; guard mode needs onFailure block", "Upgrade Claude Code"
    return "warn", detail, "Use a Claude Code version inside the tested range"


def check_hooks_drift(ctx: DoctorContext) -> Outcome:
    from agentgovern.intake.claude_code.health import drift_fields  # noqa: PLC0415

    examined, unknown = drift_fields(ctx.store.path / "spool" / "hook")
    if unknown:
        return (
            "warn",
            f"recent frames ({examined}) carried fields the adapter does not know: " + ", ".join(unknown[:8]),
            "The harness may have changed its hook input; check the adapter and the compatibility table",
        )
    return "ok", f"no unknown fields in {examined} recent frames", None


def check_langgraph_version(ctx: DoctorContext) -> Outcome:
    from agentgovern.intake.langgraph.adapter import (  # noqa: PLC0415
        PREBUILT_RANGE,
        TESTED_RANGE,
        adapter_status,
    )

    versions = dict(ctx.langgraph_versions())
    if all(v is None for v in versions.values()):
        return "ok", "LangGraph is not installed; the optional langgraph extra is not in use", None
    status = adapter_status(versions)
    if status.degraded:
        return (
            "warn",
            f"{status.reason} (adapter_degraded)",
            f"Install langgraph {TESTED_RANGE} and langgraph-prebuilt {PREBUILT_RANGE}",
        )
    return "ok", f"LangGraph is in the tested range {TESTED_RANGE}", None


def _user_config_dir(ctx: DoctorContext) -> Path:
    """The user layer's directory, as ``config.load_default`` resolves it."""
    if ctx.store.source == "flag":
        return ctx.store.path
    home = ctx.env.get("AGENTGOVERN_HOME")
    return Path(home) if home else ctx.home / ".agentgovern"


def _project_config_dir(ctx: DoctorContext, user_dir: Path) -> Path | None:
    found = resolve_store(flag=None, env={}, cwd=ctx.cwd, home=ctx.home)
    return found.path if found.source == "project" and found.path != user_dir else None


def check_approval_ladder(ctx: DoctorContext) -> Outcome:
    """The escalation ladder per class, validated and previewed (design/approve.md §15.4, K21, Q14 (b))."""
    from agentgovern.approve.escalation import (  # noqa: PLC0415 - approve stays out of the base import
        ladder_preview,
        ladders,
        terminal_only_ladders,
    )
    from agentgovern.config import approval_routing  # noqa: PLC0415

    if ctx.config_error is not None:
        return (
            "warn",
            "escalation ladders were not previewed because the config does not load",
            "Fix config.loads first, then run agentgovern doctor again",
        )
    user_dir = _user_config_dir(ctx)
    project = _project_config_dir(ctx, user_dir)
    try:
        routing = approval_routing(
            system=ctx.system_config,
            user_dir=user_dir,
            project=project / "config.toml" if project is not None else None,
            env=ctx.env,
        )
        for klass in ladders(routing):
            routing.validate(klass.name)
    except AgentgovernError as exc:
        return "fail", exc.message, "Correct the ladder in the user config, then run agentgovern doctor again"
    preview = ladder_preview(routing)
    if not preview:
        return "ok", "no approval class has an escalation ladder; every ask stays at tier 1", None
    same = terminal_only_ladders(routing)
    if same:
        return (
            "warn",
            f"every tier of {', '.join(same)} reaches the same terminal, so an escalation asks the same "
            f"place again (Q14): {' | '.join(preview)}",
            "Enable a second answering channel and list it on a later tier, or keep one tier",
        )
    return "ok", " | ".join(preview), None


def check_approval_roster(ctx: DoctorContext) -> Outcome:
    """Who answers each approval class, and whether the default roster is in use (AP-79, AP-24).

    With no roster configured for a class, its roster is the store owner: the one OS user who runs the
    daemon. That is by decision, not an error, and the check says so, so nobody is surprised by who can
    approve.
    """
    from agentgovern.config import approval_routing  # noqa: PLC0415 - approve stays out of the base import

    if ctx.config_error is not None:
        return (
            "warn",
            "approval rosters were not shown because the config does not load",
            "Fix config.loads first, then run agentgovern doctor again",
        )
    user_dir = _user_config_dir(ctx)
    project = _project_config_dir(ctx, user_dir)
    try:
        routing = approval_routing(
            system=ctx.system_config,
            user_dir=user_dir,
            project=project / "config.toml" if project is not None else None,
            env=ctx.env,
        )
    except AgentgovernError as exc:
        return "fail", exc.message, "Correct the roster in the user config, then run agentgovern doctor again"
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415

    me = principal_name(ctx.uid)
    others = sorted(
        {m for k in routing.classes.values() for t in k.tiers if not t.default for m in t.members} - {me}
    )
    if others:  # AP-79: in 0.1.0 only the store owner reaches the daemon, so these people can never answer
        return (
            "warn",
            f"a roster names {', '.join(f'`{m}`' for m in others)}, who can never answer in 0.1.0: only the "
            f"store owner `{me}` reaches the daemon, so a request that waits on them expires to deny "
            "(single-principal store, AP-79)",
            f"Name `{me}` on the roster, or remove the others; approvers other than the store owner come "
            "after 0.1.0",
        )
    using = sorted(k.name for k in routing.classes.values() if k.tiers[0].default)
    if not using:
        return "ok", "every approval class names a configured roster", None
    owner = next(k.tiers[0].members[0] for k in routing.classes.values() if k.tiers[0].default)
    return (
        "ok",
        f"{', '.join(using)} use the default roster: the store owner `{owner}` "
        "(single-principal store, AP-79)",
        "To name other approvers, define `approval.roster.<name>` in the user config "
        "and set `roster` on the class",
    )


CHECKS: tuple[Check, ...] = (
    Check(
        "config.loads",
        10,
        "Every command reads the layered config; a bad key must fail closed.",
        check_config,
    ),
    Check(
        "store.resolved",
        20,
        "Shows which store is in use and why, so you never edit the wrong one.",
        check_store_resolved,
    ),
    Check(
        "store.owner",
        25,
        "One store belongs to one OS user; a store another user owns is never read or written.",
        check_store_owned,
    ),
    Check(
        "store.writable", 30, "Records can only be kept if the store can be written.", check_store_writable
    ),
    Check(
        "store.modes",
        40,
        "The store holds sensitive records; it must be owner-only and yours.",
        check_store_modes,
    ),
    Check(
        "keys.files",
        45,
        "A signing key that is loose, unreadable or does not match its id cannot be trusted to sign.",
        check_key_files,
    ),
    Check(
        "keys.ledger",
        46,
        "Checkpoints are signed by the ledger key; without one they are written unsigned.",
        check_ledger_key,
    ),
    Check(
        "store.disk_free",
        50,
        "A full disk stops the ledger from recording, which fails closed.",
        check_disk_free,
    ),
    Check(
        "ledger.chain",
        55,
        "The ledger is the evidence; a broken chain, checkpoint or segment seal means it cannot be trusted.",
        check_ledger_chain,
    ),
    Check("sockets.dir_modes", 60, "Local sockets are only as private as their directory.", check_sockets),
    Check(
        "clock.skew",
        70,
        "Deadlines trust time; a clock behind its saved high-water mark is suspect.",
        check_clock,
    ),
    Check("python.version", 80, "Only the tested Python versions are supported.", check_python),
    Check("os.supported", 90, "Owner-only sockets and file modes need macOS or Linux.", check_os),
    Check(
        "hooks.claude_code.installed",
        100,
        "Hooks that init did not write, or that lost an event, record nothing.",
        check_hooks_installed,
    ),
    Check(
        "hooks.claude_code.effective",
        110,
        "A managed policy can switch hooks off; they must never be shown as installed then.",
        check_hooks_effective,
    ),
    Check(
        "hooks.claude_code.version",
        120,
        "The adapter is only tested against one range of Claude Code versions.",
        check_hooks_version,
    ),
    Check(
        "hooks.claude_code.drift",
        130,
        "Unknown hook input fields mean the harness changed under the adapter.",
        check_hooks_drift,
    ),
    Check(
        "adapters.langgraph.version",
        140,
        "The LangGraph adapter is only tested against one range of LangGraph versions.",
        check_langgraph_version,
    ),
    Check(
        "approve.ladder",
        150,
        "Escalation that exists only on paper never reaches anyone; the ladder is previewed and validated.",
        check_approval_ladder,
    ),
    Check(
        "approve.roster",
        160,
        "Who can approve is a decision; with no roster configured only the store owner can.",
        check_approval_roster,
    ),
)


# --- running and output ----------------------------------------------------------------------


def _clean(text: str) -> str:
    return DEFAULT.text(text).value


def run_checks(ctx: DoctorContext, checks: Sequence[Check] = CHECKS) -> list[CheckResult]:
    """Run ``checks`` in ``order``. Never raises; every string is redacted."""
    results: list[CheckResult] = []
    foreign = store_owner_error(ctx.store.path, ctx.uid) is not None
    for check in sorted(checks, key=lambda c: c.order):
        if foreign and check.id in READS_STORE:
            results.append(CheckResult(check.id, "warn", "not run: the store belongs to another user", None))
            continue
        try:
            status, detail, fix = check.fn(ctx)
        except Exception:  # a check must never take doctor down or leak its error
            status, detail, fix = "fail", INTERNAL_DETAIL, INTERNAL_FIX
        results.append(CheckResult(check.id, status, _clean(detail), _clean(fix) if fix else None))
    return results


def exit_code(results: Sequence[CheckResult]) -> ExitCode:
    return ExitCode.FAIL_CLOSED if any(r.status == "fail" for r in results) else ExitCode.OK


def explanations(checks: Sequence[Check] = CHECKS) -> dict[str, str]:
    return {c.id: c.explain for c in checks}


def document(results: Sequence[CheckResult], *, explain: bool = False) -> dict[str, object]:
    why = explanations()
    rows: list[dict[str, object]] = []
    for r in results:
        row: dict[str, object] = {"id": r.id, "status": r.status, "detail": r.detail, "fix": r.fix}
        if explain:
            row["explain"] = why.get(r.id, "")
        rows.append(row)
    return {"schema": SCHEMA, "checks": rows}


def render(results: Sequence[CheckResult], *, explain: bool = False, plain: bool = False) -> str:
    why = explanations()
    lines: list[str] = []
    for r in results:
        if plain:
            lines.append(f"{r.status}\t{r.id}\t{r.detail}")
            if r.fix:
                lines.append(f"fix\t{r.id}\t{r.fix}")
            if explain:
                lines.append(f"why\t{r.id}\t{why.get(r.id, '')}")
            continue
        lines.append(f"{r.status:<4}  {r.id}  {r.detail}")
        if r.fix:
            lines.append(f"    fix: {r.fix}")
        if explain:
            lines.append(f"    why: {why.get(r.id, '')}")
    return "\n".join(lines) + "\n"
