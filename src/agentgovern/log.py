"""0.15 Structured logging (X-9, design base.md section 12.4, PRD 19 section 7).

One JSON object per line in ``<store>/logs/agentgovern.log`` (0600 in a 0700 directory),
rotated at 10 MiB with 5 backups (PRD 14 section 10a).

Rules enforced here:

* every message, field and exception message goes through ``redact.DEFAULT`` before it is
  written; nothing else in the package formats a log line;
* timestamps come from the injected ``Clock`` (RFC 3339, UTC), never from the record;
* log injection (PRD 06 section 5): the output is ASCII-only JSON, so newlines, carriage
  returns, ANSI escapes and every other C0/C1 control character (and DEL) are written as
  ``\\uXXXX``; one record is always exactly one line;
* payload rule: fields named ``payload``, ``arguments``, ``content``, ``prompt`` or
  ``response`` (at any depth) are replaced by ``"<omitted at INFO>"`` unless the record
  level is DEBUG. At DEBUG they are kept, redacted;
* exceptions are rendered as type and redacted message only: no traceback, no locals.
"""

from __future__ import annotations

import errno
import json
import logging
import logging.handlers
import os
import stat
from io import TextIOWrapper
from pathlib import Path
from typing import Any

from agentgovern.clock import Clock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import FILE_MODE, create_file, ensure_dir
from agentgovern.redact import DEFAULT

__all__ = ["OMITTED", "PAYLOAD_FIELDS", "JsonLinesFormatter", "get_logger", "setup_logging"]

ROOT_LOGGER = "agentgovern"
LOG_NAME = "agentgovern.log"
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
OMITTED = "<omitted at INFO>"
PAYLOAD_FIELDS = frozenset({"payload", "arguments", "content", "prompt", "response"})

# Attributes every LogRecord has; anything else on a record came from ``extra=``.
_STANDARD = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}


def _drop_payloads(obj: Any) -> Any:  # noqa: ANN401 - JSON-like value
    if isinstance(obj, dict):
        return {k: OMITTED if k in PAYLOAD_FIELDS else _drop_payloads(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_drop_payloads(v) for v in obj]
    return obj


class JsonLinesFormatter(logging.Formatter):
    """Format a record as one redacted, injection-safe JSON line."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self._clock = clock

    def format(self, record: logging.LogRecord) -> str:
        try:
            message = record.getMessage()
        except (TypeError, ValueError):
            message = str(record.msg)
        out: dict[str, Any] = {
            "ts": self._clock.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "level": record.levelname,
            "logger": record.name,
            "msg": message,
            "fields": {k: v for k, v in record.__dict__.items() if k not in _STANDARD},
        }
        exc = record.exc_info
        if exc is not None and exc[1] is not None:
            out["exc"] = {"type": type(exc[1]).__name__, "msg": str(exc[1])}
        # Stringify anything that is not JSON, then redact the whole record once.
        plain = json.loads(json.dumps(out, default=str))
        if record.levelno > logging.DEBUG:
            plain["fields"] = _drop_payloads(plain["fields"])
        safe = DEFAULT.value(plain).value
        # ensure_ascii escapes quotes, backslashes, C0/C1, line separators and all non-ASCII.
        return json.dumps(safe, ensure_ascii=True, separators=(",", ":")).replace("\x7f", "\\u007f")


class _OwnerOnlyRotatingHandler(logging.handlers.RotatingFileHandler):
    """Every file the handler opens (first file and each fresh file after rollover) is 0600."""

    def _open(self) -> TextIOWrapper:
        fd = os.open(self.baseFilename, os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW, FILE_MODE)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "the log path is not a regular file", self.baseFilename)
            os.fchmod(fd, FILE_MODE)  # on the descriptor we opened: never on a file reached through a link
        except BaseException:
            os.close(fd)
            raise
        return TextIOWrapper(os.fdopen(fd, "ab"), encoding=self.encoding or "utf-8", errors=self.errors)


def setup_logging(
    store: Path,
    clock: Clock,
    level: str = "INFO",
    *,
    max_bytes: int = MAX_BYTES,
    backup_count: int = BACKUP_COUNT,
) -> logging.Logger:
    """Attach the rotating JSON-lines file handler to the ``agentgovern`` logger (idempotent)."""
    logger = logging.getLogger(ROOT_LOGGER)
    logger.setLevel(level.upper())
    logger.propagate = False
    if any(isinstance(h, _OwnerOnlyRotatingHandler) for h in logger.handlers):
        return logger
    path = ensure_dir(store, "logs") / LOG_NAME
    try:
        info: os.stat_result | None = path.lstat()
    except FileNotFoundError:
        info = None
    if info is None:
        create_file(path, b"")
    elif not stat.S_ISREG(info.st_mode):
        raise AgentgovernError(
            "store_unwritable",
            what=f"The log file {path} is a link or not a regular file",
            now="Logging was not started and nothing was written",
            next_step="Remove it, or pick another store with --home or AGENTGOVERN_HOME",
        )
    handler = _OwnerOnlyRotatingHandler(path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
    handler.setFormatter(JsonLinesFormatter(clock))
    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    """A child of the ``agentgovern`` logger."""
    if name == ROOT_LOGGER or name.startswith(ROOT_LOGGER + "."):
        return logging.getLogger(name)
    return logging.getLogger(f"{ROOT_LOGGER}.{name}")
