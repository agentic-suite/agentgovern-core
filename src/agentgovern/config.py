"""Layered strict config (0.5, PRD 19 §5, design/base.md §7).

Layers, lowest to highest: defaults, system, user, project, environment, flags. Every key is a
declared pydantic field, so an unknown key, a wrong type, ``on_error = "allow"`` or a string that
looks like a secret stops the load with a ``USAGE`` error naming the file and the key. The
effective config has a digest (``canonical.digest``) and per-key provenance for ``config explain``.

This is the only module that imports ``tomllib`` (I10). Only the sections 0.1.0 reads are
declared; later releases add theirs (PRD 16 §2, Q9).
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agentgovern.canonical import digest
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import resolve_store
from agentgovern.redact import DEFAULT


def parse_toml(text: str) -> dict[str, Any]:
    """Parse TOML text that is not config (packaged data files such as the vocabulary).

    Lives here so ``tomllib`` is imported by exactly one module (one-of-each, design base 13.2).
    """
    return tomllib.loads(text)


Value = Any

SYSTEM_PATH = Path("/etc/agentgovern/config.toml")
ENV_PREFIX = "AGENTGOVERN_"
#: Environment variables that are not config keys (design §7.1).
ENV_EXCLUDED = frozenset({"AGENTGOVERN_HOME", "AGENTGOVERN_POLICY_PATH"})
LAYER_ORDER = ("defaults", "system", "user", "project", "env", "flags")

PosInt = Annotated[int, Field(ge=1)]
NonNegInt = Annotated[int, Field(ge=0)]
Criticality = Literal["none", "low", "med", "high", "critical"]


# ---------------------------------------------------------------------------- schema


class _Section(BaseModel):
    """Strict base: unknown key is an error, no type coercion, no floats where ints are declared."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Capture(_Section):
    privacy: Literal["metadata-only", "truncated", "hashed", "full"] = "metadata-only"
    enforce: bool = False
    capture_prompts: bool = False
    capture_arguments: bool = False
    max_field_bytes: PosInt = 4096
    max_record_bytes: PosInt = 65536


class PolicySigning(_Section):
    required_signers: PosInt = 2


class Policy(_Section):
    posture: Literal["strict", "balanced", "permissive"] = "balanced"
    #: ``allow`` is never valid (D-30, PRD 19 §5): safety that cannot be established means deny or ask.
    on_error: Literal["deny", "ask"] = "deny"
    signing: PolicySigning = PolicySigning()


class ApprovalClass(_Section):
    ttl: PosInt
    warning_s: NonNegInt = 60


class Flood(_Section):
    burst: PosInt = 20
    per_minute: PosInt = 10
    window_s: PosInt = 30


def _default_classes() -> dict[str, ApprovalClass]:
    return {
        "irreversible": ApprovalClass(ttl=300),
        "external-send": ApprovalClass(ttl=900),
        "bulk": ApprovalClass(ttl=1800),
    }


class Approval(_Section):
    class_: dict[str, ApprovalClass] = Field(default_factory=_default_classes, alias="class")
    flood: Flood = Flood()


class Ledger(_Section):
    checkpoint_every: PosInt = 1000
    durability: Literal["per-record"] = "per-record"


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
    risk: dict[str, Criticality] = Field(default_factory=dict)


class Config(_Section):
    capture: Capture = Capture()
    policy: Policy = Policy()
    approval: Approval = Approval()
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


def _locate(text: str) -> dict[str, int]:
    """Best-effort map of dotted key to first line number. For ``config explain`` only."""
    found: dict[str, int] = {}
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
            found.setdefault(".".join([*table, *_parts(key.group(1))]), number)
    return found


# ---------------------------------------------------------------------------- layers


@dataclass(frozen=True)
class _Entry:
    key: str
    value: Value
    line: int | None = None


@dataclass(frozen=True)
class _Layer:
    name: str
    file: str | None
    entries: tuple[_Entry, ...]


