"""Layered strict config (0.5, PRD 19 §5, design/base.md §7).

Layers, lowest to highest: defaults, system, user, project, environment, flags. Every key is a
declared pydantic field, so an unknown key, a wrong type, ``on_error = "allow"`` or a string that
looks like a secret stops the load with a ``USAGE`` error naming the file and the key. The
effective config has a digest (``canonical.digest``) and per-key provenance for ``config explain``.

This is the only module that imports ``tomllib`` (I10). Only the sections 0.1.0 reads are
declared; later releases add theirs (PRD 16 §2, Q9).
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    ValidationError,
    field_validator,
    model_validator,
)

from agentgovern.canonical import digest
from agentgovern.decision import Criticality
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import is_safe_identifier, resolve_store
from agentgovern.redact import DEFAULT


def parse_toml(text: str) -> dict[str, Any]:
    """Parse TOML text that is not config (packaged data files such as the vocabulary).

    Lives here so ``tomllib`` is imported by exactly one module (one-of-each, design base 13.2).
    """
    return tomllib.loads(text)


Value = Any

SYSTEM_PATH = Path("/etc/agentgovern/config.toml")
ENV_PREFIX = "AGENTGOVERN_"
#: Environment variables that are not config keys (design §7.1; PRD 05 IN-77 for the run marker). Any
#: other ``AGENTGOVERN_*`` name must map to a declared key or the load fails (M0-CR-12).
ENV_EXCLUDED = frozenset({"AGENTGOVERN_HOME", "AGENTGOVERN_POLICY_PATH", "AGENTGOVERN_RUN_ID"})
LAYER_ORDER = ("defaults", "system", "user", "project", "env", "flags")

PosInt = Annotated[int, Field(ge=1)]
NonNegInt = Annotated[int, Field(ge=0)]
#: A config key path: one tuple element per TOML key segment, so a segment may itself contain a dot.
KeyPath = tuple[str, ...]
#: Same scale as ``decision.Criticality``; config files carry strings, so strictness is off for it.
RiskLevel = Annotated[Criticality, Strict(False)]


# ---------------------------------------------------------------------------- schema


class _Section(BaseModel):
    """Strict base: unknown key is an error, no type coercion, no floats where ints are declared."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Capture(_Section):
    privacy: Literal["metadata-only", "truncated", "hashed", "full"] = "metadata-only"
    enforce: bool = False
    capture_prompts: bool = False
    capture_arguments: bool = False
    max_field_bytes: PosInt = 65_536
    max_record_bytes: PosInt = 262_144
    #: IN-7 limits beyond size (design/intake.md §5).
    max_depth: PosInt = 32
    max_list_items: PosInt = 1000
    max_line_bytes: PosInt = 8192
    #: Hook spool bound (design/intake.md §8).
    spool_max_bytes: PosInt = 67_108_864
    #: Guard-mode daemon reply deadline (IN-12b, design/intake.md §6.4).
    hook_deadline_ms: PosInt = 100
    #: Sessions with no end and no activity for this long end as ``abandoned`` (§10).
    abandoned_after_seconds: PosInt = 86_400
    #: Sampling as an integer share of 10,000 sessions; 10,000 = nothing sampled (IN-35, §22).
    sample_per_10000: PosInt = 10_000


class PolicySigning(_Section):
    required_signers: PosInt = 2


class Policy(_Section):
    posture: Literal["strict", "balanced", "permissive"] = "balanced"
    #: ``allow`` is never valid (D-30, PRD 19 §5): safety that cannot be established means deny or ask.
    on_error: Literal["deny", "ask"] = "deny"
    #: Where the actions run (design/decide.md §6.2, Q9). Owner code may set ``resource.environment``
    #: per action instead; shipped rules treat ``unknown`` like ``prod``.
    environment: Literal["dev", "test", "staging", "prod", "unknown"] = "unknown"
    signing: PolicySigning = PolicySigning()


_NAME = r"^[a-z][a-z0-9_-]{0,63}$"
#: A class, roster or channel name: lowercase words with ``-`` and ``_``.
Name = Annotated[str, Field(pattern=_NAME)]
#: The channels 0.1.0 has, and the ones that can answer. Only the terminal exists (design/approve.md §14.2).
CHANNEL_NAMES = ("terminal",)
ANSWERING_CHANNELS = frozenset({"terminal"})


