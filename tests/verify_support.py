"""Builds a store (JSON Lines or SQLite) from a conformance vector directory, for ``agentgovern verify``.

A vector directory holds ``ledger.jsonl`` and optionally ``checkpoints/cp-*.json``, ``keys/published/*.pub``
and ``trust.toml`` (design/ledger.md §14). ``build_store`` lays the same content out the way a real store
does, on either sink, so one vector can be read through both code paths of ``verify``.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Literal

from agentgovern.record.ledger.checkpoint import parse_checkpoint
from agentgovern.record.ledger.sqlite import _SCHEMA, DB_NAME

Kind = Literal["jsonl", "sqlite"]


def build_store(root: Path, vector: Path, kind: Kind) -> Path:
    """Create ``root/store`` from ``vector`` and return it (the value for ``--home``)."""
    store = root / "store"
    ledger = store / "ledger"
    ledger.mkdir(parents=True)
    raw = (vector / "ledger.jsonl").read_bytes()
    checkpoints = (
        sorted((vector / "checkpoints").glob("cp-*.json")) if (vector / "checkpoints").is_dir() else []
    )
    if kind == "jsonl":
        (ledger / "seg-00000001.jsonl").write_bytes(raw)
        if checkpoints:
            (ledger / "checkpoints").mkdir()
            for path in checkpoints:
                shutil.copy(path, ledger / "checkpoints" / path.name)
    else:
        _fill_sqlite(ledger / DB_NAME, raw, checkpoints)
    if (vector / "keys").is_dir():
        shutil.copytree(vector / "keys", store / "keys")
    return store


def _fill_sqlite(path: Path, raw: bytes, checkpoints: list[Path]) -> None:
    """Complete lines only: SQLite holds records, never a torn tail (design §5.4)."""
    lines = raw.split(b"\n")[:-1]  # whatever follows the last newline is a torn tail, or empty
    con = sqlite3.connect(path)
    try:
        con.executescript(_SCHEMA)
        con.executemany("INSERT INTO records(seq, line) VALUES (?, ?)", list(enumerate(lines)))
        con.executemany(
            "INSERT INTO checkpoints(seq, body) VALUES (?, ?)",
            [(parse_checkpoint(p.read_bytes()).seq, p.read_bytes()) for p in checkpoints],
        )
        con.execute("INSERT INTO meta(key, value) VALUES ('format', '1')")
        con.commit()
    finally:
        con.close()
    path.chmod(0o600)
