"""Golden decisions: replay recorded calls and fail when a decision changes (design/decide.md §17).

WBS 3.21 and 3.24; BX-15 (its 0.1.0 part) and gate G17. A golden file is JSON in the
``agentgovern.golden.v1`` format (Q23; its JSON Schema is ``schemas/agentgovern.golden.v1.json``)::

    {"format": "agentgovern.golden.v1",
     "cases": [{"name": "refund in prod asks",
                "call": {"tool": "refund", "environment": "prod", "data_class": "customer",
                         "declaration": {"action_class": "money", "source": "builder"}},
                "agent": {"agent_class": "support", "status": "classified", "subagent": false},
                "expect": {"outcome": "ask", "reason_code": "irreversible_action",
                           "matched_rule": "gate.irreversible"}}]}

With the shipped balanced preset the refund matches ``gate.money`` and ``gate.irreversible`` (a refund is
critical); the tie-break names ``gate.irreversible`` (design/decide.md §11.1).

* :func:`check_golden` replays a file, or every ``*.json`` file directly in a folder, and raises
  :class:`GoldenMismatch` (an ``AssertionError``) naming each case whose outcome, reason code or matched
  rule changed: the case, the file, the expected and actual outcome, both rules and the policy hash.
* :func:`record_golden` writes the ``expect`` blocks from what the policy decides now.
* :func:`replay` gives one ``GoldenResult`` per case. ``agentgovern check`` calls it for the manifest's
  ``golden`` path and exits 2 when a case loosened (Q24).
* ``pytest_plugins = ["agentgovern.testing.golden"]`` gives the ``golden_decisions`` fixture. It is
  opt-in: nothing is loaded automatically (Q23). pytest is imported only by the fixture module.

How a case is replayed:

* The call becomes an Action through the code intake uses (R-7), never a second copy. A ``claude_code``
  call is a ``PreToolUse`` hook payload given to the Claude Code adapter; any other call goes through
  :func:`agentgovern.builders.action_from_tool_call` with a tool that carries the case's declaration
  (as ``@agentgovern.tool`` makes it) or MCP annotations. ``command`` is the shell command, short for
  ``args.command``; ``data_class`` is the declared data class.
* ``environment`` stands for ``[policy] environment`` (Q9); a case without one takes it from the
  settings, ``unknown`` by default. The ``agent`` block is the session state (§6.4).
* The policy is loaded as the engine loads it (``decide/policy/load.py``), and the shipped gate set is
  evaluated as phase B, so a replay decides what the engine decides.
* Offline and deterministic: no daemon, no ledger, no registry, no network, the fake clock, and fixed
  ids. The project is :data:`PROJECT` and the store :data:`STORE`; they are names only, never read, so
  a relative path in a case's arguments is a path in the project.

PYTEST_DONT_REWRITE: this module has no ``assert`` for pytest to rewrite, so a suite that imports it
before pytest loads it as a plugin gets no warning.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agentgovern.action import Action
from agentgovern.clock import FakeClock
from agentgovern.context import RunContext
from agentgovern.decide.candidate import SessionState
from agentgovern.decide.context import ContextBuilder
from agentgovern.decide.engine import Engine, FixedSource, Settings
from agentgovern.decide.policy.check import GoldenResult
from agentgovern.decide.policy.load import Failed, Snapshot, load
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.session import StaticSessions
from agentgovern.decision import Decision, Outcome
from agentgovern.errors import AgentgovernError

__all__ = [
    "FORMAT",
    "PROJECT",
    "STORE",
    "GoldenAgent",
    "GoldenCall",
    "GoldenCase",
    "GoldenDecisions",
    "GoldenDeclaration",
    "GoldenError",
    "GoldenExpect",
    "GoldenFile",
    "GoldenMismatch",
    "GoldenResult",
    "action_for",
    "check_golden",
    "describe",
    "read_golden",
    "record_golden",
    "replay",
    "state_for",
]

#: pytest loads these with this module when a test suite names it in ``pytest_plugins`` (Q23).
pytest_plugins = ["agentgovern.testing._golden_fixture"]

FORMAT = "agentgovern.golden.v1"
#: The project a replayed call runs in, and its store. Names only: nothing is read or written there.
PROJECT = "/project"
STORE = Path(PROJECT) / ".agentgovern"
#: Fixed ids, so a replay reads no clock and no random source.
_RUN_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_PARENT_RUN_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAW"
_SESSION_ID = "golden-session"
_AGENT_ID = "golden-agent"
_CALL_ID = "golden-call"
_EXPECT_KEYS = ("outcome", "reason_code", "matched_rule")

PolicyLike = str | os.PathLike[str] | Snapshot
PathLike = str | os.PathLike[str]

Environment = Literal["dev", "test", "staging", "prod", "unknown"]
DataClass = Literal["public", "internal", "customer", "secret"]
Hint = Literal["readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"]
Text = Annotated[str, Field(min_length=1)]


# ---- the format (§17.1, Q23) ----------------------------------------------------------------------


class _Strict(BaseModel):
    """Golden files are written by hand: an unknown key or a wrong type is refused, never coerced."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class GoldenDeclaration(_Strict):
    """A builder declaration, as @agentgovern.tool(...) makes it (design/intake.md §14)."""

    action_class: Literal["read", "write", "external_send", "irreversible", "money"]
    human_gate: Literal["required", "default"] = "default"
    action: str | None = Field(default=None, description="The canonical domain.verb the tool performs.")
    credential: str | None = Field(default=None, description="The credential reference name.")
    source: Literal["builder"] = "builder"


