"""agentgovern: govern AI agents locally.

``import agentgovern`` stays light: heavy modules (CLI, service, doctor) are never
imported here (design/base.md §2.2).
"""

from __future__ import annotations

from agentgovern._version import __version__

__all__ = ["__version__"]
