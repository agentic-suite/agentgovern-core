"""Action (``agentgovern.action.v1``, PRD 14 §2, IN-1, IN-6; design/base.md §4.3).

One Action type for the normalizer and the evaluator. ``Action.build`` is the one factory: it
takes the RAW arguments, computes ``args_digest`` over their canonical encoding, and stores only
the redacted copy (via the one redactor). The raw value is never held on the object. Direct
construction / ``model_validate`` is for reading records back.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from agentgovern._model import Model
from agentgovern.canonical import digest
from agentgovern.context import RunContext
from agentgovern.redact import DEFAULT

_NAME = r"^[a-z_]+$"
_DIGEST = r"^sha256:[0-9a-f]{64}$"

# ---- Canonical vocabulary (ticket 0.17) -------------------------------------------------------
# 0.17 adds the vocabulary loader (data/vocabulary.toml) here and makes `check_vocabulary`
# reject any (domain, verb) pair not in it, other than ("unknown", "unknown"). Until then only
# the format is checked.


def check_vocabulary(domain: str, verb: str) -> None:
    """Hook for the canonical vocabulary check (0.17). Format is validated by the field patterns."""


class ProducerKind(StrEnum):
    HOOK = "hook"
    SDK = "sdk"
    PROXY = "proxy"
    INGEST = "ingest"
    IMPORT = "import"
    EVENT = "event"
    RUNNER = "runner"
    DEMO = "demo"


class Producer(Model):
    kind: ProducerKind
    name: str
    version: str


class ActionName(Model):
    domain: str = Field(pattern=_NAME)
    verb: str = Field(pattern=_NAME)

    @model_validator(mode="after")
    def _vocabulary(self) -> ActionName:
        check_vocabulary(self.domain, self.verb)
        return self


class Principal(Model):
    agent_id: str
    agent_class: str = "unknown"
    on_behalf_of: str | None = None
    delegation_chain: list[str] = Field(default_factory=list)


class Resource(Model):
    tool: str
    server: str | None = None
    target: str
    environment: str = "unknown"
    data_class: str = "unknown"
    attributes: dict[str, Any] = Field(default_factory=dict)


class Result(Model):
    ok: bool
    content_digest: str | None = Field(default=None, pattern=_DIGEST)
    content: Any = None  # redacted by the producer of the result (M2)
    error: str | None = None


class Action(Model):
    SCHEMA_ID = "agentgovern.action.v1"

    id: str
    principal: Principal
    action: ActionName
    resource: Resource
    arguments: dict[str, Any]
    args_digest: str = Field(pattern=_DIGEST)
    ctx: RunContext
    producer: Producer
    result: Result | None = None

    @classmethod
    def build(  # noqa: PLR0913
        cls,
        *,
        id: str,
        principal: Principal | Mapping[str, Any],
        action: ActionName | Mapping[str, Any],
        resource: Resource | Mapping[str, Any],
        arguments: Mapping[str, Any],
        ctx: RunContext,
        producer: Producer | Mapping[str, Any],
        result: Result | Mapping[str, Any] | None = None,
    ) -> Action:
        """Build an Action from RAW arguments: digest the raw, store only the redacted copy."""
        args_digest = digest(arguments)
        redacted = DEFAULT.value(dict(arguments)).value
        return cls(
            id=id,
            principal=principal,
            action=action,
            resource=resource,
            arguments=redacted,
            args_digest=args_digest,
            ctx=ctx,
            producer=producer,
            result=result,
        )
