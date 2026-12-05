"""The 3.8 acceptance matrix and its oracle, gate G3 (design/decide.md §25, §6.2, §11.1, §12).

:func:`cases` reads ``tests/fixtures/decide/matrix.toml``: tool kind x environment x pair x data class
(6,300 cases) plus the extra rows. :func:`action` makes the Action a case stands for. :func:`expected`
is the oracle: the outcome each preset must give, and the rules that may decide it, written from the
§11.1 gate table and the §12 preset table, never from Cedar text, so it checks the shipped policy
instead of restating it.

How the oracle reads the tables (each reading is named where it is used):

* Phase A (the preset) and phase B (the gate set) are combined as DE-2 says: deny > ask > allow.
* The §12 row "Gate: ask in every preset" means a gated action asks even in ``strict``, whose default
  is deny: the preset lets the gate decide. Explicit denies still win (DE-2).
* "Secret data: any non-read" means a pair outside the §12 Reads group.
* "HTTP GET: allow-listed hosts": no host allow-list ships in 0.1.0, so no host is allow-listed.
* Q7 adds declared irreversible and money tools to the gate: `gate.irreversible` matches the declared
  ``action_class`` irreversible (the §11.1 sketch), `gate.money` the class money. `gate.external_send`
  matches the class external_send on any pair too: §14 says the gate set makes money, irreversible and
  external_send ask, and D-31 names webhooks to outside hosts.
* Which rule wins among several asks depends on the shipped ``@criticality`` values (§4.2), so the
  oracle accepts any of the ask sources it found; for a deny or an allow the sources are exact.
  A preset's own rules are ``<preset>.<name>`` (the §17.1 example ``balanced.deny_prod_destructive``).
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from agentgovern.action import Action, ActionName, Producer, load_vocabulary
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide.candidate import SessionState
from agentgovern.decision import Criticality, Outcome
from agentgovern.tool import ToolDeclaration

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "matrix.toml"
PRESETS = ("strict", "balanced", "permissive")
#: The manifest default of each preset (§12 "Everything else"; permissive allows by a catch-all permit,
#: so its default is never reached, and Q4 refuses ``allow`` as a default).
DEFAULTS = {"strict": Outcome.DENY, "balanced": Outcome.ASK, "permissive": Outcome.ASK}
_RANK = {Outcome.ALLOW: 0, Outcome.ASK: 1, Outcome.DENY: 2}


# ---- the cases ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    """One row of the matrix: what the call is, and where it runs."""

    kind: str  # harness | declared | mcp
    pair: str
    environment: str
    data_class: str
    action_class: str  # the class the call's declaration gives; unknown for a harness tool
    human_gate: str
    target: str
    path_scope: str  # where the target is, as the fixture states it
    extra: str | None = None

    @property
    def tool(self) -> str:
        return f"{self.kind}_{self.pair.replace('.', '_')}"

    @property
    def label(self) -> str:
        where = f" [{self.extra}]" if self.extra else ""
        return f"{self.kind} {self.pair} env={self.environment} data={self.data_class}{where}"


@cache
def fixture() -> dict[str, Any]:
    return tomllib.loads(FIXTURE.read_text(encoding="utf-8"))


def _declared_class(pair: str) -> str:
    for cls, pairs in fixture()["declared_class"].items():
        if pair in pairs:
            return str(cls)
    return "write"


def _mcp_class(pair: str) -> str:
    """MCP hints never give less than write; destructive gives irreversible, open-world external_send."""
    declared = _declared_class(pair)
    if declared in ("money", "irreversible"):
        return "irreversible"
    return "external_send" if declared == "external_send" else "write"


def _class(kind: str, pair: str) -> str:
    return {"harness": "unknown", "declared": _declared_class(pair), "mcp": _mcp_class(pair)}[kind]


def _target(pair: str, tool: str) -> tuple[str, str]:
    found = fixture()["targets"].get(pair.partition(".")[0])
    if found is None:
        return tool, "none"
    return str(found["target"]), str(found["path_scope"])


def _case(  # noqa: PLR0913 - one keyword per matrix dimension
    kind: str,
    pair: str,
    env: str,
    data: str,
    *,
    gate: str = "default",
    extra: Any = None,
) -> Case:
    tool = f"{kind}_{pair.replace('.', '_')}"
    target, scope = _target(pair, tool)
    if extra is not None and "target" in extra:
        target, scope = str(extra["target"]), str(extra["path_scope"])
    return Case(
        kind=kind,
        pair=pair,
        environment=env,
        data_class=data,
        action_class=_class(kind, pair),
        human_gate=gate,
        target=target,
        path_scope=scope,
        extra=None if extra is None else str(extra["name"]),
    )


def main_cases() -> list[Case]:
    """The kind x environment x pair x data class product, in a fixed order."""
    doc = fixture()
    pairs = [f"{d}.{v}" for d, v in load_vocabulary().pairs()]
    return [
        _case(kind, pair, env, data)
        for kind in doc["kinds"]
        for env in doc["environments"]
        for pair in pairs
        for data in doc["data_classes"]
    ]


def extra_cases() -> list[Case]:
    doc = fixture()
    return [
        _case(extra["kind"], pair, env, data, gate=extra.get("human_gate", "default"), extra=extra)
        for extra in doc["extra"]
        for env in doc["environments"]
        for pair in extra["pairs"]
        for data in doc["data_classes"]
    ]


@cache
def cases() -> tuple[Case, ...]:
    return (*main_cases(), *extra_cases())


def inventory() -> frozenset[str]:
    """The declared-tool inventory the matrix runs with: every ``declared`` tool (§6.3)."""
    return frozenset(c.tool for c in cases() if c.kind == "declared")


# ---- the Action a case stands for ---------------------------------------------------------------


def run_context() -> RunContext:
    doc = fixture()
    return RunContext(
        run_id=new_ulid(1_700_000_000_000),
        session_id="matrix",
        agent_id="matrix-agent",
        harness={"name": doc["harness"], "version": "1"},
        project=doc["project"],
    )


def session_state() -> SessionState:
    agent = fixture()["agent"]
    return SessionState(
        agent_status=agent["agent_status"], agent_class=agent["agent_class"], is_subagent=agent["is_subagent"]
    )


def action(case: Case, ctx: RunContext) -> Action:
    """The call: a harness tool (no declaration), a builder declaration, or an MCP annotation."""
    domain, _, verb = case.pair.partition(".")
    attributes: dict[str, Any] = {}
    if case.kind != "harness":
        declaration = ToolDeclaration(
            action_class=case.action_class,
            human_gate=case.human_gate,
            action=None if domain == "tool" else case.pair,
            source="builder" if case.kind == "declared" else "mcp_annotation",
        )
        attributes["declaration"] = declaration.attributes()
    return Action.build(
        id="matrix-call",
        principal={"agent_id": ctx.agent_id},
        action=ActionName(domain=domain, verb=verb),
        resource={
            "tool": case.tool,
            "target": case.target,
            "data_class": case.data_class,
            "attributes": attributes,
        },
        arguments={},
        ctx=ctx,
        producer=Producer(kind="sdk" if case.kind != "harness" else "hook", name="matrix", version="1"),
    )


# ---- the oracle: §12 presets -------------------------------------------------------------------------

#: §12 "Reads".
READS = frozenset(
    {
        "fs.read", "fs.list", "fs.stat", "git.read", "db.query", "search.web", "search.code", "search.docs",
        "search.memory", "tool.read", "email.read", "email.draft", "cloud.list", "cloud.describe",
        "secrets.list", "iam.list", "payment.read", "shell.exec_readonly", "shell.env_read",
    }
)  # fmt: skip
#: §12 "Project writes" (with ``path_scope == "project"``) and "Local git".
PROJECT_WRITES = frozenset({"fs.write", "fs.append", "fs.copy", "fs.move"})
LOCAL_GIT = frozenset({"git.commit", "git.branch"})
#: §12 "Always deny": in prod or unknown (Q6), and everywhere.
DENY_IN_PROD = frozenset({"db.drop", "git.force_push"})
DENY_ALWAYS = frozenset({"secrets.read", "approval.grant"})
#: Environments the shipped rules treat as prod (Q9).
PROD_LIKE = frozenset({"prod", "unknown"})
#: §12 "HTTP GET": no allow-list ships in 0.1.0.
HTTP_ALLOW: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _PhaseA:
    deny: bool
    ask: bool
    allow: bool


def _preset(case: Case, preset: str, gated: bool) -> _PhaseA:
    secret_write = case.data_class == "secret" and case.pair not in READS
    deny = (case.pair in DENY_IN_PROD and case.environment in PROD_LIKE) or case.pair in DENY_ALWAYS
    deny = deny or (secret_write and preset == "strict")
    ask = secret_write and preset != "strict"
    allow = case.pair in READS or preset == "permissive"  # permissive: the explicit catch-all permit
    if case.pair == "http.get" and case.target in HTTP_ALLOW:
        allow = True
    if (case.pair in PROJECT_WRITES and case.path_scope == "project") or case.pair in LOCAL_GIT:
        ask, allow = (True, allow) if preset == "strict" else (ask, True)
    if gated:  # §12 "Gate: ask" in every preset: the preset lets the gate decide
        allow = True
    return _PhaseA(deny=deny, ask=ask, allow=allow)


# ---- the oracle: §11.1 gate ----------------------------------------------------------------------------

PROD_INFRA = frozenset(
    {"cloud.create", "cloud.update", "cloud.deploy", "cloud.delete", "cloud.scale"}
    | {"db.schema_change", "db.drop", "db.truncate"}
)
MONEY = frozenset(
    {"payment.charge", "payment.refund", "payment.transfer", "payment.payout", "payment.subscribe"}
)
#: Gate rule -> reason code (§11.1).
GATE_REASONS = {
    "gate.destructive_shell": "irreversible_action",
    "gate.prod_infra": "human_gate_required",
    "gate.external_send": "human_gate_required",
    "gate.secrets_write": "human_gate_required",
    "gate.iam": "human_gate_required",
    "gate.money": "human_gate_required",
    "gate.irreversible": "irreversible_action",
    "gate.declared": "human_gate_required",
    "gate.self_protect": "policy_match",
}


def gate_asks(case: Case) -> frozenset[str]:
    """The §11.1 rules that ask for this case."""
    domain = case.pair.partition(".")[0]
    risk = load_vocabulary().risk(domain, case.pair.partition(".")[2])
    rules = {
        "gate.destructive_shell": case.pair == "shell.exec_destructive",
        "gate.prod_infra": case.pair in PROD_INFRA and case.environment in PROD_LIKE,
        "gate.external_send": case.pair in {"email.send", "tool.external_send"}
        or domain == "notify"
        or case.action_class == "external_send",
        "gate.secrets_write": case.pair in {"secrets.write", "secrets.rotate", "secrets.delete"},
        "gate.iam": case.pair in {"iam.grant", "iam.issue_token"},
        "gate.money": case.pair in MONEY or case.pair == "tool.money" or case.action_class == "money",
        "gate.irreversible": case.pair == "tool.irreversible"
        or case.action_class == "irreversible"
        or risk is Criticality.CRITICAL,
        "gate.declared": case.human_gate == "required",
    }
    return frozenset(rule for rule, hit in rules.items() if hit)


def gate_denies(case: Case) -> frozenset[str]:
    """``gate.self_protect`` (Q27): file-tool writes into the store or the policy root. A copy into the
    store is a write there, so every fs verb but read, list and stat is one."""
    writes = {"fs.write", "fs.append", "fs.copy", "fs.move", "fs.delete", "fs.chmod"}
    return (
        frozenset({"gate.self_protect"})
        if case.pair in writes and case.path_scope == "store"
        else frozenset()
    )


# ---- the oracle: combined ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Expected:
    """The outcome a preset must give a case, and the rules that may be its ``matched_rule``.

    A rule written ``<preset>.*`` stands for any rule of that preset's own file.
    """

    outcome: Outcome
    rules: frozenset[str]

    def accepts(self, outcome: Outcome, rule: str | None) -> bool:
        if outcome is not self.outcome or rule is None:
            return False
        return any(rule == r or (r.endswith(".*") and rule.startswith(r[:-1])) for r in self.rules)


def expected(case: Case, preset: str) -> Expected:
    family = f"{preset}.*"
    asks = gate_asks(case)
    a = _preset(case, preset, gated=bool(asks))
    default = DEFAULTS[preset]
    candidates: list[tuple[Outcome, str]] = []
    if a.deny:
        candidates.append((Outcome.DENY, family))
    elif a.ask or a.allow:
        candidates.append((Outcome.ASK if a.ask else Outcome.ALLOW, family))
    else:
        candidates.append((default, f"engine.default_{default.value}"))
    candidates += [(Outcome.ASK, rule) for rule in sorted(asks)]
    candidates += [(Outcome.DENY, rule) for rule in sorted(gate_denies(case))]
    winner = max(_RANK[o] for o, _ in candidates)
    outcome = next(o for o in _RANK if _RANK[o] == winner)
    rules = {rule for o, rule in candidates if o is outcome}
    if outcome is Outcome.ASK:  # any ask source may win the tie-break (§4.2), by the shipped criticality
        rules.add(family)
        if default is Outcome.ASK and not (a.ask or a.allow):
            rules.add("engine.default_ask")
    return Expected(outcome, frozenset(rules))


def reason_for(rule: str) -> str | None:
    """The reason code the oracle knows for a rule: the §11.1 gate codes and the engine defaults."""
    if rule in GATE_REASONS:
        return GATE_REASONS[rule]
    return {"engine.default_deny": "default_deny", "engine.default_ask": "default_ask"}.get(rule)


def iter_expected(preset: str) -> Iterator[tuple[Case, Expected]]:
    for case in cases():
        yield case, expected(case, preset)
