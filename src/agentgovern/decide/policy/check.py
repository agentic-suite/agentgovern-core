"""``agentgovern check``: errors, findings and breaking changes of the policy files (design/decide.md §9.6).

``cli.py`` calls :func:`cmd_check`. Until WBS items 3.6, 3.7 and 3.9 fill it, it says the command is
not available.
"""

from __future__ import annotations

import argparse

from agentgovern._version import __version__
from agentgovern.errors import AgentgovernError


def cmd_check(args: argparse.Namespace) -> int:
    """``agentgovern check [--strict] [--policy PATH] [--json]``."""
    raise AgentgovernError(
        "command_not_available",
        what=f"agentgovern check is not built yet in agentgovern {__version__}",
        now="Nothing was run and nothing changed",
        next_step="See docs/prd/09-roadmap.md for the release that ships it",
    )
