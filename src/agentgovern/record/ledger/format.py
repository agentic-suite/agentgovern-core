"""The store format version: the one place that decides whether this build can read a store.

Design/ledger.md §3.7, WBS 1.5, RE-5. The version lives in the genesis payload ``{"format": N}`` and,
for SQLite, in ``meta.format``. A newer build reads an older store; an older build refuses a newer one,
naming it (``store_format_unsupported``, exit 4); nothing is rewritten silently (PRD 16 §2).

A separate module, not more of ``envelope.py``: ``envelope`` stays the pure record and hash rule, and
``chain`` and both sinks import this one without a cycle. The constants stay in ``envelope``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.envelope import GENESIS_TYPE, SUPPORTED_FORMATS


def is_supported(version: object) -> bool:
    """True for an integer (never a bool) this build reads."""
    return isinstance(version, int) and not isinstance(version, bool) and version in SUPPORTED_FORMATS


def unsupported_text(version: object) -> str:
    """The sentence naming a refused version; ``chain`` puts it in its break detail."""
    return f"store format {version} is not supported (this build reads {sorted(SUPPORTED_FORMATS)})"


def require_supported(version: object) -> None:
    """Raise ``store_format_unsupported`` naming ``version`` unless this build reads it."""
    if not is_supported(version):
        raise AgentgovernError(
            "store_format_unsupported",
            what=f"The ledger is {unsupported_text(version)}.",
            now="The ledger was not opened and nothing was changed.",
            next_step="Use a build that supports that format.",
        )


def genesis_format(record: Mapping[str, Any] | None) -> object | None:
    """The ``format`` of a parsed genesis record, or ``None`` when it is not one."""
    if record is None or record.get("type") != GENESIS_TYPE:
        return None
    payload = record.get("payload")
    return payload.get("format") if isinstance(payload, dict) else None


def check_first_record(record: Mapping[str, Any] | None) -> None:
    """Refuse a store whose first stored record is a genesis naming an unknown version (a sink's open)."""
    version = genesis_format(record)
    if version is not None:
        require_supported(version)
