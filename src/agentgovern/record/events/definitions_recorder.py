"""Recorder-state events (RE-13, design/ledger.md §7.2).

1.16 registers the types with the shape the design fixes (``kind``-less: the type is the kind).
Item 1.10 owns this file after 1.16 and tightens it additively. No event carries a secret:
``old`` and ``new`` are written after redaction.

All of them are system events (``ctx: null`` allowed, Q4).
"""

from __future__ import annotations

from typing import Any

from agentgovern.record.events.registry import EventPayload


class _StateChange(EventPayload):
    CTX_NULLABLE = True

    key: str | None = None
    old: Any = None
    new: Any = None


class RecorderInstalled(_StateChange):
    """The recorder was installed into a harness."""

    SCHEMA_ID = "agentgovern.recorder-installed.v1"


class RecorderUninstalled(_StateChange):
    """The recorder was removed from a harness."""

    SCHEMA_ID = "agentgovern.recorder-uninstalled.v1"


class ConfigChanged(_StateChange):
    """A config key changed (key, old and new value after redaction, never a secret).

    One type for RE-31 ``recorder-config-changed`` and RE-32 ``config-changed`` (Q3).
    """

    SCHEMA_ID = "agentgovern.config-changed.v1"

    config_digest: str | None = None


class PrivacyModeChanged(_StateChange):
    """The privacy mode changed."""

    SCHEMA_ID = "agentgovern.privacy-mode-changed.v1"


class RetentionChanged(_StateChange):
    """A retention setting changed."""

    SCHEMA_ID = "agentgovern.retention-changed.v1"


class ExportConfigured(_StateChange):
    """An export destination was configured or changed."""

    SCHEMA_ID = "agentgovern.export-configured.v1"


class CoverageWindowOpen(EventPayload):
    """Recording started; opens a coverage window."""

    SCHEMA_ID = "agentgovern.coverage-window-open.v1"
    CTX_NULLABLE = True

    config_digest: str | None = None


class CoverageWindowClose(EventPayload):
    """Recording stopped cleanly; closes the coverage window."""

    SCHEMA_ID = "agentgovern.coverage-window-close.v1"
    CTX_NULLABLE = True

    config_digest: str | None = None


EVENTS: tuple[type[EventPayload], ...] = (
    RecorderInstalled,
    RecorderUninstalled,
    ConfigChanged,
    PrivacyModeChanged,
    RetentionChanged,
    ExportConfigured,
    CoverageWindowOpen,
    CoverageWindowClose,
)
