"""Shell dispatcher: a command string becomes a canonical ``domain.verb`` (IN-3, design/intake.md §4.3).

The string is tokenized, never executed or expanded. It is split into segments on ``;``, ``&&``,
``||``, ``|``, ``&``, newlines, subshell parentheses, ``$( )`` and backticks. Each segment's command
word (after wrappers such as ``sudo`` and ``env X=1``) and flags map through the rules in
``data/dispatcher.toml``. The result is the highest-risk segment; every segment's pair is kept.

Fail closed (R-2): a command word built at run time, ``eval``, a second ``sh -c`` inside a ``sh -c``,
unbalanced quotes, or syntax this parser does not read give ``unknown.unknown``. Nothing is guessed.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from typing import Any

from agentgovern.action import UNKNOWN_PAIR, check_vocabulary, riskiest, skeleton
from agentgovern.config import parse_toml

Pair = tuple[str, str]

_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_OPERATOR_CHARS = frozenset("();<>|&")
# A quoted operator character is swapped for a private-use character while tokenizing, so that
# `git push ">" --force` keeps `>` as an argument and never becomes a redirect.
_HIDE = {c: chr(0xE000 + ord(c)) for c in _OPERATOR_CHARS}
_SHOW = str.maketrans({v: k for k, v in _HIDE.items()})
# A `$` or backtick that the shell reads literally (single quotes, a backslash) is hidden the same way and
# restored only after the arguments are checked for run-time expansion, so `'a$'` is not one.
_HIDE_LITERAL = {c: chr(0xE000 + ord(c)) for c in "$`"}
_SHOW_LITERAL = str.maketrans({v: k for k, v in _HIDE_LITERAL.items()})
_LITERAL_ESCAPE = {**_HIDE, **_HIDE_LITERAL}
_PLACEHOLDER = "$__subst__"
_DYNAMIC = frozenset("$`*?[")
_NO_TARGET = re.compile(r"^(\d+|-|/dev/(null|stdout|stderr|tty))$")
#: An unquoted, unescaped character after which the next one begins a word, so a ``#`` there starts a
#: comment. ``<`` and ``>`` are left out: bash, dash and zsh read ``>#x`` as a comment and then stop on the
#: missing file name, but ksh writes to ``#x`` and runs what follows, so the ksh reading is kept.
_WORD_BREAK = frozenset(" \t\n;&|()")
#: Text in a comment that a shell not reading it as a comment would act on (quotes, nesting, escapes).
_ACTIVE_IN_COMMENT = frozenset("'\"`$\\(){}<")
#: An IO number (``2`` of ``2>x``, ``{fd}`` of ``{fd}>x``): a whole word joined to a redirect. It names the
#: descriptor, so it is neither the command word nor an argument. A private-use mark keeps it a word of
#: its own through tokenizing, and the segment splitter drops it.
_IO_NUMBER = re.compile(r"(?:\d+|\{[A-Za-z_][A-Za-z0-9_]*\})(?=[<>])")
_IO_MARK = ""
_MAX_SEGMENTS = 256
_MAX_SUBST_DEPTH = 3
_MAX_SHELL_DEPTH = 1
_SHELL_EXEC: Pair = ("shell", "exec")


class _Refuse(Exception):  # noqa: N818 - control flow, not an error type
    """The string cannot be classified; the whole result is ``unknown.unknown``."""


@dataclass(frozen=True)
class Parsed:
    """The result of :func:`parse`."""

    pair: Pair
    #: Every segment's pair, in order (``$( )`` and ``sh -c`` bodies included).
    segments: tuple[Pair, ...]
    #: Command word of the segment that gave ``pair``, or ``None`` (refused, or a bare redirect).
    command: str | None
    #: Why the string was refused, or ``None``.
    refused: str | None = None


@dataclass(frozen=True)
class _Rule:
    commands: frozenset[str]
    prefix: str | None
    sub: frozenset[str]
    flags: tuple[str, ...]
    flag_chars: frozenset[str]
    arg_prefix: tuple[str, ...]
    token_re: re.Pattern[str] | None
    #: Every group needs one of its flags (``--long``, or ``-c`` for one letter inside a cluster).
    require: tuple[tuple[str, ...], ...]
    #: Any of these flags stops the rule from matching.
    unless: tuple[str, ...]
    min_positional: int
    last_re: re.Pattern[str] | None
    pair: Pair


@dataclass(frozen=True)
class _Wrapper:
    value_flags: frozenset[str]
    positional: int
    #: Flags (and short-flag letters) that make the wrapper run text this parser does not read (``env -S``).
    refuse_flags: tuple[str, ...] = ()
    refuse_chars: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _Rules:
    shells: frozenset[str]
    refuse: frozenset[str]
    keywords: frozenset[str]
    ignore: frozenset[str]
    wrappers: Mapping[str, _Wrapper]
    value_flags: Mapping[str, frozenset[str]]
    rules: tuple[_Rule, ...]
    #: ``git -c KEY=...`` keys known not to run a command; ``name.*`` is a section prefix.
    safe_config: tuple[str, ...]
    #: Environment names whose prefix assignment changes what a command loads or runs; ``NAME*`` is a prefix.
    risky_assignments: tuple[str, ...]


def _pair(text: str) -> Pair:
    domain, _, verb = text.partition(".")
    check_vocabulary(domain, verb)
    if (domain, verb) == UNKNOWN_PAIR:
        raise ValueError("a dispatcher rule may not map to unknown.unknown")
    return domain, verb


def _rule(raw: Mapping[str, Any]) -> _Rule:
    pattern = raw.get("token_re")
    last = raw.get("last_re")
    return _Rule(
        commands=frozenset(skeleton(c) for c in raw.get("commands", ())),
        prefix=skeleton(raw["command_prefix"]) if "command_prefix" in raw else None,
        sub=frozenset(skeleton(s) for s in raw.get("sub", ())),
        flags=tuple(raw.get("flags", ())),
        flag_chars=frozenset(raw.get("flag_chars", ())),
        arg_prefix=tuple(raw.get("arg_prefix", ())),
        token_re=re.compile(pattern) if pattern else None,
        require=tuple(tuple(g) for g in raw.get("require", ())),
        unless=tuple(raw.get("unless", ())),
        min_positional=int(raw.get("min_positional", 0)),
        last_re=re.compile(last) if last else None,
        pair=_pair(raw["pair"]),
    )


@cache
def load_rules() -> _Rules:
    """Load (once) the dispatcher rules shipped in the package; a pair outside the vocabulary fails."""
    text = (resources.files("agentgovern") / "data" / "dispatcher.toml").read_text(encoding="utf-8")
    raw = parse_toml(text)
    return _Rules(
        shells=frozenset(raw["shells"]),
        refuse=frozenset(raw["refuse_words"]),
        keywords=frozenset(raw["keywords"]),
        ignore=frozenset(raw["ignore_words"]),
        wrappers={
            name: _Wrapper(
                frozenset(w["value_flags"]),
                int(w.get("positional", 0)),
                tuple(w.get("refuse_flags", ())),
                frozenset(w.get("refuse_chars", ())),
            )
            for name, w in raw["wrappers"].items()
        },
        value_flags={name: frozenset(c["value_flags"]) for name, c in raw["commands"].items()},
        rules=tuple(_rule(r) for r in raw["rules"]),
        safe_config=tuple(k.lower() for k in raw["git"]["safe_config"]),
        risky_assignments=tuple(raw["assignments"]["risky"]),
    )


@dataclass
class _State:
    segments: list[tuple[Pair, str | None]] = field(default_factory=list)

    def add(self, pair: Pair, command: str | None) -> None:
        if len(self.segments) >= _MAX_SEGMENTS:
            raise _Refuse("too many segments")
        self.segments.append((pair, command))


# ---- pass 1: substitutions and quoting ---------------------------------------------------------

# `<<WORD` and `<<-WORD`; `<<<` (a here-string) is not one. Inside `$(( ))` a `<<` is a shift and is not
# looked at; inside `(( ))` and `$[ ]` shells disagree, so `_flatten` refuses it.
_HEREDOC_OP = re.compile(r"<<(-?)[ \t]*")
#: Unquoted characters that end a shell word.
_WORD_END = frozenset(" \t\n;&|()<>")
_BAD_DELIMITER = "a heredoc delimiter this parser does not read"


@dataclass(frozen=True)
class _Heredoc:
    tag: str
    #: A quoted tag: the body is literal text. An unquoted tag still expands ``$( )`` and backticks.
    quoted: bool
    #: ``<<-``: leading tabs are stripped from the terminator line.
    strip: bool


def _heredoc_at(text: str, i: int) -> tuple[_Heredoc, int] | None:
    """The heredoc operator at ``i`` and the index after its delimiter word, or ``None``."""
    if text.startswith("<<<", i) or (i > 0 and text[i - 1] == "<"):
        return None
    m = _HEREDOC_OP.match(text, i)
    if m is None:
        return None
    word = _delimiter(text, m.end())
    if word is None:
        return None  # no word: the shell stops on a syntax error; the redirect check refuses it
    tag, quoted, end = word
    return _Heredoc(tag, quoted, bool(m.group(1))), end


def _delimiter(text: str, j: int) -> tuple[str, bool, int] | None:
    """The delimiter word at ``j`` read as the shell reads it: ``(tag, quoted, end)``, or ``None`` if empty.

    The word runs to an unquoted blank, newline or operator; a CR is part of it. Quotes and backslashes
    are removed and make the body literal, so ``E"OF"`` and ``E\\OF`` are ``EOF``. No shell expands the
    word, but a ``$``, a backtick, a ``#`` first, a backslash-newline or an escape inside double quotes
    is refused rather than guessed at.
    """
    start, tag, quoted = j, [], False
    if text.startswith("#", j):
        raise _Refuse(_BAD_DELIMITER)
    while j < len(text) and text[j] not in _WORD_END:
        c = text[j]
        if c in "$`" or text.startswith("\\\n", j):
            raise _Refuse(_BAD_DELIMITER)
        if c == "\\":
            tag.append(text[j + 1 : j + 2])
            quoted, j = True, j + 2
        elif c in "'\"":
            close = text.find(c, j + 1)
            body = text[j + 1 : close]
            if close < 0 or (c == '"' and any(x in body for x in "\\$`")):
                raise _Refuse(_BAD_DELIMITER)
            tag.append(body)
            quoted, j = True, close + 1
        else:
            tag.append(c)
            j += 1
    return None if j == start else ("".join(tag), quoted, j)


def _heredoc_body(text: str, start: int, hd: _Heredoc) -> tuple[str, int]:
    """The body that begins at ``start`` and the index of the newline after its terminator line.

    A line ends at a newline only, and must equal the delimiter exactly (after ``<<-`` strips leading
    tabs), as the shell compares it: with CRLF lines the delimiter word and its terminator both end in CR.
    """
    i = start
    while True:
        nl = text.find("\n", i)
        end = len(text) if nl < 0 else nl
        line = text[i:end]
        if (line.lstrip("\t") if hd.strip else line) == hd.tag:
            return text[start:i], end
        if nl < 0:
            raise _Refuse("unterminated heredoc")
        i = nl + 1


def _line_feeds_shell(line: str) -> bool:
    """A shell word anywhere on the line that holds the heredoc: its body may be commands to run."""
    try:
        words = _tokens(line)
    except _Refuse:
        return True
    shells = load_rules().shells
    return any(skeleton(posixpath.basename(w.translate(_SHOW))) in shells for w in words)


def _close_paren(text: str, start: int, *, arith: bool = False) -> int:  # noqa: PLR0912, PLR0915
    """Index of the ``)`` that closes the ``(`` at ``start``, honouring quotes, escapes, heredoc bodies,
    comments and ``${ }``. Inside ``(( ))`` (or all of it, with ``arith``) a ``<<`` is a shift.

    Shells differ inside ``$( )``: bash 3.2 reads only some comments there, and zsh and dash keep a ``)``
    inside ``${ }`` while bash 3.2 and ksh end the substitution at it. So a comment whose text could move
    the end (a quote, a parenthesis, ``$``, a backslash), and a parenthesis inside ``${ }``, are refused,
    not guessed.
    """
    depth, i, quote, brace = 0, start, "", 0
    arith_at = 0 if arith else -1  # the depth an `((` opened at, while inside it
    word_start = False
    pending: list[_Heredoc] = []
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            word_start = word_start and text.startswith("\n", i + 1)  # a line continuation keeps it
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif text.startswith("$'", i):
            _ansi_c(text, i)
        elif text.startswith("${", i):
            brace += 1
            i += 2
            word_start = False
            continue
        elif brace:  # inside ${ }: no heredoc, no comment, and the parentheses are part of the word
            if c in "()" or (c == "#" and word_start and _comment_could_act(text, i)):
                raise _Refuse("${ } inside $( ) that shells read differently")
            brace -= c == "}"
        elif c == "<" and arith_at < 0 and (hd := _heredoc_at(text, i)) is not None:
            pending.append(hd[0])
            i = hd[1]
            continue
        elif c == "\n" and pending:
            i += 1
            for h in pending:
                i = _heredoc_body(text, i, h)[1]
            pending.clear()
            word_start = True
            continue
        elif c == "#" and word_start:
            if _comment_could_act(text, i):
                raise _Refuse("a comment inside $( ) that shells read differently")
            i = _comment_end(text, i)
            continue
        elif c == "(":
            if arith_at < 0 and text.startswith("((", i):
                arith_at = depth
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
            arith_at = -1 if depth <= arith_at else arith_at
        word_start = not quote and c in _WORD_BREAK
        i += 1
    raise _Refuse("unterminated command substitution")


def _ansi_c(text: str, start: int) -> None:
    """Check the unquoted ``$'...'`` at ``start``; with no backslash in it, it reads as ``'...'``.

    bash, zsh and ksh read a backslash inside ``$'...'`` as an escape, so ``\\'`` does not end it; a shell
    without ``$'...'`` (dash before 0.5.12) ends it there. Where it ends, and what it holds, then depend on
    the shell, so it is refused. With no backslash every shell ends it at the next ``'``.
    """
    end = text.find("'", start + 2)
    if "\\" in text[start + 2 : len(text) if end < 0 else end]:
        raise _Refuse("$'...' with a backslash, which shells read differently")


def _comment_could_act(text: str, start: int) -> bool:
    """The comment at ``start`` holds text a shell that does not read it as a comment would act on."""
    return any(ch in _ACTIVE_IN_COMMENT for ch in text[start : _comment_end(text, start)])


def _backtick_end(text: str, start: int) -> int:
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "`":
            return i
        i += 1
    raise _Refuse("unterminated backtick")


def _comment_end(text: str, start: int) -> int:
    """Index of the newline that ends the comment starting at ``start`` (or the end of the text).

    A CR does not end it: to the shell a CR is a word character, and the comment runs to the newline.
    """
    end = text.find("\n", start)
    return len(text) if end < 0 else end


def _substitution(text: str, i: int, st: _State, subst: int, shell: int) -> int | None:
    """If ``$( )``, ``$(( ))`` or a backtick pair starts at ``i``: parse it, return the index after it."""
    if text.startswith("$(", i):
        end = _close_paren(text, i + 1)
        if text.startswith("$((", i) and _close_paren(text, i + 2, arith=True) == end - 1:
            body = text[i + 3 : end - 1]
            if "$(" in body or "`" in body:
                raise _Refuse("command substitution inside arithmetic")
        else:
            _run(text[i + 2 : end], st, subst + 1, shell)
        return end + 1
    if text.startswith("`", i):
        end = _backtick_end(text, i)
        _run(text[i + 1 : end].replace("\\`", "`"), st, subst + 1, shell)
        return end + 1
    return None


def _heredoc_bodies(  # noqa: PLR0913, PLR0917
    text: str, i: int, pending: list[_Heredoc], line: str, st: _State, subst: int, shell: int
) -> int:
    """Skip the bodies of the heredocs opened on ``line`` (its newline is at ``i``); return the index after.

    A body is data for a reader such as ``cat``. A body fed to a shell is commands, so it is parsed. An
    unquoted body still runs ``$( )`` and backticks, so those are parsed either way.
    """
    feeds_shell = _line_feeds_shell(line)
    i += 1
    for hd in pending:
        body, i = _heredoc_body(text, i, hd)
        if feeds_shell:
            _run(body, st, subst + 1, shell)
        elif not hd.quoted:
            j = 0
            while j < len(body):
                if body[j] == "\\":
                    j += 2
                elif (end := _substitution(body, j, st, subst, shell)) is not None:
                    j = end
                else:
                    j += 1
    pending.clear()
    return i


def _flatten(text: str, st: _State, subst: int, shell: int) -> str:  # noqa: PLR0912, PLR0915 - per construct
    """Replace substitutions with a placeholder (parsing their bodies) and hide quoted operators.

    Words are read the way the shell reads them. A backslash-newline is removed, so the words on both
    sides join. A ``#`` starts a comment only where a word starts: at the start, or after an unquoted,
    unescaped blank, newline or operator (an escaped blank, a CR or a closing quote does not end a word).
    Inside ``${ }`` there is no comment and no heredoc. A heredoc body starts after the newline, not a CR.
    Inside ``(( ))`` and ``$[ ]`` bash, zsh and ksh read ``<<`` as a shift and dash as a heredoc, so it is
    refused.
    """
    out: list[str] = []
    i, quote = 0, ""
    pending: list[_Heredoc] = []
    line_start = 0
    word_start, brace = True, 0
    paren, arith_at, bracket = 0, -1, 0  # `(` depth, the depth an `((` opened at, `$[ ]` depth
    while i < len(text):
        c = text[i]
        starts = False  # does the next character begin a word?
        if quote == "'":
            out.append(_LITERAL_ESCAPE.get(c, c))
            quote = "" if c == "'" else quote
            i += 1
        elif c == "\\" and text.startswith("\n", i + 1):
            i += 2  # a line continuation: the shell removes it, and the word goes on
            continue
        elif c == "\\":
            pair = text[i : i + 2]
            out.append(pair[0] + "".join(_LITERAL_ESCAPE.get(x, x) for x in pair[1:]))
            i += 2
        elif c in "$`" and (end := _substitution(text, i, st, subst, shell)) is not None:
            out.append(_PLACEHOLDER)
            i = end
        elif not quote and text.startswith("$'", i):
            _ansi_c(text, i)
            out.append(c)  # the `'` that follows opens a single-quoted string
            i += 1
        elif not quote and text.startswith("${", i):
            out.append("${")
            brace += 1
            i += 2
        elif not quote and brace and c == "}":
            out.append(c)
            brace -= 1
            i += 1
        elif not quote and text.startswith("$[", i):
            out.append("$[")
            bracket += 1
            i += 2
        elif not quote and not brace and word_start and (io := _IO_NUMBER.match(text, i)) is not None:
            out.append(_IO_MARK + io.group())  # `2` of `2>x`: part of the redirect, dropped in _split
            i = io.end()
        elif c == "<" and not quote and not brace and (hd := _heredoc_at(text, i)) is not None:
            if arith_at >= 0 or bracket:
                raise _Refuse("<< inside (( )) or $[ ], which shells read differently")
            pending.append(hd[0])
            out.append(" << _ ")  # a redirect from a file named `_`; the body is read below
            i = hd[1]
        elif c == "\n" and not quote and pending:
            line = "".join(out[line_start:])
            out.append(" ; ")
            i = _heredoc_bodies(text, i, pending, line, st, subst, shell)
            line_start = len(out)
            starts = True
        else:
            if c in "'\"" and (not quote or c == quote):
                quote = "" if quote else c
                out.append(c)
            elif c in "\r\n" and not quote:
                out.append(" ; ")
            elif c == "#" and not quote and not brace and word_start:
                i = _comment_end(text, i)
                continue
            else:
                out.append(_HIDE.get(c, c) if quote else c)
            if not quote and not brace and c in "()[]":
                if c == "(":
                    arith_at = paren if arith_at < 0 and text.startswith("((", i) else arith_at
                    paren += 1
                elif c == ")":
                    paren -= 1
                    arith_at = -1 if paren <= arith_at else arith_at
                elif bracket:
                    bracket += 1 if c == "[" else -1
            starts = not quote and not brace and c in _WORD_BREAK
            i += 1
        word_start = starts
    return "".join(out)


# ---- pass 2: tokens, segments, rules ------------------------------------------------------------


#: The shell's operators, longest first: POSIX's, and bash's ``;;&``, ``;&``, ``|&``, ``&>``, ``&>>``,
#: ``<<<`` and the process substitutions ``<(`` and ``>(``. Every operator character alone is one.
_OPERATORS = tuple(
    sorted(
        {"<<<", "&>>", ";;&", "&&", "||", ";;", ";&", "|&", "<<", ">>", "<&", ">&", "<>", ">|", "&>"}
        | {"<(", ">("}
        | _OPERATOR_CHARS,
        key=lambda op: (-len(op), op),
    )
)


def _operators(run: str) -> Iterator[str]:
    """Split a run of operator characters the way a shell's lexer does: the longest operator first.

    shlex returns ``>;`` as one token; a shell reads ``>`` then ``;``, so the redirect has no word and
    the line is refused, instead of the next segment's command word being taken as the file name.
    """
    i = 0
    while i < len(run):
        op = next(o for o in _OPERATORS if run.startswith(o, i))
        yield op
        i += len(op)


def _tokens(flat: str) -> list[str]:
    lex = shlex.shlex(flat, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return [op for tok in lex for op in (_operators(tok) if _is_operator(tok) else (tok,))]
    except ValueError as exc:
        raise _Refuse(f"cannot tokenize: {exc}") from None


def _is_operator(token: str) -> bool:
    return bool(token) and all(c in _OPERATOR_CHARS for c in token)


def _split(tokens: Sequence[str]) -> Iterator[tuple[list[str], list[str]]]:
    """Yield ``(words, redirects)`` per segment; ``redirects`` holds ``">"``/``">>"`` for output."""
    words: list[str] = []
    redirects: list[str] = []
    it = iter(tokens)
    for tok in it:
        if tok.startswith(_IO_MARK):
            continue  # the descriptor of the redirect that follows
        if not _is_operator(tok):
            words.append(tok.translate(_SHOW))
        elif ("<" in tok or ">" in tok) and "(" not in tok:  # `<(cmd)` starts a segment, like `(`
            target = next(it, "")
            if _is_operator(target):  # `> >(cmd)`: not read
                raise _Refuse("redirect to an operator")
            if ">" in tok and not _NO_TARGET.match(target):
                redirects.append(">>" if tok == ">>" else ">")
        else:
            yield words, redirects
            words, redirects = [], []
    yield words, redirects


def _long_flag_hit(flag: str, rule_flag: str) -> bool:
    """``flag`` is ``rule_flag``, ``rule_flag=value``, or an unambiguous-looking abbreviation of a long flag.

    GNU and Go option parsers accept ``--delet`` for ``--delete``; a prefix of at least ``--xx`` is read as
    the flag, which can only raise the result (over-matching is the fail-closed side).
    """
    if flag == rule_flag or flag.startswith(rule_flag + "="):
        return True
    base = flag.split("=", 1)[0]
    return (
        rule_flag.startswith("--") and base.startswith("--") and len(base) >= 4 and rule_flag.startswith(base)
    )


def _refused_wrapper_flag(wrapper: _Wrapper, flag: str) -> bool:
    if (
        any(_long_flag_hit(flag, r) for r in wrapper.refuse_flags if r.startswith("--"))
        or flag in wrapper.refuse_flags
    ):
        return True
    return not flag.startswith("--") and any(c in wrapper.refuse_chars for c in flag[1:])


def _risky_assignment(head: str, rules: _Rules) -> bool:
    name = head.split("=", 1)[0]
    return any(name.startswith(r[:-1]) if r.endswith("*") else name == r for r in rules.risky_assignments)


def _peel(words: list[str], rules: _Rules) -> tuple[list[str], bool]:
    """Drop leading assignments, block keywords and wrappers; return the command word onward.

    The flag is true when a dropped assignment sets a name that changes what the command loads or runs.
    """
    tokens = words
    risky = False
    while tokens:
        head = tokens[0]
        name = skeleton(posixpath.basename(head))
        if _ASSIGN.match(head) or head in rules.keywords:
            risky = risky or (bool(_ASSIGN.match(head)) and _risky_assignment(head, rules))
            tokens = tokens[1:]
            continue
        wrapper = rules.wrappers.get(name)
        if wrapper is None:
            break
        rest, i = tokens[1:], 0
        while i < len(rest) and rest[i].startswith("-") and rest[i] != "-":
            if rest[i] == "--":
                i += 1
                break
            if _refused_wrapper_flag(wrapper, rest[i]):
                raise _Refuse(f"{name} {rest[i]} runs text this parser does not read")
            i += 2 if rest[i] in wrapper.value_flags else 1
        tokens = rest[i + wrapper.positional :]
        if not tokens:
            return [name], risky
    return tokens, risky


@dataclass(frozen=True)
class _Args:
    flags: tuple[str, ...]
    positional: tuple[str, ...]
    every: tuple[str, ...]
    #: Index of the first positional argument (the subcommand, for ``git push ...``), or -1.
    first: int = -1


def _args(args: Sequence[str], value_flags: frozenset[str]) -> _Args:
    flags: list[str] = []
    positional: list[str] = []
    i, only_positional, first = 0, False, -1
    while i < len(args):
        tok = args[i]
        if only_positional or not tok.startswith("-") or tok == "-":
            positional.append(tok)
            first = i if first < 0 else first
        elif tok == "--":
            only_positional = True
        else:
            flags.append(tok)
            if tok in value_flags:
                i += 1
        i += 1
    return _Args(tuple(flags), tuple(positional), tuple(args), first)


def _in_scope(rule: _Rule, word: str, a: _Args) -> bool:
    """The rule is about this command word (and subcommand); its flag conditions are not looked at."""
    if word not in rule.commands and not (rule.prefix and word.startswith(rule.prefix)):
        return False
    return not rule.sub or bool(a.positional and skeleton(a.positional[0]) in rule.sub)


def _has_flag(a: _Args, spec: str) -> bool:
    """``--long`` (or an abbreviation), a ``-long`` word, or ``-c`` for one letter inside a short cluster."""
    if len(spec) == 2 and not spec.startswith("--"):
        return any(spec[1] in f[1:] for f in a.flags if not f.startswith("--"))
    return any(_long_flag_hit(f, spec) for f in a.flags)


def _matches(rule: _Rule, word: str, a: _Args) -> bool:  # noqa: PLR0911
    if not _in_scope(rule, word, a):
        return False
    if any(_has_flag(a, f) for f in rule.unless):
        return False
    if any(not any(_has_flag(a, f) for f in group) for group in rule.require):
        return False
    if len(a.positional) - (1 if rule.sub else 0) < rule.min_positional:
        return False
    if rule.last_re is not None and not (a.positional and rule.last_re.search(skeleton(a.positional[-1]))):
        return False
    if rule.flags and not any(_long_flag_hit(f, r) for f in a.flags for r in rule.flags):
        return False
    if rule.flag_chars and not any(
        c in rule.flag_chars for f in a.flags if not f.startswith("--") for c in f[1:]
    ):
        return False
    if rule.arg_prefix and not any(p.startswith(rule.arg_prefix) for p in a.positional):
        return False
    return rule.token_re is None or any(rule.token_re.search(skeleton(t)) for t in a.every)


_SHELL_VALUE_OPTIONS = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})


def _shell_string(args: Sequence[str]) -> str | None:
    """The string after ``-c`` in ``sh -c '<string>'`` (also inside a cluster such as ``-lc``).

    Only options before the first operand count: in ``sh script.sh -c ls`` the ``-c`` belongs to the script.
    """
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in _SHELL_VALUE_OPTIONS:
            i += 2
            continue
        if not tok.startswith(("-", "+")) or tok in {"-", "--", "+"}:
            return None  # the first operand is a script file (or `--`): -c is not an option here
        if tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:]:
            return args[i + 1] if i + 1 < len(args) else None
        i += 1
    return None


def _git_config_keys(args: Sequence[str], value_flags: frozenset[str]) -> Iterator[str]:
    """Keys of ``-c KEY=VALUE`` and ``--config-env KEY=ENV`` (also ``=``) given before the subcommand."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        tok = args[i]
        if tok in {"-c", "--config-env"}:
            if i + 1 < len(args):
                yield args[i + 1].split("=", 1)[0]
        elif tok.startswith("--config-env="):
            yield tok.removeprefix("--config-env=").split("=", 1)[0]
        i += 2 if tok in value_flags else 1


