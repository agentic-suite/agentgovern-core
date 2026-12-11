"""Decide events (0.1.0-M3, design/decide.md §20, Q15).

Registered up front so that parallel M3 work does not collide on this file or on ``schemas/``. M4 adds
``policy-verified`` and ``policy-refused`` the same way (4.11). All are system events (``ctx`` may be
null, like the recorder events): a policy load is not about one run.

* ``policy-loaded``: a policy load succeeded; carries the ``PolicyRef``, the file digests and the pins
  a re-run must match (DE-4, Q14).
* ``policy-load-failed``: a load failed; every call is denied ``policy_unavailable`` until a good load.
  Error messages pass the redactor before they are written.
* ``policy-changed``: a load succeeded with a hash different from the last one (DE-12). Until signed
  policy (0.1.0-M4) every change is ``reviewed: false``, ``review: "unsigned"``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictBool, StrictInt

from agentgovern._model import Model
from agentgovern.decision import PolicyRef
from agentgovern.record.events.registry import EventPayload

#: Where the policy root came from (design/decide.md §9.1): ``AGENTGOVERN_POLICY_PATH`` or the store.
RootKind = Literal["env", "store"]


class FileDigest(Model):
    """One policy file as read: its path relative to the policy root and the digest of its bytes."""

    path: str
    sha256: str


class Pins(Model):
    """What a re-run must match to give the same decisions (DE-4, design/decide.md §10.2)."""

    agentgovern: str
    cedarpy: str
    cedar: str
    vocabulary: str
    config: str


class LoadError(Model):
    """One reason a load failed. ``file``, ``line`` and ``column`` are null when nothing names a place."""

    code: str
    file: str | None = None
    line: StrictInt | None = Field(default=None, ge=1)
    column: StrictInt | None = Field(default=None, ge=1)
    message: str


class PolicyVersion(Model):
    """A policy's owner-set version and its hash."""

    version: str
    hash: str


class PolicyLoaded(EventPayload):
    """A policy load succeeded: what was loaded, from where, and the pins."""

    SCHEMA_ID = "agentgovern.policy-loaded.v1"
    CTX_NULLABLE = True

    policy: PolicyRef
    source: Literal["files", "preset"]
    root_kind: RootKind
    files: list[FileDigest]
    schema_: str = Field(alias="schema")
    schema_digest: str
    pins: Pins
    shadow_requested: StrictBool


class PolicyLoadFailed(EventPayload):
    """A policy load failed, so every call is denied ``policy_unavailable`` until a good load."""

    SCHEMA_ID = "agentgovern.policy-load-failed.v1"
    CTX_NULLABLE = True

    root_kind: RootKind
    hash: str
    files: list[FileDigest]
    errors: list[LoadError]


class PolicyChanged(EventPayload):
    """A load succeeded with a different hash from the last one (DE-12); unreviewed until signing (M4)."""

    SCHEMA_ID = "agentgovern.policy-changed.v1"
    CTX_NULLABLE = True

    from_: PolicyVersion = Field(alias="from")
    to: PolicyVersion
    reviewed: StrictBool
    review: str


class Signer(Model):
    """One accepted reviewer signature: the trust entry's ``signer`` name and the key that signed."""

    signer: str
    key_id: str


class PolicyVerified(EventPayload):
    """A signed load: who signed the policy content and under which label (0.1.0-M4, 4.11, D-74)."""

    SCHEMA_ID = "agentgovern.policy-verified.v1"
    CTX_NULLABLE = True

    policy: PolicyVersion
    content: str
    label: Literal["signed", "single-signer"]
    required_signers: StrictInt = Field(ge=1)
    signers: list[Signer]


class PolicyRefused(EventPayload):
    """A signature failure: the attempted policy was refused and the last good one stays (0.1.0-M4, 4.11)."""

    SCHEMA_ID = "agentgovern.policy-refused.v1"
    CTX_NULLABLE = True

    root_kind: RootKind
    attempted: PolicyVersion
    in_force: PolicyVersion | None
    required_signers: StrictInt = Field(ge=1)
    errors: list[LoadError]


EVENTS: tuple[type[EventPayload], ...] = (
    PolicyLoaded,
    PolicyLoadFailed,
    PolicyChanged,
    PolicyVerified,
    PolicyRefused,
)
