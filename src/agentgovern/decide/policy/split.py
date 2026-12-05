"""Statement splitter: the file, line and column of every Cedar statement (design/decide.md §9.4, 3.6).

``cedarpy`` reports no source position, so this small lexer finds them. It knows Cedar strings (with
backslash escapes) and ``//`` comments (Cedar has no block comments; a comment ends at a line feed or
a carriage return, as in Cedar), and ends a statement at a ``;`` outside both. Cedar remains the only
parser that decides validity; the splitter only finds where each statement starts, and :func:`locate`
finds the token an error message names inside one statement.

Lines and columns are 1-based and count characters, not bytes. A trailing statement with no ``;`` is
kept (``terminated=False``) so that Cedar can report it; whitespace and comments alone are no statement.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

#: ``reparse(text) -> message or None``: Cedar's parse error for ``text``, or None when it parses.
Reparse = Callable[[str], "str | None"]

_BACKTICK = re.compile(r"`([^`]+)`")
_POLICY_ID = re.compile(r"policy\d+")
_WORD = re.compile(r"\w")
_END_OF_INPUT = "unexpected end of input"
_LINE_BREAK = re.compile(r"[\r\n]")
#: Up to this many occurrences of an error's token are reparsed in order; more are binary searched.
_LINEAR = 8


@dataclass(frozen=True)
class Statement:
    """One statement: its source text and where it starts in the file (``start``/``end`` are offsets)."""

    text: str
    start: int
    end: int
    line: int
    column: int
    terminated: bool


def position(text: str, offset: int) -> tuple[int, int]:
    """``(line, column)``, both 1-based, of ``offset`` in ``text``. The end of the text is a position."""
    line = text.count("\n", 0, offset) + 1
    column = offset - (text.rfind("\n", 0, offset) + 1) + 1
    return line, column


def _skip_string(text: str, i: int) -> int:
    """``text[i]`` opens a string; the offset just past its closing quote, or the end of the text."""
    n = len(text)
    i += 1
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            return i + 1
        i += 1
    return n


def _skip_comment(text: str, i: int) -> int:
    """``text[i:i+2]`` is ``//``; the offset of the line break that ends the comment, or the end.

    Cedar's lexer ends a comment at the first line feed or carriage return, so a lone carriage return
    ends it here too: what follows it is code to Cedar, and must be code to the splitter.
    """
    end = _LINE_BREAK.search(text, i)
    return len(text) if end is None else end.start()


def _code_spans(text: str) -> Iterator[tuple[int, int]]:
    """``(start, end)`` of every run of text outside comments (strings included)."""
    n = len(text)
    i = run = 0
    while i < n:
        ch = text[i]
        if ch == '"':
            i = _skip_string(text, i)
        elif text.startswith("//", i):
            yield run, i
            i = run = _skip_comment(text, i)
        else:
            i += 1
    yield run, n


def split(text: str) -> list[Statement]:
    """Every statement in ``text`` in source order, with its start line and column."""
    out: list[Statement] = []
    n = len(text)
    i = 0
    start: int | None = None  # offset of the current statement's first token
    last = 0  # offset just past the current statement's last token
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if text.startswith("//", i):
            i = _skip_comment(text, i)
            continue
        if start is None:
            start = i
        if ch == '"':
            i = last = _skip_string(text, i)
            continue
        i = last = i + 1
        if ch == ";":
            out.append(_statement(text, start, i, terminated=True))
            start = None
    if start is not None:
        out.append(_statement(text, start, last, terminated=False))
    return out


def _statement(text: str, start: int, end: int, *, terminated: bool) -> Statement:
    line, column = position(text, start)
    return Statement(text[start:end], start, end, line, column, terminated)


# ---------------------------------------------------------------------------- locating an error


def _token_of(message: str) -> str | None:
    """The token an error message names: its last backticked text, else the text after the last
    ``": "``. Positional policy ids (``policy0``) are never the token."""
    named: list[str] = [t for t in _BACKTICK.findall(message) if not _POLICY_ID.fullmatch(t)]
    if named:
        return named[-1]
    if ": " in message:
        return message.rsplit(": ", 1)[1].strip() or None
    return None


def _candidates(token: str) -> list[str]:
    """Spellings to search for, most specific first: an attribute path ``a.b`` by its last segment
    (the one that was not found), then whole; an entity id ``T::"id"`` whole, then by its quoted id."""
    if '::"' in token:
        return [token, token[token.index('::"') + 2 :]]
    if "." in token and '"' not in token and " " not in token:
        return [token.rsplit(".", 1)[1], token]
    return [token]


def _occurrences(text: str, token: str) -> list[int]:
    """Offsets of ``token`` in ``text`` outside comments; a word token only on word boundaries.

    An empty token (the part after the dot of ``.``) occurs nowhere.
    """
    found: list[int] = []
    if not token:
        return found
    for lo, hi in _code_spans(text):
        at = text.find(token, lo, hi)
        while at >= 0:
            before = text[at - 1] if at > 0 else ""
            after = text[at + len(token)] if at + len(token) < len(text) else ""
            starts_word = bool(_WORD.match(token[0])) and bool(before) and bool(_WORD.match(before))
            ends_word = bool(_WORD.match(token[-1])) and bool(after) and bool(_WORD.match(after))
            if not (starts_word or ends_word):
                found.append(at)
            at = text.find(token, at + 1, hi)
    return found


def find(text: str, token: str) -> int:
    """The offset of the first ``token`` in ``text`` outside comments (on word boundaries), else 0."""
    hits = _occurrences(text, token)
    return hits[0] if hits else 0


def locate(stmt: Statement, message: str, reparse: Reparse | None) -> int:
    """The offset in ``stmt.text`` of the token ``message`` names, or 0 (the statement start).

    For a parse error (``reparse`` given), when the token occurs more than once, the first occurrence
    whose prefix reproduces the same error is the bad one (an earlier, valid occurrence leaves the
    input merely unfinished). The search is bounded: see :func:`_reproducing`. A validation message
    is no parse error, so the caller passes no ``reparse`` and the first occurrence is taken.
    ``unexpected end of input`` points just past the statement's last token.
    """
    if message.strip() == _END_OF_INPUT:
        return len(stmt.text)
    token = _token_of(message)
    if token is None:
        return 0
    for spelling in _candidates(token):
        hits = _occurrences(stmt.text, spelling)
        if not hits:
            continue
        if reparse is not None:
            found = _reproducing(stmt.text, [at + len(spelling) for at in hits], message, reparse)
            if found is not None:
                return hits[found]
        if message.startswith("duplicate") and len(hits) > 1:
            return hits[1]  # the first repeat is the duplicate
        return hits[0]
    return 0


def _reproducing(text: str, ends: list[int], message: str, reparse: Reparse) -> int | None:
    """The index of the first prefix ``text[:ends[i]]`` that Cedar fails on with ``message``.

    Up to :data:`_LINEAR` prefixes are tried in order. With more, a binary search: Cedar reports only
    its first error, so every prefix that reaches the bad token fails with the same message and every
    shorter one does not, and at most about log2(n) prefixes are parsed. The loader holds its lock
    while it places an error, so the number of parses must not grow with the occurrences.
    """

    def same(i: int) -> bool:
        return reparse(text[: ends[i]]) == message

    if len(ends) <= _LINEAR:
        return next((i for i in range(len(ends)) if same(i)), None)
    lo, hi = 0, len(ends) - 1
    if not same(hi):
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if same(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo
