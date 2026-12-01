"""Per-run supervisor: owns the child's process group and answers ``ping`` on sup-<run_id>.sock.

It has no dependency on the daemon, so killing the daemon leaves it running. Stop work is 0.1.1.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
from collections.abc import Sequence

from agentgovern.service.socket import Server, install_stop_signals, socket_path, supervisor_socket_name


def main(run_id: str, argv: Sequence[str], stop: threading.Event | None = None) -> int:
    """Run ``argv`` (never via a shell) in its own session and return its exit status.

    A negative status (killed by signal N) is reported as 128+N. SIGTERM/SIGINT to the supervisor
    is forwarded to the child's process group.
    """
    path = socket_path(supervisor_socket_name(run_id))
    server = Server(path)
    server.start()
    event = stop if stop is not None else threading.Event()
    done = threading.Event()
    thread = threading.Thread(target=server.serve_forever, args=(done,), daemon=True)
    restore = install_stop_signals(event)
    try:
        child = subprocess.Popen(list(argv), start_new_session=True)
        thread.start()
        while True:
            try:
                code = child.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if event.is_set():
                    event.clear()
                    with contextlib.suppress(ProcessLookupError):  # child already exited
                        os.killpg(child.pid, signal.SIGTERM)
    finally:
        restore()
        done.set()
        if thread.is_alive():
            thread.join()
        server.close()
    return code if code >= 0 else 128 - code
