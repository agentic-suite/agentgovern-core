"""AP-2, §9.1: a producer's ``action_identity`` that differs from the computed one is ``request_invalid``.

The one path that takes a producer's own ``approval-request/1.0`` document is ``ApprovalIntake.submit``, which
the socket ``create`` op calls. It computes the identity from the document (the tool, the server, the action,
the digest of the producer's *unredacted* arguments, the run and the session) and compares.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.contract import RequestRejected, validate_request
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.approve.lifecycle import action_identity, request_action
from agentgovern.intake.ask import AskService
from agentgovern.service import socket as svc
from tests.approve.intake_support import make_intake
from tests.approve.store.support import Env, open_env
from tests.approve.support import good_request
from tests.canary import CANARIES

pytestmark = pytest.mark.req("AP-2")


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


@pytest.fixture
def stage(env: Env) -> ApprovalIntake:
    return make_intake(env)


def document(**over: Any) -> dict[str, Any]:
    """A producer's document whose identity is the one the stage computes from it."""
    body = good_request(**over)
    request = validate_request(body).request
    body["action_identity"] = action_identity(request_action(request, body["arguments"]))
    return body


def test_a_document_with_the_computed_identity_is_accepted(env: Env, stage: ApprovalIntake) -> None:
    body = document()
    record = stage.submit(body)
    assert record.action_identity == body["action_identity"]
    assert [r.request_id for r in env.store.list_pending()] == [record.request_id]


def test_a_document_with_another_identity_is_request_invalid_and_stores_nothing(
    env: Env, stage: ApprovalIntake
) -> None:
    with pytest.raises(RequestRejected) as err:
        stage.submit(good_request())  # the fixture's identity is not the computed one
    assert err.value.reason == "request_invalid"
    assert err.value.field == "action_identity"
    assert env.store.list_pending() == []


def test_the_identity_binds_the_arguments(env: Env, stage: ApprovalIntake) -> None:
    body = document()
    body["arguments"] = {"sql": "drop table other"}  # the identity was computed for other arguments
    with pytest.raises(RequestRejected) as err:
        stage.submit(body)
    assert err.value.field == "action_identity"


def test_the_identity_binds_the_unredacted_arguments(env: Env, stage: ApprovalIntake) -> None:
    secret = CANARIES[0]
    body = document(arguments={"note": secret.text})
    record = stage.submit(body)  # computed from what the producer sent, not from the redacted copy
    assert secret.marker not in str(record.arguments)
    redacted = dict(body, arguments=dict(record.arguments))
    with pytest.raises(RequestRejected):  # the redacted copy is a different identity: two secrets must differ
        stage.submit(redacted)


def test_the_socket_create_op_refuses_a_wrong_identity(env: Env, stage: ApprovalIntake) -> None:
    service = AskService(env.store, raise_request=stage.submit)

    def create(body: dict[str, Any]) -> dict[str, Any]:
        frame = {"v": 1, "id": "t1", "phase": "ask", "payload": {"op": "create", "request": body}}
        with svc.peer_context(os.getuid()):
            return service.handle(frame)

    refused = create(good_request())
    assert refused["ok"] is False
    assert refused["error"]["reason"] == "request_invalid"
    assert env.store.list_pending() == []
    accepted = create(document())
    assert accepted["ok"] is True
    assert len(env.store.list_pending()) == 1