def _terminal() -> list[str]:
    return ["terminal"]


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


class LadderTier(_Section):
    """One escalation tier after the first (design/approve.md §15.1, Q8).

    ``delay`` is the offset in seconds from the creation of the request at which the tier starts, so it is
    positive. ``roster`` names an ``[approval.roster.<name>]``.
    """

    delay: PosInt
    roster: Name
    channels: list[Name] = Field(default_factory=_terminal)


class ApprovalClass(_Section):
    """An approval class: deadline, floor and ceiling (Q3), roster and ladder (Q8).

    Tier 1 is the class's own ``roster`` and ``channels`` and starts at creation. ``ladder`` holds the later
    tiers. ``floor_s`` defaults to ``warning_s`` + 60 and ``ceiling_s`` to ``ttl`` (Q3 (a)).
    ``critical`` (Q2 (a), D-51) makes the class need 2 distinct approvers; it is off by default and only
    explicit config turns it on.
    """

    ttl: PosInt
    warning_s: NonNegInt = 60
    floor_s: PosInt | None = None
    ceiling_s: PosInt | None = None
    critical: bool = False
    roster: Name | None = None
    channels: list[Name] = Field(default_factory=_terminal)
    ladder: list[LadderTier] = Field(default_factory=list)

    @model_validator(mode="after")
    def _delays_increase(self) -> ApprovalClass:
        delays = [tier.delay for tier in self.ladder]
        if any(later <= earlier for earlier, later in pairwise(delays)):
            raise ValueError(f"ladder delays must be strictly increasing, got {delays}")
        return self


class Flood(_Section):
    """``burst``, ``per_minute`` and ``window_s`` are the agent and session buckets, the only ones that trip.
    The env and uid buckets cap total volume and never trip (§16.2), so they default to five times as much."""

    burst: PosInt = 20
    per_minute: PosInt = 10
    window_s: PosInt = 30
    env_burst: PosInt = 100
    env_per_minute: PosInt = 50
    uid_burst: PosInt = 100
    uid_per_minute: PosInt = 50


class Roster(_Section):
    """Named approvers (Q8): OS user names in 0.1.0 (design/approve.md §12.5)."""

    members: list[Annotated[str, AfterValidator(_not_blank)]] = Field(default_factory=list)


class ClassMapping(_Section):
    """Owner overrides of how an ``ask`` maps to an approval class (Q1), over the shipped table."""

    rule: dict[str, Name] = Field(default_factory=dict)
    reason_code: dict[str, Name] = Field(default_factory=dict)
    declared_class: dict[str, Name] = Field(default_factory=dict)


def _default_classes() -> dict[str, ApprovalClass]:
    return {
        "irreversible": ApprovalClass(ttl=300),
        "external-send": ApprovalClass(ttl=900),
        "bulk": ApprovalClass(ttl=1800),
    }


class Approval(_Section):
    class_: dict[str, ApprovalClass] = Field(default_factory=_default_classes, alias="class")
    flood: Flood = Flood()
    roster: dict[Name, Roster] = Field(default_factory=dict)
    mapping: ClassMapping = ClassMapping()
    #: IN-64: the cap on the canonical JSON of one approval request.
    max_request_bytes: PosInt = 262_144


class Terminal(_Section):
    enabled: bool = True


class Channels(_Section):
    """``[channels.<name>]``. Only ``terminal`` exists in 0.1.0 (design/approve.md §14.2)."""

    terminal: Terminal = Terminal()


class Bus(_Section):
    """The job bus (design/approve.md §17): the driver and the delivery retry numbers (Q16 (a))."""

    driver: Literal["inproc", "spool"] = "inproc"
    #: Attempts per channel before failing over.
    attempts: PosInt = 3
    #: Seconds to wait between attempts.
    backoff_s: Annotated[list[PosInt], Field(min_length=1)] = Field(default_factory=lambda: [1, 5, 25])


