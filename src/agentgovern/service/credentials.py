"""Credential service skeleton: binds credentials.sock and answers ``ping``.

It holds nothing in 0.1.0; real credential work is 0.1.1 (D-9 left 0.1.0).
"""

from __future__ import annotations

import threading

from agentgovern.service.socket import run_service


def main(stop: threading.Event | None = None) -> int:
    """Serve until SIGTERM/SIGINT (or ``stop``); the socket is removed on exit."""
    return run_service("credentials", stop)