class GoldenCall(_Strict):
    """One tool call, as the harness or the builder's code makes it.

    A claude_code call is a harness tool: it takes no declaration, annotations or data_class.
    data_class needs a declaration. command and args.command are never both given.
    """

    harness: Literal["claude_code", "langgraph", "raw"] = Field(
        default="raw",
        description="claude_code: a PreToolUse hook call to a Claude Code tool. langgraph or raw: a call "
        "built by agentgovern.builders.action_from_tool_call.",
    )
    tool: Text
    args: dict[str, Any] = Field(default_factory=dict, description="The tool's arguments.")
    command: str | None = Field(default=None, description="The shell command; short for args.command.")
    environment: Environment | None = Field(
        default=None, description="[policy] environment for this call; without it the settings decide."
    )
    data_class: DataClass | None = Field(default=None, description="The declared data class.")
    declaration: GoldenDeclaration | None = None
    annotations: dict[Hint, bool] | None = Field(default=None, description="MCP tool annotation hints.")

    @model_validator(mode="after")
    def _coherent(self) -> GoldenCall:
        if self.harness == "claude_code" and (self.declaration or self.annotations or self.data_class):
            raise ValueError(
                "a claude_code call is a harness tool: it takes no declaration, annotations or data_class"
            )
        if self.data_class is not None and self.declaration is None:
            raise ValueError("data_class is the declared data class: it needs a declaration")
        if self.command is not None and "command" in self.args:
            raise ValueError("command is given twice: as command and in args")
        return self

    @property
    def arguments(self) -> dict[str, Any]:
        """``args``, with ``command`` in it when the case gives one."""
        return self.args if self.command is None else {**self.args, "command": self.command}


class GoldenAgent(_Strict):
    """The agent's session state: its registry class and status, and whether the run is a subagent."""

    agent_class: Text = "unknown"
    status: Literal["probation", "classified", "retired", "unknown"] = "unknown"
    subagent: bool = False


class GoldenExpect(_Strict):
    """The decision the case must keep. These three fields are compared."""

    outcome: Outcome
    reason_code: Text
    matched_rule: Text


class GoldenCase(_Strict):
    """One golden case. expect is written by record_golden, and every case needs it to be checked."""

    name: Text
    call: GoldenCall
    agent: GoldenAgent = Field(default_factory=GoldenAgent)
    expect: GoldenExpect | None = None


