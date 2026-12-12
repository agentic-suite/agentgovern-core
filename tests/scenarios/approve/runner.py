"""The scenario runner: loads, plays and judges one approval scenario (design/approve-ops.md §4).

A scenario is one TOML file. :func:`parse_scenario` reads it and refuses what it does not know: a key, a
step, a requirement id outside the 34 of §4.1. :func:`play` builds a :class:`World` (the real approval stage
over a fresh store, a ledger and a ``FakeClock``, behind a fake person), plays every step through the real
code paths, and judges the run: each step's ``expect``, the verdict (exact,
:mod:`tests.scenarios.approve.verdict`) and the four checks that hold for every scenario whatever its verdict
says:

1. the ledger verifies;
2. no terminal state changes, and nothing terminal becomes approved;
3. ``consume`` allows only an approved, unconsumed request whose identity matches, once;
4. no claim secret and no value the redactor removed is in the ledger bytes, the logs or any rendered output.

Only the person and the faults are faked. A crash, a lost job, a clock jump and a second user are made in test
code and never change anything under ``src/``.
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import threading
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from unittest import mock

from agentgovern import layout
from agentgovern.action import Action
from agentgovern.approve import intake as intake_module
from agentgovern.approve import lifecycle
from agentgovern.approve.answer import Arrival
from agentgovern.approve.bus import spool as spool_module
from agentgovern.approve.channels.terminal import TerminalChannel
from agentgovern.approve.contract import ApprovalRecord, State, current_resolution, validate_request
from agentgovern.approve.frames import ApprovalFrames
from agentgovern.approve.stage import ApprovalStage, open_stage
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import ApprovalRouting, Config, approval_routing, load_config
from agentgovern.context import RunContext
from agentgovern.errors import AgentgovernError
from agentgovern.intake.ask import AskService
from agentgovern.record.ledger.dedup import local_key
from agentgovern.record.ledger.writer import Ledger
from agentgovern.record.verify import verify_sink
from agentgovern.redact import Receipt
from agentgovern.service import socket as svc
from tests.approve.store.support import open_ledger
from tests.canary import CANARIES
from tests.scenarios.approve.steps import (
    STEPS,
    MissingSeam,
    SimulatedCrash,
    Step,
    StepFailure,
    StepResult,
    check_expect,
    default_decision,
    plan_classes,
    validate_step,
)
from tests.scenarios.approve.verdict import (
    Mismatch,
    Normalizer,
    Observed,
    ReceiptItem,
    ScenarioError,
    Verdict,
    compare,
    parse_verdict,
    render_mismatches,
)

__all__ = [
    "BLOCKERS",
    "GROUPS",
    "REPO",
    "REQUIREMENT_IDS",
    "SCENARIO_DIR",
    "Case",
    "Cast",
    "ClaimInfo",
    "CorpusCase",
    "Known",
    "Person",
    "Played",
    "Scenario",
    "World",
    "build_config",
    "discover",
    "dump_toml",
    "expand",
    "load_scenario",
    "parse_scenario",
    "play",
    "prd_approval_rows",
    "scenario_files",
]

SCENARIO_DIR: Final = Path(__file__).resolve().parent
REPO: Final = SCENARIO_DIR.parents[2]
SNAPSHOT_DIR: Final = SCENARIO_DIR / "snapshots"
START: Final = datetime(2026, 1, 1, tzinfo=UTC)

#: The six folders a scenario lives in (§4.2).
GROUPS: Final = ("lifecycle", "card", "answer", "delivery", "intake", "principal")
#: The six release blockers of G30 (§5.1).
BLOCKERS: Final = (
    "spoof-replay-forge",
    "poisoned-corpus",
    "flood-pack",
    "illegal-transitions",
    "self-asserted-trust",
    "console-forgery",
)
#: The 34 requirement ids of §4.1. Hard-coded on purpose: a requirement added to or dropped from PRD 05 shows
#: up as a failing meta test, not as a catalogue that quietly changed.
REQUIREMENT_IDS: Final = (
    *(f"AP-{n}" for n in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14)),
    *(f"AP-{n}" for n in (20, 21, 22, 23, 24, 25, 26, 27)),
    "AP-40",
    "AP-42",
    "AP-43",
    "AP-44",
    "AP-79",
    "AP-95",
    *(f"IN-{n}" for n in (60, 61, 62, 63, 64, 65)),
    "IN-81",
)

SCENARIO_KEYS: Final = frozenset(
    {"id", "title", "requirements", "gates", "blocker", "cast", "config", "steps", "verdict", "corpus"}
)
REQUIRED_KEYS: Final = SCENARIO_KEYS - {"corpus", "config"}
CAST_KEYS: Final = frozenset({"owner", "principals"})
PERSON_KEYS: Final = frozenset({"uid", "tty", "roster"})
_GATE = re.compile(r"^G\d+$")
_WIRE = re.compile(r"cl_[0-9a-f]{12}\.[0-9a-f]{32}")
_SUBST = re.compile(r"\$identity\(([^)]+)\)|\$claim\(([^)]+)\)|\$store\b|\$([A-Za-z][A-Za-z0-9_-]*)")
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


# ---------------------------------------------------------------------------- the scenario file


@dataclass(frozen=True)
class Person:
    """One member of the cast: a name, a uid, whether they hold a TTY, and their rostered classes."""

    name: str
    uid: int
    tty: bool = True
    roster: tuple[str, ...] = ()


@dataclass(frozen=True)
class Cast:
    owner: str
    people: Mapping[str, Person]


@dataclass(frozen=True)
class Scenario:
    """A parsed scenario file."""

    id: str
    title: str
    requirements: tuple[str, ...]
    gates: tuple[str, ...]
    blocker: str
    cast: Cast
    config: Mapping[str, Any]
    steps: tuple[Step, ...]
    verdict: Verdict
    corpus: str | None
    #: The file's own text: the canary reads the values a scenario puts in (design §4.5, check 4).
    text: str = ""


def _table(value: object, where: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(type(k) is str for k in value):
        raise ScenarioError(f"{where} must be a table")
    return value


def _unknown(table: Mapping[str, Any], allowed: frozenset[str], where: str) -> None:
    extra = sorted(set(table) - allowed)
    if extra:
        raise ScenarioError(
            f"{where} has the unknown key(s) {', '.join(repr(k) for k in extra)}; "
            f"the keys are {', '.join(sorted(allowed))}"
        )


def _text_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(type(v) is str for v in value):
        raise ScenarioError(f"{where} must be a list of text")
    return tuple(value)


def _parse_cast(raw: object) -> Cast:
    table = _table(raw, "cast")
    _unknown(table, CAST_KEYS, "cast")
    owner = table.get("owner")
    if type(owner) is not str or not owner:
        raise ScenarioError("cast.owner must name the store owner")
    given = _table(table.get("principals"), "cast.principals")
    people: dict[str, Person] = {}
    for name, body in given.items():
        where = f"cast.principals.{name}"
        entry = _table(body, where)
        _unknown(entry, PERSON_KEYS, where)
        uid = entry.get("uid")
        if type(uid) is not int or uid < 0:
            raise ScenarioError(f"{where}.uid must be a whole number, 0 or more")
        tty = entry.get("tty", True)
        if type(tty) is not bool:
            raise ScenarioError(f"{where}.tty must be true or false")
        roster = _text_list(entry["roster"], f"{where}.roster") if "roster" in entry else ()
        people[name] = Person(name, uid, tty, roster)
    if owner not in people:
        known = ", ".join(people) or "none"
        raise ScenarioError(f"cast.owner {owner!r} is not one of cast.principals ({known})")
    return Cast(owner, people)


def _parse_scenario(raw: dict[str, Any], stem: str | None, text: str) -> Scenario:
    _unknown(raw, SCENARIO_KEYS, "the file")
    missing = sorted(REQUIRED_KEYS - set(raw))
    if missing:
        raise ScenarioError(f"the file lacks {', '.join(repr(k) for k in missing)}")
    ident, title, requirements, gates, blocker = _parse_header(raw, stem)
    config = _table(raw.get("config", {}), "config")
    steps, corpus = _parse_steps(raw)
    return Scenario(
        id=ident,
        title=title,
        requirements=requirements,
        gates=gates,
        blocker=blocker,
        cast=_parse_cast(raw["cast"]),
        config=config,
        steps=steps,
        verdict=parse_verdict(raw["verdict"]),
        corpus=corpus,
        text=text,
    )


def _parse_header(
    raw: Mapping[str, Any], stem: str | None
) -> tuple[str, str, tuple[str, ...], tuple[str, ...], str]:
    """``id``, ``title``, ``requirements``, ``gates`` and ``blocker``, each checked."""
    ident = raw["id"]
    if type(ident) is not str or not ident:
        raise ScenarioError("id must be text")
    if stem is not None and ident != stem:
        raise ScenarioError(f"id {ident!r} must equal the file name {stem!r}")
    title = raw["title"]
    if type(title) is not str or not title.strip():
        raise ScenarioError("title must be text")
    requirements = _text_list(raw["requirements"], "requirements")
    if not requirements:
        raise ScenarioError("requirements needs at least one id")
    for rid in requirements:
        if rid not in REQUIREMENT_IDS:
            raise ScenarioError(f"requirement {rid!r} is not one of the 34 ids of design/approve-ops.md 4.1")
    gates = _text_list(raw["gates"], "gates")
    for gate in gates:
        if not _GATE.match(gate):
            raise ScenarioError(f"gate {gate!r} must look like G7")
    blocker = raw["blocker"]
    if type(blocker) is not str or blocker not in ("", *BLOCKERS):
        raise ScenarioError(f"blocker must be empty or one of: {', '.join(BLOCKERS)}")
    return ident, title, requirements, gates, blocker


def _parse_steps(raw: Mapping[str, Any]) -> tuple[tuple[Step, ...], str | None]:
    """The steps, and the corpus glob that feeds the ``create`` step when there is one."""
    raw_steps = raw["steps"]
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ScenarioError("steps needs at least one [[steps]] table")
    steps = tuple(validate_step(item, n, "the file") for n, item in enumerate(raw_steps))
    corpus = raw.get("corpus")
    if corpus is not None:
        if type(corpus) is not str or not corpus or Path(corpus).is_absolute() or ".." in Path(corpus).parts:
            raise ScenarioError(
                "corpus must be a repo-relative glob such as tests/fixtures/approve/poisoned/*.json"
            )
        if not any(step.do == "create" for step in steps):
            raise ScenarioError(
                "a corpus scenario needs a `create` step: the corpus file is that step's request"
            )
    kinds = {str(s.params.get("cause")) for s in steps if s.do == "lose-job"}
    if "overflow" in kinds and kinds & {"unreadable", "publish-failed"}:
        raise ScenarioError(
            "lose-job `overflow` needs the in-process bus and the other causes need the spool: split it"
        )
    return steps, corpus


def parse_scenario(text: str, *, source: str = "<inline>", stem: str | None = None) -> Scenario:
    """Read one scenario from TOML ``text``. A refusal names ``source``, the key and the fix."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ScenarioError(f"{source}: not valid TOML: {exc}") from None
    try:
        return _parse_scenario(raw, stem, text)
    except ScenarioError as exc:
        raise ScenarioError(f"{source}: {exc}") from None


