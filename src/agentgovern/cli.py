"""The ``agentgovern`` command: one command registry for the whole product (PRD 19 §1, 0.2).

Every command in the PRD 19 command map is registered here once. The argparse parser, the
top-level help, shell completions and the man page are all generated from the registry, so a
name can never mean two things and the docs can never drift from the CLI.

A command that is registered but not built yet has a working ``--help``; running it says so and
exits 2 (``USAGE``) without doing anything (design/base.md §12.1, Q14).
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from agentgovern._version import OTEL_GENAI_SEMCONV, __version__
from agentgovern.errors import AgentgovernError, ExitCode, envelope, exit_code_doc, reason, reason_code_doc

#: Command groups, in the order of PRD 19 §1.
GROUPS: tuple[str, ...] = (
    "Setup",
    "Decide",
    "Approve",
    "Credentials",
    "Supply chain",
    "Files",
    "Stop",
    "Record",
    "Investigate",
    "Attack",
    "Service",
)

#: Groups where ``--yes`` may appear (PRD 19 §1: setup and destructive record operations only).
_YES_GROUPS = frozenset({"Setup", "Record"})

#: Set to any non-empty value to print the (redacted) traceback of an unexpected error.
DEBUG_ENV = "AGENTGOVERN_DEBUG"

Handler = Callable[[argparse.Namespace], int]


@dataclass(frozen=True)
class Command:
    """One registered command.

    ``read`` commands take ``--json``; ``writes`` commands take ``--dry-run``; ``yes`` adds
    ``--yes`` and is only legal for Setup commands and destructive Record commands.
    """

    path: tuple[str, ...]
    group: str
    summary: str
    read: bool = False
    writes: bool = False
    yes: bool = False
    destructive: bool = False
    handler: Handler | None = None
    options: tuple[tuple[str, str], ...] = ()  # command-specific store_true flags: (flag, help)
    values: tuple[tuple[str, str, bool], ...] = ()  # command-specific value flags: (flag, help, repeatable)
    positionals: tuple[tuple[str, str], ...] = ()  # required positional arguments: (name, help)

    def __post_init__(self) -> None:
        if self.yes and self.group not in _YES_GROUPS:
            raise ValueError(f"--yes is not allowed on {self.group} commands: {' '.join(self.path)}")
        if self.yes and self.group == "Record" and not self.destructive:
            raise ValueError(f"--yes on a Record command needs destructive=True: {' '.join(self.path)}")

    @property
    def name(self) -> str:
        return " ".join(self.path)


class CommandRegistry:
    """Ordered, duplicate-free set of commands."""

    def __init__(self) -> None:
        self._commands: dict[tuple[str, ...], Command] = {}

    def add(self, command: Command) -> None:
        if command.group not in GROUPS:
            raise ValueError(f"unknown group {command.group!r} for {command.name}")
        if command.path in self._commands:
            raise ValueError(f"duplicate command: {command.name}")
        self._commands[command.path] = command

    def all(self) -> tuple[Command, ...]:
        return tuple(self._commands.values())


# --- command handlers (imported lazily so `import agentgovern.cli` stays light) -------------


def _cmd_redact(args: argparse.Namespace) -> int:
    from agentgovern.canonical import sorted_json  # noqa: PLC0415
    from agentgovern.redact import DEFAULT  # noqa: PLC0415

    out = DEFAULT.text(sys.stdin.read())
    if args.json:
        receipts = [r.as_dict() for r in out.receipts]
        doc = {"schema": "agentgovern.redact.v1", "text": out.value, "receipts": receipts}
        print(sorted_json(doc))
    elif args.preview:
        if not out.receipts:
            print("nothing to redact")
        for r in out.receipts:
            print(f"{r.cls}\t{r.count}\t{r.rule_id}")
    else:
        sys.stdout.write(out.value)
    return ExitCode.OK


def _cmd_doctor(args: argparse.Namespace) -> int:
    from pathlib import Path  # noqa: PLC0415

    from agentgovern import doctor  # noqa: PLC0415
    from agentgovern.canonical import sorted_json  # noqa: PLC0415

    flag = Path(args.home) if getattr(args, "home", None) else None
    from agentgovern.intake.claude_code import health  # noqa: PLC0415

    ctx = doctor.build_context(
        env=dict(os.environ),
        cwd=Path.cwd(),
        home=Path.home(),
        flag=flag,
        managed_dirs=health.default_managed_dirs(sys.platform),
        claude_probe=health.probe_claude_version,
    )
    results = doctor.run_checks(ctx)
    if args.json:
        print(sorted_json(doctor.document(results, explain=args.explain)))
    else:
        sys.stdout.write(doctor.render(results, explain=args.explain, plain=args.plain))
    return doctor.exit_code(results)


def _cmd_verify(args: argparse.Namespace) -> int:
    from pathlib import Path  # noqa: PLC0415

    from agentgovern import layout  # noqa: PLC0415
    from agentgovern.record import verify  # noqa: PLC0415

    flag = Path(args.home) if getattr(args, "home", None) else None
    store = layout.resolve_store(flag=flag, env=dict(os.environ), cwd=Path.cwd(), home=Path.home())
    layout.check_store_owner(store.path)  # AP-79: nothing in another user's store is read
    from agentgovern.record.events import registry  # noqa: PLC0415
    from agentgovern.record.sign.trust import TrustStore, user_trust_dir  # noqa: PLC0415

    pin = Path(args.trust) if args.trust else None
    trust_error: AgentgovernError | None = None
    try:
        trust = TrustStore.load(store.path, user_trust_dir(dict(os.environ), Path.home()), pin=pin)
    except AgentgovernError as exc:
        if pin is not None:
            raise
        trust, trust_error = TrustStore(), exc  # trust nothing, then see whether the ledger verifies
    report = verify.verify_dir(
        store.path / "ledger",
        is_registered=registry.is_registered,
        run=args.run,
        children=not args.no_children,
        trust=trust,
        keys_dir=store.path,
    )
    if trust_error is not None:
        if report.exit_code == ExitCode.OK:
            raise trust_error
        sys.stderr.write(f"{trust_error}\n")
    sys.stdout.write(report.to_json() + "\n" if args.json else verify.render(report, plain=args.plain))
    return report.exit_code


def _stdin_is_tty() -> bool:
    return sys.stdin.isatty()


def _confirm(question: str) -> bool:
    return input(f"{question} [y/N] ").strip().lower() in {"y", "yes"}


def _parse_set(items: Sequence[str]) -> dict[str, Any]:
    """``--set KEY=VALUE`` pairs; values parse as TOML scalars, else stay strings."""
    from agentgovern.config import parse_toml  # noqa: PLC0415

    out: dict[str, Any] = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or not key.strip():
            raise AgentgovernError(
                "config_invalid",
                what=f"--set needs key=value, got {item!r}",
                now="Nothing was written",
                next_step="Use --set section.key=value, for example --set log.level=DEBUG",
            )
        try:
            out[key.strip()] = parse_toml(f"v = {raw.strip()}")["v"]
        except ValueError:
            out[key.strip()] = raw.strip()
    return out


def _declined_or_ok(result: Any, args: argparse.Namespace) -> int:  # noqa: ANN401 - install.Result
    """A declined confirmation is a refusal (FAIL_CLOSED), not success: scripts must see it."""
    if result.applied or args.dry_run:
        return ExitCode.OK
    raise AgentgovernError(
        "confirmation_required",
        what=f"The {result.action} confirmation was declined",
        now="Nothing was written and nothing was changed",
        next_step=f"Run agentgovern {result.action} again and answer y, or pass --yes",
    )


def _cmd_init(args: argparse.Namespace) -> int:
    from pathlib import Path  # noqa: PLC0415

    from agentgovern import install  # noqa: PLC0415

    overrides = _parse_set(args.set or [])
    if args.enforce:
        overrides["capture.enforce"] = True
    plan = install.plan_init(
        project_dir=Path.cwd(),
        profile=args.profile or "solo",
        posture=args.posture,
        overrides=overrides,
        ledger_key=True,
    )
    print(install.render_plan(plan))
    result = install.apply_init(
        plan, is_tty=_stdin_is_tty(), yes=args.yes, dry_run=args.dry_run, confirm=_confirm
    )
    if result.applied and not result.dry_run:
        from agentgovern.intake.claude_code import install as cc_install  # noqa: PLC0415

        if cc_install.wrote_hooks(plan.project_dir, plan.writes):
            cc_install.record_installed(
                plan.project_dir,
                env=dict(os.environ),
                home=Path.home(),
                mode="guard" if overrides.get("capture.enforce") is True else "record",
            )
    return _declined_or_ok(result, args)


def _cmd_uninstall(args: argparse.Namespace) -> int:
    from pathlib import Path  # noqa: PLC0415

    from agentgovern import install  # noqa: PLC0415

    plan = install.plan_uninstall(Path.cwd())
    print(install.render_plan(plan))
    result = install.apply_uninstall(
        plan, is_tty=_stdin_is_tty(), yes=args.yes, dry_run=args.dry_run, confirm=_confirm
    )
    if result.applied and not result.dry_run:
        from agentgovern.intake.claude_code import install as cc_install  # noqa: PLC0415

        if cc_install.removed_hooks(plan.project_dir, (u.path for u in plan.undo)):
            cc_install.record_uninstalled(plan.project_dir, env=dict(os.environ), home=Path.home())
    return _declined_or_ok(result, args)


def _cmd_rejects_list(args: argparse.Namespace) -> int:
    from agentgovern.record import rejects  # noqa: PLC0415

    return rejects.cmd_list(args)


def _cmd_rejects_inspect(args: argparse.Namespace) -> int:
    from agentgovern.record import rejects  # noqa: PLC0415

    return rejects.cmd_inspect(args)


def _cmd_rejects_requeue(args: argparse.Namespace) -> int:
    from agentgovern.record import rejects  # noqa: PLC0415

    return rejects.cmd_requeue(args)


def _cmd_rejects_clear(args: argparse.Namespace) -> int:
    from agentgovern.record import rejects  # noqa: PLC0415

    return rejects.cmd_clear(args)


def _cmd_check(args: argparse.Namespace) -> int:
    from agentgovern.decide.policy import check  # noqa: PLC0415

    return check.cmd_check(args)


def _cmd_posture_diff(args: argparse.Namespace) -> int:
    from agentgovern.decide import posture  # noqa: PLC0415

    return posture.cmd_diff(args)


def _cmd_explain(args: argparse.Namespace) -> int:
    from agentgovern.decide import explain  # noqa: PLC0415

    return explain.cmd_explain(args)


def _cmd_policy_sign(args: argparse.Namespace) -> int:
    from agentgovern.decide.signing import commands  # noqa: PLC0415

    return commands.cmd_sign(args)


def _cmd_policy_verify(args: argparse.Namespace) -> int:
    from agentgovern.decide.signing import commands  # noqa: PLC0415

    return commands.cmd_verify(args)


def _cmd_audit_query(args: argparse.Namespace) -> int:
    from agentgovern.decide import shadow  # noqa: PLC0415

    return shadow.cmd_query(args)


def _cmd_policy_init(args: argparse.Namespace) -> int:
    from agentgovern.decide import generate  # noqa: PLC0415

    return generate.cmd_init(args)


def _cmd_reload(args: argparse.Namespace) -> int:
    from agentgovern.service import daemon  # noqa: PLC0415

    return daemon.cmd_reload(args)


def _cmd_pending(args: argparse.Namespace) -> int:
    from agentgovern.approve import commands  # noqa: PLC0415

    return commands.cmd_pending(args)


def _cmd_approve(args: argparse.Namespace) -> int:
    from agentgovern.approve import commands  # noqa: PLC0415

    return commands.cmd_approve(args)


def _cmd_deny(args: argparse.Namespace) -> int:
    from agentgovern.approve import commands  # noqa: PLC0415

    return commands.cmd_deny(args)


def _cmd_channels(args: argparse.Namespace) -> int:
    from agentgovern.approve import commands  # noqa: PLC0415

    return commands.cmd_channels(args)


def _cmd_conformance_approvals(args: argparse.Namespace) -> int:
    from agentgovern.approve import commands  # noqa: PLC0415

    return commands.cmd_conformance_approvals(args)


_POLICY_ROOT_HELP = "policy root (default: AGENTGOVERN_POLICY_PATH, then <store>/policy)"
_POSTURES = "strict, balanced, permissive"


def _registry() -> CommandRegistry:  # noqa: PLR0915 - one flat table is the readable form
    reg = CommandRegistry()

    def add(  # noqa: PLR0913 - mirrors the Command fields
        path: str,
        group: str,
        summary: str,
        *,
        handler: Handler | None = None,
        options: tuple[tuple[str, str], ...] = (),
        values: tuple[tuple[str, str, bool], ...] = (),
        positionals: tuple[tuple[str, str], ...] = (),
        **kw: bool,
    ) -> None:
        cmd = Command(
            tuple(path.split()),
            group,
            summary,
            handler=handler,
            options=options,
            values=values,
            positionals=positionals,
            **kw,
        )
        reg.add(cmd)

    # Setup
    add(
        "init",
        "Setup",
        "Install agentgovern for this project (consent-first).",
        writes=True,
        yes=True,
        handler=_cmd_init,
        options=(("--enforce", "turn on enforcement (capture.enforce = true)"),),
        values=(
            ("--profile", "install profile: solo, team, compliance, ci (default solo)", False),
            ("--posture", "policy posture: strict, balanced, permissive", False),
            ("--set", "set a config key, KEY=VALUE (repeatable)", True),
        ),
    )
    add(
        "uninstall",
        "Setup",
        "Restore every file init changed.",
        writes=True,
        yes=True,
        handler=_cmd_uninstall,
    )
    add(
        "doctor",
        "Setup",
        "Run ordered health checks.",
        read=True,
        handler=_cmd_doctor,
        options=(("--explain", "say why each check exists"),),
    )
    add("config explain", "Setup", "Show the effective config and where each value came from.", read=True)
    add(
        "channels",
        "Setup",
        "List approval channels and their assurance.",
        read=True,
        handler=_cmd_channels,
    )
    add("selftest", "Setup", "Run the redaction and integrity self-tests.", read=True)
    add("runbook", "Setup", "Print the operational runbooks.", read=True)
    add("demo", "Setup", "Run a local demo in a scratch store.", writes=True, yes=True)
    # Decide
    add("evaluate", "Decide", "Decide one action.", read=True)
    add(
        "explain",
        "Decide",
        "Explain a decision.",
        read=True,
        handler=_cmd_explain,
        positionals=(("action_json", "the call as JSON (a golden-case call), or - for stdin"),),
        values=(("--policy", _POLICY_ROOT_HELP, False),),
    )
    add(
        "check",
        "Decide",
        "Check policy files.",
        read=True,
        handler=_cmd_check,
        options=(("--strict", "also count files the policy root ignores as findings"),),
        values=(("--policy", _POLICY_ROOT_HELP, False),),
    )
    add(
        "posture diff",
        "Decide",
        "Compare policy against its posture preset.",
        read=True,
        handler=_cmd_posture_diff,
        values=(
            ("--posture", f"preset to compare against: {_POSTURES} (default: the manifest posture)", False),
            ("--policy", _POLICY_ROOT_HELP, False),
        ),
    )
    add("compile", "Decide", "Compile policy to a harness-native artifact.", writes=True)
    add("test", "Decide", "Run policy tests.", read=True)
    add("lint", "Decide", "Lint policy.", read=True)
    for sub in ("validate", "test", "list", "info"):
        add(f"pack {sub}", "Decide", f"Rule packs: {sub}.", read=True)
    add("freeze declare", "Decide", "Declare a freeze window.", writes=True)
    add("freeze list", "Decide", "List freeze windows.", read=True)
    add("freeze lift", "Decide", "Lift a freeze window.", writes=True)
    add("manifest submit", "Decide", "Submit a task manifest.", writes=True)
    add("manifest show", "Decide", "Show a task manifest.", read=True)
    add("manifest revoke", "Decide", "Revoke a task manifest.", writes=True)
    add(
        "policy init",
        "Decide",
        "Generate policy from declared tools.",
        writes=True,
        handler=_cmd_policy_init,
        options=(("--check", "write nothing; exit 14 when anything is pending"),),
        values=(
            (
                "--from-tools",
                "module:object that lists the declared tools (imports and runs that module)",
                False,
            ),
            ("--posture", f"posture of a new scaffold: {_POSTURES}", False),
            ("--policy", _POLICY_ROOT_HELP, False),
        ),
    )
    add(
        "policy sign",
        "Decide",
        "Sign a policy change.",
        writes=True,
        handler=_cmd_policy_sign,
        options=(("--new-key", "create a policy signing key and print its public trust stanza"),),
        values=(
            ("--policy", _POLICY_ROOT_HELP, False),
            ("--key", "id of the policy signing key to sign with", False),
        ),
    )
    add(
        "policy verify",
        "Decide",
        "Verify policy signatures.",
        read=True,
        handler=_cmd_policy_verify,
        values=(
            ("--policy", _POLICY_ROOT_HELP, False),
            ("--trust", "a trust file to verify against instead of the usual trust sources", False),
        ),
    )
    add("rules list", "Decide", "List rules.", read=True)
    add("rules test", "Decide", "Test rules.", read=True)
    add("backtest", "Decide", "Replay recorded actions against a policy.", read=True)
    add("suggest-policy", "Decide", "Suggest policy from recorded activity.", read=True)
    add("draft", "Decide", "Draft a policy change.", writes=True)
    # Approve
    add("ask", "Approve", "Raise an approval request.", writes=True)
    add(
        "approve",
        "Approve",
        "Open a pending request's card and answer it with the keys.",
        writes=True,
        handler=_cmd_approve,
        positionals=(("request_id", "the request to open (req_ and 16 hex characters)"),),
    )
    add(
        "deny",
        "Approve",
        "Open a pending request's card and deny it.",
        writes=True,
        handler=_cmd_deny,
        positionals=(("request_id", "the request to open (req_ and 16 hex characters)"),),
        values=(("--reason", "why the request is denied (required for the irreversible class)", False),),
    )
    add("pending", "Approve", "List pending requests; open one.", read=True, handler=_cmd_pending)
    add("checkpoint", "Approve", "Wait for an approval in CI.", read=True)
    add("grant list", "Approve", "List grants.", read=True)
    add("grant revoke", "Approve", "Revoke a grant.", writes=True)
    add("approvers init", "Approve", "Write an approver roster.", writes=True)
    add("reload", "Approve", "Reload policy in the running daemon.", writes=True, handler=_cmd_reload)
    add("train", "Approve", "Practise approvals on sample requests.", read=True)
    add(
        "conformance approvals",
        "Approve",
        "Run the approval conformance suite.",
        read=True,
        handler=_cmd_conformance_approvals,
    )
    # Credentials
    for sub, w in (("ref", True), ("run", True), ("revoke", True), ("scan", False), ("import", True)):
        add(f"credential {sub}", "Credentials", f"Credentials: {sub}.", read=not w, writes=w)
    add("credential posture", "Credentials", "Report credential posture.", read=True)
    # Supply chain
    add("lock", "Supply chain", "Pin the agent supply chain.", writes=True)
    add("lock verify", "Supply chain", "Check pins for drift.", read=True)
    add("canary plant", "Supply chain", "Plant a canary.", writes=True)
    add("canary list", "Supply chain", "List canaries.", read=True)
    add("canary remove", "Supply chain", "Remove a canary.", writes=True)
    # Files
    add("snapshots list", "Files", "List pre-action file snapshots.", read=True)
    add("restore", "Files", "Restore files from a snapshot.", writes=True)
    # Stop
    add("run", "Stop", "Run an agent under a supervisor.")
    add("attach", "Stop", "Attach a supervisor to a running agent.")
    for mode in ("stop", "pause", "quarantine", "kill", "escalate", "resume", "lift"):
        add(mode, "Stop", f"Stop control: {mode}.")
    add("status", "Stop", "Show stop and run status.", read=True)
    add("rehearse", "Stop", "Rehearse a stop.")
    add("prove", "Stop", "Verify a stop receipt.", read=True)
    add("journal show", "Stop", "Show the stop journal.", read=True)
    add("journal verify", "Stop", "Verify the stop journal.", read=True)
    # Record
    add(
        "verify",
        "Record",
        "Verify the ledger chain offline.",
        read=True,
        handler=_cmd_verify,
        options=(("--no-children", "with --run, leave out child runs (joined through parent_run_id)"),),
        values=(
            ("--run", "limit the report to one run id and its child runs", False),
            (
                "--trust",
                "pin the trust file that decides which keys are accepted (ignores the repo and user files)",
                False,
            ),
        ),
    )
    add("import-segment", "Record", "Import a ledger segment.", writes=True)
    add("evidence", "Record", "Build an evidence bundle for a session.", writes=True)
    add("evidence verify", "Record", "Verify an evidence bundle offline.", read=True)
    add("evidence find", "Record", "Find evidence for a subject.", read=True)
    add("evidence collect", "Record", "Collect stop evidence again.", writes=True)
    add("verify-privacy", "Record", "Check that no content leaked under the privacy mode.", read=True)
    add(
        "redact",
        "Record",
        "Redact stdin to stdout.",
        read=True,
        handler=_cmd_redact,
        options=(("--preview", "list what would be redacted (classes and counts, never values)"),),
    )
    add("rejects list", "Record", "List rejected input.", read=True, handler=_cmd_rejects_list)
    add(
        "rejects inspect",
        "Record",
        "Show one rejected input (redacted).",
        read=True,
        handler=_cmd_rejects_inspect,
        options=(("--raw", "show the unredacted bytes after confirmation; recorded as store-access"),),
        positionals=(("id", "the rejects id"),),
    )
    add(
        "rejects requeue",
        "Record",
        "Requeue rejected input (once; repeats return the same seq).",
        read=True,
        writes=True,
        handler=_cmd_rejects_requeue,
        positionals=(("id", "the rejects id"),),
    )
    add(
        "rejects clear",
        "Record",
        "Clear rejected input.",
        read=True,
        writes=True,
        yes=True,
        destructive=True,
        handler=_cmd_rejects_clear,
        values=(("--reason", "why the rejects are cleared (required; recorded in the ledger)", False),),
    )
    add("purge", "Record", "Purge records.", writes=True, yes=True, destructive=True)
    add("hold", "Record", "Manage legal holds.", writes=True)
    add("retention apply", "Record", "Apply retention.", writes=True, yes=True, destructive=True)
    add("archive", "Record", "Archive old segments.", writes=True, yes=True, destructive=True)
    add("export", "Record", "Export records (also --request for approvals).", writes=True)
    add("export-session", "Record", "Export one session.", writes=True)
    add("ledger export", "Record", "Export the ledger.", writes=True)
    add("bom", "Record", "Print the agent bill of materials.", read=True)
    add("event emit", "Record", "Emit a registered event.", writes=True)
    add("ingest", "Record", "Ingest foreign telemetry.", writes=True)
    add("import transcripts", "Record", "Import harness transcripts.", writes=True)
    # Investigate
    for name in (
        "sessions", "replay", "tail", "search", "impact", "oversight", "coverage", "cost", "diff",
        "tree", "blame", "at", "trace", "provenance", "inventory", "digest", "flow", "secrets",
        "outcomes", "concurrency",
    ):  # fmt: skip
        add(name, "Investigate", f"Investigate: {name}.", read=True)
    add(
        "audit query",
        "Investigate",
        "List what shadow mode would have blocked, and calibrate it.",
        read=True,
        handler=_cmd_audit_query,
        options=(
            ("--shadow", "list records a shadow policy let through (deny and ask)"),
            ("--all", "with --shadow, list every shadow record, allows too"),
            ("--calibration", "print the shadow calibration report"),
        ),
        values=(
            ("--since", "only records at or after this time", False),
            ("--until", "only records before this time", False),
            ("--project", "only records of this project", False),
            ("--session-id", "only records of this session", False),
            ("--limit", "show at most this many rows", False),
            ("--labels", "with --calibration, a file of {record id, ok | should_block} labels", False),
            ("--out", "with --calibration, write the report to this file", False),
        ),
    )
    add("annotate", "Investigate", "Annotate a record.", writes=True)
    add("case", "Investigate", "Manage investigation cases.", writes=True)
    add("report", "Investigate", "Build reports from results files.", read=True)
    add("report manifests", "Investigate", "Report task manifests.", read=True)
    add("compliance report", "Investigate", "Build a compliance report.", read=True)
    add("detectors eval", "Investigate", "Evaluate detectors.", read=True)
    add("index", "Investigate", "Manage the derived query index.", writes=True)
    add("ui", "Investigate", "Open the local console.", read=True)
    add("mcp-serve", "Investigate", "Serve read-only record tools over MCP.", read=True)
    # Attack
    for sub in (
        "run", "list", "validate", "coverage", "attribute", "loop", "schedule", "quickstart",
        "init", "diff", "outdated",
    ):  # fmt: skip
        add(f"attack {sub}", "Attack", f"Attack testing: {sub}.", read=True)
    for sub in ("lint", "publish", "verify", "deprecate"):
        add(f"attack pack {sub}", "Attack", f"Attack packs: {sub}.", read=True)
    add("attack registry sync", "Attack", "Sync the pack registry.", writes=True)
    add("attack export ci", "Attack", "Export a CI configuration.", writes=True)
    add("attack benchmark export", "Attack", "Export benchmark results.", writes=True)
    add("attack cache stats", "Attack", "Show attack cache statistics.", read=True)
    # Service
    add("serve", "Service", "Run the daemon, loopback HTTP and MCP server.")
    add("release verify", "Service", "Verify a release's signatures and provenance.", read=True)
    return reg


REGISTRY = _registry()
COMMANDS: tuple[Command, ...] = REGISTRY.all()


def version_string() -> str:
    """The text printed by ``agentgovern --version``."""
    return f"agentgovern {__version__} (otel-genai-semconv {OTEL_GENAI_SEMCONV})"


def common_flags(cmd: Command) -> tuple[str, ...]:
    """The common flags a command takes, by the PRD 19 §1 scope rules."""
    flags = ["--plain", "--no-color"]
    if cmd.read:
        flags.append("--json")
    if cmd.writes:
        flags.append("--dry-run")
    if cmd.yes:
        flags.append("--yes")
    return tuple(flags)


_FLAG_HELP = {
    "--plain": "one fact per line",
    "--no-color": "no colour (also NO_COLOR)",
    "--json": "schema-versioned JSON output",
    "--dry-run": "show the exact change, write nothing",
    "--yes": "confirm without a prompt (never for approvals or stops)",
}


# --- parser ---------------------------------------------------------------------------------


class _Node:
    def __init__(self) -> None:
        self.command: Command | None = None
        self.children: dict[str, _Node] = {}


def _tree() -> _Node:
    root = _Node()
    for cmd in COMMANDS:
        node = root
        for part in cmd.path:
            node = node.children.setdefault(part, _Node())
        node.command = cmd
    return root


def _overview() -> str:
    lines = ["commands:"]
    for group in GROUPS:
        names = [c.name for c in COMMANDS if c.group == group]
        lines.append(f"  {group}:")
        lines.append("    " + ", ".join(names))
    return "\n".join(lines)


_HOME_HELP = (
    "store root override, the first step of store resolution (used by doctor; "
    "init and uninstall always use the project directory)"
)


def _populate(parser: argparse.ArgumentParser, node: _Node, prefix: tuple[str, ...]) -> None:
    if node.command is not None:
        parser.set_defaults(_command=node.command)
        for flag in common_flags(node.command):
            parser.add_argument(flag, action="store_true", help=_FLAG_HELP[flag])
        for flag, text in node.command.options:
            parser.add_argument(flag, action="store_true", help=text)
        parser.add_argument("--home", default=argparse.SUPPRESS, metavar="PATH", help=_HOME_HELP)
        for flag, text, repeatable in node.command.values:
            parser.add_argument(flag, action="append" if repeatable else "store", help=text)
        for name, text in node.command.positionals:
            parser.add_argument(name, help=text)
    else:
        parser.set_defaults(_command=None, _group=prefix)
    if node.children:
        sub = parser.add_subparsers(title="subcommands", metavar="<subcommand>")
        for name, child in node.children.items():
            summary = child.command.summary if child.command else f"{' '.join((*prefix, name))} commands"
            child_parser = sub.add_parser(name, help=summary, description=summary)
            _populate(child_parser, child, (*prefix, name))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentgovern",
        description="Govern AI agents locally: intake, decide, approve, enforce, record.",
        epilog=_overview(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=version_string())
    parser.add_argument("--home", default=None, metavar="PATH", help=_HOME_HELP)
    _populate(parser, _tree(), ())
    return parser


def _not_built(cmd: Command) -> int:
    print(
        f"agentgovern {cmd.name} is not built yet in agentgovern {__version__}. "
        "Nothing was run and nothing changed. "
        "See docs/prd/09-roadmap.md for the release that ships it.",
        file=sys.stderr,
    )
    return reason("command_not_available").exit or ExitCode.USAGE


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``argv`` and run; returns the exit code."""
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    cmd: Command | None = getattr(args, "_command", None)
    if cmd is None:
        group: tuple[str, ...] = getattr(args, "_group", ())
        if not group:
            parser.print_help()
            return ExitCode.OK
        # a group name without a subcommand: show that group's help, then fail as usage
        with contextlib.suppress(SystemExit):
            parser.parse_args([*group, "--help"])
        return ExitCode.USAGE
    if cmd.handler is None:
        return _not_built(cmd)
    if extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    try:
        return cmd.handler(args)
    except AgentgovernError as err:
        return _report(err, args)
    except Exception as exc:  # last line of defence: no raw traceback, no secrets
        return _report(_internal(exc), args, cause=exc)