class Ledger(_Section):
    checkpoint_every: PosInt = 1000
    durability: Literal["per-record"] = "per-record"
    #: Sink name in the sink registry (design/ledger.md §5.6); ``jsonl`` is the default store.
    sink: str = "jsonl"
    #: Segment rotation after this many checkpoints (Q6).
    segment_checkpoints: PosInt = 10
    #: A silence longer than this, with a stale lock, is a recording gap (Q7).
    gap_threshold_seconds: PosInt = 5
    #: Full chain verify every this many records, as well as at start (Q13).
    full_verify_every: PosInt = 100_000
    #: How long an idempotent intake key is remembered (Q15).
    dedup_window_seconds: PosInt = 86_400

    @field_validator("sink")
    @classmethod
    def _durable_sink(cls, name: str) -> str:
        if name == "memory":  # for tests and embedding only: the record would be lost at exit
            raise ValueError("the memory sink keeps no record; use jsonl or sqlite")
        return name


class Retention(_Section):
    activity_days: PosInt = 30
    activity_mb: PosInt = 1024
    evidence_days: PosInt = 90


class Export(_Section):
    enabled: bool = False


class Redaction(_Section):
    #: Extra key names whose values are always masked, on top of the built-in rules.
    extra_key_names: list[str] = Field(default_factory=list)


class Service(_Section):
    bind: str = "127.0.0.1"
    health_port: Annotated[int, Field(ge=1, le=65535)] = 9100


