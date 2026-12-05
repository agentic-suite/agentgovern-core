"""Posture presets, the scaffold writer and ``agentgovern posture diff`` (design/decide.md §12, §13).

``cli.py`` calls :func:`cmd_diff`. Until WBS item 3.11 fills it, it says the command is not available.
"""

from __future__ import annotations

import argparse

from agentgovern._version import __version__
from agentgovern.errors import AgentgovernError


def cmd_diff(args: argparse.Namespace) -> int:
    """``agentgovern posture diff [--posture <p>] [--policy PATH] [--json]``."""
    raise AgentgovernError(
        "command_not_available",
        what=f"agentgovern posture diff is not built yet in agentgovern {__version__}",
        now="Nothing was run and nothing changed",
        next_step="See docs/prd/09-roadmap.md for the release that ships it",
    )