def _flatten(data: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Value]]:
    """Leaves of a nested mapping; an empty table is a leaf so that it can be told apart from absent."""
    out: list[tuple[str, Value]] = []
    for k, v in data.items():
        key = f"{prefix}{k}"
        if isinstance(v, Mapping) and v:
            out.extend(_flatten(v, f"{key}."))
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
                f"The value of `{e.key}` in {_where(layer.name, layer.file)} looks like a secret",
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
        if not name.startswith(ENV_PREFIX) or name in ENV_EXCLUDED or "__" not in name[len(ENV_PREFIX) :]:
            continue
        parts = name[len(ENV_PREFIX) :].lower().split("__")
        if not all(parts):
            raise _usage(
                "config_invalid",
                f"The environment variable {name} has an empty section or key name",
                _NOT_STARTED,
                "Use AGENTGOVERN_<SECTION>__<KEY> with one double underscore between levels",
            )
        entries.append(_Entry(".".join(parts), _parse_env_value(env[name])))
    return _Layer("env", None, tuple(entries))


def _flags_layer(flags: Mapping[str, Any]) -> _Layer:
    return _Layer("flags", None, tuple(_Entry(k, v) for k, v in flags.items() if v is not None))


def _set(root: dict[str, Any], key: str, value: Value) -> None:
    *path, last = key.split(".")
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


def _source(provenance: Mapping[str, Provenance], key: str) -> Provenance | None:
    parts = key.split(".")
    for n in range(len(parts), 0, -1):
        found = provenance.get(".".join(parts[:n]))
        if found is not None:
            return found
    prefix = key + "."
    return next((p for k, p in sorted(provenance.items()) if k.startswith(prefix)), None)


def _validation_error(exc: ValidationError, provenance: Mapping[str, Provenance]) -> AgentgovernError:
    first = exc.errors()[0]
    key = ".".join(str(p) for p in first["loc"])
    src = _source(provenance, key)
    where = _where(src.layer, src.file) if src else "the merged configuration"
    if first["type"] == "extra_forbidden":
        return _usage(
            "config_unknown_key",
            f"The key `{key}` in {where} is not a config key this release knows",
            _NOT_STARTED,
            "Remove or correct the key; `agentgovern config explain` lists the keys that exist",
        )
    if key == "policy.on_error" and first.get("input") == "allow":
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
    history: dict[str, list[tuple[Provenance, Value]]] = {}
    for layer in layers:
        _check_secrets(layer)
        for e in layer.entries:
            _set(merged, e.key, e.value)
            prov = Provenance(layer.name, layer.file, e.key, e.line)
            history.setdefault(e.key, []).append((prov, e.value))
    provenance = {k: h[-1][0] for k, h in history.items()}
    try:
        cfg = Config.model_validate(merged)
    except ValidationError as exc:
        raise _validation_error(exc, provenance) from None
    # keys that exist only because a model default filled them in (e.g. a new custom class)
    for key, value in _flatten(cfg.model_dump(by_alias=True)):
        if key not in history:
            history[key] = [(Provenance("defaults", None, key), value)]
            provenance[key] = history[key][0][0]
    return EffectiveConfig(cfg, provenance, {k: tuple(h) for k, h in history.items()})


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


# ---------------------------------------------------------------------------- explain


def explain(effective: EffectiveConfig, key: str | None = None) -> list[ExplainRow]:
    """Rows for ``agentgovern config explain [KEY]``: value, layer, file, line, what it overrode.

    ``key`` selects one key or every key under a section. Values pass through the redactor.
    """
    leaves = dict(_flatten(effective.as_dict()))
    rows: list[ExplainRow] = []
    for k in sorted(leaves):
        if key is not None and k != key and not k.startswith(key + "."):
            continue
        hist = effective.history[k]
        prov = effective.provenance[k]
        rows.append(
            ExplainRow(
                key=k,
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