class GoldenFile(_Strict):
    """A golden decision file (design/decide.md §17.1). Case names are unique within a file."""

    format: Literal["agentgovern.golden.v1"]
    cases: list[GoldenCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> GoldenFile:
        seen: set[str] = set()
        for case in self.cases:
            if case.name in seen:
                raise ValueError(f"case name {case.name!r} is used twice")
            seen.add(case.name)
        return self


# ---- errors ---------------------------------------------------------------------------------------


class GoldenError(AgentgovernError):
    """A golden file cannot be read, or the policy it is replayed against does not load."""


class GoldenMismatch(AssertionError):  # noqa: N818 - named in design/decide.md §17.2
    """Golden decisions changed. ``results`` holds the changed cases; ``policy`` is the policy hash."""

    def __init__(self, results: Sequence[GoldenResult], *, policy: str) -> None:
        self.results = tuple(results)
        self.policy = policy
        super().__init__("\n".join(describe(r, policy) for r in self.results))


def describe(result: GoldenResult, policy: str) -> str:
    """One line for a changed case: ``golden flip`` when the outcome changed, else ``golden change``."""
    where = f'case "{result.case}" ({result.file})'
    if result.expected != result.actual:
        return (
            f"golden flip: {where}: expected {result.expected} by {result.expected_rule}, "
            f"got {result.actual} by {result.actual_rule} (policy {policy})"
        )
    return (
        f"golden change: {where}: expected {result.expected} by {result.expected_rule} with "
        f"{result.expected_reason}, got {result.actual} by {result.actual_rule} with {result.actual_reason} "
        f"(policy {policy})"
    )


def _file_error(file: Path, problem: str) -> GoldenError:
    return GoldenError(
        "policy_invalid",
        what=f"golden file {file} {problem}",
        now="No golden decision was replayed and no file was written",
        next_step="Fix the file; design/decide.md §17.1 describes the agentgovern.golden.v1 format",
    )


def _problems(exc: ValidationError) -> str:
    out = []
    for error in exc.errors(include_url=False):
        where = ".".join(str(part) for part in error["loc"]) or "the file"
        out.append(f"{where}: {error['msg']}")
    return "; ".join(out)


# ---- reading --------------------------------------------------------------------------------------


def read_golden(path: PathLike) -> GoldenFile:
    """The golden file at ``path``; :class:`GoldenError` when it cannot be read or is not valid."""
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _file_error(file, f"cannot be read ({type(exc).__name__})") from None
    try:
        json.loads(text)
    except ValueError as exc:
        raise _file_error(file, f"is not JSON ({exc})") from None
    except RecursionError:
        raise _file_error(file, "is not JSON (it is nested too deeply)") from None
    try:
        return GoldenFile.model_validate_json(text)
    except ValidationError as exc:
        raise _file_error(file, f"is not a valid {FORMAT} file: {_problems(exc)}") from None


def _files(path: Path) -> list[Path]:
    """``path`` itself, or the ``*.json`` files directly in it, by name (hidden files skipped)."""
    if not path.is_dir():
        return [path]
    found = [p for p in path.iterdir() if p.suffix == ".json" and not p.name.startswith(".") and p.is_file()]
    return sorted(found, key=lambda p: p.name)


def _selected(path: Path) -> list[Path]:
    files = _files(path)
    if not files:
        raise GoldenError(
            "policy_invalid",
            what=f"there is no golden file (*.json) in {path}",
            now="No golden decision was replayed",
            next_step="Name a golden file or a folder that holds one",
        )
    return files


# ---- one case -------------------------------------------------------------------------------------


class _Tool:
    """The builder's tool object: a name, and the MCP hints when the case gives them."""

    def __init__(self, name: str, annotations: Mapping[Hint, bool] | None) -> None:
        self.name = name
        self.annotations = None if annotations is None else dict(annotations)


def _context(case: GoldenCase) -> RunContext:
    return RunContext(
        run_id=_RUN_ID,
        session_id=_SESSION_ID,
        agent_id=_AGENT_ID,
        parent_run_id=_PARENT_RUN_ID if case.agent.subagent else None,
        harness={"name": case.call.harness},
        project=PROJECT,
    )


def action_for(case: GoldenCase) -> Action:
    """The Action of the case's call, made by the code intake uses for that harness (R-7)."""
    call = case.call
    ctx = _context(case)
    if call.harness == "claude_code":
        from agentgovern.intake.claude_code.adapter import ClaudeCodeAdapter  # noqa: PLC0415 - lazy

        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": ctx.session_id,
            "tool_name": call.tool,
            "tool_use_id": _CALL_ID,
            "tool_input": call.arguments,
        }
        return ClaudeCodeAdapter().to_action(json.dumps(payload).encode("utf-8"), ctx)
    from agentgovern.builders import action_from_tool_call  # noqa: PLC0415 - lazy
    from agentgovern.tool import tool as declare  # noqa: PLC0415

    tool = _Tool(call.tool, call.annotations)
    declared = call.declaration
    if declared is not None:
        declare(
            action_class=declared.action_class,
            data_class=call.data_class,
            action=declared.action,
            credential=declared.credential,
            human_gate=declared.human_gate,
        )(tool)
    return action_from_tool_call(
        {"name": call.tool, "args": call.arguments, "id": _CALL_ID}, tool=tool, ctx=ctx
    )


def state_for(case: GoldenCase) -> SessionState:
    """The session state the case's ``agent`` block stands for (§6.4)."""
    agent = case.agent
    return SessionState(agent_status=agent.status, agent_class=agent.agent_class, is_subagent=agent.subagent)


def _decide(snapshot: Snapshot, case: GoldenCase, settings: Settings, file: Path) -> Decision:
    environment = case.call.environment
    here = settings if environment is None else dataclasses.replace(settings, environment=environment)
    try:
        action = action_for(case)
    except ValueError as exc:  # a declaration the builder refuses, or a call intake cannot read
        raise _file_error(file, f'has case "{case.name}" that cannot be replayed: {exc}') from None
    engine = Engine(
        STORE,
        settings=here,
        source=FixedSource(snapshot),
        requests=ContextBuilder(STORE, here),
        session=StaticSessions(state_for(case)),
        clock=FakeClock(),
        env={},
    )
    return engine.decide(action, action.ctx)


