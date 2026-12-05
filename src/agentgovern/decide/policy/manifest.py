"""The ``policy.toml`` manifest (design/decide.md §9.2, §10.1, §10.3).

```toml
version = "1"                              # required; owner-set; 1 to 64 printable characters (Q14)
posture = "balanced"                       # the preset the files were scaffolded with
schema = "agentgovern.cedar-schema.v1"     # the schema the rules were written for (Q30)
default = "ask"                            # unmatched actions: "deny" or "ask"; "allow" is refused (Q4)
shadow = false                             # read in M3; acted on in 0.1.0-M4 (Q28)
golden = "tests/golden"                    # optional; check replays these (Q23)

[gate]
waive = []                                 # refused until signed policy (Q8)
```

Every problem is collected with the line it is on, so ``check`` can name them all; any problem refuses
the load. An unknown key is a problem (a typo must not be silently ignored). A schema this engine
does not support is reported as a breaking change (DE-63).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from agentgovern.config import parse_toml
from agentgovern.decide.schema import SCHEMA_NAME

MANIFEST = "policy.toml"
#: Cedar schemas this engine evaluates rules against (Q30: name-versioned).
SUPPORTED_SCHEMAS: tuple[str, ...] = (SCHEMA_NAME,)
POSTURES: tuple[str, ...] = ("strict", "balanced", "permissive")
#: The manifest default of each shipped preset (§12). ``permissive`` allows through an explicit
#: catch-all ``permit`` in its rules, so its default is only reached while that rule is absent.
PRESET_DEFAULTS: dict[str, Literal["deny", "ask"]] = {
    "strict": "deny",
    "balanced": "ask",
    "permissive": "ask",
}
MAX_VERSION = 64

_TOP = frozenset({"version", "posture", "schema", "default", "shadow", "golden", "gate"})
_GATE = frozenset({"waive"})
_AT = re.compile(r"\s*\(at line (\d+), column (\d+)\)\s*$")
_AT_END = re.compile(r"\s*\(at end of document\)\s*$")
_HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_.\- ]+?)\s*\]\s*(?:#.*)?$")
_KEY = re.compile(r"^\s*([A-Za-z0-9_\-]+(?:\s*\.\s*[A-Za-z0-9_\-]+)*)\s*=")


@dataclass(frozen=True)
class Manifest:
    """A parsed manifest. Only ``version`` has no default."""

    version: str
    posture: str | None = None
    schema: str = SCHEMA_NAME
    default: Literal["deny", "ask"] = "deny"
    shadow: bool = False
    golden: str | None = None
    #: ``(dotted key, line)`` of each key as written, for messages; not part of equality.
    lines: tuple[tuple[str, int], ...] = field(default=(), compare=False, repr=False)

    def line_of(self, key: str) -> int | None:
        """The line ``key`` (dotted, such as ``gate.waive``) is on, or None when it is not written."""
        return dict(self.lines).get(key)


@dataclass(frozen=True)
class ManifestProblem:
    """One problem in ``policy.toml``; ``line`` and ``column`` are None when nothing names a place."""

    line: int | None
    column: int | None
    message: str


class ManifestError(ValueError):
    """``policy.toml`` cannot be used; ``problems`` lists every reason, in line order."""

    def __init__(self, problems: list[ManifestProblem]) -> None:
        self.problems = problems
        super().__init__("; ".join(p.message for p in problems))


def preset_manifest(posture: str, *, version: str) -> Manifest:
    """The manifest a shipped preset applies with when the policy root holds no files (Q3)."""
    return Manifest(version=version, posture=posture, default=PRESET_DEFAULTS[posture])


def _lines(text: str) -> dict[tuple[str, ...], int]:
    """First line of each key path and table header; best effort, for messages only."""
    found: dict[tuple[str, ...], int] = {}
    table: tuple[str, ...] = ()
    for number, line in enumerate(text.splitlines(), start=1):
        header = _HEADER.match(line)
        if header:
            table = tuple(part.strip() for part in header.group(1).split("."))
            found.setdefault(table, number)
            continue
        key = _KEY.match(line)
        if key:
            found.setdefault((*table, *(p.strip() for p in key.group(1).split("."))), number)
    return found


def syntax_problem(exc: ValueError) -> ManifestProblem:
    """A TOML syntax error as a problem, with its line and column when the parser gives them."""
    message = str(exc)
    at = _AT.search(message)
    if at:
        return ManifestProblem(int(at.group(1)), int(at.group(2)), _AT.sub("", message))
    return ManifestProblem(None, None, _AT_END.sub(" at the end of the file", message))


class _Reader:
    """Collects problems, each at the line of the key it is about."""

    def __init__(self, text: str) -> None:
        self.lines = _lines(text)
        self.problems: list[ManifestProblem] = []

    def problem(self, key: tuple[str, ...], message: str) -> None:
        line = self.lines.get(key)
        if line is None and len(key) > 1:
            line = self.lines.get(key[:1])
        self.problems.append(ManifestProblem(line, None if line is None else 1, message))


def _version(r: _Reader, data: Mapping[str, Any]) -> str:
    if "version" not in data:
        r.problems.append(ManifestProblem(None, None, f"{MANIFEST} has no version (it is required)"))
        return ""
    value = data["version"]
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_VERSION or not value.isprintable():
        r.problem(("version",), f"version must be 1 to {MAX_VERSION} printable characters, not {value!r}")
        return ""
    return value


def _posture(r: _Reader, data: Mapping[str, Any]) -> str | None:
    value = data.get("posture")
    if value is None:
        return None
    if isinstance(value, str) and value in POSTURES:
        return value
    r.problem(("posture",), f"posture must be one of {', '.join(POSTURES)}, not {value!r}")
    return None


def _schema(r: _Reader, data: Mapping[str, Any]) -> str:
    value = data.get("schema", SCHEMA_NAME)
    if not isinstance(value, str):
        r.problem(("schema",), f"schema must be a schema name such as {SCHEMA_NAME!r}, not {value!r}")
    elif value not in SUPPORTED_SCHEMAS:
        r.problem(
            ("schema",),
            f"breaking change: the rules were written for schema {value!r}, which this agentgovern does "
            f"not support (supported: {', '.join(SUPPORTED_SCHEMAS)}); rewrite them for a supported schema",
        )
    else:
        return value
    return SCHEMA_NAME


def _default(r: _Reader, data: Mapping[str, Any]) -> Literal["deny", "ask"]:
    value = data.get("default", "deny")
    if value == "deny":
        return "deny"
    if value == "ask":
        return "ask"
    if value == "allow":
        r.problem(
            ("default",),
            'default = "allow" is refused: an action no rule decides is denied or asked (Q4); '
            "to allow everything else, write an explicit catch-all permit rule",
        )
    else:
        r.problem(("default",), f'default must be "deny" or "ask", not {value!r}')
    return "deny"


def _gate(r: _Reader, data: Mapping[str, Any]) -> None:
    gate = data.get("gate", {})
    if not isinstance(gate, Mapping):
        r.problem(("gate",), "gate must be a table with a waive list")
        return
    for key in gate:
        if key not in _GATE:
            r.problem(("gate", key), f"unknown key gate.{key} in {MANIFEST}")
    waive = gate.get("waive", [])
    if not isinstance(waive, list) or not all(isinstance(w, str) for w in waive):
        r.problem(("gate", "waive"), "gate.waive must be a list of gate rule ids")
        return
    for rule in waive:  # Q8: lowering the gate needs a signed change (D-84), which is 0.1.0-M4
        r.problem(("gate", "waive"), f"{rule} cannot be waived without a signed policy (0.1.0-M4)")


def parse_manifest(text: str) -> Manifest:
    """The manifest in ``text``, or :class:`ManifestError` listing every problem."""
    try:
        data = parse_toml(text)
    except ValueError as exc:  # tomllib.TOMLDecodeError
        raise ManifestError([syntax_problem(exc)]) from None
    r = _Reader(text)
    for key in data:
        if key not in _TOP:
            r.problem((key,), f"unknown key {key} in {MANIFEST}")
    version = _version(r, data)
    posture = _posture(r, data)
    schema = _schema(r, data)
    default = _default(r, data)
    shadow = data.get("shadow", False)
    if not isinstance(shadow, bool):
        r.problem(("shadow",), f"shadow must be true or false, not {shadow!r}")
    golden = data.get("golden")
    if golden is not None and (not isinstance(golden, str) or not golden):
        r.problem(("golden",), "golden must be a non-empty path to golden decision files")
    _gate(r, data)
    if r.problems:
        raise ManifestError(sorted(r.problems, key=lambda p: (p.line is None, p.line or 0)))
    lines = tuple(sorted((".".join(key), line) for key, line in r.lines.items()))
    return Manifest(version, posture, schema, default, shadow is True, golden, lines)
