"""Where the policy lives (design/decide.md §9.1, Q2, Q3; DE-11).

First match wins:

1. ``AGENTGOVERN_POLICY_PATH``, if set and not empty. If it does not exist or has no ``policy.toml``,
   every call is denied ``policy_unavailable``: a typo must not fall back to something else.
2. ``<store>/policy/``. For a project store that is ``<project>/.agentgovern/policy/``, in the repo.
3. Nothing there: the preset named by ``[policy] posture`` applies, labelled as a preset (Q3).

Only top-level files are read in 0.1.0. ``check --policy PATH`` names a root the way the environment
variable does, so it is an explicit root too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from agentgovern.record.events.definitions_decide import RootKind

POLICY_PATH_ENV = "AGENTGOVERN_POLICY_PATH"
STORE_POLICY_DIR = "policy"


@dataclass(frozen=True)
class PolicyRoot:
    """A policy root. ``env`` roots are named explicitly and must exist; a missing ``store`` root
    means no policy was written, so the posture preset applies."""

    path: Path
    kind: RootKind

    @property
    def explicit(self) -> bool:
        return self.kind == "env"


def resolve_root(*, store: Path, env: Mapping[str, str]) -> PolicyRoot:
    """``AGENTGOVERN_POLICY_PATH`` when set and not empty, else ``<store>/policy``. Pure: no I/O."""
    named = env.get(POLICY_PATH_ENV, "")
    if named:
        return PolicyRoot(Path(named), "env")
    return PolicyRoot(store / STORE_POLICY_DIR, "store")
