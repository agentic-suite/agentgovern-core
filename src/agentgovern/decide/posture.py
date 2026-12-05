"""Posture presets, the scaffold and ``agentgovern posture diff`` (design/decide.md §12, §13; DE-15, DE-16).

Presets (§12, Q5). ``data/policy/presets/<posture>.cedar`` holds each shipped posture as a commented
owner policy whose rule ids are ``<posture>.<name>``. When the policy root holds no policy files the
``[policy] posture`` preset applies (Q3; the loader reads it). Its manifest default is
:data:`~agentgovern.decide.policy.manifest.PRESET_DEFAULTS`: ``strict`` denies what no rule matches,
``balanced`` and ``permissive`` ask (``permissive`` allows through an explicit catch-all permit).

Scaffold (§12, Q29). :func:`scaffold` gives the two files ``agentgovern init --posture <p>`` writes into
the policy root: ``policy.toml`` (commented) and ``posture.cedar`` (the preset, byte for byte). ``init``
writes them through the install plan (``agentgovern.install``), so they get a backup, consent and
uninstall like every other file it writes.

Diff (§13, DE-16). ``agentgovern posture diff`` loads the policy root as the engine does and compares
its rules with a preset (default: the policy's posture) by ``@id``. ``kept``: the same rule in Cedar's
parsed form, so comments and spacing do not count; ``overridden``: another rule under that id;
``missing``: a preset id the owner files lack; ``added``: an owner id the preset lacks. It exits 0 when
it runs: the diff is information. A policy that does not load is refused (``policy_invalid``).
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from agentgovern.canonical import sorted_json
from agentgovern.decide.policy.manifest import MANIFEST, POSTURES, PRESET_DEFAULTS
from agentgovern.decide.policy.root import PolicyRoot, resolve_root
from agentgovern.decide.schema import SCHEMA_NAME
from agentgovern.errors import AgentgovernError, ExitCode

if TYPE_CHECKING:
    from agentgovern.decide.engine import Settings
    from agentgovern.decide.policy.load import Rule

#: The rules file the scaffold writes next to ``policy.toml``.
POSTURE_FILE = "posture.cedar"
#: Where the presets ship, relative to the ``agentgovern`` package.
PRESETS_DIR = ("data", "policy", "presets")
#: How the loader, ``check`` and ``posture diff`` name a shipped preset.
PRESET_LABEL = "agentgovern:presets/{}.cedar"
DIFF_SCHEMA = "agentgovern.posture-diff.v1"

Status = Literal["kept", "overridden", "missing", "added"]
#: The row statuses in the order the diff lists them (§13).
STATUSES: tuple[Status, ...] = ("kept", "overridden", "missing", "added")

_MANIFEST = """\
# agentgovern policy manifest, written by `agentgovern init --posture {posture}`.
# {rules} holds the rules, copied from the {posture} preset: edit them there or add more .cedar files
# next to it. `agentgovern check` validates this directory; `agentgovern posture diff` lists the rules
# you kept, changed, removed or added compared with the preset.

# Your label for this version of the policy; every decision carries it. Change it when you change a rule.
version = "1"
# The preset these files came from; `agentgovern posture diff` compares against it.
posture = "{posture}"
# The Cedar schema the rules are written against.
schema = "{schema}"
# What an action no rule decides gets: "deny" or "ask". "allow" is refused; to allow everything else,
# write an explicit catch-all permit rule.
default = "{default}"
# Shadow mode is read but not acted on yet: every decision is enforced.
shadow = {shadow}

[gate]
# Gate rules to lower. Lowering the human gate needs a signed policy change, so every entry here is
# refused (`agentgovern check` exits 2) until signed policy is available.
waive = []
"""


def _known(posture: str) -> str:
    if posture not in POSTURES:
        raise ValueError(f"posture must be one of {', '.join(POSTURES)}, not {posture!r}")
    return posture


def preset_bytes(posture: str) -> bytes:
    """The shipped preset rules of ``posture``, as packaged."""
    name = f"{_known(posture)}.cedar"
    return resources.files("agentgovern").joinpath(*PRESETS_DIR, name).read_bytes()


def manifest_text(posture: str, *, shadow: bool = False) -> str:
    """The scaffold's ``policy.toml`` for ``posture``: version ``1``, the preset's default, no waiver."""
    return _MANIFEST.format(
        posture=_known(posture),
        rules=POSTURE_FILE,
        schema=SCHEMA_NAME,
        default=PRESET_DEFAULTS[posture],
        shadow="true" if shadow else "false",
    )


def scaffold(posture: str, *, shadow: bool = False) -> dict[str, bytes]:
    """The files ``init --posture`` writes into the policy root, by name: manifest first, then rules.

    ``shadow`` is for ``policy init --from-tools``, which scaffolds with ``shadow = true`` (§14, Q28).
    """
    return {
        MANIFEST: manifest_text(posture, shadow=shadow).encode("utf-8"),
        POSTURE_FILE: preset_bytes(posture),
    }


# ---- posture diff (§13, DE-16) ------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One rule of the diff. ``file``, ``line`` and ``column`` place the owner's rule (None for missing)."""

    id: str
    status: Status
    file: str | None = None
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class Diff:
    """The owner rules of ``root`` against the ``posture`` preset, one row per ``@id``."""

    root: PolicyRoot
    posture: str
    source: Literal["files", "preset"]
    rows: tuple[Row, ...]

    @property
    def preset(self) -> str:
        return PRESET_LABEL.format(self.posture)

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for r in self.rows if r.status == s) for s in STATUSES}


