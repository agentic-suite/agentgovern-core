"""Recorder-state records: once per real change, rapid repeats coalesce (WBS 1.10, RE-13, design §7.2).

``StateRecorder.emit(kind, key, old, new)`` is the emit helper the design names. Three rules:

* **Real change only.** The last recorded state of each ``(kind, key)`` is read from the ledger
  itself on first use (one scan, then kept in memory), so a restart does not repeat a record and no
  second state file can disagree with the chain. A change whose ``new`` equals the last recorded
  ``new`` is not recorded. With no prior record, the caller's ``old`` is the baseline.
* **Coalescing.** Changes to the same ``(kind, key)`` inside ``COALESCE_WINDOW_SECONDS`` (1 s,
  measured from the first change, on the injected clock's monotonic reading, within one process)
  become one record with the first ``old`` and the last ``new``. A burst that ends where it began
  records nothing. The record is written when the window has elapsed, on the next ``emit`` or
  ``flush``, or on ``flush(force=True)``, which the owner calls before closing the ledger.
* **No secrets.** ``old`` and ``new`` pass through the redactor under the key's name before they are
  compared or written. When the value is masked, ``config_digest`` is what tells two secrets apart.

Coverage windows (``open_window`` and ``close_window``) are not coalesced: open and close bracket
real periods (PRD 22 §2), so each is written at once, but a repeat of the current state is not.

The design puts the helper on the writer (``ledger.emit_state_change``); ``writer.py`` belongs to
another item here, so :func:`emit_state_change` takes the ledger as its first argument and keeps one
recorder per ledger.
"""

from __future__ import annotations

import json
import weakref
from dataclasses import dataclass
from typing import Any

from agentgovern.canonical import sorted_json
from agentgovern.clock import Clock, SystemClock
from agentgovern.record.ledger.writer import Ledger
from agentgovern.redact import DEFAULT, Redactor

COALESCE_WINDOW_SECONDS = 1.0

_PREFIX = "agentgovern."
_SUFFIX = ".v1"
#: kinds that carry ``key``, ``old`` and ``new``; the coverage-window pair is separate.
CHANGE_KINDS = (
    "recorder-installed",
    "recorder-uninstalled",
    "config-changed",
    "privacy-mode-changed",
    "retention-changed",
    "export-configured",
)
WINDOW_KINDS = ("coverage-window-open", "coverage-window-close")

_NS_PER_S = 1_000_000_000
_MASKED = "[redacted]"
_WINDOW = "window"

_Slot = tuple[str, str | None]
_State = tuple[Any, str | None]  # (redacted value, digest when the value is masked)


def type_of(kind: str) -> str:
    """The registered event type for a state kind."""
    return f"{_PREFIX}{kind}{_SUFFIX}"


@dataclass
class _Pending:
    kind: str
    key: str | None
    old: Any
    new: Any
    digest: str | None
    state: _State
    origin: _State
    started_ns: int


