"""Daemon entry point (``agentgovern serve``): binds daemon.sock and serves ``ping`` in 0.1.0."""

from __future__ import annotations

import threading

from agentgovern.service.socket import run_service


def main(stop: threading.Event | None = None) -> int:
    """Serve until SIGTERM/SIGINT (or ``stop``); the socket is removed on exit."""
    return run_service("daemon", stop)
