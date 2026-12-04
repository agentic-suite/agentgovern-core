"""Usage extraction: token counts and model per assistant turn, from a transcript (2.10, IN-17).

The transcript is untrusted input (R-5): each line is parsed as JSON and never executed. Only the
allow-listed paths below are copied into a new object; the line itself is dropped and never
logged, so no prompt or tool text can reach a record (design/intake.md §11, §12, §25).

The transcript format is not a documented contract. A missing or malformed allow-listed field is
``None`` (unknown), never zero, and marks the turn as drifted (``gap:transcript-format-drift``).
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentgovern.redact import redact_text

#: The only transcript fields ever read (design §12). Anything else is ignored.
ALLOW_LIST: tuple[str, ...] = (
    "type",
    "uuid",
    "timestamp",
    "message.model",
    "message.usage.input_tokens",
    "message.usage.output_tokens",
    "message.usage.cache_creation_input_tokens",
    "message.usage.cache_read_input_tokens",
)

TOKEN_FIELDS: tuple[str, ...] = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)

DRIFT_GAP = "gap:transcript-format-drift"
MAX_LINE_BYTES = 4 * 1024 * 1024  # a longer line is skipped unread
MAX_TEXT = 128  # cap for model, uuid and timestamp strings
_CHUNK = 64 * 1024


@dataclass(frozen=True)
class TurnUsage:
    """One assistant turn. ``None`` means unknown, never zero."""

    turn_id: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cache_creation_input_tokens: int | None
    cache_read_input_tokens: int | None
    timestamp: str | None
    drift: bool

    @property
    def gap(self) -> str | None:
        return DRIFT_GAP if self.drift else None

    def payload(self) -> dict[str, Any]:
        """The ``usage`` event payload (``definitions_intake.Usage``)."""
        return {
            "turn_id": self.turn_id,
            "model": self.model,
            **{name: getattr(self, name) for name in TOKEN_FIELDS},
        }


@dataclass(frozen=True)
class UsageRead:
    """Turns found, and the byte offset to resume from (after the last complete line)."""

    turns: tuple[TurnUsage, ...]
    next_offset: int


def _text(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return redact_text(value[:MAX_TEXT])


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def extract_turn(line: bytes) -> TurnUsage | None:
    """Copy the allow-listed fields of one transcript line; ``None`` if it is not an assistant turn.

    Never raises on bad input: undecodable or non-object lines are not turns.
    """
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("type") != "assistant":
        return None
    message = _dict(obj.get("message"))
    usage = _dict(message.get("usage"))
    turn_id = _text(obj.get("uuid"))
    model = _text(message.get("model"))
    tokens = {name: _count(usage.get(name)) for name in TOKEN_FIELDS}
    drift = turn_id is None or model is None or any(v is None for v in tokens.values())
    return TurnUsage(
        turn_id=turn_id,
        model=model,
        timestamp=_text(obj.get("timestamp")),
        drift=drift,
        **tokens,
    )


def open_transcript(path: str | os.PathLike[str], *, home: Path | None = None) -> int | None:
    """Open ``path`` read-only, or return ``None`` if it may not be read (design §25).

    The resolved path must be a regular file under ``~/.claude/`` and owned by this user.
    """
    root = ((home or Path.home()) / ".claude").resolve()
    try:
        real = Path(path).resolve(strict=True)
        if not real.is_relative_to(root):
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(real, flags)
    except (OSError, RuntimeError, ValueError):
        return None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        os.close(fd)
        return None
    return fd


def read_usage(
    path: str | os.PathLike[str], offset: int = 0, *, home: Path | None = None
) -> UsageRead | None:
    """Read assistant turns from ``offset``; ``None`` if the path may not be read.

    Only complete lines are consumed, so a line still being written is read next time. An offset
    outside the file (truncated or replaced transcript) restarts at 0.
    """
    fd = open_transcript(path, home=home)
    if fd is None:
        return None
    turns: list[TurnUsage] = []
    with os.fdopen(fd, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        pos = offset if 0 <= offset <= size else 0
        fh.seek(pos)
        while True:
            line = fh.readline(MAX_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_LINE_BYTES and not line.endswith(b"\n"):
                if not _skip_rest(fh):
                    break
                pos = fh.tell()
                continue
            if not line.endswith(b"\n"):
                break  # incomplete last line
            pos += len(line)
            turn = extract_turn(line)
            if turn is not None:
                turns.append(turn)
    return UsageRead(tuple(turns), pos)


def _skip_rest(fh: Any) -> bool:  # noqa: ANN401 - binary file object
    """Discard the rest of an oversize line; True if its newline was found."""
    while True:
        chunk = fh.readline(_CHUNK)
        if not chunk:
            return False
        if chunk.endswith(b"\n"):
            return True
