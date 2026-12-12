"""CLI handlers of the Approve group built in 6.17 (design/approve.md §14.3, §13, §20.4).

``pending``, ``approve <id>``, ``deny <id> --reason``, ``channels`` and ``conformance approvals``. Thin:
the keys and the card are :mod:`agentgovern.approve.channels.terminal`, the claim and the commit are the
daemon's, and every answer goes to the daemon as the structured answer of §12.3.

**Non-interactive mode never answers (AP-26, Q11 (a)).** Without a terminal on both stdin and stdout,
``pending`` prints the requests as JSON and exits 5 (still pending; 0 when none is), and ``approve`` and
``deny`` print the
request as JSON, change nothing and exit 5, or 4 when a typed confirmation or a reason was required. No flag,
variable or config key turns this off. ``--json`` on ``pending`` is the same non-interactive output.

The flags of these commands are ``--plain``, ``--no-color``, ``--json`` (read commands) and ``--dry-run``
(commands that write), and ``--reason`` on ``deny``. There is no flag that answers for the approver.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentgovern.approve.card import TextOptions
from agentgovern.approve.channels.base import ASSURANCE
from agentgovern.approve.channels.terminal import (
    PENDING_SCHEMA,
    AskClient,
    TtyTerminal,
    View,
    review,
    run_pending,
    summarize,
)
from agentgovern.approve.contract import ApprovalRecord, State, exit_code_of
from agentgovern.approve.guard import (
    needs_deny_reason,
    needs_typed_confirmation,
    no_terminal,
    require_interactive,
)
from agentgovern.canonical import sorted_json
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import check_store_owner, resolve_store

__all__ = [
    "cmd_approve",
    "cmd_channels",
    "cmd_conformance_approvals",
    "cmd_deny",
    "cmd_pending",
]

CHANNELS_SCHEMA = "channels/1.0"
CONFORMANCE_SCHEMA = "approval-conformance/1.0"


def _own_store(args: argparse.Namespace) -> None:
    """Refuse a store another OS user owns before the daemon is asked anything (AP-79, ``store_not_owned``).

    The daemon socket is per user, so a request for another user's store would otherwise end as an
    unreachable daemon, which does not say why.
    """
    flag = getattr(args, "home", None)
    found = resolve_store(
        flag=Path(flag) if flag else None, env=dict(os.environ), cwd=Path.cwd(), home=Path.home()
    )
    check_store_owner(found.path)


def _is_interactive() -> bool:
    try:
        require_interactive(sys.stdin, sys.stdout)
    except AgentgovernError:
        return False
    return True


def _options(args: argparse.Namespace) -> TextOptions:
    out = sys.stdout
    return TextOptions.resolve(
        plain=bool(getattr(args, "plain", False)),
        no_color=bool(getattr(args, "no_color", False)),
        isatty=out.isatty(),
        encoding=getattr(out, "encoding", None),
    )


def _interrupted() -> int:
    print("\ninterrupted; nothing was decided", file=sys.stderr)
    return int(ExitCode.PENDING)


# ---------------------------------------------------------------------------- pending


def _document(rows: list[dict[str, Any]], reason_code: str) -> str:
    return sorted_json(
        {"schema": PENDING_SCHEMA, "decided": False, "reason_code": reason_code, "requests": rows}
    )


def cmd_pending(args: argparse.Namespace) -> int:
    """List the pending requests; open one by its number to see its card and answer it."""
    _own_store(args)
    client = AskClient()
    if bool(getattr(args, "json", False)) or not _is_interactive():
        rows = client.pending()
        print(_document(rows, "human_approval_required"))
        return int(ExitCode.PENDING) if rows else int(ExitCode.OK)
    try:
        return run_pending(
            client, TtyTerminal(sys.stdin, sys.stdout), _options(args), stdin=sys.stdin, stdout=sys.stdout
        )
    except KeyboardInterrupt:
        return _interrupted()


# ---------------------------------------------------------------------------- approve and deny


def _present(view: View) -> ApprovalRecord:
    if view.record is None:
        raise AgentgovernError(
            "deny_request_unknown",
            what="There is no approval request with that id",
            now="Nothing was decided",
            next_step="Run `agentgovern pending` to list what is waiting",
        )
    return view.record


def _refuse_without_terminal(client: AskClient, request_id: str, *, deny: bool) -> int:
    """Print the request as JSON and refuse (AP-26, Q11 (a)). A resolved request prints its resolution."""
    view = client.get(request_id)
    record = _present(view)
    if record.state is not State.PENDING:
        doc = view.resolution.model_dump(mode="json")
        print(sorted_json({"schema": PENDING_SCHEMA, "decided": True, "resolution": doc}))
        return int(exit_code_of(view.resolution))
    typing = needs_deny_reason(record) if deny else needs_typed_confirmation(record)
    err = no_terminal(needs_typing=typing)  # the caller found that stdin or stdout is not a terminal
    rows = [{**summarize(record, view.now), "record": record.model_dump(mode="json")}]
    print(_document(rows, err.reason))
    raise err


def _answer(args: argparse.Namespace, *, deny: bool) -> int:
    _own_store(args)
    client = AskClient()
    request_id = str(args.request_id)
    if bool(getattr(args, "dry_run", False)):
        record = _present(client.get(request_id))
        print(f"would open {record.request_id} ({record.state.value}) on the terminal; nothing was sent")
        return int(ExitCode.OK)
    if not _is_interactive():
        return _refuse_without_terminal(client, request_id, deny=deny)
    reason = getattr(args, "reason", None) if deny else None
    try:
        result = review(
            client,
            TtyTerminal(sys.stdin, sys.stdout),
            _options(args),
            request_id,
            stdin=sys.stdin,
            stdout=sys.stdout,
            reason=reason,
        )
    except KeyboardInterrupt:
        return _interrupted()
    if result.outcome == "answered":
        return int(ExitCode.OK)
    if result.error is not None:
        raise result.error
    return int(ExitCode.PENDING)  # left: nothing was decided and the request is still pending


def cmd_approve(args: argparse.Namespace) -> int:
    """Open one request's card and answer it with the keys. Not a way around the card or the confirmation."""
    return _answer(args, deny=False)


def cmd_deny(args: argparse.Namespace) -> int:
    """Open one request's card and answer it with the keys; ``--reason`` is the reason a deny gives."""
    return _answer(args, deny=True)


# ---------------------------------------------------------------------------- channels


def _enabled(args: argparse.Namespace) -> Mapping[str, bool]:
    from agentgovern.config import SYSTEM_PATH, approval_routing  # noqa: PLC0415

    env = dict(os.environ)
    flag = getattr(args, "home", None)
    user_dir = Path(flag) if flag else Path(env["AGENTGOVERN_HOME"]) if env.get("AGENTGOVERN_HOME") else None
    routing = approval_routing(
        system=SYSTEM_PATH, user_dir=user_dir or Path.home() / ".agentgovern", project=None, env=env
    )
    return routing.channels


def cmd_channels(args: argparse.Namespace) -> int:
    """List the approval channels and the assurance each gives (AP-27)."""
    enabled = _enabled(args)
    rows = [
        {
            "channel": row.channel,
            "can_answer": row.can_answer,
            "assurance": row.assurance,
            "assurance_tier": row.tier,
            "principal": row.principal,
            "release": row.release,
            "built": row.in_this_release,
            "enabled": bool(enabled.get(row.channel, False)),
            "limit": row.limit,
        }
        for row in ASSURANCE
    ]
    if getattr(args, "json", False):
        print(sorted_json({"schema": CHANNELS_SCHEMA, "channels": rows}))
        return int(ExitCode.OK)
    plain = bool(getattr(args, "plain", False))
    for row in rows:
        facts = [
            ("answers", "yes" if row["can_answer"] else "no"),
            ("assurance", row["assurance"]),
            ("tier", row["assurance_tier"] or "none defined"),
            ("principal", row["principal"]),
            ("release", f"{row['release']} ({'built' if row['built'] else 'not built'})"),
            ("enabled", "yes" if row["enabled"] else "no"),
            ("limit", row["limit"]),
        ]
        if not plain:
            print(row["channel"])
        for label, value in facts:
            print(f"{row['channel']}.{label}: {value}" if plain else f"  {label}: {value}")
    return int(ExitCode.OK)


# ---------------------------------------------------------------------------- conformance


def cmd_conformance_approvals(args: argparse.Namespace) -> int:
    """Run the store suite for every shipped store driver and the bus suite for every shipped bus driver."""
    from agentgovern.testing.conformance.approvals import (  # noqa: PLC0415
        BUS_DRIVERS,
        STORE_DRIVERS,
        run_bus_suite,
        run_store_suite,
    )

    reports = [run_store_suite(d) for d in STORE_DRIVERS.values()]
    reports += [run_bus_suite(d) for d in BUS_DRIVERS.values()]
    passed = all(r.passed for r in reports)
    if getattr(args, "json", False):
        doc = [
            {
                "suite": r.suite,
                "subject": r.subject,
                "cases": r.cases,
                "skipped": dict(sorted(r.skipped.items())),
                "findings": [str(f) for f in r.findings],
            }
            for r in reports
        ]
        print(sorted_json({"schema": CONFORMANCE_SCHEMA, "passed": passed, "reports": doc}))
    else:
        for report in reports:
            print(report.render())
    return int(ExitCode.OK if passed else ExitCode.LINT_FINDINGS)