def load_scenario(path: Path) -> Scenario:
    """Read the scenario file at ``path``; its ``id`` must equal the file stem."""
    return parse_scenario(path.read_text(encoding="utf-8"), source=_shown(path), stem=path.stem)


def _shown(path: Path) -> str:
    try:
        return path.relative_to(REPO).as_posix()
    except ValueError:
        return path.as_posix()


def scenario_files() -> list[Path]:
    """Every ``*.toml`` under ``approve/<group>/``, sorted by group and name."""
    return [path for group in GROUPS for path in sorted((SCENARIO_DIR / group).glob("*.toml"))]


# ---------------------------------------------------------------------------- the corpus (§5.2)


@dataclass(frozen=True)
class CorpusCase:
    """One corpus file: its request laid over the ``create`` step's, and what intake must do with it."""

    stem: str
    request: Mapping[str, Any]
    expect: str
    text: str


def _load_corpus_file(path: Path) -> CorpusCase:
    text = path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise ScenarioError(f"{_shown(path)}: not valid JSON: {exc}") from None
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("request"), dict)
        or doc.get("expect")
        not in (
            "render",
            "rejected",
        )
    ):
        raise ScenarioError(
            f"{_shown(path)}: a corpus file needs `request` (a table) and `expect` (render or rejected)"
        )
    return CorpusCase(path.stem, doc["request"], doc["expect"], text)