def _internal(exc: Exception) -> AgentgovernError:
    return AgentgovernError(
        "internal_error",
        what=f"agentgovern hit an unexpected {type(exc).__name__}",
        now="The command stopped and nothing further was run",
        next_step=f"Retry, or set {DEBUG_ENV}=1 to see the redacted traceback",
    )


def _report(err: AgentgovernError, args: argparse.Namespace, cause: Exception | None = None) -> int:
    print(envelope(err) if getattr(args, "json", False) else err.message, file=sys.stderr)
    if cause is not None and os.environ.get(DEBUG_ENV):
        import traceback  # noqa: PLC0415

        from agentgovern.redact import redact_text  # noqa: PLC0415

        text = "".join(traceback.format_exception(cause))
        print(redact_text(text), file=sys.stderr, end="")
    return err.code


def run() -> None:
    """Console-script entry point."""
    sys.exit(main())


# --- generated assets: completions and man page -------------------------------------------


def _children() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}

    def walk(node: _Node, prefix: tuple[str, ...]) -> None:
        if node.children:
            out[" ".join(prefix)] = list(node.children)
        for name, child in node.children.items():
            walk(child, (*prefix, name))

    walk(_tree(), ())
    return out


def completion(shell: str) -> str:
    """Shell completion script generated from the registry."""
    kids = _children()
    if shell == "bash":
        cases = "\n".join(f'        "{k}") words="{" ".join(v)}" ;;' for k, v in kids.items())
        return (
            "# bash completion for agentgovern (generated; do not edit)\n"
            "_agentgovern() {\n"
            '    local cur="${COMP_WORDS[COMP_CWORD]}" path="" w words=""\n'
            '    for w in "${COMP_WORDS[@]:1:COMP_CWORD-1}"; do\n'
            '        case "$w" in -*) ;; *) path="${path:+$path }$w" ;; esac\n'
            "    done\n"
            '    case "$path" in\n'
            f"{cases}\n"
            "    esac\n"
            '    COMPREPLY=($(compgen -W "$words --help" -- "$cur"))\n'
            "}\n"
            "complete -F _agentgovern agentgovern\n"
        )
    if shell == "zsh":
        cases = "\n".join(f'    "{k}") _ag_next=({" ".join(v)}) ;;' for k, v in kids.items())
        return (
            "#compdef agentgovern\n"
            "# zsh completion for agentgovern (generated; do not edit)\n"
            "local _ag_path _ag_w\n"
            "local -a _ag_next\n"
            "for _ag_w in ${words[2,CURRENT-1]}; do\n"
            '  [[ $_ag_w == -* ]] || _ag_path="${_ag_path:+$_ag_path }$_ag_w"\n'
            "done\n"
            "case $_ag_path in\n"
            f"{cases}\n"
            "esac\n"
            "compadd -- $_ag_next --help\n"
        )
    if shell == "fish":
        lines = ["# fish completion for agentgovern (generated; do not edit)", "complete -c agentgovern -f"]
        for parent, names in kids.items():
            if parent:
                cond = " && ".join(f"__fish_seen_subcommand_from {p}" for p in parent.split())
            else:
                cond = "__fish_use_subcommand"
            lines.append(f"complete -c agentgovern -n '{cond}' -a '{' '.join(names)}'")
        return "\n".join(lines) + "\n"
    raise ValueError(f"unsupported shell: {shell}")


