"""RunContext, Action, Decision, ULID and generated schemas (design/base.md §4, WBS 0.7)."""

from __future__ import annotations

import hashlib
import json
import random
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import agentgovern.context as mod
from agentgovern.action import Action, ActionName, Producer
from agentgovern.canonical import FloatNotAllowedError, canonical_bytes, digest
from agentgovern.context import RunContext, new_ulid
from agentgovern.decision import COMBINATION_ORDER, Decision, Outcome
from agentgovern.schemas import generated_schemas, write_schemas
from tests.canary import CANARIES

pytestmark = pytest.mark.req("IN-1", "IN-6", "IN-7")

ROOT = Path(__file__).resolve().parent.parent
TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def seeded(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311 - deterministic ids are the point of these tests


def make_ctx(**kw: Any) -> RunContext:
    base: dict[str, Any] = {
        "run_id": new_ulid(1_700_000_000_000, seeded(1)),
        "session_id": "s1",
        "agent_id": "agent-a",
        "harness": {"name": "claude_code", "version": "1.2.3"},
        "project": "/work/p",
    }
    base.update(kw)
    return RunContext(**base)


def make_action(args: dict[str, Any] | None = None) -> Action:
    return Action.build(
        id="call-1",
        principal={"agent_id": "agent-a", "agent_class": "unknown"},
        action=ActionName(domain="db", verb="drop"),
        resource={"tool": "psql", "target": "prod"},
        arguments=args if args is not None else {"sql": "drop table t"},
        ctx=make_ctx(),
        producer=Producer(kind="hook", name="claude", version="1"),
    )


# ---- ULID -------------------------------------------------------------------------------------


def test_ulid_deterministic_golden() -> None:
    a = new_ulid(1_700_000_000_000, seeded(7))
    b = new_ulid(1_700_000_000_000, seeded(7))
    assert a == b
    assert len(a) == 26
    assert a[:10] == "01HF7YAT00"  # 48-bit ms timestamp, Crockford base32


def test_ulid_zero_and_ordering() -> None:
    assert new_ulid(0, seeded(0))[:10] == "0000000000"
    ids = [new_ulid(t, seeded(t)) for t in (1, 2, 1000, 10**12, 2**48 - 1)]
    assert ids == sorted(ids)


def test_ulid_default_rng_and_bounds() -> None:
    assert len(new_ulid(5)) == 26
    assert new_ulid(5) != new_ulid(5)
    for bad in (-1, 2**48):
        with pytest.raises(ValueError, match="48-bit"):
            new_ulid(bad)


# ---- RunContext ------------------------------------------------------------------------------


def test_context_valid_and_frozen() -> None:
    ctx = make_ctx(traceparent=TRACE, labels={"team": "x"}, parent_run_id=new_ulid(1, seeded(2)))
    assert ctx.traceparent == TRACE
    assert RunContext.SCHEMA_ID == "agentgovern.context.v1"
    with pytest.raises(ValidationError):
        ctx.session_id = "other"  # type: ignore[misc]


@pytest.mark.parametrize(
    "bad",
    [
        "garbage",
        "00-" + "0" * 32 + "-00f067aa0ba902b7-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-" + "0" * 16 + "-01",
        "ff-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01",
        42,
    ],
)
def test_traceparent_invalid_becomes_none(bad: object) -> None:
    assert make_ctx(traceparent=bad).traceparent is None


def test_traceparent_default_none() -> None:
    assert make_ctx().traceparent is None


def test_context_rejects_bad_fields() -> None:
    with pytest.raises(ValidationError):
        make_ctx(run_id="not-a-ulid")
    with pytest.raises(ValidationError):
        make_ctx(harness={"name": "nope"})
    with pytest.raises(ValidationError):
        make_ctx(project="relative/path")
    with pytest.raises(ValidationError):
        make_ctx(parent_run_id="x")


def test_strict_construction_but_forward_compatible_read() -> None:
    with pytest.raises(ValidationError, match="unknown field"):
        make_ctx(future="x")
    data = make_ctx().model_dump(mode="json")
    data["future"] = {"k": 1}
    back = RunContext.model_validate(data)
    assert back.model_dump(mode="json")["future"] == {"k": 1}


def test_context_has_no_global_state() -> None:
    assert not [n for n in vars(mod) if "current" in n.lower()]


# ---- Action ----------------------------------------------------------------------------------


def test_action_digest_over_unredacted_args() -> None:
    canary = CANARIES[0]
    raw = {"cmd": f"echo {canary.text}", "n": 1}
    act = make_action(raw)
    assert act.args_digest == digest(raw)
    assert canary.marker not in act.model_dump_json()
    assert canary.marker not in json.dumps(act.arguments)
    assert act.arguments != raw


def test_action_all_canaries_not_stored() -> None:
    for c in CANARIES:
        act = make_action({"v": c.text})
        assert c.marker not in act.model_dump_json(), c.cls
        assert act.args_digest == digest({"v": c.text})


def test_action_roundtrip_and_golden() -> None:
    act = make_action()
    assert act.args_digest == "sha256:" + hashlib.sha256(b'{"sql":"drop table t"}').hexdigest()
    again = Action.model_validate_json(act.model_dump_json())
    assert again == act
    assert canonical_bytes(again.model_dump(mode="json")) == canonical_bytes(act.model_dump(mode="json"))


def test_action_float_args_become_decimals_before_the_digest() -> None:
    """Q29: a float is `Decimal(repr(f))` at intake, so the same value always gives the same digest."""
    action = make_action({"x": 1.5})
    assert action.args_digest == digest({"x": Decimal("1.5")})
    assert action.arguments == {"x": Decimal("1.5")}
    with pytest.raises(FloatNotAllowedError, match="float"):
        canonical_bytes({"x": 1.5})  # the encoder itself still refuses a float


def test_action_unknown_and_bad_names() -> None:
    assert ActionName(domain="unknown", verb="unknown").domain == "unknown"
    for d, v in [("DB", "drop"), ("db", "drop it"), ("", "x"), ("db1", "x")]:
        with pytest.raises(ValidationError):
            ActionName(domain=d, verb=v)


@pytest.mark.parametrize("kind", ["hook", "sdk", "proxy", "ingest", "import", "event", "runner", "demo"])
def test_producer_kinds_accepted(kind: str) -> None:
    assert Producer(kind=kind, name="n", version="1").kind == kind


def test_producer_unknown_kind_rejected() -> None:
    with pytest.raises(ValidationError):
        Producer(kind="plugin", name="n", version="1")


def test_action_direct_construction_validates_digest_shape() -> None:
    act = make_action()
    data = act.model_dump(mode="json")
    data["args_digest"] = "md5:abc"
    with pytest.raises(ValidationError):
        Action.model_validate(data)


# ---- Decision --------------------------------------------------------------------------------


def test_decision_defaults_and_enums() -> None:
    d = Decision(outcome="deny", reason_code="policy.deny", criticality="high", explanation="No.")
    assert d.enforced_by == "unknown"
    assert d.record_phase == "unknown"
    assert d.shadow is False
    assert Decision.model_validate_json(d.model_dump_json()) == d
    assert set(COMBINATION_ORDER) == {o.value for o in Outcome}
    assert COMBINATION_ORDER == ("stop", "deny", "ask", "rate_limit", "redact", "allow")
    for bad in ({"outcome": "maybe"}, {"criticality": "extreme"}, {"enforced_by": "magic"}):
        kw: dict[str, Any] = {"outcome": "deny", "reason_code": "r", "criticality": "low", "explanation": "x"}
        kw.update(bad)
        with pytest.raises(ValidationError):
            Decision(**kw)


def test_decision_full() -> None:
    d = Decision(
        outcome="ask",
        reason_code="ask.required",
        criticality="med",
        explanation="Needs approval.",
        factors=[{"dimension": "env", "value": "prod", "contribution": "raise"}],
        matched_rule="r1",
        policy={"version": "1", "hash": "sha256:" + "0" * 64, "posture": "balanced", "packs": ["core"]},
        budget_state={"calls": 3},
        retry_after=5,
        ask_id="req_1",
        redactions=[{"class": "aws-access-key", "count": 1, "location": "$.arguments"}],
        permitted_alternatives=["read"],
        suggested_change="use staging",
        context_ids={"stop_id": "01HF7YAT00000000000000000"},
        shadow=True,
        enforced_by="hook",
        record_phase="pre",
        ledger_ref={"ledger_id": "l1", "seq": 4},
    )
    assert Decision.model_validate(d.model_dump(mode="json", by_alias=True)) == d


# ---- Schemas ---------------------------------------------------------------------------------


def test_committed_schemas_equal_generated() -> None:
    generated = generated_schemas()
    assert set(generated) == {
        "schemas/agentgovern.context.v1.json",
        "schemas/agentgovern.action.v1.json",
        "schemas/agentgovern.action.v2.json",
        "schemas/agentgovern.decision.v1.json",
        "schemas/agentgovern.agent.v1.json",
    }
    for rel, text in generated.items():
        assert (ROOT / rel).read_text(encoding="utf-8") == text, f"{rel} is stale: run make generate"


def test_write_schemas(tmp_path: Path) -> None:
    write_schemas(tmp_path)
    for rel, text in generated_schemas().items():
        assert (tmp_path / rel).read_text(encoding="utf-8") == text


def test_schema_covers_model_output() -> None:
    schemas = {k: json.loads(v) for k, v in generated_schemas().items()}
    ctx = schemas["schemas/agentgovern.context.v1.json"]
    assert ctx["$id"] == "agentgovern.context.v1"
    assert set(ctx["required"]) <= set(make_ctx().model_dump(mode="json"))
    act = schemas["schemas/agentgovern.action.v2.json"]
    assert set(act["required"]) <= set(make_action().model_dump(mode="json"))
    dec = Decision(outcome="allow", reason_code="r", criticality="none", explanation="ok")
    required = schemas["schemas/agentgovern.decision.v1.json"]["required"]
    assert set(required) <= set(dec.model_dump(mode="json"))