@dataclass(frozen=True)
class Case:
    """One pytest case: a scenario, or one run of a corpus scenario over one corpus file."""

    id: str
    scenario: Scenario
    corpus: CorpusCase | None = None


def expand(scenario: Scenario) -> list[Case]:
    """The cases of ``scenario``: itself, or once per file of its corpus with the id ``<id>[<file stem>]``."""
    if scenario.corpus is None:
        return [Case(scenario.id, scenario)]
    files = sorted(REPO.glob(scenario.corpus))
    if not files:
        raise ScenarioError(f"{scenario.id}: the corpus {scenario.corpus!r} matches no file")
    return [Case(f"{scenario.id}[{path.stem}]", scenario, _load_corpus_file(path)) for path in files]


def discover() -> list[tuple[str, Case | ScenarioError]]:
    """Every scenario file, expanded. A file that does not load comes back as its error, under its stem."""
    out: list[tuple[str, Case | ScenarioError]] = []
    for path in scenario_files():
        try:
            out += [(case.id, case) for case in expand(load_scenario(path))]
        except ScenarioError as exc:
            out.append((path.stem, exc))
    return out


# ---------------------------------------------------------------------------- PRD 05 (the meta test, §4.7)


def prd_approval_rows(text: str) -> dict[str, str]:
    """The approval rows of PRD 05 and their release cell: every ``AP-`` row, and the rows of §1.6 ("Approval
    requests from outside")."""
    rows: dict[str, str] = {}
    heading = ""
    for line in text.splitlines():
        if line.startswith("#"):
            heading = line
            continue
        found = re.match(r"^\|\s*((?:AP|IN)-\d+)\s*\|.*\|\s*([^|]*?)\s*\|\s*$", line)
        if found is None:
            continue
        ident = found.group(1)
        if ident.startswith("AP-") or heading.startswith("### 1.6") or ident == "IN-81":
            rows[ident] = found.group(2)
    return rows


