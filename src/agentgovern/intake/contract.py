"""The versioned adapter contract (IN-36, design/intake.md §17, Q27).

``AdapterManifest`` is what every adapter declares: capabilities, known gaps and a tested version range.
``HookAdapter`` takes the harness's raw bytes (Claude Code); ``FrameworkAdapter`` takes framework
objects in process (LangGraph). Adapters never decide: they classify, normalize and answer.

Item 2.15 owns registration (entry points) and load-time validation in ``intake/registry.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, ClassVar, Literal, Protocol

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from pydantic import Field, field_validator

from agentgovern._model import Model
from agentgovern.action import Action
from agentgovern.context import HarnessName, RunContext
from agentgovern.decision import Decision

#: Contract version. A change to the protocols below is a new contract version.
CONTRACT_VERSION = 1

#: Stages a capability may name (PRD 05 IN-80).
STAGES: frozenset[str] = frozenset({"guard", "record", "approve", "credential", "stop"})

_CAPABILITY = re.compile(r"^(guard|record|approve|credential|stop):[A-Za-z0-9_.-]+$")
_GAP = re.compile(r"^[a-z_]+:[A-Za-z0-9_.:-]+$")


class AdapterManifest(Model):
    """What an adapter declares (``agentgovern.adapter.v1``)."""

    SCHEMA_ID: ClassVar[str | None] = "agentgovern.adapter.v1"

    contract: Literal[1] = 1
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    harness: HarnessName
    kind: Literal["hook", "framework"]
    version: str
    #: PEP 440 specifier of the harness or framework versions this adapter is tested against.
    tested_versions: str
    #: ``<stage>:<event or surface>``, e.g. ``guard:PreToolUse``, ``record:SessionEnd``.
    capabilities: frozenset[str]
    #: ``<kind>:<what>``, e.g. ``event:PostToolBatch``, ``session_end:errored``.
    known_gaps: frozenset[str] = frozenset()

    @field_validator("tested_versions")
    @classmethod
    def _tested_versions(cls, value: str) -> str:
        try:
            spec = SpecifierSet(value)
        except InvalidSpecifier as exc:
            raise ValueError(f"tested_versions must be a PEP 440 specifier: {value!r}") from exc
        if not str(spec):
            raise ValueError("tested_versions must not be empty")
        return value

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, value: frozenset[str]) -> frozenset[str]:
        bad = sorted(c for c in value if not _CAPABILITY.match(c))
        if bad:
            raise ValueError(f"capabilities must be '<stage>:<surface>' with a known stage: {bad}")
        return value

    @field_validator("known_gaps")
    @classmethod
    def _gaps(cls, value: frozenset[str]) -> frozenset[str]:
        bad = sorted(g for g in value if not _GAP.match(g))
        if bad:
            raise ValueError(f"known gaps must be '<kind>:<what>': {bad}")
        return value

    def can_guard(self, surface: str) -> bool:
        """True only when the manifest declares ``guard:<surface>`` (the G31 truth source)."""
        return f"guard:{surface}" in self.capabilities


@dataclass(frozen=True)
class ToolCall:
    """A tool call the harness is about to run or has run."""

    action: Action
    surface: str  # the harness event, e.g. "PreToolUse"
    span_id: str | None  # e.g. Claude Code tool_use_id


@dataclass(frozen=True)
class Lifecycle:
    """A non-action event (session, subagent, prompt, compaction, …) to record."""

    event_type: str  # a registered agentgovern event type
    payload: dict[str, Any]
    surface: str


@dataclass(frozen=True)
class Unknown:
    """Input the adapter could not classify; recorded as a hook error, denied in guard mode."""

    reason: str
    surface: str | None = None


Inbound = ToolCall | Lifecycle | Unknown


@dataclass(frozen=True)
class HookAnswer:
    """What a guard-mode hook prints and how it exits."""

    stdout: str
    exit_code: int = 0


class HookAdapter(Protocol):
    """An adapter over a harness's hook surface (bytes in, harness-native answer out)."""

    manifest: AdapterManifest

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound: ...

    def to_action(self, raw: bytes, ctx: RunContext) -> Action: ...

    def answer(self, decision: Decision, surface: str) -> HookAnswer: ...


class FrameworkAdapter(Protocol):
    """An adapter used in process by a framework (framework objects in, Action out)."""

    manifest: AdapterManifest

    def to_action(self, call: object, ctx: RunContext) -> Action: ...
