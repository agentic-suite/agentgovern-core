"""A store, the ``ask`` service and a socket server for the terminal tests (6.17).

``FakeAnswers`` stands in for the answer pipeline (``approve/answer.py``, built elsewhere): it takes the three
things the real entry point takes, checks the claim, and moves the request with the store's own
compare-and-set.
Its calls are kept so a test can say whether the pipeline was reached.
"""

from __future__ import annotations

import functools
import os
import shutil
import tempfile
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentgovern.approve.channels.base import Authenticated
from agentgovern.approve.contract import ApprovalRecord, Resolution, ResolutionStatus, resolution_for
from agentgovern.approve.store import ApprovalStore
from agentgovern.errors import AgentgovernError
from agentgovern.intake.ask import AskService
from agentgovern.service import socket as svc
from tests.approve.store.support import Env, make_request, open_env, vouched_class


class FakeAnswers:
    def __init__(self, store: ApprovalStore) -> None:
        self.store = store
        self.calls: list[tuple[dict[str, Any], str, Authenticated]] = []

    def __call__(self, answer: Mapping[str, Any], claim: str, principal: Authenticated, /) -> Resolution:
        self.calls.append((dict(answer), claim, principal))
        claim_id, _, secret = claim.partition(".")
        found = self.store.check_claim(claim_id, bytes.fromhex(secret))
        if not found.ok:
            raise AgentgovernError("claim_invalid", what="The claim is bad", now="Nothing", next_step="Retry")
        record = self.store.read(str(answer["request_id"]))
        assert record is not None
        status: ResolutionStatus = "approved" if answer["value"] == "approve" else "denied"
        stamp = self.store.expiry_now().isoformat()
        resolution = resolution_for(
            status,
            request_id=record.request_id,
            action_identity=record.action_identity,
            decided_at=stamp,
            answered_by=principal.principal,
        )
        self.store.consume_claim(claim_id, bytes.fromhex(secret))
        won = self.store.cas_status(
            record.request_id, "pending", status, resolution=resolution, decided_at=stamp
        )
        assert won
        return resolution


@dataclass
class Rig:
    env: Env
    answers: FakeAnswers
    service: AskService

    @property
    def store(self) -> ApprovalStore:
        return self.env.store

    def raise_request(self, identity: str = "a", **over: Any) -> ApprovalRecord:
        request = make_request(identity, **over)
        trust = vouched_class(request) if "class" in over else None  # a class the stage chose, not a producer
        return self.store.create(request, trust=trust).record

    def frame(self, op: str, **fields: Any) -> dict[str, Any]:
        return {"v": 1, "id": "t1", "phase": "ask", "payload": {"op": op, **fields}}

    def call(self, op: str, *, uid: int | None = None, **fields: Any) -> dict[str, Any]:
        """One op, as the server calls it for a peer of ``uid`` (the owner by default)."""
        with svc.peer_context(os.getuid() if uid is None else uid):
            return self.service.handle(self.frame(op, **fields))


@contextmanager
def make_rig(tmp_path: Path, **service: Any) -> Iterator[Rig]:
    env = open_env(tmp_path)
    answers = FakeAnswers(env.store)
    try:
        yield Rig(env, answers, AskService(env.store, accept=answers, **service))
    finally:
        env.close()


@contextmanager
def serve(rig: Rig, *, peer_uid_fn: Any = None, uid: int | None = None) -> Iterator[Path]:
    """The rig's ``ask`` service on a real socket in a short runtime directory (AF_UNIX paths are short)."""
    runtime = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    old = os.environ.get("XDG_RUNTIME_DIR")
    os.environ["XDG_RUNTIME_DIR"] = str(runtime)
    handler = functools.partial(svc.handle_request, phases={"ask": rig.service.handle})
    kwargs: dict[str, Any] = {} if peer_uid_fn is None else {"peer_uid_fn": peer_uid_fn, "uid": uid}
    server = svc.Server(svc.socket_path("daemon"), handler, **kwargs)
    server.start()
    stop = threading.Event()
    thread = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
    thread.start()
    try:
        yield runtime
    finally:
        stop.set()
        thread.join(timeout=5)
        server.close()
        if old is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = old
        shutil.rmtree(runtime, ignore_errors=True)