class Log(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class ClockSection(_Section):
    skew_tolerance_s: NonNegInt = 60


class Agent(_Section):
    name: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")] | None = None


class VocabularySection(_Section):
    disabled_domains: list[str] = Field(default_factory=list)
    risk: dict[str, RiskLevel] = Field(default_factory=dict)


class Config(_Section):
    capture: Capture = Capture()
    policy: Policy = Policy()
    approval: Approval = Approval()
    channels: Channels = Channels()
    bus: Bus = Bus()
    ledger: Ledger = Ledger()
    retention: Retention = Retention()
    export: Export = Export()
    redaction: Redaction = Redaction()
    service: Service = Service()
    log: Log = Log()
    clock: ClockSection = ClockSection()
    agent: Agent = Agent()
    vocabulary: VocabularySection = VocabularySection()


# ---------------------------------------------------------------------------- results


@dataclass(frozen=True)
class Provenance:
    """Where one effective value came from. ``line`` is best effort and never used for decisions."""

    layer: str
    file: str | None
    key: str
    line: int | None = None


@dataclass(frozen=True)
class Overridden:
    layer: str
    file: str | None
    line: int | None
    value: Value


@dataclass(frozen=True)
class ExplainRow:
    key: str
    value: Value
    layer: str
    file: str | None
    line: int | None
    overrode: tuple[Overridden, ...]


@dataclass(frozen=True)
class EffectiveConfig:
    config: Config
    provenance: Mapping[str, Provenance]
    #: Every layer that set a key, lowest first: ``(provenance, raw value)``.
    history: Mapping[str, tuple[tuple[Provenance, Value], ...]]

    def as_dict(self) -> dict[str, Any]:
        """The effective config as plain JSON-like data (aliases, no models)."""
        return self.config.model_dump(by_alias=True, mode="json")

    @property
    def digest(self) -> str:
        """``config_digest``: canonical digest of the effective values (design §7.4)."""
        return digest(self.as_dict())


# ---------------------------------------------------------------------------- errors


def _where(layer: str, file: str | None) -> str:
    if file is not None:
        return file
    return {
        "env": "the environment (AGENTGOVERN_*)",
        "flags": "the command-line flags",
        "defaults": "the built-in defaults",
    }[layer]


def _usage(reason: str, what: str, now: str, next_step: str) -> AgentgovernError:
    return AgentgovernError(reason, what=what, now=now, next_step=next_step, code=ExitCode.USAGE)


_NOT_STARTED = "Nothing was started, because a config that cannot be trusted is refused"


# ---------------------------------------------------------------------------- locator

_PART = re.compile(r"\"([^\"]*)\"|'([^']*)'|([A-Za-z0-9_-]+)")
_HEADER = re.compile(r"^\s*\[(?!\[)(.+?)\]\s*(?:#.*)?$")
_ARRAY_HEADER = re.compile(r"^\s*\[\[")
_KEY_LINE = re.compile(
    r"^\s*((?:\"[^\"]*\"|'[^']*'|[A-Za-z0-9_-]+)(?:\s*\.\s*(?:\"[^\"]*\"|'[^']*'|[A-Za-z0-9_-]+))*)\s*="
)


def _parts(text: str) -> list[str]:
    return [a or b or c for a, b, c in _PART.findall(text)]


def format_key(path: KeyPath) -> str:
    """A key path as the dotted text used in messages, flags and ``config explain``.

    A segment that is not a bare TOML key (letters, digits, ``_``, ``-``) is quoted, so
    ``("vocabulary", "risk", "fs.delete")`` is ``vocabulary.risk."fs.delete"``.
    """
    out = []
    for seg in path:
        if is_safe_identifier(seg):
            out.append(seg)
        elif '"' in seg and "'" not in seg:
            out.append(f"'{seg}'")
        else:
            out.append(f'"{seg}"')
    return ".".join(out)


def parse_key(text: str) -> KeyPath:
    """Inverse of ``format_key``: split on dots outside quotes. Raises ``ValueError`` if malformed."""
    parts: list[str] = []
    pos = 0
    while True:
        m = _PART.match(text, pos)
        if m is None:
            raise ValueError(text)
        parts.append(
            m.group(1) if m.group(1) is not None else m.group(2) if m.group(2) is not None else m.group(3)
        )
        pos = m.end()
        if pos == len(text):
            return tuple(parts)
        if text[pos] != ".":
            raise ValueError(text)
        pos += 1


def _locate(text: str) -> dict[KeyPath, int]:
    """Best-effort map of key path to first line number. For ``config explain`` only."""
    found: dict[KeyPath, int] = {}
    table: list[str] = []
    skipping = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _ARRAY_HEADER.match(line):
            skipping = True
            continue
        header = _HEADER.match(line)
        if header:
            skipping = False
            table = _parts(header.group(1))
            continue
        key = _KEY_LINE.match(line)
        if key and not skipping:
            found.setdefault((*table, *_parts(key.group(1))), number)
    return found


# ---------------------------------------------------------------------------- layers


@dataclass(frozen=True)
class _Entry:
    key: KeyPath
    value: Value
    line: int | None = None


@dataclass(frozen=True)
class _Layer:
    name: str
    file: str | None
    entries: tuple[_Entry, ...]


def _flatten(data: Mapping[str, Any], prefix: KeyPath = ()) -> list[tuple[KeyPath, Value]]:
    """Leaves of a nested mapping; an empty table is a leaf so that it can be told apart from absent."""
    out: list[tuple[KeyPath, Value]] = []
    for k, v in data.items():
        key = (*prefix, k)
        if isinstance(v, Mapping) and v:
            out.extend(_flatten(v, key))
        else:
            out.append((key, v))
    return out


def _strings(value: Value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


_SECRET_RULES = frozenset(r.id for r in DEFAULT.rules if r.kind == "secret")


def _looks_secret(value: Value) -> bool:
    return any(rc.rule_id in _SECRET_RULES for s in _strings(value) for rc in DEFAULT.text(s).receipts)


def _check_secrets(layer: _Layer) -> None:
    for e in layer.entries:
        if _looks_secret(e.value):
            raise _usage(
                "config_secret_literal",
                f"The value of `{format_key(e.key)}` in {_where(layer.name, layer.file)} looks like a secret",
                f"{_NOT_STARTED}, and the value is not shown here",
                "Keep the secret in a credential store and put a reference such as ref:name in the config",
            )


def _read_file(layer: str, path: Path | None) -> _Layer:
    if path is None:
        return _Layer(layer, None, ())
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return _Layer(layer, None, ())
    except (OSError, UnicodeDecodeError):
        raise _usage(
            "config_invalid",
            f"The {layer} config file {path} could not be read as UTF-8 text",
            _NOT_STARTED,
            "Fix the file or its permissions, or remove it",
        ) from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise _usage(
            "config_invalid",
            f"The {layer} config file {path} is not valid TOML ({exc})",
            _NOT_STARTED,
            "Fix the syntax in that file and run the command again",
        ) from None
    lines = _locate(text)
    return _Layer(layer, str(path), tuple(_Entry(k, v, lines.get(k)) for k, v in _flatten(data)))


def _parse_env_value(raw: str) -> Value:
    """A TOML scalar or array if it parses as one, otherwise the raw string."""
    try:
        parsed = tomllib.loads(f"v = {raw}")
    except tomllib.TOMLDecodeError:
        return raw
    return parsed["v"] if list(parsed) == ["v"] else raw


def _env_layer(env: Mapping[str, str]) -> _Layer:
    entries: list[_Entry] = []
    for name in sorted(env):
        if not name.startswith(ENV_PREFIX) or name in ENV_EXCLUDED:
            continue
        if "__" not in name[len(ENV_PREFIX) :]:
            # No `__`: it cannot name a key (every top-level key is a section). Fail closed.
            raise _usage(
                "config_unknown_key",
                f"The environment variable {name} does not map to a config key",
                _NOT_STARTED,
                "Use AGENTGOVERN_<SECTION>__<KEY> with a double underscore between levels, or unset it",
            )
        parts = name[len(ENV_PREFIX) :].lower().split("__")
        if not all(parts):
            raise _usage(
                "config_invalid",
                f"The environment variable {name} has an empty section or key name",
                _NOT_STARTED,
                "Use AGENTGOVERN_<SECTION>__<KEY> with one double underscore between levels",
            )
        entries.append(_Entry(tuple(parts), _parse_env_value(env[name])))
    return _Layer("env", None, tuple(entries))


def _flags_layer(flags: Mapping[str, Any]) -> _Layer:
    entries: list[_Entry] = []
    for k, v in flags.items():
        if v is None:
            continue
        try:
            path = parse_key(k)
        except ValueError:
            raise _usage(
                "config_invalid",
                f"The flag key `{k}` is not a valid config key path",
                _NOT_STARTED,
                'Write dots between levels and quote a segment with a dot, as in vocabulary.risk."fs.delete"',
            ) from None
        entries.append(_Entry(path, v))
    return _Layer("flags", None, tuple(entries))


def _set(root: dict[str, Any], key: KeyPath, value: Value) -> None:
    *path, last = key
    node = root
    for part in path:
        child = node.get(part)
        if not isinstance(child, dict):
            child = node[part] = {}
        node = child
    if value == {}:
        if not isinstance(node.get(last), dict):
            node[last] = {}
    else:
        node[last] = value


# ---------------------------------------------------------------------------- load


def _source(provenance: Mapping[KeyPath, Provenance], key: KeyPath) -> Provenance | None:
    for n in range(len(key), 0, -1):
        found = provenance.get(key[:n])
        if found is not None:
            return found
    return next((p for k, p in sorted(provenance.items()) if k[: len(key)] == key), None)


def _validation_error(exc: ValidationError, provenance: Mapping[KeyPath, Provenance]) -> AgentgovernError:
    first = exc.errors()[0]
    path = tuple(str(p) for p in first["loc"])
    key = format_key(path)
    src = _source(provenance, path)
    where = _where(src.layer, src.file) if src else "the merged configuration"
    if first["type"] == "extra_forbidden":
        return _usage(
            "config_unknown_key",
            f"The key `{key}` in {where} is not a config key this release knows",
            _NOT_STARTED,
            "Remove or correct the key; `agentgovern config explain` lists the keys that exist",
        )
    if path == ("policy", "on_error") and first.get("input") == "allow":
        return _usage(
            "config_invalid",
            f"`policy.on_error` in {where} is set to allow, which is never permitted",
            _NOT_STARTED,
            "Set it to deny or ask",
        )
    return _usage(
        "config_invalid",
        f"The key `{key}` in {where} is invalid: {first['msg']}",
        _NOT_STARTED,
        "Correct the value in that place and run the command again",
    )


def load_config(
    *,
    system: Path | None,
    user: Path | None,
    project: Path | None,
    env: Mapping[str, str],
    flags: Mapping[str, Any],
) -> EffectiveConfig:
    """Merge every layer, validate strictly and return the effective config with provenance.

    Pure: the paths and mappings are injected, nothing is read from the process environment.
    """
    defaults = _Layer(
        "defaults", None, tuple(_Entry(k, v) for k, v in _flatten(Config().model_dump(by_alias=True)))
    )
    layers = [
        defaults,
        _read_file("system", system),
        _read_file("user", user),
        _read_file("project", project),
        _env_layer(env),
        _flags_layer(flags),
    ]
    merged: dict[str, Any] = {}
    history: dict[KeyPath, list[tuple[Provenance, Value]]] = {}
    for layer in layers:
        _check_secrets(layer)
        for e in layer.entries:
            _set(merged, e.key, e.value)
            prov = Provenance(layer.name, layer.file, format_key(e.key), e.line)
            history.setdefault(e.key, []).append((prov, e.value))
    provenance = {k: h[-1][0] for k, h in history.items()}
    try:
        cfg = Config.model_validate(merged)
    except ValidationError as exc:
        raise _validation_error(exc, provenance) from None
    # keys that exist only because a model default filled them in (e.g. a new custom class)
    for key, value in _flatten(cfg.model_dump(by_alias=True)):
        if key not in history:
            history[key] = [(Provenance("defaults", None, format_key(key)), value)]
            provenance[key] = history[key][0][0]
    return EffectiveConfig(
        cfg,
        {format_key(k): p for k, p in provenance.items()},
        {format_key(k): tuple(h) for k, h in history.items()},
    )


def load_default(  # noqa: PLR0913 - the standard locations need these inputs
    *,
    cwd: Path,
    home: Path,
    env: Mapping[str, str],
    flags: Mapping[str, Any],
    home_flag: Path | None = None,
    system: Path | None = SYSTEM_PATH,
) -> EffectiveConfig:
    """``load_config`` with the standard file locations, resolved through ``layout``."""
    user_dir = home_flag or (Path(env["AGENTGOVERN_HOME"]) if env.get("AGENTGOVERN_HOME") else None)
    user_dir = user_dir or home / ".agentgovern"
    found = resolve_store(flag=None, env={}, cwd=cwd, home=home)
    project_dir = found.path if found.source == "project" else None
    if project_dir is not None and project_dir == user_dir:
        project_dir = None
    return load_config(
        system=system,
        user=user_dir / "config.toml",
        project=project_dir / "config.toml" if project_dir else None,
        env=env,
        flags=flags,
    )


def policy_required_signers(*, user_dir: Path | None, env: Mapping[str, str]) -> int:
    """``[policy.signing] required_signers`` as signed policy reads it (0.1.0-M4, decision C9, M0-CR-13).

    Only the defaults, the user config (``<user_dir>/config.toml``) and the environment are read. The project
    layer comes from a cloned repo and can be written by an agent, so it never lowers the number of
    reviewers a policy needs; nor does the system layer or a flag. Pure apart from reading that one file.
    """
    effective = load_config(
        system=None,
        user=user_dir / "config.toml" if user_dir is not None else None,
        project=None,
        env=env,
        flags={},
    )
    return effective.config.policy.signing.required_signers


# ---------------------------------------------------------------------------- approval routing (Q7)


def _clamp(seconds: int, floor: int, ceiling: int) -> int:
    return min(max(seconds, floor), ceiling)


@dataclass(frozen=True)
class Tier:
    """One escalation tier of a class, 1 first (design/approve.md §15)."""

    number: int
    #: Seconds after creation at which the tier starts; 0 for tier 1.
    delay_s: int
    roster: str | None
    members: tuple[str, ...]
    channels: tuple[str, ...]
    #: True when no roster is configured for the class and ``members`` is the default: the one OS user who
    #: owns the store (owner decision 2026-12-10, AP-79). ``roster`` is ``None`` then.
    default: bool = False


@dataclass(frozen=True)
class ClassRouting:
    """One approval class as the trusted layers set it, with the deadline after a project may shorten it."""

    name: str
    #: The class's default deadline from the trusted layers. A ladder is checked against it (§15.4).
    ttl: int
    warning_s: int
    floor_s: int
    ceiling_s: int
    #: The deadline an internal ``ask`` gets: ``ttl``, or a shorter one from the project layer, clamped.
    deadline_s: int
    tiers: tuple[Tier, ...]
    #: Q2 (a): the class needs 2 distinct approvers (D-51). Only explicit config sets it.
    critical: bool = False

    @property
    def approvers_required(self) -> int:
        return 2 if self.critical else 1

    def clamp(self, seconds: int) -> int:
        """A producer's deadline kept between the floor and the ceiling (Q3 (a), (i)); the ceiling wins."""
        return _clamp(seconds, self.floor_s, self.ceiling_s)


@dataclass(frozen=True)
class ApprovalRouting:
    """What approval intake may rely on: rosters, ladders, channels, ceilings and the class mapping come
    from the defaults, the system and user files and the environment only (Q7)."""

    classes: Mapping[str, ClassRouting]
    rosters: Mapping[str, tuple[str, ...]]
    #: Channel name to whether it is enabled.
    channels: Mapping[str, bool]
    mapping: ClassMapping
    max_request_bytes: int

    def validate(self, class_name: str) -> None:
        """Check one class the way intake needs it (design/approve.md §15.4, IN-65).

        Every tier has a roster member and an enabled channel that can answer, and the last tier starts
        before the class's default deadline. Raises a ``USAGE`` error naming the class and the tier.
        """
        klass = self.classes.get(class_name)
        if klass is None:
            raise _usage(
                "config_invalid",
                f"There is no approval class `{class_name}`",
                "Nothing was started",
                "Use a class from `approval.class`, or define it in the user config",
            )
        for tier in klass.tiers:
            if not tier.members or (tier.roster is None and not tier.default):
                raise _usage(
                    "config_invalid",
                    f"Tier {tier.number} of approval class `{class_name}` has no roster member",
                    "Nothing was asked, because nobody could answer",
                    f"Name a roster with at least one member in the user config for `{class_name}`",
                )
            if not any(self.channels.get(c, False) and c in ANSWERING_CHANNELS for c in tier.channels):
                raise _usage(
                    "channel_not_configured",
                    f"Tier {tier.number} of approval class `{class_name}` has no enabled channel "
                    "that can answer",
                    "Nothing was asked, because nobody could be reached",
                    "Enable `channels.terminal` or list a channel that can answer for that tier",
                )
        if klass.critical and len(set(klass.tiers[0].members)) < klass.approvers_required:
            raise _usage(
                "config_invalid",
                f"Approval class `{class_name}` is critical and needs 2 distinct approvers, but its roster "
                f"has {len(set(klass.tiers[0].members))}",
                "Nothing was asked, because no two people could approve it",
                f"Add a second member to the roster of `{class_name}` in the user config, or drop `critical`",
            )
        last = klass.tiers[-1]
        if last.delay_s >= klass.ttl:
            raise _usage(
                "config_invalid",
                f"The last tier of approval class `{class_name}` starts at {last.delay_s} s, "
                f"not before its deadline of {klass.ttl} s",
                "Nothing was asked, because that tier could never be reached",
                "Lower the delay of the last tier, or raise the class ttl",
            )


def store_owner() -> str:
    """The OS user the daemon runs as, by the name the terminal channel authenticates (§14.2)."""
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415 - approve loads lazily

    return principal_name(os.getuid())


def approval_routing(
    *,
    system: Path | None,
    user_dir: Path | None,
    project: Path | None,
    env: Mapping[str, str],
    owner: str | None = None,
) -> ApprovalRouting:
    """The approval routing intake reads (design/approve.md §24 Q7, as ``policy_required_signers`` does).

    Rosters, ladders, channels, floors, ceilings, warnings, the class mapping and the request cap come from
    the defaults, the system file, the user config (``<user_dir>/config.toml``) and the environment. The
    project layer comes from a clone that an agent can write, so it never adds an approver or a channel; it
    may only shorten a class deadline. A project file is still read and must be valid (config is strict).
    A flag never counts.

    A class with no roster configured gets the default roster: the store owner, the one OS user whose uid the
    daemon runs as (``owner``; owner decision 2026-12-10, a single-principal store, AP-79). A roster from a
    trusted layer replaces it, and no layer adds to it.
    """
    owner = owner if owner is not None else store_owner()
    user = user_dir / "config.toml" if user_dir is not None else None
    trusted = load_config(system=system, user=user, project=None, env=env, flags={}).config
    full = (
        load_config(system=system, user=user, project=project, env=env, flags={}).config
        if project is not None
        else trusted
    )
    rosters = {name: tuple(r.members) for name, r in trusted.approval.roster.items()}
    classes: dict[str, ClassRouting] = {}
    for name, c in trusted.approval.class_.items():
        floor = c.floor_s if c.floor_s is not None else c.warning_s + 60
        ceiling = c.ceiling_s if c.ceiling_s is not None else c.ttl
        shorter = full.approval.class_.get(name)
        wanted = min(c.ttl, shorter.ttl) if shorter is not None else c.ttl
        first = (
            Tier(1, 0, None, (owner,), tuple(c.channels), default=True)
            if c.roster is None
            else Tier(1, 0, c.roster, _members(rosters, name, c.roster), tuple(c.channels))
        )
        tiers = [first]
        tiers += [
            Tier(i, t.delay, t.roster, _members(rosters, name, t.roster), tuple(t.channels))
            for i, t in enumerate(c.ladder, start=2)
        ]
        deadline = _clamp(wanted, floor, ceiling)
        classes[name] = ClassRouting(
            name, c.ttl, c.warning_s, floor, ceiling, deadline, tuple(tiers), critical=c.critical
        )
    mapping = trusted.approval.mapping
    for table in (mapping.rule, mapping.reason_code, mapping.declared_class):
        for key, target in table.items():
            if target not in classes:
                raise _usage(
                    "config_invalid",
                    f"`approval.mapping` sends `{key}` to the class `{target}`, which is not defined",
                    _NOT_STARTED,
                    "Map it to a class under `approval.class`, or define that class",
                )
    return ApprovalRouting(
        MappingProxyType(classes),
        MappingProxyType(rosters),
        MappingProxyType({name: getattr(trusted.channels, name).enabled for name in CHANNEL_NAMES}),
        mapping,
        trusted.approval.max_request_bytes,
    )


def store_approval_routing(  # noqa: PLR0913 - the store and the facts of the environment
    store: Path,
    *,
    cwd: Path,
    home: Path,
    env: Mapping[str, str],
    trusted_store: bool = True,
    system: Path | None = SYSTEM_PATH,
) -> ApprovalRouting:
    """The approval routing of the stage that holds ``store`` (design/approve.md §5.8, §24 Q7).

    The daemon and the library both open the approval stage over a store, so both read its routing here.
    ``trusted_store`` says the store was chosen by the user (a flag, ``AGENTGOVERN_HOME`` or the user store):
    its ``config.toml`` is the user layer, and a project ``.agentgovern/`` found from ``cwd`` is only a
    project layer. A store that was found as a project store (``trusted_store=False``) is a clone an agent can
    write, so it is the project layer and the user layer is ``AGENTGOVERN_HOME`` or ``~/.agentgovern``: it
    never supplies a roster or a channel.
    """
    found = resolve_store(flag=None, env={}, cwd=cwd, home=home)
    project_dir = found.path if found.source == "project" else None
    if trusted_store:
        user_dir = store
        if project_dir == store:
            project_dir = None
    else:
        chosen = env.get("AGENTGOVERN_HOME")
        user_dir = Path(chosen) if chosen else home / ".agentgovern"
        project_dir = store if store != user_dir else None
    return approval_routing(
        system=system,
        user_dir=user_dir,
        project=project_dir / "config.toml" if project_dir is not None else None,
        env=env,
    )


def _members(rosters: Mapping[str, tuple[str, ...]], class_name: str, roster: str | None) -> tuple[str, ...]:
    if roster is None:
        return ()
    if roster not in rosters:
        raise _usage(
            "config_invalid",
            f"Approval class `{class_name}` names the roster `{roster}`, which no trusted layer defines",
            _NOT_STARTED,
            "Define `approval.roster."
            + roster
            + "` in the user config; a project file cannot define a roster",
        )
    return rosters[roster]


# ---------------------------------------------------------------------------- explain


def explain(effective: EffectiveConfig, key: str | None = None) -> list[ExplainRow]:
    """Rows for ``agentgovern config explain [KEY]``: value, layer, file, line, what it overrode.

    ``key`` selects one key or every key under a section. Values pass through the redactor.
    """
    selected: KeyPath | None = None
    if key is not None:
        try:
            selected = parse_key(key)
        except ValueError:
            selected = (key,)  # cannot match any key; reported as unknown below
    leaves = dict(_flatten(effective.as_dict()))
    rows: list[ExplainRow] = []
    for k in sorted(leaves):
        if selected is not None and k[: len(selected)] != selected:
            continue
        hist = effective.history[format_key(k)]
        prov = effective.provenance[format_key(k)]
        rows.append(
            ExplainRow(
                key=format_key(k),
                value=DEFAULT.value(leaves[k]).value,
                layer=prov.layer,
                file=prov.file,
                line=prov.line,
                overrode=tuple(
                    Overridden(p.layer, p.file, p.line, DEFAULT.value(v).value)
                    for p, v in reversed(hist[:-1])
                ),
            )
        )
    if not rows:
        raise _usage(
            "config_unknown_key",
            f"There is no config key `{key}`",
            "Nothing was changed",
            "Run `agentgovern config explain` without a key to list every key",
        )
    return rows
