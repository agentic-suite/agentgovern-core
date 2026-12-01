"""Recorder-state records: once per real change, rapid repeats coalesce (WBS 1.10, RE-13, design §7.2).

``StateRecorder.emit(kind, key, old, new)`` is the emit helper the design names. Three rules:

* **Real change only.** The last recorded state of each ``(kind, key)`` is read from the ledger
  itself on first use (one scan, then kept in memory), so a restart does not repeat a record and no
  second state file can disagree with the chain. A change whose ``new`` equals the last recorded
  ``new`` is not recorded; equality is of the canonical form, so ``1`` and ``True`` differ. With no
  prior record, the caller's ``old`` is the baseline.
* **Coalescing.** Changes to the same ``(kind, key)`` inside ``COALESCE_WINDOW_SECONDS`` (1 s,
  measured from the first change, on the injected clock's monotonic reading, within one process)
  become one record with the first ``old`` and the last ``new``. A burst that ends where it began
  records nothing. The record is written when the window has elapsed, on the next ``emit`` or
  ``flush``, or on ``close``. A change stays pending until its append succeeds.
* **Nothing lost at close.** Use ``with StateRecorder(ledger) as rec:`` or call ``close``. Changes
  emitted through :func:`emit_state_change` are also written by ``ledger.close()``. A record's ``ts``
  is the time it was written: the event schemas have no field for the time of the change.
* **No secrets.** ``old`` and ``new`` pass through the redactor under the key's name before they are
  compared or written. When ``new`` is masked, the record carries ``value_mac``, an HMAC of the raw
  value under the store-local key (:func:`~agentgovern.record.ledger.dedup.local_key`), which is what
  tells two secrets apart across restarts. It is not a plain digest, so it cannot be guessed from the
  ledger (design §3.3). A caller's ``config_digest`` is stored for every kind and, when both sides
  have one, decides.

Coverage windows (``open_window`` and ``close_window``) are not coalesced: open and close bracket
real periods (PRD 22 §2), so each is written at once, but a repeat of the current state is not. A
window left open by a writer that stopped uncleanly (a ``recording-gap`` follows it, or the lock was
stale) counts as closed, so a restart opens a new one.

The design puts the helper on the writer (``ledger.emit_state_change``); ``writer.py`` belongs to
another item here, so :func:`emit_state_change` takes the ledger as its first argument and keeps one
recorder per ledger.
"""

from __future__ import annotations

import json
import weakref
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from agentgovern.canonical import canonical_bytes
from agentgovern.clock import Clock, SystemClock
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.dedup import keyed_digest, local_key
from agentgovern.record.ledger.envelope import GAP_TYPE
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
_WINDOW = "window"

_Slot = tuple[str, str | None]
#: Ledgers on which this process has opened a window: a stale lock says nothing about those.
_OPENED_HERE: weakref.WeakSet[Ledger] = weakref.WeakSet()


@dataclass(frozen=True)
class _State:
    """What one side of a change is compared by."""

    value: Any  # redacted
    masked: bool = False
    config_digest: str | None = None  # the caller's
    mac: str | None = None  # of the raw value, when masked

    def same_as(self, new: _State) -> bool:
        """Is ``new`` no change from this state?"""
        if canonical_bytes(self.value) != canonical_bytes(new.value):  # type-aware: 1 is not True
            return False
        if not new.masked:
            return True
        if self.config_digest and new.config_digest:
            return self.config_digest == new.config_digest
        if self.mac and new.mac:
            return self.mac == new.mac
        return new.config_digest is None


def type_of(kind: str) -> str:
    """The registered event type for a state kind."""
    return f"{_PREFIX}{kind}{_SUFFIX}"


