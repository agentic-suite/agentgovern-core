"""The declared-tool inventory in ``tools.toml`` and the schema it composes (design/decide.md §6.3, §14).

``policy init --from-tools`` writes ``tools.toml`` (3.22). The loader reads one table per tool,
keyed by its name::

    [tools.refund]
    action_class = "money"        # "unknown" when the tool carries no declaration

A tool whose ``action_class`` is ``"unknown"`` has no declaration, so it is not in the inventory. The
other names join the schema as the ``DeclaredTool`` enum (Q12) through
:func:`agentgovern.decide.schema.composed_text`; Cedar then refuses a rule that names a tool not in
it. ``source`` says where the declaration came from (``builder`` when the entry has none): a call is
in the inventory's ``DeclaredTool`` only when its declaration has that source, so an MCP tool cannot
take the name of a tool the owner's code declared (M3-CR-CTX-2). The other keys of an entry belong to the
generator and are not read here.
"""

from __future__ import annotations

from collections.abc import Mapping

from agentgovern.config import parse_toml
from agentgovern.decide import schema
from agentgovern.decide.policy.manifest import ManifestProblem, syntax_problem

TOOLS = "tools.toml"
UNKNOWN = "unknown"
#: The source of an entry that names none: the owner wrote it, for a tool their code declares.
DEFAULT_SOURCE = "builder"


class ToolsError(ValueError):
    """``tools.toml`` cannot be used; ``problems`` lists every reason with its place when known."""

    def __init__(self, problems: list[ManifestProblem]) -> None:
        self.problems = problems
        super().__init__("; ".join(p.message for p in problems))


def _line_of(text: str, name: str) -> int | None:
    """The line of the ``[tools.<name>]`` header, for messages only."""
    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip().replace(" ", "") in (f"[tools.{name}]", f'[tools."{name}"]'):
            return number
    return None


def declared_tools(data: bytes) -> frozenset[str]:
    """The declared tool names in ``tools.toml`` bytes, or :class:`ToolsError`."""
    return frozenset(declared_sources(data))


def declared_sources(data: bytes) -> dict[str, str]:
    """Each declared tool name in ``tools.toml`` bytes with its declaration source, or :class:`ToolsError`.

    A ``source`` that is not text is kept as ``""``, which no call's declaration has.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolsError([ManifestProblem(None, None, f"{TOOLS} is not UTF-8 text")]) from None
    try:
        parsed = parse_toml(text)
    except ValueError as exc:  # tomllib.TOMLDecodeError
        raise ToolsError([syntax_problem(exc)]) from None
    tools = parsed.get("tools", {})
    if not isinstance(tools, Mapping):
        raise ToolsError(
            [ManifestProblem(None, None, "tools must be a table of tools by name, [tools.<name>]")]
        )
    names: dict[str, str] = {}
    problems: list[ManifestProblem] = []
    for name, entry in tools.items():
        line = _line_of(text, name)
        column = None if line is None else 1
        if not isinstance(entry, Mapping):
            problems.append(ManifestProblem(line, column, f"tools.{name} must be a table"))
        elif not name:
            problems.append(ManifestProblem(line, column, "a tool name is empty"))
        elif entry.get("action_class", UNKNOWN) != UNKNOWN:
            source = entry.get("source", DEFAULT_SOURCE)
            names[name] = source if isinstance(source, str) else ""
    if problems:
        raise ToolsError(problems)
    return names


def compose(tools: bytes | None) -> tuple[str, frozenset[str]]:
    """The schema text Cedar loads and the declared names, from ``tools.toml`` bytes or none."""
    names = frozenset() if tools is None else declared_tools(tools)
    return schema.composed_text(names), names