def preset_rules(posture: str) -> dict[str, Mapping[str, Any]]:
    """The shipped preset's rules in Cedar's parsed JSON form, by ``@id``."""
    from agentgovern.decide import cedar  # noqa: PLC0415 - lazy: only cedar.py imports cedarpy

    doc = cedar.parse_json(preset_bytes(posture).decode("utf-8"))
    return {str(p["annotations"]["id"]): p for p in doc.get("staticPolicies", {}).values()}


def compare(owner: Mapping[str, Rule], preset: Mapping[str, Mapping[str, Any]]) -> tuple[Row, ...]:
    """Kept, overridden, missing and added rows, each group sorted by id (§13).

    Two rules are the same when Cedar's parsed forms are equal: comments and spacing are gone there, and
    annotations, scope and conditions all count.
    """
    rows: list[Row] = []
    for rule_id, rule in owner.items():
        if rule_id in preset:
            status: Status = "kept" if dict(rule.parsed) == dict(preset[rule_id]) else "overridden"
        else:
            status = "added"
        rows.append(Row(rule_id, status, rule.file, rule.line, rule.column))
    rows += [Row(rule_id, "missing") for rule_id in preset if rule_id not in owner]
    return tuple(sorted(rows, key=lambda r: (STATUSES.index(r.status), r.id)))


def run_diff(root: PolicyRoot, settings: Settings, *, posture: str | None = None) -> Diff:
    """Load ``root`` as the engine does and compare it with ``posture`` (default: the policy's posture).

    The policy's posture is the manifest ``posture``, else ``[policy] posture`` (as on every decision).
    A root with no policy files compares the preset that applies with itself. A policy that does not
    load is refused: ``agentgovern check`` says why.
    """
    from agentgovern.decide.policy.load import Failed, load  # noqa: PLC0415 - lazy: the CLI stays light

    if posture is not None and posture not in POSTURES:
        raise AgentgovernError(
            "config_invalid",
            what=f"--posture must be one of {', '.join(POSTURES)}, not {posture!r}",
            now="Nothing was compared",
            next_step="Pass --posture strict, balanced or permissive, or omit it for the policy posture",
        )
    result = load(root, settings)
    if isinstance(result, Failed):
        ours = any(e.code == "engine_unavailable" for e in result.errors)
        raise AgentgovernError(
            "engine_unavailable" if ours else "policy_invalid",
            what=f"The policy at {root.path} does not load ({len(result.errors)} errors)",
            now="Nothing was compared",
            next_step="Run agentgovern check to see each error with its file, line and column",
        )
    against = posture or result.policy.posture
    rows = compare(result.rules, preset_rules(against))
    return Diff(root, against, result.source, rows)


def _shown(root: PolicyRoot, file: str | None, cwd: Path) -> str:
    """A path as the owner would open it: relative to ``cwd`` when below it; shipped labels as they are."""
    if file is not None and file.startswith("agentgovern:"):
        return file
    path = root.path if file is None else root.path / file
    try:
        return path.absolute().relative_to(cwd.absolute()).as_posix()
    except ValueError:
        return path.as_posix()


def _where(diff: Diff, row: Row, cwd: Path) -> str:
    if row.file is None:
        return diff.preset
    return f"{_shown(diff.root, row.file, cwd)}:{row.line}:{row.column}"


def render_diff(diff: Diff, *, cwd: Path) -> str:
    """One line per rule, ``<where>: <status> <id>``, then a summary line."""
    root = _shown(diff.root, None, cwd)
    lines = []
    if diff.source == "preset":
        lines.append(f"{root}: note: no policy files: the {diff.posture} preset applies")
    lines += [f"{_where(diff, row, cwd)}: {row.status} {row.id}" for row in diff.rows]
    counts = ", ".join(f"{n} {status}" for status, n in diff.counts().items())
    lines.append(f"{root}: {counts}, compared with the {diff.posture} preset")
    return "\n".join(lines) + "\n"


def document(diff: Diff, *, cwd: Path) -> dict[str, Any]:
    """The ``--json`` form, ``agentgovern.posture-diff.v1``."""
    return {
        "schema": DIFF_SCHEMA,
        "root": _shown(diff.root, None, cwd),
        "posture": diff.posture,
        "source": diff.source,
        "preset": diff.preset,
        "counts": diff.counts(),
        "rules": [
            {
                "id": row.id,
                "status": row.status,
                "file": row.file,
                "path": None if row.file is None else _shown(diff.root, row.file, cwd),
                "line": row.line,
                "column": row.column,
            }
            for row in diff.rows
        ],
    }


def cmd_diff(args: argparse.Namespace) -> int:
    """``agentgovern posture diff [--posture <p>] [--policy PATH] [--json]``. Exit 0 when it runs."""
    from agentgovern import layout  # noqa: PLC0415 - lazy: the CLI stays light
    from agentgovern.decide.engine import load_settings  # noqa: PLC0415

    env = dict(os.environ)
    cwd = Path.cwd()
    flag = Path(args.home) if getattr(args, "home", None) else None
    store = layout.resolve_store(flag=flag, env=env, cwd=cwd, home=Path.home()).path
    settings = load_settings(store, env)
    root = PolicyRoot(Path(args.policy), "env") if args.policy else resolve_root(store=store, env=env)
    diff = run_diff(root, settings, posture=args.posture or None)
    if args.json:
        print(sorted_json(document(diff, cwd=cwd)))
    else:
        print(render_diff(diff, cwd=cwd), end="")
    return int(ExitCode.OK)