# ---------------------------------------------------------------------------- config


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _merge(into: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    for key, value in over.items():
        if isinstance(value, Mapping) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = _plain(value)
    return into


def _nest(flat: Mapping[str, Any]) -> dict[str, Any]:
    """``{"approval.class.bulk": {...}}`` as nested tables: the keys of ``[config]`` are dotted paths."""
    out: dict[str, Any] = {}
    for key, value in flat.items():
        parts = key.split(".")
        node = out
        for part in parts[:-1]:
            nxt = node.setdefault(part, {})
            if not isinstance(nxt, dict):
                raise ScenarioError(f"config key {key!r} clashes with another key")
            node = nxt
        _merge(node, {parts[-1]: value})
    return out


def build_config(scenario: Scenario) -> dict[str, Any]:
    """The user config of the scenario's store: its ``[config]``, then what the cast and the steps need.

    A person's ``roster`` gives a roster ``r-<class>`` of the persons listed for that class, set as the
    class's tier-1 roster. An ``ask`` ``class`` gets an ``approval.mapping.rule`` entry. A ``lose-job`` of
    cause ``unreadable`` or ``publish-failed`` switches the bus to the spool. Whatever the scenario wrote
    itself is kept.
    """
    cfg = _nest(scenario.config)
    approval = cfg.setdefault("approval", {})
    classes = approval.setdefault("class", {})
    rosters = approval.setdefault("roster", {})
    by_class: dict[str, list[str]] = {}
    for person in scenario.cast.people.values():
        for klass in person.roster:
            by_class.setdefault(klass, []).append(person.name)
    for klass, members in by_class.items():
        name = f"r-{klass}"
        rosters.setdefault(name, {"members": members})
        classes.setdefault(klass, {}).setdefault("roster", name)
    rules = approval.setdefault("mapping", {}).setdefault("rule", {})
    for rule, klass in plan_classes(scenario.steps).items():
        rules.setdefault(rule, klass)
    causes = {str(s.params.get("cause")) for s in scenario.steps if s.do == "lose-job"}
    if causes & {"unreadable", "publish-failed"}:
        cfg.setdefault("bus", {}).setdefault("driver", "spool")
    return cfg


def _key(name: str) -> str:
    return name if _BARE_KEY.match(name) else json.dumps(name)


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_value(v) for v in value) + "]"
    if isinstance(value, Mapping):
        if not value:
            return "{}"
        return "{ " + ", ".join(f"{_key(str(k))} = {_value(v)}" for k, v in value.items()) + " }"
    raise ScenarioError(f"config value {value!r} cannot be written as TOML")


def dump_toml(table: Mapping[str, Any], prefix: tuple[str, ...] = ()) -> str:
    """``table`` as TOML: scalars and lists first, then each sub-table under its own ``[a.b]`` header."""
    lines = [f"{_key(k)} = {_value(v)}" for k, v in table.items() if not isinstance(v, Mapping)]
    out = "\n".join(lines) + ("\n" if lines else "")
    for key, value in table.items():
        if isinstance(value, Mapping):
            path = (*prefix, key)
            body = dump_toml(value, path)
            out += f"\n[{'.'.join(_key(p) for p in path)}]\n{body}"
    return out


# ---------------------------------------------------------------------------- the world

Builder = Callable[
    [str | None, Mapping[str, Any] | None, str | None], tuple[Action, RunContext, dict[str, Any]]
]


@dataclass
class Known:
    """A request a scenario named: its id, identity, how to rebuild the call, and its redaction receipts."""

    ref: str
    request_id: str
    identity: str
    build: Builder
    receipts: tuple[ReceiptItem, ...] = ()


@dataclass(frozen=True)
class ClaimInfo:
    """A claim a step opened and kept under a name."""

    name: str
    ref: str
    wire: str
    claim_id: str


@dataclass
class Spy:
    """What the intake's ``validate_request`` redacted during one step."""

    receipts: tuple[Receipt, ...] = ()

    def receipts_for(self, _record: ApprovalRecord) -> tuple[Receipt, ...]:
        return self.receipts


@dataclass
class _Served:
    runtime: Path
    server: svc.Server
    stop: threading.Event
    thread: threading.Thread


