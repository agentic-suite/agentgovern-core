"""The sink contract, capability flags and an in-memory sink (design/ledger.md §4).

A sink stores canonical lines and serves them back in order. It never hashes or verifies; ``chain``
does that for every sink, so one set of vectors covers all of them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from agentgovern.errors import AgentgovernError


@dataclass(frozen=True)
class Capabilities:
    """What a sink declares it can guarantee (RE-3)."""

    single_writer: bool  # cannot be written safely by two writers; the writer lock is mandatory
    atomic_issue: bool  # an append and a participant change can commit all-or-nothing
    cluster_safe: bool  # safe with writers on more than one host


@dataclass(frozen=True)
class Requirements:
    """What a configuration needs from its sink (design §4.2)."""

    atomic_issue: bool = False
    cluster_safe: bool = False


@dataclass(frozen=True)
class Tip:
    """``(seq, hash)`` of the last complete record."""

    seq: int
    hash: str


@dataclass(frozen=True)
class RecoveryReport:
    """Result of ``Sink.recover``: bytes of an incomplete final line removed, and where they were saved."""

    torn_bytes: int = 0
    saved_to: Path | None = None


@dataclass(frozen=True)
class Fingerprint:
    """Cheap stat-like summary for the tripwire (§8.4): changes whenever the stored bytes change."""

    records: int
    size: int


@runtime_checkable
class Sink(Protocol):
    """Where canonical lines live. Lines are ``canonical_bytes`` plus an optional trailing newline."""

    capabilities: Capabilities

    def open(self, ledger_dir: Path) -> None: ...
    def tip(self) -> Tip | None: ...
    def recover(self) -> RecoveryReport: ...
    def append(self, lines: Sequence[bytes], *, sync: bool) -> None: ...
    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Iterator[bytes]: ...
    def replace_line(self, seq: int, line: bytes) -> None: ...
    def fingerprint(self) -> Fingerprint: ...
    def close(self) -> None: ...


def check_requirements(name: str, declared: Capabilities, required: Requirements) -> None:
    """Refuse a sink that falls short of what the configuration needs (``ledger_unsupported``, exit 4)."""
    short = [
        flag
        for flag in ("atomic_issue", "cluster_safe")
        if getattr(required, flag) and not getattr(declared, flag)
    ]
    if not declared.single_writer:  # the lock is mandatory for every built sink; a sink must say so
        short.append("single_writer")
    if short:
        raise AgentgovernError(
            "ledger_unsupported",
            what=f"The {name!r} sink does not provide: {', '.join(short)}.",
            now="The ledger did not start.",
            next_step="Choose a sink that declares these capabilities, or change the configuration.",
        )


class MemorySink:
    """A sink that keeps lines in a list. For tests and for the writer (1.2) before the file sinks (1.3).

    Record ``n`` is the line at index ``n``: the ledger starts at ``seq 0`` and is contiguous.
    """

    capabilities = Capabilities(single_writer=True, atomic_issue=True, cluster_safe=False)

    def __init__(self) -> None:
        self.lines: list[bytes] = []
        self.is_open = False

    def open(self, ledger_dir: Path) -> None:
        self.is_open = True

    def tip(self) -> Tip | None:
        if not self.lines:
            return None
        last = json.loads(self.lines[-1])
        return Tip(seq=last["seq"], hash=last["hash"])

    def recover(self) -> RecoveryReport:
        return RecoveryReport()

    def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
        self.lines.extend(lines)

    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Iterator[bytes]:
        stop = len(self.lines) if last_seq is None else last_seq + 1
        yield from self.lines[first_seq:stop]

    def replace_line(self, seq: int, line: bytes) -> None:
        if not 0 <= seq < len(self.lines):
            raise IndexError(f"no record at seq {seq}")
        self.lines[seq] = line

    def fingerprint(self) -> Fingerprint:
        return Fingerprint(records=len(self.lines), size=sum(len(line) for line in self.lines))

    def close(self) -> None:
        self.is_open = False


#: Sinks by config name (``[ledger] sink``). 1.3 registers ``jsonl`` and ``sqlite`` here.
SinkFactory = Callable[[], Sink]
_SINKS: dict[str, SinkFactory] = {"memory": MemorySink}

#: Declared in the design but not built in 0.1.0.
_DECLARED_NOT_BUILT = frozenset({"postgres"})


def register_sink(name: str, factory: SinkFactory) -> None:
    """Register a sink factory under its config name."""
    _SINKS[name] = factory


def get_sink(name: str) -> Sink:
    """A new sink by config name; an unknown or unbuilt name is ``ledger_unsupported``."""
    from agentgovern.record.ledger import jsonl, sqlite  # noqa: F401, PLC0415 - registers the built sinks

    factory = _SINKS.get(name)
    if factory is None:
        built = "not built in 0.1.0" if name in _DECLARED_NOT_BUILT else "unknown"
        raise AgentgovernError(
            "ledger_unsupported",
            what=f"The {name!r} sink is {built}.",
            now="The ledger did not start.",
            next_step="Set [ledger] sink to a built sink such as jsonl.",
        )
    return factory()
