"""Event registry (design/ledger.md §12): ``is_registered(type)``, ``resolve(type)``.

Only the cheap registry module is imported here; the ``definitions_*`` modules load on first use.
"""

from agentgovern.record.events.registry import (
    Entry,
    EventPayload,
    EventValidationError,
    Registry,
    SchemaPolicyError,
    default_registry,
    is_registered,
    resolve,
    valid_type,
)

__all__ = [
    "Entry",
    "EventPayload",
    "EventValidationError",
    "Registry",
    "SchemaPolicyError",
    "default_registry",
    "is_registered",
    "resolve",
    "valid_type",
]
