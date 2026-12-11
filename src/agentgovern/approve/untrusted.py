"""Escaping for untrusted text on the approval card (design/approve.md §11.4, rules 2 and 4; AP-12).

Request text (arguments, tool names, session titles, a producer's name) is data from the agent. It is
never allowed to look like the card's own chrome, so every such string passes through
:func:`escape_untrusted` before it reaches a :class:`~agentgovern.approve.card.Card`:

* control characters (so ANSI and OSC sequences lose their ``ESC``), newlines, the backslash and the double
  quote become visible escapes, so a string cannot close the quotes it is shown in, cannot start a line of
  its own and cannot move the cursor;
* bidirectional controls, zero-width characters, separators, blank-looking letters, variation selectors,
  private-use, unassigned and surrogate code points become visible ``\\u`` escapes, so what an approver reads
  is what the bytes are;
* a URL is made inert by breaking its scheme separator (``https[://]host``), so no terminal or chat client
  turns it into a link;
* the string is capped, and the cap is stated: ``[+N chars omitted]``.

The result is always shown inside double quotes under a fixed label (see ``card.py``). Readable text in any
script passes through; a formatter that must be ASCII folds the rest to ``\\x`` and ``\\u`` escapes.
"""

from __future__ import annotations

import unicodedata
from typing import Final

__all__ = ["CAP_ARGUMENTS", "CAP_STRING", "escape_untrusted"]

#: Q13(a): the length cap of one untrusted string, in characters of the original text.
CAP_STRING: Final = 200
#: Q13(a): the cap of the whole arguments block, in characters of the original text.
CAP_ARGUMENTS: Final = 1024

_NAMED: Final = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}
#: General categories whose characters are always shown as an escape: controls, format characters (bidi
#: controls, zero-width characters, tags), line and paragraph separators, private use, surrogates, unassigned.
_HIDDEN: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs", "Cn"})
#: Characters outside those categories that still show as nothing or as a space: combining joiners, blank
#: letters, variation selectors, the blank braille cell.
_BLANK_LOOKING: Final = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180F, 0x2800, 0x3164, 0xFFA0}
    | set(range(0x180B, 0x180E))
    | set(range(0xFE00, 0xFE10))
    | set(range(0xE0100, 0xE01F0))
)
#: Breaking ``://`` is enough: a terminal or a chat client links a URL by its scheme separator.
_URL_SEPARATOR: Final = "://"
_URL_INERT: Final = "[://]"


def _is_hidden(char: str) -> bool:
    if char == " ":
        return False
    category = unicodedata.category(char)
    return category in _HIDDEN or category == "Zs" or ord(char) in _BLANK_LOOKING


def _escape_char(char: str) -> str:
    named = _NAMED.get(char)
    if named is not None:
        return named
    if not _is_hidden(char):
        return char
    code = ord(char)
    if code <= 0xFF:
        return f"\\x{code:02x}"
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    return f"\\U{code:08x}"


def escape_untrusted(text: str, *, cap: int = CAP_STRING) -> str:
    """``text`` as inert, visible, capped plain text, to be shown inside double quotes.

    The cap counts characters of the original string; what it cuts is counted in the marker, so
    ``"+N chars omitted"`` is exact. The marker is chrome text the escaper adds, after the escaped text.
    """
    if type(cap) is not int or cap < 0:
        raise ValueError("cap must be a non-negative int")
    shown, omitted = text[:cap], max(0, len(text) - cap)
    out = "".join(_escape_char(c) for c in shown).replace(_URL_SEPARATOR, _URL_INERT)
    return f"{out}[+{omitted} chars omitted]" if omitted else out