def _safe_config_key(key: str, rules: _Rules) -> bool:
    k = skeleton(key)
    return any(k.startswith(s[:-1]) if s.endswith(".*") else k == s for s in rules.safe_config)


def _dynamic_args(args: Sequence[str]) -> bool:
    """An argument the shell will expand at run time: ``$x``, ``${x}``, ``$(..)``, a backtick, ``{a,b}``."""
    return any("$" in t or "`" in t or ("{" in t and ("," in t or ".." in t)) for t in args)


def _hidden_flag_risk(word: str, a: _Args, rules: _Rules, chosen: Pair, raw: Sequence[str]) -> bool:
    """True when a rule for this command and subcommand would rank higher if an expanded argument held a flag.

    ``git push $FLAGS`` could be ``git push --force``. ``git commit -m "$(cat msg)"`` cannot: no rule for
    ``git commit`` reads a flag.
    """
    if (
        a.first >= 0
        and _dynamic_args(raw[a.first : a.first + 1])
        and any(r.sub and word in r.commands for r in rules.rules)
    ):
        return True  # `git $sub --force`: the subcommand itself is built at run time
    dyn_all = _dynamic_args(raw)
    dyn_tail = _dynamic_args(raw[a.first + 1 :]) if a.first >= 0 else False
    return any(
        (dyn_tail if r.sub else dyn_all)
        and _in_scope(r, word, a)
        and (r.flags or r.flag_chars or r.arg_prefix or r.token_re or r.require or r.unless)
        and r.pair != chosen
        and riskiest([chosen, r.pair]) == r.pair
        for r in rules.rules
    )


