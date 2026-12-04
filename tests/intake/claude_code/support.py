"""Shared test support for the Claude Code hook client tests."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentgovern.service import socket as svc


class Daemon:
    """A fake daemon: records the frames it gets and answers with ``reply``."""

    def __init__(self, env: dict[str, str]) -> None:
        self.frames: list[dict[str, Any]] = []
        self.reply: Callable[[dict[str, Any]], dict[str, Any]] = lambda f: {
            "v": 1,
            "id": f["id"],
            "ok": True,
            "payload": {"ack": True, "seq": 1},
        }
        self.delay = 0.0
        self.server = svc.Server(svc.socket_path("daemon", env), self._handle)
        self.server.start()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.server.serve_forever, args=(self._stop,), daemon=True)
        self._thread.start()

    def _handle(self, raw: bytes) -> dict[str, Any]:
        frame = json.loads(raw)
        self.frames.append(frame)
        if self.delay:
            threading.Event().wait(self.delay)
        return self.reply(frame)

    @property
    def inputs(self) -> list[dict[str, Any]]:
        """Frames that carry a hook input."""
        return [f for f in self.frames if "hook_error" not in f["payload"]]

    @property
    def errors(self) -> list[dict[str, Any]]:
        """The ``hook_error`` bodies the daemon was handed directly."""
        return [f["payload"]["hook_error"] for f in self.frames if "hook_error" in f["payload"]]

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self.server.close()


def _all(store: Path) -> list[dict[str, Any]]:
    d = store / "spool" / "hook"
    return [json.loads(p.read_bytes()) for p in sorted(d.glob("*.frame"))] if d.is_dir() else []


def spooled(store: Path) -> list[dict[str, Any]]:
    """The spooled hook frames that carry a hook input (not the ``hook-error`` frames)."""
    return [f for f in _all(store) if "hook_error" not in f["payload"]]


def hook_errors(store: Path) -> list[dict[str, Any]]:
    """The ``hook_error`` bodies of every spooled ``hook-error`` frame."""
    return [f["payload"]["hook_error"] for f in _all(store) if "hook_error" in f["payload"]]
