"""IN-35: security-relevant records are never sampled; ordinary steps are sampled by session hash."""

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest

from agentgovern.intake.sampling import BUCKETS, Candidate, Sampler, is_sampleable
from agentgovern.record.events.definitions_intake import SamplingSummary

pytestmark = pytest.mark.req("IN-35")

KEY = b"k" * 32

ORDINARY = [
    Candidate("decision.evaluated", outcome="allow"),
    Candidate("tool.result", ok=True),
    Candidate("step", step_type="tool", status="ok"),
    Candidate("usage"),
]


def _drop_all() -> Sampler:
    # share 1 of 10,000: almost every session is sampled out
    return Sampler(KEY, 1)


def _sampled_out(sampler: Sampler, n: int = 1) -> list[str]:
    found = [s for s in (f"s{i}" for i in range(2000)) if not sampler.session_kept(s)]
    return found[:n]


@pytest.mark.parametrize("cand", ORDINARY)
def test_ordinary_records_may_be_sampled(cand: Candidate) -> None:
    assert is_sampleable(cand)


def test_default_share_samples_nothing() -> None:
    sampler = Sampler(KEY, BUCKETS)
    assert all(sampler.session_kept(f"s{i}") for i in range(500))
    assert sampler.admit("s1", ORDINARY[0]) is True
    assert sampler.take_summary("s1") is None


def test_share_above_buckets_keeps_everything() -> None:
    assert Sampler(KEY, BUCKETS * 3).session_kept("anything")


def test_session_decision_is_deterministic_and_ratio_is_close() -> None:
    a, b = Sampler(KEY, 3000), Sampler(KEY, 3000)
    sessions = [f"session-{i}" for i in range(4000)]
    assert [a.session_kept(s) for s in sessions] == [b.session_kept(s) for s in sessions]
    kept = sum(a.session_kept(s) for s in sessions)
    assert 0.25 < kept / len(sessions) < 0.35


def test_key_changes_the_bucket() -> None:
    base, other = Sampler(KEY, 5000), Sampler(b"z" * 32, 5000)
    sessions = [f"s{i}" for i in range(200)]
    assert [base.session_kept(s) for s in sessions] != [other.session_kept(s) for s in sessions]


def test_invalid_share_is_refused() -> None:
    with pytest.raises(ValueError, match="sample_per_10000"):
        Sampler(KEY, 0)


def _never_sampled() -> list[Candidate]:
    out: list[Candidate] = []
    for outcome in ("deny", "ask", "rate_limit", "redact", "stop", "", "weird", None):
        out.append(Candidate("decision.evaluated", outcome=outcome))
        out.append(Candidate("denied", outcome=outcome))
    out.append(Candidate("tool.result", ok=False))
    out.append(Candidate("tool.result", ok=None))
    out.append(Candidate("step", step_type="approval", status="ok"))
    for status in ("error", "interrupted", "weird", None):
        out.append(Candidate("step", step_type="tool", status=status))
    out.append(Candidate("step", step_type=None, status="ok"))
    for event in (
        "hook-error",
        "session.started",
        "session.ended",
        "subagent.started",
        "subagent.stopped",
        "run.started",
        "run.ended",
        "prompt.submitted",
        "tool.started",
        "harness-event",
        "sampling-summary",
        "approval.requested",
        "approval.resolved",
        "stop",
        "unknown-future-event",
        "",
    ):
        out.append(Candidate(event))
        out.append(Candidate(event, outcome="allow", ok=True, step_type="tool", status="ok"))
    return out


def test_never_list_is_never_sampled_even_in_sampled_out_sessions() -> None:
    sampler = _drop_all()
    (session,) = _sampled_out(sampler)
    never = _never_sampled()
    for cand in never:
        assert not is_sampleable(cand), cand
        assert sampler.admit(session, cand) is True, cand
    # an ordinary record carrying any security flag, in every combination
    for cand, hits, secret, err in itertools.product(ORDINARY, (0, 3), (False, True), (False, True)):
        flagged = replace(cand, redaction_hits=hits, secret_detected=secret, error=err)
        if hits or secret or err:
            assert sampler.admit(session, flagged) is True, flagged
    assert sampler.take_summary(session) is None


@pytest.mark.parametrize("cand", ORDINARY)
def test_a_flag_makes_an_ordinary_record_unsampleable(cand: Candidate) -> None:
    assert not is_sampleable(replace(cand, redaction_hits=1))
    assert not is_sampleable(replace(cand, secret_detected=True))
    assert not is_sampleable(replace(cand, error=True))


def test_sampled_out_session_counts_ordinary_records_and_summarises_once() -> None:
    sampler = _drop_all()
    (session,) = _sampled_out(sampler)
    results = [sampler.admit(session, c) for c in ORDINARY + ORDINARY[:2]]
    assert results == [False] * 6
    # a record that must be kept does not count
    assert sampler.admit(session, Candidate("decision.evaluated", outcome="deny")) is True
    summary = sampler.take_summary(session)
    assert summary == {"counts": {"decision.evaluated": 2, "tool.result": 2, "step:tool": 1, "usage": 1}}
    SamplingSummary.model_validate(summary)
    assert sampler.take_summary(session) is None


def test_kept_session_is_never_counted() -> None:
    sampler = Sampler(KEY, 5000)
    kept = next(s for s in (f"s{i}" for i in range(1000)) if sampler.session_kept(s))
    assert all(sampler.admit(kept, c) for c in ORDINARY)
    assert sampler.take_summary(kept) is None


def test_summaries_are_per_session() -> None:
    sampler = _drop_all()
    first, second = _sampled_out(sampler, 2)
    sampler.admit(first, ORDINARY[0])
    sampler.admit(second, ORDINARY[3])
    assert sampler.take_summary(first) == {"counts": {"decision.evaluated": 1}}
    assert sampler.take_summary(second) == {"counts": {"usage": 1}}
