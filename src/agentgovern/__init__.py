"""agentgovern: govern AI agents locally.

``import agentgovern`` stays light: heavy modules (CLI, service, doctor) are never
imported here (design/base.md §2.2). Public names load on first use (design/intake.md §13.1).
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from agentgovern._version import __version__

if TYPE_CHECKING:
    from agentgovern.builders import action_from_tool_call as action_from_tool_call
    from agentgovern.builders import context as context
    from agentgovern.builders import context_from_config as context_from_config
    from agentgovern.decide.refusal import Refused as Refused
    from agentgovern.sdk import aask as aask
    from agentgovern.sdk import aenforce as aenforce
    from agentgovern.sdk import aevaluate as aevaluate
    from agentgovern.sdk import ask as ask
    from agentgovern.sdk import enforce as enforce
    from agentgovern.sdk import evaluate as evaluate
    from agentgovern.sdk import span as span
    from agentgovern.sdk import trace_agent as trace_agent
    from agentgovern.tool import govern_tools as govern_tools
    from agentgovern.tool import tool as tool

__all__ = ["__version__"]

# Public name -> module that defines it (lazy, so the import stays under its time cap).
_LAZY: dict[str, str] = {
    "evaluate": "agentgovern.sdk",
    "aevaluate": "agentgovern.sdk",
    "enforce": "agentgovern.sdk",
    "aenforce": "agentgovern.sdk",
    "Refused": "agentgovern.decide.refusal",  # light: no policy code, no Cedar, no intake
    "ask": "agentgovern.sdk",
    "aask": "agentgovern.sdk",
    "trace_agent": "agentgovern.sdk",
    "span": "agentgovern.sdk",
    "tool": "agentgovern.tool",
    "govern_tools": "agentgovern.tool",
    "action_from_tool_call": "agentgovern.builders",
    "context_from_config": "agentgovern.builders",
    "context": "agentgovern.context",  # a callable module that forwards to builders.context
}

# Names that are also submodules. Both modules are callable (see tool.py and context.py), and the import
# system binds the submodule over the name, so the lazy name returns the module too: the same object on
# every access, whichever came first.
_CALLABLE_MODULES = frozenset({"tool", "context"})


def __getattr__(name: str) -> Any:  # noqa: ANN401
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module 'agentgovern' has no attribute {name!r}")
    mod = import_module(module)
    return mod if name in _CALLABLE_MODULES else getattr(mod, name)
