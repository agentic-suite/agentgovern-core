"""Action (``agentgovern.action.v1``, PRD 14 §2, IN-1, IN-6; design/base.md §4.3).

One Action type for the normalizer and the evaluator. ``Action.build`` is the one factory: it
takes the RAW arguments, computes ``args_digest`` over their canonical encoding, and stores only
the redacted copy (via the one redactor). The raw value is never held on the object. Direct
construction / ``model_validate`` is for reading records back.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Mapping
from enum import StrEnum
from functools import cache
from importlib import resources
from types import MappingProxyType
from typing import Any

from pydantic import Field, ValidationInfo, model_validator

from agentgovern._model import Model
from agentgovern.canonical import digest
from agentgovern.context import RunContext
from agentgovern.decision import Criticality
from agentgovern.redact import DEFAULT

_NAME = r"^[a-z_]+$"
_DIGEST = r"^sha256:[0-9a-f]{64}$"

# ---- Canonical vocabulary (ticket 0.17, design/base.md §11) -----------------------------------
# `data/vocabulary.toml` lists the 13 domains and their verbs with a baseline risk on the Decision
# criticality scale. `data/confusables.txt` is a pinned subset of Unicode UTS #39 confusables.
# Organization overrides (config `[vocabulary]`) are passed in as plain arguments; this module
# never reads config.

_RANK = {c: i for i, c in enumerate(Criticality)}  # none < low < med < high < critical
_UNKNOWN = "unknown"
_DATA = "data"


class Vocabulary:
    """The canonical (domain, verb) vocabulary with baseline risk (IN-4, D-32)."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._domains: dict[str, tuple[str, dict[str, tuple[Criticality, str]]]] = {}
        for dname, d in raw["domains"].items():
            verbs = {v: (Criticality(vd["risk"]), str(vd["description"])) for v, vd in d["verbs"].items()}
            self._domains[dname] = (str(d["description"]), verbs)

    def domains(self) -> tuple[str, ...]:
        return tuple(self._domains)

    def description(self, domain: str) -> str:
        return self._domains[domain][0]

    def verbs(self, domain: str) -> tuple[str, ...]:
        return tuple(self._domains[domain][1])

    def pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple((d, v) for d, (_, vs) in self._domains.items() for v in vs)

    def verb_description(self, domain: str, verb: str) -> str:
        return self._domains[domain][1][verb][1]

    def _check_disabled(self, disabled_domains: Collection[str]) -> None:
        for d in disabled_domains:
            if d not in self._domains:
                raise ValueError(f"disabled domain {d!r} is not a vocabulary domain")

    def is_known(self, domain: str, verb: str, *, disabled_domains: Collection[str] = ()) -> bool:
        """True when the pair is in the vocabulary and its domain is not disabled."""
        self._check_disabled(disabled_domains)
        return domain not in disabled_domains and verb in self._domains.get(domain, ("", {}))[1]

    def risk(
        self,
        domain: str,
        verb: str,
        overrides: Mapping[str, str | Criticality] | None = None,
        *,
        disabled_domains: Collection[str] = (),
    ) -> Criticality:
        """Baseline risk, or the override for ``"domain.verb"``. KeyError for an unknown pair."""
        if not self.is_known(domain, verb, disabled_domains=disabled_domains):
            raise KeyError(f"{domain}.{verb}")
        chosen: Criticality | None = None
        for key, level in (overrides or {}).items():  # validate EVERY entry, whatever the order
            od, _, ov = key.partition(".")
            if not self.is_known(od, ov):
                raise ValueError(f"risk override {key!r} is not a vocabulary pair")
            try:
                parsed = Criticality(level)
            except ValueError:
                raise ValueError(f"risk override {key!r}: {level!r} is not a risk level") from None
            baseline = self._domains[od][1][ov][0]
            if _RANK[parsed] < _RANK[baseline]:
                # D-84: lowering risk needs a signed policy change (M4); raising is allowed.
                raise ValueError(
                    f"risk override {key!r}: {parsed.value} lowers the baseline {baseline.value}; "
                    "lowering risk needs a signed policy change"
                )
            if (od, ov) == (domain, verb):
                chosen = parsed
        if chosen is not None:
            return chosen
        return self._domains[domain][1][verb][0]


@cache
def load_vocabulary() -> Vocabulary:
    """Load (once) the vocabulary shipped in the package."""
    text = (resources.files("agentgovern") / _DATA / "vocabulary.toml").read_text(encoding="utf-8")
    from agentgovern.config import parse_toml  # noqa: PLC0415 - keep import agentgovern.action light

    return Vocabulary(parse_toml(text))


def check_vocabulary(domain: str, verb: str, *, disabled_domains: Collection[str] = ()) -> None:
    """Reject a pair that is not in the vocabulary, except exactly ``unknown.unknown`` (design §4.3)."""
    if (domain, verb) == (_UNKNOWN, _UNKNOWN):
        return
    if not load_vocabulary().is_known(domain, verb, disabled_domains=disabled_domains):
        raise ValueError(f"{domain}.{verb} is not in the canonical vocabulary; use unknown.unknown")


@cache
def confusables_map() -> Mapping[str, str]:
    """Pinned UTS #39 subset: non-ASCII code point -> ASCII skeleton character."""
    text = (resources.files("agentgovern") / _DATA / "confusables.txt").read_text(encoding="utf-8")
    table: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        src, tgt, *_ = (f.strip() for f in line.split(";"))
        table[chr(int(src, 16))] = chr(int(tgt.split()[0], 16))
    return MappingProxyType(table)


def skeleton(s: str) -> str:
    """NFKC, casefold, collapse whitespace, then map confusables to ASCII (tables for M2 2.1)."""
    folded = " ".join(unicodedata.normalize("NFKC", s).casefold().split())
    table = confusables_map()
    return "".join(table.get(c, c) for c in folded).lower()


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
    def _vocabulary(self, info: ValidationInfo) -> ActionName:
        # Only construction checks the vocabulary. Reading a stored record (model_validate) must
        # keep a pair a later release added or this one dropped readable (read-forward, _model.py).
        if info.context and info.context.get("strict_fields"):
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
