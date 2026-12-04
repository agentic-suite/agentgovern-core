"""agentgovern: govern AI agents locally.

``import agentgovern`` stays light: heavy modules (CLI, service, doctor) are never
imported here (design/base.md §2.2). Public names load on first use (design/intake.md §13.1).
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from agentgovern._version import __version__

if TYPE_CHECKING:
    from agentgovern.tool import govern_tools as govern_tools
    from agentgovern.tool import tool as tool

__all__ = ["__version__"]

# Public name -> module that defines it (lazy, so the import stays under its time cap).
_LAZY: dict[str, str] = {
    "tool": "agentgovern.tool",
    "govern_tools": "agentgovern.tool",
}


def __getattr__(name: str) -> Any:  # noqa: ANN401
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module 'agentgovern' has no attribute {name!r}")
    # For ``tool`` the module itself is callable (see agentgovern/tool.py), so either binding works.
    mod = import_module(module)
    return mod if name == "tool" else getattr(mod, name)
