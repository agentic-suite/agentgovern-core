"""Session state read from the registry (design/decide.md §6.4; WBS 3.8).

:func:`open_reader` is the seam the engine opens once per store, the first time a loaded policy needs
session state. Until 3.8 lands there is no reader, so opening one fails and the engine denies
``engine_unavailable``. A reader that cannot read the registry raises, which the engine denies
``session_store_unavailable``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentgovern.clock import Clock
    from agentgovern.decide.engine import SessionReader


def open_reader(store: Path, clock: Clock) -> SessionReader:
    """The session reader for ``store``: the agent's registry entry, once per decision."""
    raise NotImplementedError("session state is read from WBS item 3.8")
