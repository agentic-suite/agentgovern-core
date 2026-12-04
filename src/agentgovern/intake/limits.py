"""Producer check and record limits for intake (2.2, IN-6, IN-7, design/intake.md §5).

``check_producer`` rejects a record whose producer is missing or whose kind is not in the closed
``ProducerKind`` set (reason ``event_invalid``).

``apply_limits`` bounds one record by size, string field size, nesting depth, list length and text
line length. An over-limit part is cut, never dropped silently: the cut leaves ``MARKER`` in the value
and adds ``{field, original_bytes, rule}`` to the returned ``truncated`` list, and the caller still
writes the record (IN-7). Strings are cut at a UTF-8 boundary. The input is never modified.

Limits apply after the argument digest is computed and after redaction, before the record is stored
(§5, §7.2); that ordering belongs to the pipeline (2.3). A cut never lands inside a redaction
placeholder: it moves back to the placeholder's start, so a placeholder is whole or absent. A marker
can exceed a limit smaller than ``len(MARKER)``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from agentgovern._model import Model
from agentgovern.action import Producer, ProducerKind
from agentgovern.canonical import canonical_bytes
from agentgovern.config import Capture
from agentgovern.errors import AgentgovernError
from agentgovern.redact import placeholder_spans

#: Left in a value wherever part of it was cut. Visible to a reader of the record.
MARKER = "[truncated]"

#: ``Truncation.rule`` values.
RULE_FIELD = "field_bytes"
RULE_LINE = "line_bytes"
RULE_DEPTH = "depth"
RULE_LIST = "list_items"
RULE_RECORD = "record_bytes"

_MARKER_BYTES = len(MARKER)

Tokens = tuple[str | int, ...]


class Truncation(Model):
    """One cut: where, how big the cut part was, and which limit caused it."""

    field: str
    original_bytes: int
    rule: str


@dataclass(frozen=True)
class Limits:
    """The IN-7 limits, from ``[capture]``."""

    max_record_bytes: int
    max_field_bytes: int
    max_depth: int
    max_list_items: int
    max_line_bytes: int

    @classmethod
    def from_capture(cls, capture: Capture) -> Limits:
        return cls(
            max_record_bytes=capture.max_record_bytes,
            max_field_bytes=capture.max_field_bytes,
            max_depth=capture.max_depth,
            max_list_items=capture.max_list_items,
            max_line_bytes=capture.max_line_bytes,
        )


@dataclass(frozen=True)
class Limited:
    """A record after limits, and every cut made."""

    value: dict[str, Any]
    truncated: tuple[Truncation, ...]


def _invalid(what: str, now: str, next_step: str) -> AgentgovernError:
    return AgentgovernError("event_invalid", what=what, now=now, next_step=next_step)


def check_producer(raw: object) -> Producer:
    """Return the producer, or raise ``event_invalid`` when it is missing, malformed or of unknown kind."""
    if isinstance(raw, Producer):
        return raw
    if not isinstance(raw, Mapping):
        raise _invalid(
            "The record has no producer",
            "It was rejected and nothing was recorded for it",
            "Send producer {kind, name, version} with every record",
        )
    kind = raw.get("kind")
    kinds = [k.value for k in ProducerKind]
    if not isinstance(kind, str) or kind not in kinds:
        raise _invalid(
            f"The producer kind {kind!r} is not known",
            "The record was rejected",
            f"Use one of: {', '.join(kinds)}",
        )
    for key in ("name", "version"):
        value = raw.get(key)
        if not isinstance(value, str) or not value:
            raise _invalid(
                f"The producer has no {key}",
                "The record was rejected",
                "Send producer {kind, name, version} with all three set",
            )
    extra = sorted(str(k) for k in set(raw) - {"kind", "name", "version"})
    if extra:
        raise _invalid(
            f"The producer has unknown field(s): {', '.join(extra)}",
            "The record was rejected",
            "Send producer {kind, name, version} and nothing else",
        )
    return Producer(kind=ProducerKind(kind), name=raw["name"], version=raw["version"])


# ---------------------------------------------------------------------------- limits


def _blen(text: str) -> int:
    return len(text.encode("utf-8", "replace"))


def _cut(text: str, budget: int) -> str:
    """``text`` cut to at most ``budget`` UTF-8 bytes, never inside a character or a redaction placeholder."""
    kept = text.encode("utf-8", "replace")[: max(budget, 0)].decode("utf-8", "ignore")
    if len(kept) < len(text):
        for start, end in placeholder_spans(text):
            if start < len(kept) < end:
                return kept[:start]
    return kept


def _fit(text: str, limit: int) -> str:
    """Cut ``text`` so that text plus marker fits in ``limit`` bytes (marker alone when it cannot)."""
    return _cut(text, limit - _MARKER_BYTES) + MARKER


def _size(value: Any) -> int:  # noqa: ANN401 - any JSON-like value
    return len(canonical_bytes(value))


class _Walker:
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.cuts: list[Truncation] = []

    def cut(self, path: str, original: int, rule: str) -> None:
        self.cuts.append(Truncation(field=path, original_bytes=original, rule=rule))

    def string(self, text: str, path: str) -> str:
        lim = self.limits
        size = _blen(text)
        if size > lim.max_field_bytes:
            self.cut(path, size, RULE_FIELD)
            text = _fit(text, lim.max_field_bytes)
        lines = text.split("\n")
        for i, line in enumerate(lines):
            n = _blen(line)
            if n > lim.max_line_bytes:
                self.cut(path, n, RULE_LINE)
                lines[i] = _fit(line, lim.max_line_bytes)
        return "\n".join(lines)

    def walk(self, obj: Any, path: str, depth: int) -> Any:  # noqa: ANN401 - any JSON-like value
        if isinstance(obj, str):
            return self.string(obj, path)
        is_map = isinstance(obj, Mapping)
        if not is_map and not isinstance(obj, list | tuple):
            return obj
        if depth > self.limits.max_depth:
            self.cut(path, _size(obj), RULE_DEPTH)
            return MARKER
        if is_map:
            return {str(k): self.walk(v, f"{path}.{k}", depth + 1) for k, v in obj.items()}
        items = list(obj)
        kept = items[: self.limits.max_list_items]
        out = [self.walk(v, f"{path}[{i}]", depth + 1) for i, v in enumerate(kept)]
        if len(items) > len(kept):
            self.cut(path, _size(items[len(kept) :]), RULE_LIST)
            out.append(MARKER)
        return out


def _nodes(obj: Any, path: str, tokens: Tokens) -> Iterator[tuple[str, Tokens, Any]]:  # noqa: ANN401
    """Every string, dict and list strictly below ``obj`` with its path and key tokens."""
    if isinstance(obj, dict):
        children = [(f"{path}.{k}", (*tokens, k), v) for k, v in obj.items()]
    elif isinstance(obj, list):
        children = [(f"{path}[{i}]", (*tokens, i), v) for i, v in enumerate(obj)]
    else:
        return
    for child_path, child_tokens, child in children:
        if isinstance(child, str | dict | list):
            yield child_path, child_tokens, child
        yield from _nodes(child, child_path, child_tokens)


def _set(root: dict[str, Any], tokens: Tokens, value: str) -> None:
    node: Any = root
    for token in tokens[:-1]:
        node = node[token]
    node[tokens[-1]] = value


def _shrink_once(root: dict[str, Any], excess: int, cuts: list[Truncation]) -> None:
    """Make ``root`` strictly smaller: cut the largest string, else mark a container, else drop a key."""
    nodes = list(_nodes(root, "$", ()))
    strings = [n for n in nodes if isinstance(n[2], str) and _blen(n[2]) > _MARKER_BYTES]
    if strings:
        path, tokens, text = max(strings, key=lambda n: _blen(n[2]))
        size = _blen(text)
        _set(root, tokens, _fit(text, size - excess))
        cuts.append(Truncation(field=path, original_bytes=size, rule=RULE_RECORD))
        return
    containers = [n for n in nodes if not isinstance(n[2], str) and _size(n[2]) > _MARKER_BYTES + 2]
    if containers:
        path, tokens, node = max(containers, key=lambda n: _size(n[2]))
        _set(root, tokens, MARKER)
        cuts.append(Truncation(field=path, original_bytes=_size(node), rule=RULE_RECORD))
        return
    key = next(reversed(root))
    cuts.append(Truncation(field=f"$.{key}", original_bytes=_size(root[key]), rule=RULE_RECORD))
    del root[key]


def apply_limits(record: Mapping[str, Any], limits: Limits) -> Limited:
    """Bound ``record`` by the IN-7 limits. Over-limit parts are cut and marked; nothing is refused."""
    walker = _Walker(limits)
    root: dict[str, Any] = {str(k): walker.walk(v, f"$.{k}", 2) for k, v in record.items()}
    cuts = walker.cuts
    size = _size(root)
    while size > limits.max_record_bytes and root:
        _shrink_once(root, size - limits.max_record_bytes, cuts)
        size = _size(root)
    return Limited(value=root, truncated=tuple(cuts))
