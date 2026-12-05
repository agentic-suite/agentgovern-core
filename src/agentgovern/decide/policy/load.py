"""The policy source of a store (design/decide.md §9.5; WBS 3.6).

:func:`open_source` is the seam the engine opens once per store. Until the loader lands it gives a
source with no valid policy, so every call is denied ``policy_unavailable`` (DE-11). The loader reads
the root once, hashes and parses the same bytes, swaps an immutable snapshot, and reloads on change.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from agentgovern.decide import failure

if TYPE_CHECKING:
    from agentgovern.decide.engine import PolicySource, Settings


def open_source(store: Path, settings: Settings, env: Mapping[str, str]) -> PolicySource:
    """The policy source for ``store``. ``env`` carries ``AGENTGOVERN_POLICY_PATH`` (§9.1)."""
    from agentgovern.decide.engine import FixedSource, Unavailable  # noqa: PLC0415 - no import cycle

    return FixedSource(Unavailable(failure.unavailable_policy(settings.posture)))
