"""6.2 The session tail of the card: the last 5 decisions of the session, read from the ledger (Q13(a)).

The reader is read-only and bounded. A session with nothing on record is an empty list, which the card
shows as ``[unknown]`` (I3, AP-11).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.record.tail import DEFAULT_N, RecentDecision, recent_decisions
from tests.approve.store.support import Env, open_env
from tests.approve.support import make_ctx

pytestmark = pytest.mark.req("IN-61", "AP-10")

DECISION = "agentgovern.decision.evaluated.v1"
DENIED = "agentgovern.denied.v1"


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def decide(  # noqa: PLR0913 - one keyword per field of the decision a test records
    env: Env,
    verb: str,
    outcome: str = "allow",
    *,
    session: str = "s1",
    tool: str = "psql",
    kind: str = DECISION,
) -> None:
    body: dict[str, Any] = {
        "action": {"action": {"domain": "db", "verb": verb}, "resource": {"tool": tool}},
        "decision": {"outcome": outcome},
    }
    env.ledger.append(kind, body, ctx=make_ctx(session_id=session).model_dump(mode="json"))


def test_an_empty_ledger_gives_an_empty_tail(env: Env) -> None:
    assert recent_decisions(env.ledger, "s1") == []


def test_the_last_five_decisions_of_the_session_oldest_first(env: Env) -> None:
    for n in range(8):
        decide(env, f"v{'abcdefgh'[n]}")
    got = recent_decisions(env.ledger, "s1")
    assert len(got) == DEFAULT_N == 5
    assert [d.title for d in got] == [f"db.v{c} (psql)" for c in "defgh"]
    assert all(d.outcome == "allow" for d in got)


def test_a_title_is_domain_verb_and_tool_never_arguments(env: Env) -> None:
    decide(env, "drop", "deny", kind=DENIED, tool="pg")
    assert recent_decisions(env.ledger, "s1") == [RecentDecision("db.drop (pg)", "deny")]


def test_other_sessions_and_other_record_types_are_left_out(env: Env) -> None:
    decide(env, "mine")
    decide(env, "theirs", session="s2")
    env.ledger.append(
        "agentgovern.approval.requested.v1", {}, ctx=make_ctx(session_id="s1").model_dump(mode="json")
    )
    assert [d.title for d in recent_decisions(env.ledger, "s1")] == ["db.mine (psql)"]
    assert [d.title for d in recent_decisions(env.ledger, "s2")] == ["db.theirs (psql)"]
    assert recent_decisions(env.ledger, "s3") == []


def test_a_record_without_the_fields_is_skipped_not_an_error(env: Env) -> None:
    env.ledger.append(DECISION, {"decision": {"outcome": "allow"}}, ctx=make_ctx().model_dump(mode="json"))
    decide(env, "ok")
    assert [d.title for d in recent_decisions(env.ledger, "s1")] == ["db.ok (psql)"]


def test_the_scan_is_bounded(env: Env) -> None:
    decide(env, "old")
    for _ in range(10):
        decide(env, "other", session="s2")
    assert recent_decisions(env.ledger, "s1", scan=5) == []
    assert [d.title for d in recent_decisions(env.ledger, "s1", scan=500)] == ["db.old (psql)"]


def test_reading_never_changes_the_ledger(env: Env) -> None:
    decide(env, "a")
    before = env.ledger.tip
    recent_decisions(env.ledger, "s1")
    assert env.ledger.tip == before