def _unsafe_git_config(args: Sequence[str], rules: _Rules) -> bool:
    flags = rules.value_flags.get("git", frozenset())
    return any(not _safe_config_key(k, rules) for k in _git_config_keys(args, flags))


def _classify(words: list[str], redirects: list[str], st: _State, subst: int, shell: int) -> None:
    rules = load_rules()
    tokens, risky = _peel(words, rules)
    written = [("fs", "append" if r == ">>" else "write") for r in redirects]
    if not tokens:
        for pair in [*written, *([_SHELL_EXEC] if risky else [])]:
            st.add(pair, None)
        return
    raw_word = tokens[0]
    if any(c in raw_word for c in _DYNAMIC) or ("{" in raw_word and ("," in raw_word or ".." in raw_word)):
        raise _Refuse("command word built at run time")
    word = skeleton(posixpath.basename(raw_word.translate(_SHOW_LITERAL)))
    if word in rules.refuse:
        raise _Refuse(f"{word} runs text this parser does not read")
    if word in rules.ignore and not written:
        return
    args = tokens[1:]
    raw_args = args
    args = [t.translate(_SHOW_LITERAL) for t in args]
    if word in rules.shells and (inner := _shell_string(args)) is not None:
        if shell >= _MAX_SHELL_DEPTH:
            raise _Refuse("nested sh -c")
        _run(inner, st, subst, shell + 1)
        for pair in [*written, *([_SHELL_EXEC] if risky else [])]:
            st.add(pair, None)
        return
    parsed = _args(args, rules.value_flags.get(word, frozenset()))
    candidates = [r.pair for r in rules.rules if _matches(r, word, parsed)] or [_SHELL_EXEC]
    if risky or (word == "git" and _unsafe_git_config(args, rules)):
        candidates.append(_SHELL_EXEC)
    chosen = riskiest([*candidates, *written])
    if _hidden_flag_risk(word, parsed, rules, chosen, raw_args):
        raise _Refuse(f"{word} has an argument built at run time that could hold a flag")
    st.add(chosen, word)