class _LogCapture(logging.Handler):
    """Every log record of the library, as text, for the canary."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(f"{record.getMessage()} {record.__dict__!r}")


def _down(*_args: object, **_kwargs: object) -> None:
    raise AgentgovernError(
        "audit_sink_error", what="The sink is down.", now="Nothing was written.", next_step="Wait."
    )


class World:
    """One scenario's stage: store, ledger, bus, intake, answer pipeline, scheduler and consumer, in files
    under ``tmp``, with a ``FakeClock``. The step functions of :mod:`tests.scenarios.approve.steps` act on
    it."""

    def __init__(self, scenario: Scenario, tmp: Path, corpus: CorpusCase | None = None) -> None:
        self.scenario = scenario
        self.root = tmp
        self.store_dir = tmp / "store"
        self.repo = REPO
        self.corpus = corpus
        self.clock = FakeClock(START)
        self.people = dict(scenario.cast.people)
        self.owner = self.people[scenario.cast.owner]
        self.known: dict[str, Known] = {}
        self.claims: dict[str, ClaimInfo] = {}
        self._by_ref: dict[str, list[str]] = {}
        self.cards: list[str] = []
        self.refusal = ""
        self.reason_codes: list[str] = []
        self.outputs: list[str] = []
        self.violations: list[str] = []
        self.store_writes = 0
        self.baseline = 0
        self._allowed: set[str] = set()
        self._calls = 0
        self._agents: dict[str, int] = {}
        self._servers: dict[int, _Served] = {}
        self._patches: list[Any] = []
        self._infra: set[int] = set()
        self._down = False
        self._service: AskService | None = None
        self.logs = _LogCapture()
        self._logger = logging.getLogger("agentgovern")
        self._logger.addHandler(self.logs)
        self.key = b""
        layout.ensure_store(self.store_dir)
        config_file = self.store_dir / "config.toml"
        config_file.write_text(dump_toml(build_config(scenario)), encoding="utf-8")
        config_file.chmod(0o600)
        self._open()
        self.stage.pump()  # the recovery pass of a fresh start has nothing to recover
        self.baseline = len(self.records())

    # ------------------------------------------------------------------ opening and closing

    def _open(self, before: int = 0) -> None:
        """Open guard, ledger and stage over the store. ``before`` is how many records the ledger held when it
        was closed: what opening it again writes is not the scenario's."""
        self.guard = TimeGuard(self.clock, self.store_dir / "high-water")
        self.ledger: Ledger = open_ledger(self.store_dir, self.guard)
        opened = len(self.records())
        self._infra.update(range(before, opened))  # what opening the ledger writes is not the scenario's
        self.key = local_key(self.ledger)[0]
        user = self.store_dir / "config.toml"
        self.config: Config = load_config(system=None, user=user, project=None, env={}, flags={}).config
        self.routing: ApprovalRouting = approval_routing(
            system=None, user_dir=self.store_dir, project=None, env={}, owner=self.owner.name
        )
        self.stage: ApprovalStage = open_stage(
            self.store_dir,
            self.config,
            ledger=self.ledger,
            guard=self.guard,
            routing=lambda: self.routing,
        )
        self.store = self.stage.store
        self.intake = self.stage.intake
        self.frames = ApprovalFrames(self.intake, lambda _action, _ctx: default_decision())
        self._service = None
        self._down = False

    def _close_stage(self) -> None:
        for served in self._servers.values():
            served.stop.set()
            served.thread.join(timeout=5)
            served.server.close()
            shutil.rmtree(served.runtime, ignore_errors=True)
        self._servers.clear()
        self._service = None
        self.stage.close()
        with contextlib.suppress(OSError):
            self.guard.flush()
        self.ledger.close()

    def _stop_patches(self) -> None:
        while self._patches:
            self._patches.pop().stop()

    def restart(self) -> None:
        """Close and reopen on the same files, then run the scheduler's recovery pass (AP-5)."""
        self._stop_patches()
        held = len(self.records())
        self._close_stage()
        self._open(held)
        self.stage.pump()

    def close(self) -> None:
        self._stop_patches()
        self._close_stage()
        self._logger.removeHandler(self.logs)

    # ------------------------------------------------------------------ what the steps need

    def records(self) -> list[dict[str, Any]]:
        """Every ledger record so far, as the sink holds it."""
        out: list[dict[str, Any]] = [json.loads(line) for line in self.ledger.sink.read()]
        return out

    def principal(self, name: str) -> Person:
        person = self.people.get(name)
        if person is None:
            raise ScenarioError(f"the cast has no {name!r}; it has {', '.join(self.people)}")
        return person

    def known_of(self, ref: str) -> Known:
        found = self.known.get(ref)
        if found is None:
            raise ScenarioError(f"no request is named {ref!r} yet; name one with `ref` on an earlier step")
        return found

    def ref_of(self, request_id: str) -> str | None:
        return next((k.ref for k in self.known.values() if k.request_id == request_id), None)

    def bind(self, ref: str, record: ApprovalRecord, build: Builder, receipts: Sequence[Receipt]) -> None:
        """Name ``record`` ``ref``. A ref names one request for the whole scenario."""
        existing = self.known.get(ref)
        if existing is not None:
            if existing.request_id != record.request_id:
                raise ScenarioError(f"ref {ref!r} already names another request; use a new ref")
            return
        twin = next((k for k in self.known.values() if k.request_id == record.request_id), None)
        items = tuple(ReceiptItem(r.field_path, r.cls, r.count, r.rule_id) for r in receipts)
        self.known[ref] = Known(
            ref,
            record.request_id,
            record.action_identity,
            build,
            twin.receipts if twin is not None else items,
        )

    def keep_claim(self, name: str, ref: str, wire: str) -> None:
        self.claims[name] = ClaimInfo(name, ref, wire, wire.partition(".")[0])
        self._by_ref.setdefault(ref, []).append(name)

    def latest_claim(self, ref: str) -> ClaimInfo | None:
        names = self._by_ref.get(ref)
        return self.claims.get(names[-1]) if names else None

    def keep_card(self, text: str) -> None:
        self.cards.append(text)

    def next_call(self) -> int:
        self._calls += 1
        return self._calls

    def agent_index(self, agent: str) -> int:
        return self._agents.setdefault(agent, len(self._agents) + 1)

    def arrival(self, name: str, over: Mapping[str, Any]) -> Arrival:
        """What the channel established about an answer: the person's own facts, with ``over`` laid on top."""
        allowed = {"tty", "peer_uid_ok", "uid", "principal", "channel", "can_answer", "signature_ok"}
        extra = sorted(set(over) - allowed)
        if extra:
            raise ScenarioError(f"answer.arrival has unknown key(s) {extra}; the keys are {sorted(allowed)}")
        person = self.principal(name)
        uid = over.get("uid", person.uid)
        principal = over.get("principal", person.name)
        return Arrival(
            channel=str(over.get("channel", "terminal")),
            principal=None if principal == "" else str(principal),
            can_answer=bool(over.get("can_answer", True)),
            peer_uid_ok=bool(over.get("peer_uid_ok", uid == self.owner.uid)),
            tty=bool(over.get("tty", person.tty)),
            signature_ok=over.get("signature_ok"),
        )

    def edit_config(self, changes: Mapping[str, Any]) -> None:
        """Lay ``changes`` (dotted keys, as in ``[config]``) over the store's config file, then read the
        routing again: the roster is read on every answer, so an edit applies at the next one (AP-77)."""
        path = self.store_dir / "config.toml"
        cfg = tomllib.loads(path.read_text(encoding="utf-8"))
        path.write_text(dump_toml(_merge(cfg, _nest(changes))), encoding="utf-8")
        self.routing = approval_routing(
            system=None, user_dir=self.store_dir, project=None, env={}, owner=self.owner.name
        )

    def subst_text(self, text: str) -> str:
        def one(found: re.Match[str]) -> str:
            if found.group(1) is not None:
                return self.known_of(found.group(1)).identity
            if found.group(2) is not None:
                claim = self.claims.get(found.group(2))
                if claim is None:
                    raise ScenarioError(f"$claim({found.group(2)}) names no claim: `open` one with `claim`")
                return claim.wire
            if found.group(0) == "$store":
                return str(self.store_dir)
            ref = self.known.get(found.group(3))
            return found.group(0) if ref is None else ref.request_id

        return _SUBST.sub(one, text)

    def subst(self, value: Any) -> Any:
        """``$r1``, ``$identity(r1)``, ``$claim(name)`` and ``$store`` replaced by what they name."""
        if isinstance(value, str):
            return self.subst_text(value) if "$" in value else value
        if isinstance(value, list):
            return [self.subst(v) for v in value]
        if isinstance(value, Mapping):
            return {k: self.subst(v) for k, v in value.items()}
        return value

    # ------------------------------------------------------------------ the ask service and its socket

    def _name_of(self, uid: int) -> str:
        if uid == self.owner.uid:
            return self.owner.name
        return next((p.name for p in self.people.values() if p.uid == uid), f"uid:{uid}")

    @property
    def service(self) -> AskService:
        if self._service is None:
            self._service = self.stage.ask_service(
                channel=TerminalChannel(daemon_uid=self.owner.uid, names=self._name_of),
                uid=self.owner.uid,
                tiers_for=lambda record: self.routing.classes[record.class_].tiers,
            )
        return self._service

    def call_service(self, op: str, fields: Mapping[str, Any], name: str) -> dict[str, Any]:
        """One op of the ``ask`` phase, as the daemon calls it for a peer with ``name``'s uid."""
        frame = {"v": 1, "id": f"s{self.next_call()}", "phase": "ask", "payload": {"op": op, **fields}}
        with svc.peer_context(self.principal(name).uid):
            reply: dict[str, Any] = self.service.handle(frame)
        return reply

    def runtime(self, name: str) -> Path:
        """The runtime directory of a daemon socket whose peer is ``name``, for a real command."""
        person = self.principal(name)
        served = self._servers.get(person.uid)
        if served is None:
            runtime = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
            path = svc.socket_path("daemon", {"XDG_RUNTIME_DIR": str(runtime)})
            handler = functools.partial(svc.handle_request, phases={"ask": self.service.handle})
            uid = person.uid
            server = svc.Server(path, handler, uid=uid, peer_uid_fn=lambda _conn: uid)
            server.start()
            stop = threading.Event()
            thread = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
            thread.start()
            served = self._servers[uid] = _Served(runtime, server, stop, thread)
        return served.runtime

    # ------------------------------------------------------------------ spies and faults

    @contextlib.contextmanager
    def intake_spies(self) -> Iterator[Spy]:
        """Keep the receipts of the redaction the intake runs, for the verdict's ``receipts``."""
        spy = Spy()
        real = validate_request  # the intake's own name for it is the one patched below

        def wrapped(raw: object, **kwargs: Any) -> Any:
            checked = real(raw, **kwargs)
            spy.receipts = tuple(checked.receipts)
            return checked

        with mock.patch.object(intake_module, "validate_request", wrapped):
            yield spy

    def _start(self, patch: Any) -> None:
        patch.start()
        self._patches.append(patch)

    def _ledger_down(self) -> None:
        if not self._down:
            self._down = True
            self._start(mock.patch.object(self.ledger, "append_batch", side_effect=_down))

    def arm_crash(self, at: str) -> None:
        """Break the next answer at ``at``; the ledger stays down until the ``restart`` that follows (AP-8).

        ``after-decided``: the answer's ledger append fails, so nothing is approved and the request resolves
        deny ``crash_recovered``. ``after-prepare``: the append succeeds and the process dies before the store
        is finalized, so recovery finalizes to the outcome the ledger holds.
        """
        if at == "after-decided":
            self._ledger_down()
            return

        def die(_tx_id: str) -> None:
            self._ledger_down()
            raise SimulatedCrash

        self._start(mock.patch.object(self.store, "finalize", die))

    def note_died(self) -> None:
        """The process died inside a step: nothing more reaches the ledger until the restart."""
        self._ledger_down()

    def arm_publish_failure(self) -> None:
        """The spool's next write fails once, as a full disk does: the bus reports the loss itself."""
        if self.config.bus.driver != "spool":
            raise MissingSeam('lose-job publish-failed needs the spool bus; set `bus.driver = "spool"`')
        state = {"armed": True}
        real = layout.create_file_atomic  # the spool's own name for it is the one patched below

        def failing(*args: Any, **kwargs: Any) -> Any:
            if state["armed"]:
                state["armed"] = False
                raise OSError("no space left on device")
            return real(*args, **kwargs)

        self._start(mock.patch.object(spool_module, "create_file_atomic", failing))

    # ------------------------------------------------------------------ the standing checks

    def snapshot(self) -> dict[str, tuple[Any, ...]]:
        """The state facts of every request in the store, read straight from the table."""
        path = self.store_dir / "approvals" / "approvals.db"
        con = sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True, timeout=30)
        try:
            rows = con.execute(
                "SELECT request_id, state, tier, consumed_us, tx_pending, decided_seq FROM requests"
            ).fetchall()
            counts = dict(
                con.execute(
                    "SELECT request_id, COUNT(*) FROM answers WHERE status = 'committed' GROUP BY request_id"
                ).fetchall()
            )
        finally:
            con.close()
        return {row[0]: (*row[1:], counts.get(row[0], 0)) for row in rows}

    def after_step(self, before: Mapping[str, tuple[Any, ...]]) -> None:
        """Count the changes to requests that already existed, and hold terminal states to account (G7)."""
        for rid, now in self.snapshot().items():
            was = before.get(rid)
            if was is None:
                continue
            if was != now:
                self.store_writes += 1
            if was[0] != "pending" and now[0] != was[0]:
                self.violations.append(f"request {rid} left the terminal state {was[0]} for {now[0]}")

    def note_allow(self, request_id: str, _action: Action) -> None:
        """An allow the hook path gave: once per request (G6)."""
        if request_id in self._allowed:
            self.violations.append(f"request {request_id} was allowed more than once")
        self._allowed.add(request_id)

    def check_consume(self, request_id: str, action: Action, before: ApprovalRecord | None) -> None:
        """An allow from ``consume`` must be for an approved, unconsumed request of this identity, inside its
        deadline, and only once (G6, AP-2)."""
        problems: list[str] = []
        if before is None:
            problems.append("it is not in the store")
        else:
            if before.state is not State.APPROVED:
                problems.append(f"its state was {before.state.value}")
            if before.consumed_at is not None:
                problems.append("it was already consumed")
            if before.action_identity != lifecycle.action_identity(action):
                problems.append("its identity is not the call's")
            if self.clock.now() >= datetime.fromisoformat(before.expires_at):
                problems.append("it was past its deadline")
        if request_id in self._allowed:
            problems.append("it was allowed before")
        self._allowed.add(request_id)
        if problems:
            self.violations.append(f"consume allowed request {request_id}, but {'; '.join(problems)}")

    def _haystacks(self) -> list[tuple[str, str]]:
        ledger = "\n".join(
            line if isinstance(line, str) else line.decode("utf-8", "replace")
            for line in self.ledger.sink.read()
        )
        return [
            ("the ledger", ledger),
            ("the logs", "\n".join(self.logs.lines)),
            ("a step's output", "\n".join(self.outputs)),
            ("a rendered card", "\n".join(self.cards)),
        ]

    def canary(self) -> list[str]:
        """Check 4: no claim secret and no removed value in the ledger, the logs or any output."""
        secrets: dict[str, str] = {}
        for claim in self.claims.values():
            secrets[f"the secret of claim {claim.name!r}"] = claim.wire.partition(".")[2]
            secrets[f"the wire form of claim {claim.name!r}"] = claim.wire
        sources = self.scenario.text + (self.corpus.text if self.corpus is not None else "")
        markers = sorted({c.marker for c in CANARIES if c.marker in sources})
        found: list[str] = []
        for place, text in self._haystacks():
            for what, secret in secrets.items():
                if secret and secret in text:
                    found.append(f"{what} is in {place}")
            if _WIRE.search(text):
                found.append(f"a claim in its wire form is in {place}")
            found += [f"the canary value {marker!r} is in {place}" for marker in markers if marker in text]
        return found

    def standing(self) -> list[str]:
        """The four checks of §4.5 that hold whatever the verdict says. Each failure is one line."""
        out = list(self.violations)
        report = verify_sink(self.ledger.sink)
        if not report.intact:
            out.append(f"the ledger does not verify: {[repr(b) for b in report.breaks][:3]}")
        return out + self.canary()

    # ------------------------------------------------------------------ what the run produced

    def observe(self) -> Observed:
        """The run in the words of the verdict, with every id replaced by its name."""
        norm = Normalizer()
        for item in self.known.values():
            norm.request(item.ref, item.request_id, item.identity)
            norm.suffix(item.ref, item.identity)
        for claim in self.claims.values():
            norm.claim(claim.name, claim.claim_id)
        seen = Observed()
        for index, record in enumerate(self.records()):
            if index < self.baseline or index in self._infra:
                continue
            seen.events.append(str(record["type"]).removeprefix("agentgovern."))
            seen.event_payloads.append(norm.value(record.get("payload", {})))
        seen.reason_codes = [norm.text(code) for code in self.reason_codes]
        for item in self.known.values():
            stored = self.store.read(item.request_id)
            if stored is None:
                continue
            resolution = current_resolution(stored, read="enforcer")
            seen.requests[item.ref] = {
                "state": stored.state.value,
                "consumed": stored.consumed_at is not None,
                "tier": stored.tier,
                "answered_by": stored.resolution.answered_by if stored.resolution is not None else None,
                "class": stored.class_,
                "trust": {name: getattr(t, "value", str(t)) for name, t in stored.trust.items()},
            }
            seen.resolutions[item.ref] = {
                "status": resolution.status,
                "outcome": resolution.outcome,
                "reason_code": resolution.reason_code,
                "retryable": resolution.retryable,
                "answered_by": resolution.answered_by,
                "rescope_hint": bool(resolution.rescope_hint),
            }
            seen.receipts[item.ref] = list(item.receipts)
        seen.store_writes = self.store_writes
        seen.cards = [norm.card(card) for card in self.cards]
        return seen


