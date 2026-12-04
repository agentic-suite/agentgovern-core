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


def _pair(text: str) -> Pair:
    domain, _, verb = text.partition(".")
    check_vocabulary(domain, verb)
    if (domain, verb) == UNKNOWN_PAIR:
        raise ValueError("a dispatcher rule may not map to unknown.unknown")
    return domain, verb


def _rule(raw: Mapping[str, Any]) -> _Rule:
    pattern = raw.get("token_re")
    return _Rule(
        commands=frozenset(skeleton(c) for c in raw.get("commands", ())),
        prefix=skeleton(raw["command_prefix"]) if "command_prefix" in raw else None,
        sub=frozenset(skeleton(s) for s in raw.get("sub", ())),
        flags=tuple(raw.get("flags", ())),
        flag_chars=frozenset(raw.get("flag_chars", ())),
        arg_prefix=tuple(raw.get("arg_prefix", ())),
        token_re=re.compile(pattern) if pattern else None,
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
    )


@dataclass
class _State:
    segments: list[tuple[Pair, str | None]] = field(default_factory=list)

    def add(self, pair: Pair, command: str | None) -> None:
        if len(self.segments) >= _MAX_SEGMENTS:
            raise _Refuse("too many segments")
        self.segments.append((pair, command))


# ---- pass 1: substitutions and quoting ---------------------------------------------------------


def _close_paren(text: str, start: int) -> int:
    """Index of the ``)`` that closes the ``(`` at ``start``, honouring quotes and escapes."""
    depth, i, quote = 0, start, ""
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise _Refuse("unterminated command substitution")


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
    """Index of the line break that ends the comment starting at ``start`` (or the end of the text)."""
    ends = [j for j in (text.find("\n", start), text.find("\r", start)) if j >= 0]
    return min(ends) if ends else len(text)


def _flatten(text: str, st: _State, subst: int, shell: int) -> str:  # noqa: PLR0912
    """Replace substitutions with a placeholder (parsing their bodies) and hide quoted operators."""
    out: list[str] = []
    i, quote = 0, ""
    while i < len(text):
        c = text[i]
        if quote == "'":
            out.append(_LITERAL_ESCAPE.get(c, c))
            quote = "" if c == "'" else quote
            i += 1
        elif c == "\\":
            pair = text[i : i + 2]
            out.append(pair[0] + "".join(_LITERAL_ESCAPE.get(x, x) for x in pair[1:]))
            i += 2
        elif c == "$" and text.startswith("$(", i):
            end = _close_paren(text, i + 1)
            if text.startswith("$((", i) and _close_paren(text, i + 2) == end - 1:
                body = text[i + 3 : end - 1]
                if "$(" in body or "`" in body:
                    raise _Refuse("command substitution inside arithmetic")
            else:
                _run(text[i + 2 : end], st, subst + 1, shell)
            out.append(_PLACEHOLDER)
            i = end + 1
        elif c == "`":
            end = _backtick_end(text, i)
            _run(text[i + 1 : end].replace("\\`", "`"), st, subst + 1, shell)
            out.append(_PLACEHOLDER)
            i = end + 1
        else:
            if c in "'\"" and (not quote or c == quote):
                quote = "" if quote else c
                out.append(c)
            elif c in "\r\n" and not quote:
                out.append(" ; ")
            elif c == "#" and not quote and (i == 0 or text[i - 1] in " \t\r\n;&|("):
                i = _comment_end(text, i)
                continue
            else:
                out.append(_HIDE.get(c, c) if quote else c)
            i += 1
    return "".join(out)


# ---- pass 2: tokens, segments, rules ------------------------------------------------------------


def _tokens(flat: str) -> list[str]:
    lex = shlex.shlex(flat, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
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


def _peel(words: list[str], rules: _Rules) -> list[str]:
    """Drop leading assignments, block keywords and wrappers; return the command word onward."""
    tokens = words
    while tokens:
        head = tokens[0]
        name = skeleton(posixpath.basename(head))
        if _ASSIGN.match(head) or head in rules.keywords:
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
            return [name]
    return tokens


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


def _matches(rule: _Rule, word: str, a: _Args) -> bool:
    if not _in_scope(rule, word, a):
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
        and (r.flags or r.flag_chars or r.arg_prefix or r.token_re)
        and r.pair != chosen
        and riskiest([chosen, r.pair]) == r.pair
        for r in rules.rules
    )


def _classify(words: list[str], redirects: list[str], st: _State, subst: int, shell: int) -> None:
    rules = load_rules()
    tokens = _peel(words, rules)
    written = [("fs", "append" if r == ">>" else "write") for r in redirects]
    if not tokens:
        for pair in written:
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
        for pair in written:
            st.add(pair, None)
        return
    parsed = _args(args, rules.value_flags.get(word, frozenset()))
    candidates = [r.pair for r in rules.rules if _matches(r, word, parsed)] or [_SHELL_EXEC]
    chosen = riskiest([*candidates, *written])
    if _hidden_flag_risk(word, parsed, rules, chosen, raw_args):
        raise _Refuse(f"{word} has an argument built at run time that could hold a flag")
    st.add(chosen, word)


def _run(command: str, st: _State, subst: int, shell: int) -> None:
    if subst > _MAX_SUBST_DEPTH:
        raise _Refuse("substitutions nested too deeply")
    flat = _flatten(command, st, subst, shell)
    for words, redirects in _split(_tokens(flat)):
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