def manpage() -> str:
    """The agentgovern(1) man page in roff, generated from the registry."""
    out = [
        f'.TH AGENTGOVERN 1 "" "agentgovern {__version__}" "agentgovern manual"',
        ".SH NAME",
        r"agentgovern \- govern AI agents locally",
        ".SH SYNOPSIS",
        r".B agentgovern",
        r"[\-\-version] <command> [options]",
        ".SH DESCRIPTION",
        "One command for intake, decide, approve, enforce and record. "
        "Every command is listed below by group.",
        ".SH COMMANDS",
    ]
    for group in GROUPS:
        out.append(f".SS {group}")
        for cmd in COMMANDS:
            if cmd.group != group:
                continue
            flags = " ".join(f"[{f}]" for f in common_flags(cmd))
            out += [".TP", rf".B {cmd.name} {flags}".replace("-", r"\-"), cmd.summary]
    return "\n".join(out) + "\n"


def generated_assets() -> dict[str, str]:
    """Files committed to the repo that are generated from the registries and the vocabulary."""
    from agentgovern.action import load_vocabulary  # noqa: PLC0415
    from agentgovern.decide import schema  # noqa: PLC0415

    return {
        "share/completions/agentgovern.bash": completion("bash"),
        "share/completions/_agentgovern": completion("zsh"),
        "share/completions/agentgovern.fish": completion("fish"),
        "share/man/man1/agentgovern.1": manpage(),
        "docs/reference/exit-codes.md": exit_code_doc(),
        "docs/reference/reason-codes.md": reason_code_doc(),
        **schema.generated_files(load_vocabulary()),  # the Cedar schema and its copy under schemas/
    }


def write_generated_assets(root: str) -> None:
    """Write every generated asset under ``root`` (used by ``make generate``)."""
    from pathlib import Path  # noqa: PLC0415

    for rel, text in generated_assets().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