# ---------------------------------------------------------------------------- playing


@dataclass
class Played:
    """The judgement of one run."""

    case_id: str
    #: A step's ``expect`` that did not hold, one line each.
    steps: list[str] = field(default_factory=list)
    mismatches: list[Mismatch] = field(default_factory=list)
    #: A standing check that failed, one line each.
    standing: list[str] = field(default_factory=list)
    observed: Observed = field(default_factory=Observed)

    @property
    def ok(self) -> bool:
        return not (self.steps or self.mismatches or self.standing)

    def report(self) -> str:
        """The failure text: the steps, then the verdict side by side, then the standing checks."""
        parts: list[str] = []
        if self.steps:
            listed = "\n".join(f"  - {line}" for line in self.steps)
            parts.append(f"steps whose `expect` did not hold:\n{listed}")
        if self.mismatches:
            parts.append(render_mismatches(self.case_id, self.mismatches))
        if self.standing:
            listed = "\n".join(f"  - {line}" for line in self.standing)
            parts.append(f"standing checks that failed:\n{listed}")
        return f"scenario {self.case_id} failed\n" + "\n\n".join(parts)


def _snapshot_reader(name: str) -> str:
    if Path(name).name != name or not name:
        raise ScenarioError(f"verdict.card {name!r} must be a file name inside snapshots/")
    path = SNAPSHOT_DIR / name
    if not path.is_file():
        raise ScenarioError(f"verdict.card names {name!r}, and snapshots/{name} does not exist")
    return path.read_text(encoding="utf-8")