@dataclass
class _Pending:
    kind: str
    key: str | None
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

    # ------------------------------------------------------------------ closing

    def close(self) -> None:
        """Write every pending change. The ledger stays open: close the recorder first."""
        self.flush(force=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    @property
    def pending(self) -> bool:
        """Is any change not yet written?"""
        return bool(self._pending)

    # ------------------------------------------------------------------ last recorded state

    def _known(self) -> dict[_Slot, _State]:
        """Last recorded state per ``(kind, key)``, read from the ledger once."""
        if self._last is not None:
            return self._last
        last: dict[_Slot, _State] = {}
        window: str | None = None
        by_type = {type_of(k): k for k in (*CHANGE_KINDS, *WINDOW_KINDS)}
        for line in self._ledger.sink.read():
            rec = json.loads(line)
            if rec.get("type") == GAP_TYPE:  # an unclean stop: any open window ended there
                window = None
                continue
            kind = by_type.get(rec.get("type"))
            payload = rec.get("payload")
            if kind is None or payload is None:  # another type, or tombstoned
                continue
            if kind in WINDOW_KINDS:
                window = "open" if kind.endswith("open") else "closed"
                continue
            last[(kind, payload.get("key"))] = _State(
                payload.get("new"),
                config_digest=payload.get("config_digest"),
                mac=payload.get("value_mac"),
            )
        if window == "open" and self._ledger.stale_lock and self._ledger not in _OPENED_HERE:
            window = None  # stale lock inside the gap threshold: no gap record, same unclean stop
        if window is not None:
            last[(_WINDOW, None)] = _State(window)
        self._last = last
        return last

    # ------------------------------------------------------------------ changes

    def _state(self, name: str, value: Any, config_digest: str | None = None) -> _State:  # noqa: ANN401
        redacted = self._redactor.value({name: value})
        if not redacted.receipts:
            return _State(redacted.value[name], config_digest=config_digest)
        mac = keyed_digest(local_key(self._ledger)[0], value)
        return _State(redacted.value[name], True, config_digest, mac)

    def emit(
        self,
        kind: str,
        key: str | None,
        old: Any,  # noqa: ANN401 - any JSON-like value
        new: Any,  # noqa: ANN401
        *,
        config_digest: str | None = None,
    ) -> None:
        """Record ``old`` -> ``new`` for ``(kind, key)`` unless it is no change; coalesce rapid repeats.

        A value the ledger cannot hold (a float, a non-JSON object) is refused here with
        ``event_invalid``. If writing an earlier change fails, this one is still kept and the failure
        is raised.
        """
        if kind not in CHANGE_KINDS:
            raise ValueError(f"{kind!r} is not a recorder-state change kind; use one of {CHANGE_KINDS}")
        try:
            canonical_bytes([key, old, new, config_digest])
        except (TypeError, ValueError) as exc:
            raise AgentgovernError(
                "event_invalid",
                what=f"The {kind} change cannot be recorded: {str(exc)[:300]}",
                now="Nothing was written.",
                next_step="Pass JSON values only; write a number with a fraction as text or Decimal.",
            ) from exc
        failure: AgentgovernError | None = None
        try:
            self.flush()
        except AgentgovernError as exc:
            failure = exc
        self._hold(kind, key, old, new, config_digest)
        if failure is not None:
            raise failure

    def _hold(
        self,
        kind: str,
        key: str | None,
        old: Any,  # noqa: ANN401
        new: Any,  # noqa: ANN401
        config_digest: str | None,
    ) -> None:
        slot = (kind, key)
        name = key or ""
        state = self._state(name, new, config_digest)
        pending = self._pending.get(slot)
        if pending is not None:
            pending.state = state
            if pending.origin.same_as(state):
                del self._pending[slot]  # the burst ended where it began
            return
        known = self._known().get(slot)
        baseline = known if known is not None else self._state(name, old)
        if not baseline.same_as(state):
            self._pending[slot] = _Pending(kind, key, state, baseline, self._clock.monotonic_ns())

    def flush(self, *, force: bool = False) -> None:
        """Write every pending change whose window has elapsed (all of them with ``force``).

        A change leaves the queue only once it is appended. The first failure is raised after every
        due change has been tried.
        """
        now = self._clock.monotonic_ns()
        failure: AgentgovernError | None = None
        for slot, p in list(self._pending.items()):
            if force or now - p.started_ns >= self._window_ns:
                try:
                    self._write(p)
                except AgentgovernError as exc:
                    failure = failure or exc
                    continue
                del self._pending[slot]
                self._known()[slot] = p.state
        if failure is not None:
            raise failure

    def _write(self, p: _Pending) -> None:
        payload: dict[str, Any] = {"key": p.key, "old": p.origin.value, "new": p.state.value}
        if p.kind == "config-changed" or p.state.config_digest is not None:
            payload["config_digest"] = p.state.config_digest
        if p.state.mac is not None and local_key(self._ledger)[1]:
            payload["value_mac"] = p.state.mac
        self._ledger.append(type_of(p.kind), payload)

    # ------------------------------------------------------------------ coverage windows

    def open_window(self, *, config_digest: str | None = None) -> bool:
        """Write ``coverage-window-open`` unless a window is already open. True when written."""
        return self._window("open", config_digest)

    def close_window(self, *, config_digest: str | None = None) -> bool:
        """Write ``coverage-window-close`` unless no window is open. True when written."""
        return self._window("closed", config_digest)

    def _window(self, state: str, config_digest: str | None) -> bool:
        known = self._known()
        if known.get((_WINDOW, None), _State("closed")).value == state:
            return False
        kind = "coverage-window-open" if state == "open" else "coverage-window-close"
        self._ledger.append(type_of(kind), {"config_digest": config_digest})
        known[(_WINDOW, None)] = _State(state)
        if state == "open":
            _OPENED_HERE.add(self._ledger)
        return True


_RECORDERS: weakref.WeakKeyDictionary[Ledger, StateRecorder] = weakref.WeakKeyDictionary()


def _recorder(ledger: Ledger, clock: Clock | None) -> StateRecorder:
    rec = _RECORDERS.get(ledger)
    if rec is None:
        rec = _RECORDERS[ledger] = StateRecorder(ledger, clock)
        _flush_on_close(ledger, rec)
    return rec


def _flush_on_close(ledger: Ledger, rec: StateRecorder) -> None:
    """Make ``ledger.close()`` (and leaving its ``with`` block) write ``rec``'s pending changes first."""
    close = ledger.close

    def flush_then_close() -> None:
        ledger.close = close  # type: ignore[method-assign]  # once: a second close is the plain one
        try:
            if rec.pending:
                rec.flush(force=True)
        finally:
            close()

    ledger.close = flush_then_close  # type: ignore[method-assign]  # until the writer has a close hook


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
    """Write pending coalesced changes now; ``ledger.close()`` writes whatever is left."""
    _recorder(ledger, None).flush(force=force)
