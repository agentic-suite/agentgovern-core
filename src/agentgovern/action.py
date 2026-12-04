"""Action (``agentgovern.action.v2``, PRD 14 §2, IN-1, IN-6; design/base.md §4.3).

One Action type for the normalizer and the evaluator. ``Action.build`` is the one factory: it
takes the RAW arguments, computes ``args_digest`` over their canonical encoding, and stores only
the redacted copy (via the one redactor). The raw value is never held on the object. Direct
construction / ``model_validate`` is for reading records back.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from importlib import resources
from types import MappingProxyType
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationInfo, model_validator

from agentgovern._model import Model
from agentgovern.canonical import decimalize, digest
from agentgovern.context import RunContext
from agentgovern.decision import Criticality
from agentgovern.redact import DEFAULT

_NAME = r"^[a-z_]+$"
_DIGEST = r"^sha256:[0-9a-f]{64}$"
#: ``args_digest`` is plain ``sha256`` without a key, or ``hmac-sha256`` under the store-local key (Q23).
_ARGS_DIGEST = r"^(sha256|hmac-sha256):[0-9a-f]{64}$"
_DIGEST_KEY: ContextVar[bytes | None] = ContextVar("agentgovern_args_digest_key", default=None)


@contextmanager
def keyed_args_digest(key: bytes) -> Iterator[None]:
    """Inside the block ``Action.build`` stores ``args_digest`` as ``hmac-sha256`` under ``key`` (Q23).

    The intake pipeline sets the store-local key around its adapter call, so an adapter that builds an
    Action needs no knowledge of the key. Binding still works inside one installation, and the digest
    of a low-entropy argument cannot be guessed from the ledger.
    """
    token = _DIGEST_KEY.set(key)
    try:
        yield
    finally:
        _DIGEST_KEY.reset(token)


# ---- Canonical vocabulary (ticket 0.17, design/base.md §11) -----------------------------------
# `data/vocabulary.toml` lists the 13 domains and their verbs with a baseline risk on the Decision
# criticality scale. `data/confusables.txt` is a pinned subset of Unicode UTS #39 confusables.
# Organization overrides (config `[vocabulary]`) are passed in as plain arguments; this module
# never reads config.

_RANK = {c: i for i, c in enumerate(Criticality)}  # none < low < med < high < critical
_UNKNOWN = "unknown"
_DATA = "data"
#: The pair for anything the normalizer cannot classify. Decide denies it (IN-2).
UNKNOWN_PAIR: tuple[str, str] = (_UNKNOWN, _UNKNOWN)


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
    SCHEMA_ID = "agentgovern.action.v2"

    id: str
    principal: Principal
    action: ActionName
    resource: Resource
    arguments: dict[str, Any]
    args_digest: str = Field(pattern=_ARGS_DIGEST)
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
        """Build an Action from RAW arguments: digest the raw, store only the redacted copy.

        A float becomes ``Decimal(repr(f))`` first (Q29). Inside :func:`keyed_args_digest` the digest is
        keyed (Q23).
        """
        exact = decimalize(dict(arguments))
        key = _DIGEST_KEY.get()
        if key is None:
            args_digest = digest(exact)
        else:
            from agentgovern.record.ledger.dedup import keyed_digest  # noqa: PLC0415 - keep import light

            args_digest = keyed_digest(key, exact)
        redacted = DEFAULT.value(exact, "$.arguments").value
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


def riskiest(pairs: Iterable[tuple[str, str]]) -> tuple[str, str]:
    """The pair with the highest baseline risk; the first one on a tie. ``unknown.unknown`` wins all."""
    best: tuple[str, str] | None = None
    for pair in pairs:
        if pair == UNKNOWN_PAIR:
            return pair
        if best is None or _rank(pair) > _rank(best):
            best = pair
    if best is None:
        raise ValueError("riskiest() needs at least one pair")
    return best


def _rank(pair: tuple[str, str]) -> int:
    return _RANK[load_vocabulary().risk(*pair)]


# ---- Normalizer (WBS 2.1, IN-1 .. IN-5, design/intake.md §4) ----------------------------------

#: A harness table value that sends the tool's ``command`` argument to the shell dispatcher.
SHELL_DISPATCH = "@shell"
_COMMAND_KEYS = ("command", "cmd")
_PATH_KEYS = ("file_path", "path", "notebook_path")
_HTTP_VERBS = {
    "GET": "get", "HEAD": "get", "POST": "post", "PUT": "put", "PATCH": "put", "DELETE": "delete",
}  # fmt: skip


#: Request headers that make many servers and proxies treat a POST or GET as another method.
_METHOD_OVERRIDE_HEADERS = frozenset({"x-http-method-override", "x-http-method", "x-method-override"})


def fold_table(table: Mapping[str, str]) -> dict[str, str]:
    """The harness table keyed by skeleton name. Two keys that fold to one name are an error (IN-2).

    Without this check the later key would silently win and a lookup could return the wrong pair.
    """
    folded: dict[str, str] = {}
    origin: dict[str, str] = {}
    for key, value in table.items():
        name = skeleton(key)
        if name in folded:
            raise ValueError(
                f"harness table keys {origin[name]!r} and {key!r} collide after folding to {name!r}"
            )
        folded[name] = value
        origin[name] = key
    return folded


def normalize_tool_name(name: str) -> str:
    """The form every tool-name lookup uses: NFKC, casefold, one space, confusables to ASCII (IN-2)."""
    return skeleton(name)


@dataclass(frozen=True)
class RawCall:
    """What an adapter hands the normalizer: one call, before it is an Action (IN-1)."""

    source: Literal["hook", "mcp", "tool_node", "sdk", "http", "shell"]
    #: The tool name as the producer gave it. For ``http`` the arguments carry ``method`` and ``url``;
    #: for ``shell`` the arguments carry ``command``.
    tool: str
    arguments: Mapping[str, Any]
    id: str
    principal: Principal
    ctx: RunContext
    producer: Producer
    #: The harness's own table: tool name -> ``"domain.verb"`` or :data:`SHELL_DISPATCH`. The
    #: adapter passes it in; keys are matched in skeleton form. ``None``: no built-in tools.
    harness_table: Mapping[str, str] | None = None
    #: The MCP server the harness reported (``mcp_server.name`` in Claude Code), if any.
    mcp_server: str | None = None
    #: A pair from a tool declaration or MCP annotations (design §14). Never read from the name.
    declared: tuple[str, str] | None = None
    #: Set by an entry point that could not read its input (a malformed ``tools/call``).
    defect: str | None = None


@dataclass(frozen=True)
class _Classified:
    pair: tuple[str, str]
    tool: str
    server: str | None = None
    command: str | None = None
    attributes: Mapping[str, Any] | None = None


def _known(pair: tuple[str, str] | None) -> tuple[str, str] | None:
    """The pair if it is in the vocabulary, else ``None`` (a bad table or declaration fails closed)."""
    if pair is None or not load_vocabulary().is_known(*pair):
        return None
    return pair


def _split_pair(text: str) -> tuple[str, str] | None:
    domain, dot, verb = text.partition(".")
    return _known((domain, verb)) if dot else None


def _unknown(tool: str, reason: str) -> _Classified:
    return _Classified(UNKNOWN_PAIR, tool, attributes={"reason": reason})


def _shell(arguments: Mapping[str, Any], tool: str) -> _Classified:
    from agentgovern.intake.dispatcher import parse  # noqa: PLC0415 - keep import agentgovern.action light

    command = next((arguments[k] for k in _COMMAND_KEYS if k in arguments), None)
    if not isinstance(command, str):
        return _unknown(tool, "no_command")
    parsed = parse(command)
    attrs: dict[str, Any] = {"segments": [f"{d}.{v}" for d, v in parsed.segments]}
    if parsed.refused is not None:
        attrs["reason"] = "dispatcher_refused"
        attrs["dispatcher"] = parsed.refused
    return _Classified(parsed.pair, tool, command=parsed.command, attributes=attrs)


def _http(arguments: Mapping[str, Any], tool: str) -> _Classified:
    method = arguments.get("method")
    verb = _HTTP_VERBS.get(method.upper()) if isinstance(method, str) else None
    if verb is None:
        return _unknown(tool, "unknown_http_method")
    pair = ("http", verb)
    # A method-override header makes the server act on another method; the riskier of the two is used.
    for override in _override_methods(arguments.get("headers")):
        other = _HTTP_VERBS.get(override.upper())
        if other is not None:
            pair = riskiest([pair, ("http", other)])
    return _Classified(pair, tool)


def _override_methods(headers: object) -> Iterator[str]:
    """Values of any method-override header, from a mapping, ``"Name: value"`` strings or name/value pairs."""
    items: Iterable[Any]
    if isinstance(headers, Mapping):
        items = headers.items()
    elif isinstance(headers, list | tuple):
        items = headers
    else:
        return
    for item in items:
        if isinstance(item, str):
            name, _, value = item.partition(":")
        elif isinstance(item, list | tuple) and len(item) == 2:
            name, value = item
        else:
            continue
        if isinstance(name, str) and isinstance(value, str) and skeleton(name) in _METHOD_OVERRIDE_HEADERS:
            yield value.strip()


def _mcp(raw: RawCall, name: str) -> _Classified:
    from agentgovern.intake.mcp import parse_mcp_name  # noqa: PLC0415 - keep import agentgovern.action light

    parsed = parse_mcp_name(name, raw.mcp_server)
    attrs: dict[str, Any] = {"mcp_parse": "ambiguous"} if parsed.ambiguous else {}
    pair = _known(raw.declared)
    if pair is None:
        attrs["reason"] = "mcp_undeclared"
        pair = UNKNOWN_PAIR
    return _Classified(pair, raw.tool if parsed.ambiguous else parsed.tool, parsed.server, None, attrs)


def _classify(raw: RawCall, name: str) -> _Classified:  # noqa: PLR0911
    if raw.defect is not None:
        return _unknown(name, raw.defect)
    if raw.source == "shell":
        return _shell(raw.arguments, name or "shell")
    if raw.source == "http":
        return _http(raw.arguments, name or "http")
    if raw.source == "mcp" or name.startswith("mcp__"):
        return _mcp(raw, name)
    table = {skeleton(k): v for k, v in (raw.harness_table or {}).items()}
    mapped = table.get(name)
    if mapped == SHELL_DISPATCH:
        return _shell(raw.arguments, name)
    pair = _split_pair(mapped) if mapped is not None else _known(raw.declared)
    if pair is None:
        return _unknown(name, "unmapped_tool" if mapped is None else "bad_table_entry")
    return _Classified(pair, name)


def _target(c: _Classified, arguments: Mapping[str, Any]) -> str:
    """A short, non-secret target: the command word, a URL host, a redacted path, else the tool."""
    if c.command:
        return c.command
    url = arguments.get("url")
    if isinstance(url, str):
        try:
            return urlsplit(url).hostname or "unknown"
        except ValueError:
            return "unknown"
    for key in _PATH_KEYS:
        if isinstance(arguments.get(key), str):
            return DEFAULT.text(arguments[key]).value
    return c.tool or "unknown"


def normalize(raw: RawCall) -> Action:
    """Turn any raw call into one Action: the one place "what is this action" is decided (IN-1).

    The tool name is normalized first (IN-2); an unmapped name, an undeclared MCP tool or a shell
    string the dispatcher refuses is ``unknown.unknown``, which decide denies. The raw name is kept in
    ``resource.attributes.raw_tool``.
    """
    name = normalize_tool_name(raw.tool)
    c = _classify(raw, name)
    return Action.build(
        id=raw.id,
        principal=raw.principal,
        action=ActionName(domain=c.pair[0], verb=c.pair[1]),
        resource=Resource(
            tool=c.tool,
            server=c.server,
            target=_target(c, raw.arguments),
            attributes={"raw_tool": raw.tool, **(c.attributes or {})},
        ),
        arguments=raw.arguments,
        ctx=raw.ctx,
        producer=raw.producer,
    )