def _label(step: Step) -> str:
    ref = step.params.get("ref")
    return f"step {step.index + 1} ({step.do}{f' {ref}' if isinstance(ref, str) else ''})"


def _run_step(world: World, step: Step) -> StepResult:
    label = _label(step)
    try:
        return STEPS[step.do](world, world.subst(step.params))
    except ScenarioError as exc:
        raise ScenarioError(f"{label}: {exc}") from None
    except MissingSeam as exc:
        raise MissingSeam(f"{label}: {exc}") from None
    except StepFailure as exc:
        raise StepFailure(f"{label}: {exc}") from None
    except Exception as exc:
        raise StepFailure(f"{label} raised {type(exc).__name__}: {exc}") from exc


def play(
    scenario: Scenario, tmp: Path, corpus: CorpusCase | None = None, *, case_id: str | None = None
) -> Played:
    """Play ``scenario`` in a fresh world under ``tmp`` and judge it. Raises on a step that cannot run;
    everything the run produced is in the result."""
    world = World(scenario, tmp, corpus)
    played = Played(case_id or scenario.id)
    rejected = corpus is not None and corpus.expect == "rejected"
    try:
        for step in scenario.steps:
            before = world.snapshot()
            result = _run_step(world, step)
            world.after_step(before)
            world.outputs += result.outputs
            if step.do in ("answer", "consume") and result.reason_code is not None:
                world.reason_codes.append(result.reason_code)
            played.steps += [f"{_label(step)}: {line}" for line in check_expect(step, result)]
            if rejected and step.do == "create":  # a rejected corpus file ends at the refused create
                if result.error != "request_invalid":
                    played.steps.append(
                        f"{_label(step)}: the corpus file is expected to be refused `request_invalid`, "
                        f"and the step gave error {result.error!r}"
                    )
                break
        played.observed = world.observe()
        if rejected:
            if played.observed.events:
                played.steps.append(f"a refused corpus file wrote events: {played.observed.events}")
            if world.known:
                played.steps.append(f"a refused corpus file stored requests: {sorted(world.known)}")
        else:
            played.mismatches = compare(scenario.verdict, played.observed, snapshot=_snapshot_reader)
        played.standing = world.standing()
    finally:
        world.close()
    return played
