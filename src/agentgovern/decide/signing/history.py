"""Whether a store has ever held signed policy (owner decision, 2026-12-10; design/decision-controls.md §5.5).

A store that has *ever* had a signed policy and now holds no policy files must deny everything, not fall back
to the shipped preset: deleting the files must not be a way round signing. Whether a store was ever signed is
read from its hash-chained ledger (a ``policy-verified`` record, written beside every signed load), never from
a file or folder in the store, which an agent can write. The loader adds its own memory of a signed load in
this process.

The ledger is read read-only and without its lock, on either sink (both, when both are there), as
``agentgovern verify`` does. No ledger at all means a store with no history. A ledger that is there and
cannot be read raises: the caller fails closed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

from agentgovern.record.ledger.sqlite import DB_NAME
from agentgovern.record.verify import SEGMENT_GLOB, SegmentLines, SqliteLines

#: The record type written beside every signed load (``PolicyVerified``).
VERIFIED_TYPE: Final = "agentgovern.policy-verified.v1"
LEDGER_DIR: Final = "ledger"
_NEEDLE: Final = VERIFIED_TYPE.encode("ascii")


def ever_signed(store: Path) -> bool:
    """True when the ledger of ``store`` holds a ``policy-verified`` record.

    A line that names the record type but cannot be read as a record counts as one: the answer errs toward
    "was signed", which denies. Raises ``AgentgovernError`` when the ledger is there and cannot be read.
    """
    directory = store / LEDGER_DIR
    database = directory / DB_NAME
    sources: list[SqliteLines | SegmentLines] = []
    # Both are read when both are there: a database planted beside the segments (or segments beside the
    # database) must not hide a signing recorded in the other (M4-CR-SIG-1).
    if database.is_file():
        sources.append(SqliteLines(database))
    if any(directory.glob(SEGMENT_GLOB)):
        sources.append(SegmentLines(directory))
    return any(
        isinstance(line, bytes) and _NEEDLE in line and _is_verified(line)
        for lines in sources
        for line in lines
    )


def _is_verified(line: bytes) -> bool:
    try:
        record = json.loads(line)
    except ValueError:
        return True
    return isinstance(record, dict) and record.get("type") == VERIFIED_TYPE
