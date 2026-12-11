"""A scripted terminal and an in-process ``ask`` client for the 6.C coverage tests (no socket, no tty)."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentgovern.approve.channels.terminal import AskClient
from agentgovern.service import socket as svc
from tests.approve.channels.rig import Rig


class Script:
    """A terminal that answers from a script and keeps everything written to it."""

    def __init__(self, keys: list[str] | None = None, lines: list[str | None] | None = None) -> None:
        self.keys = list(keys or [])
        self.lines = list(lines or [])
        self.out: list[str] = []

    def write(self, text: str) -> None:
        self.out.append(text)

    def read_key(self, prompt: str) -> str:
        self.out.append(prompt)
        return self.keys.pop(0) if self.keys else ""

    def read_line(self, prompt: str) -> str | None:
        self.out.append(prompt)
        return self.lines.pop(0) if self.lines else None

    @property
    def text(self) -> str:
        return "".join(self.out)


def client_for(rig: Rig, mutate: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> AskClient:
    """An ``AskClient`` over the rig's service; ``mutate`` may change each reply before the client sees it."""

    def send(_path: Path, frame: dict[str, Any], _timeout: float) -> dict[str, Any]:
        with svc.peer_context(os.getuid()):
            reply = rig.service.handle(frame)
        return reply if mutate is None else mutate(reply)

    return AskClient(Path("/unused"), send=send)