# ---- replay, check, record ------------------------------------------------------------------------


def replay(snapshot: Snapshot, path: PathLike, *, settings: Settings | None = None) -> list[GoldenResult]:
    """One result per case of ``path`` (a golden file, or the ``*.json`` files directly in a folder).

    ``snapshot`` is a loaded policy. This is the seam ``agentgovern check`` calls (§10.3, Q24). A
    folder with no golden file gives no result, which ``check`` reports as a finding. :class:`GoldenError`
    when a file is not valid or a case has no ``expect`` block.
    """
    settings = settings if settings is not None else Settings()
    out: list[GoldenResult] = []
    for file in _files(Path(path)):
        for case in read_golden(file).cases:
            expect = case.expect
            if expect is None:
                raise _file_error(
                    file, f'has case "{case.name}" with no expect block; write it with record_golden'
                )
            decision = _decide(snapshot, case, settings, file)
            out.append(
                GoldenResult(
                    case=case.name,
                    file=str(file),
                    expected=expect.outcome,
                    actual=decision.outcome,
                    expected_rule=expect.matched_rule,
                    actual_rule=decision.matched_rule,
                    expected_reason=expect.reason_code,
                    actual_reason=decision.reason_code,
                )
            )
    return out


def _snapshot(policy: PolicyLike, settings: Settings | None) -> Snapshot:
    """``policy`` as a snapshot: given, or a policy root loaded as ``check --policy`` loads it."""
    if isinstance(policy, Snapshot):
        return policy
    root = Path(policy)
    loaded = load(PolicyRoot(root, "env"), settings if settings is not None else Settings())
    if isinstance(loaded, Failed):
        first = loaded.errors[0] if loaded.errors else None
        where = ""
        if first is not None and first.file:
            where = f"{first.file}:{first.line or 1}:{first.column or 1}: "
        detail = f"{where}{first.message}" if first is not None else loaded.code
        raise GoldenError(
            loaded.code,
            what=f"the policy at {root} does not load ({detail})",
            now="No golden decision was replayed and no file was written",
            next_step=f"Run agentgovern check --policy {root} to see every error",
        )
    return loaded


def check_golden(
    path: PathLike, *, policy: PolicyLike, settings: Settings | None = None
) -> list[GoldenResult]:
    """Replay ``path`` against ``policy`` (a policy root, or a loaded snapshot) and fail on any change.

    Raises :class:`GoldenMismatch` naming every changed case; returns the results when none changed.
    """
    snapshot = _snapshot(policy, settings)
    _selected(Path(path))
    results = replay(snapshot, path, settings=settings)
    changed = [r for r in results if r.changed]
    if changed:
        raise GoldenMismatch(changed, policy=snapshot.policy.hash)
    return results


def record_golden(path: PathLike, *, policy: PolicyLike, settings: Settings | None = None) -> list[Path]:
    """Write the ``expect`` block of every case of ``path`` from what ``policy`` decides now.

    The rest of each file is kept, key order included. Nothing is written unless every file reads and
    the policy loads. Returns the files written.
    """
    snapshot = _snapshot(policy, settings)
    settings = settings if settings is not None else Settings()
    texts: list[tuple[Path, str]] = []
    for file in _selected(Path(path)):
        doc = read_golden(file)
        raw = json.loads(file.read_text(encoding="utf-8"))
        for case, entry in zip(doc.cases, raw["cases"], strict=True):
            decision = _decide(snapshot, case, settings, file)
            values = (decision.outcome.value, decision.reason_code, decision.matched_rule)
            entry["expect"] = dict(zip(_EXPECT_KEYS, values, strict=True))
        texts.append((file, json.dumps(raw, indent=2, ensure_ascii=False) + "\n"))
    for file, text in texts:
        file.write_text(text, encoding="utf-8")
    return [file for file, _ in texts]


class GoldenDecisions:
    """What the ``golden_decisions`` fixture gives a test (§17.2): this module's helpers."""

    def check(
        self, path: PathLike, *, policy: PolicyLike, settings: Settings | None = None
    ) -> list[GoldenResult]:
        """:func:`check_golden`."""
        return check_golden(path, policy=policy, settings=settings)

    def record(self, path: PathLike, *, policy: PolicyLike, settings: Settings | None = None) -> list[Path]:
        """:func:`record_golden`."""
        return record_golden(path, policy=policy, settings=settings)

    def replay(
        self, path: PathLike, *, policy: PolicyLike, settings: Settings | None = None
    ) -> list[GoldenResult]:
        """:func:`replay` against ``policy`` (a policy root or a snapshot); a change raises nothing."""
        return replay(_snapshot(policy, settings), path, settings=settings)