#: bash and zsh read ``&>`` and ``&>>`` as one redirect of both outputs. dash and ksh (and so ``sh`` where it
#: is dash) read ``&``, which runs the command in the background, then a redirect of the next command.
_POSIX_READING = {"&>": ("&", ">"), "&>>": ("&", ">>")}


def _run(command: str, st: _State, subst: int, shell: int) -> None:
    """Classify ``command`` into ``st``. With ``&>`` in it, both readings are classified and the pairs the
    POSIX one adds are kept too, so the command after ``&>`` is never taken for a file name only."""
    if subst > _MAX_SUBST_DEPTH:
        raise _Refuse("substitutions nested too deeply")
    tokens = _tokens(_flatten(command, st, subst, shell))
    _segments(tokens, st, subst, shell)
    if any(t in _POSIX_READING for t in tokens):
        posix = _State()
        _segments([p for t in tokens for p in _POSIX_READING.get(t, (t,))], posix, subst, shell)
        seen = {p for p, _ in st.segments}
        for pair, word in posix.segments:
            if pair not in seen:
                seen.add(pair)
                st.add(pair, word)


def _segments(tokens: Sequence[str], st: _State, subst: int, shell: int) -> None:
    for words, redirects in _split(tokens):
        if words or redirects:
            _classify(words, redirects, st, subst, shell)


def parse(command: str) -> Parsed:
    """Classify a shell command string. Never raises; never executes or expands anything."""
    st = _State()
    try:
        _run(command, st, 0, 0)
        if not st.segments:
            raise _Refuse("no command")
    except _Refuse as why:
        return Parsed(UNKNOWN_PAIR, (), None, str(why))
    best = riskiest([p for p, _ in st.segments])
    top = next(c for p, c in st.segments if p == best)
    return Parsed(best, tuple(p for p, _ in st.segments), top)
