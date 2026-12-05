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
"""

from __future__ import annotations

import argparse
from importlib import resources

from agentgovern._version import __version__
from agentgovern.decide.policy.manifest import MANIFEST, POSTURES, PRESET_DEFAULTS
from agentgovern.decide.schema import SCHEMA_NAME
from agentgovern.errors import AgentgovernError

#: The rules file the scaffold writes next to ``policy.toml``.
POSTURE_FILE = "posture.cedar"
#: Where the presets ship, relative to the ``agentgovern`` package.
PRESETS_DIR = ("data", "policy", "presets")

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


def cmd_diff(args: argparse.Namespace) -> int:
    """``agentgovern posture diff [--posture <p>] [--policy PATH] [--json]``."""
    raise AgentgovernError(
        "command_not_available",
        what=f"agentgovern posture diff is not built yet in agentgovern {__version__}",
        now="Nothing was run and nothing changed",
        next_step="See docs/prd/09-roadmap.md for the release that ships it",
    )
