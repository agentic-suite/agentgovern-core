"""RunContext (``agentgovern.context.v1``, PRD 14 §1) and ULIDs (D-37, design/base.md §4.2).

A RunContext is passed explicitly. There is no module-level "current context" (PRD 02 §3
rule 7). Extra-field behaviour: see :mod:`agentgovern._model`.
"""

from __future__ import annotations

import logging
import re
import secrets
import sys
from enum import StrEnum
from types import ModuleType
from typing import Any, Protocol

from pydantic import Field, field_validator

from agentgovern._model import Model

log = logging.getLogger(__name__)

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ULID_PATTERN = r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$"
_TRACEPARENT = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


class RandomSource(Protocol):
    """The slice of ``random.Random`` the ULID generator needs."""

    def getrandbits(self, k: int, /) -> int: ...


def new_ulid(now_ms: int, rng: RandomSource | None = None) -> str:
    """A ULID: 48-bit millisecond timestamp + 80 random bits, Crockford base32, 26 chars.

    ``now_ms`` and ``rng`` are injected so a fixed clock and seed give identical ids.
    The default random source is the OS CSPRNG.
    """
    if not 0 <= now_ms < 2**48:
        raise ValueError(f"now_ms must fit in 48-bit unsigned, got {now_ms}")
    source: RandomSource = rng if rng is not None else secrets.SystemRandom()
    value = (now_ms << 80) | source.getrandbits(80)
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def valid_traceparent(value: object) -> bool:
    """W3C trace context ``version-traceid-spanid-flags`` (version ff and all-zero ids invalid)."""
    if not isinstance(value, str):
        return False
    m = _TRACEPARENT.match(value)
    if m is None:
        return False
    return m[1] != "ff" and set(m[2]) != {"0"} and set(m[3]) != {"0"}


class HarnessName(StrEnum):
    CLAUDE_CODE = "claude_code"
    CODEX_CLI = "codex_cli"
    LANGGRAPH = "langgraph"
    OPENAI_AGENTS = "openai_agents"
    MCP = "mcp"
    RAW = "raw"


class Harness(Model):
    name: HarnessName
    version: str | None = None


class RunContext(Model):
    SCHEMA_ID = "agentgovern.context.v1"

    run_id: str = Field(pattern=ULID_PATTERN)
    session_id: str
    agent_id: str
    parent_run_id: str | None = Field(default=None, pattern=ULID_PATTERN)
    harness: Harness
    project: str = Field(pattern=r"^/")
    labels: dict[str, str] = Field(default_factory=dict)
    traceparent: str | None = None

    @field_validator("traceparent", mode="before")
    @classmethod
    def _traceparent_or_none(cls, value: Any) -> Any:  # noqa: ANN401
        if value is None or valid_traceparent(value):
            return value
        log.warning("invalid traceparent dropped")
        return None


class _CallableModule(ModuleType):
    """``agentgovern.context`` is both this module and the public builder (design/intake.md §13.1):
    importing the module binds it over the lazy name, so the module is callable and forwards."""

    def __call__(self, **kwargs: Any) -> RunContext:  # noqa: ANN401
        from agentgovern.builders import context as build  # noqa: PLC0415 - builders imports this module

        return build(**kwargs)


sys.modules[__name__].__class__ = _CallableModule