class StateRecorder:
    """Writes recorder-state events to one ledger, once per real change."""

    def __init__(
        self,
        ledger: Ledger,
        clock: Clock | None = None,
        *,
        window_seconds: float = COALESCE_WINDOW_SECONDS,
        redactor: Redactor = DEFAULT,
    ) -> None:
        self._ledger = ledger
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._window_ns = int(window_seconds * _NS_PER_S)
        self._redactor = redactor
        self._last: dict[_Slot, _State] | None = None
        self._pending: dict[_Slot, _Pending] = {}

    # ------------------------------------------------------------------ last recorded state

    def _known(self) -> dict[_Slot, _State]:
        """Last recorded state per ``(kind, key)``, read from the ledger once."""
        if self._last is not None:
            return self._last
        last: dict[_Slot, _State] = {}
        by_type = {type_of(k): k for k in (*CHANGE_KINDS, *WINDOW_KINDS)}
        for line in self._ledger.sink.read():
            rec = json.loads(line)
            kind = by_type.get(rec.get("type"))
            payload = rec.get("payload")
            if kind is None or payload is None:  # another type, or tombstoned
                continue
            if kind in WINDOW_KINDS:
                last[(_WINDOW, None)] = ("open" if kind.endswith("open") else "closed", None)
                continue
            new = payload.get("new")
            masked = _MASKED in sorted_json(new)
            last[(kind, payload.get("key"))] = (new, payload.get("config_digest") if masked else None)
        self._last = last
        return last

    # ------------------------------------------------------------------ changes

    def emit(
        self,
        kind: str,
        key: str | None,
        old: Any,  # noqa: ANN401 - any JSON-like value
        new: Any,  # noqa: ANN401
        *,
        config_digest: str | None = None,
    ) -> None:
        """Record ``old`` -> ``new`` for ``(kind, key)`` unless it is no change; coalesce rapid repeats."""
        if kind not in CHANGE_KINDS:
            raise ValueError(f"{kind!r} is not a recorder-state change kind; use one of {CHANGE_KINDS}")
        self.flush()
        slot = (kind, key)
        name = key or ""
        r_new = self._redactor.value({name: new})
        new_v = r_new.value[name]
        state: _State = (new_v, config_digest if r_new.receipts else None)
        pending = self._pending.get(slot)
        if pending is not None:
            pending.new, pending.digest, pending.state = new_v, config_digest, state
            if state == pending.origin:
                del self._pending[slot]  # the burst ended where it began
            return
        known = self._known().get(slot)
        baseline: _State = (
            known if known is not None else (self._redactor.value({name: old}).value[name], None)
        )
        if state == baseline:
            return
        self._pending[slot] = _Pending(
            kind, key, baseline[0], new_v, config_digest, state, baseline, self._clock.monotonic_ns()
        )

    def flush(self, *, force: bool = False) -> None:
        """Write every pending change whose window has elapsed (all of them with ``force``)."""
        now = self._clock.monotonic_ns()
        for slot, p in list(self._pending.items()):
            if force or now - p.started_ns >= self._window_ns:
                del self._pending[slot]
                payload: dict[str, Any] = {"key": p.key, "old": p.old, "new": p.new}
                if p.kind == "config-changed":
                    payload["config_digest"] = p.digest
                self._ledger.append(type_of(p.kind), payload)
                self._known()[slot] = p.state

    # ------------------------------------------------------------------ coverage windows

    def open_window(self, *, config_digest: str | None = None) -> bool:
        """Write ``coverage-window-open`` unless a window is already open. True when written."""
        return self._window("open", config_digest)

    def close_window(self, *, config_digest: str | None = None) -> bool:
        """Write ``coverage-window-close`` unless no window is open. True when written."""
        return self._window("closed", config_digest)

    def _window(self, state: str, config_digest: str | None) -> bool:
        known = self._known()
        if known.get((_WINDOW, None), ("closed", None))[0] == state:
            return False
        kind = "coverage-window-open" if state == "open" else "coverage-window-close"
        self._ledger.append(type_of(kind), {"config_digest": config_digest})
        known[(_WINDOW, None)] = (state, None)
        return True


_RECORDERS: weakref.WeakKeyDictionary[Ledger, StateRecorder] = weakref.WeakKeyDictionary()


def _recorder(ledger: Ledger, clock: Clock | None) -> StateRecorder:
    rec = _RECORDERS.get(ledger)
    if rec is None:
        rec = _RECORDERS[ledger] = StateRecorder(ledger, clock)
    return rec


def emit_state_change(  # noqa: PLR0913 - the design's (kind, key, old, new) plus ledger, digest, clock
    ledger: Ledger,
    kind: str,
    key: str | None,
    old: Any,  # noqa: ANN401 - any JSON-like value
    new: Any,  # noqa: ANN401
    *,
    config_digest: str | None = None,
    clock: Clock | None = None,
) -> None:
    """Emit a recorder-state change on ``ledger``'s shared :class:`StateRecorder` (``clock`` on first use)."""
    _recorder(ledger, clock).emit(kind, key, old, new, config_digest=config_digest)


def flush_state_changes(ledger: Ledger, *, force: bool = False) -> None:
    """Write pending coalesced changes; call with ``force=True`` before closing the ledger."""
    _recorder(ledger, None).flush(force=force)
