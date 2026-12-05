"""Cedar requests from an Action, its RunContext and session state (design/decide.md §5.3, §6.2; WBS 3.8).

:func:`open_builder` is the seam the engine opens once per store, the first time a loaded policy needs
a request. Until 3.8 lands there is no builder, so opening one fails and the engine denies
``engine_unavailable``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentgovern.decide.engine import RequestBuilder, Settings


def open_builder(store: Path, settings: Settings) -> RequestBuilder:
    """The request builder for ``store``: the §6.2 context of each known pair."""
    raise NotImplementedError("Cedar requests are built from WBS item 3.8")
