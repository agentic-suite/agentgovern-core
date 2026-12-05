"""``agentgovern policy init --from-tools``: policy from declared tools (design/decide.md §14, BX-3).

``cli.py`` calls :func:`cmd_init`. Until WBS item 3.22 fills it, it says the command is not available.
"""

from __future__ import annotations

import argparse

from agentgovern._version import __version__
from agentgovern.errors import AgentgovernError


def cmd_init(args: argparse.Namespace) -> int:
    """``agentgovern policy init --from-tools <module:object> [--posture <p>] [--policy PATH] [--check]``."""
    raise AgentgovernError(
        "command_not_available",
        what=f"agentgovern policy init is not built yet in agentgovern {__version__}",
        now="Nothing was run and nothing changed",
        next_step="See docs/prd/09-roadmap.md for the release that ships it",
    )
