"""6.1 Request contract: ``approval-request/1.0`` and the stored record (IN-61, IN-64; design/approve.md §5).

Acceptance: malformed and oversize requests are rejected with a diagnostic naming the field, and nothing
partial survives (the function has no side effect, so there is nothing to store).
"""

from __future__ import annotations

import copy
import json
import random
from typing import Any

import pytest

from agentgovern.approve import contract
from agentgovern.approve.contract import (
    DEFAULT_MAX_REQUEST_BYTES,
    ApprovalRecord,
    Request,
    RequestRejected,
    validate_request,
)
from agentgovern.canonical import canonical_bytes
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.redact import DEFAULT_RULES, Redactor, Rule
from tests.approve.support import EXPIRES, IDENTITY, good_request
from tests.canary import CANARIES

pytestmark = pytest.mark.req("IN-61", "IN-64")

REQUIRED = [
    "schema",
    "action_identity",
    "tool",
    "action",
    "arguments",
    "ctx",
    "environment",
    "data_class",
    "class",
    "reason_code",
    "criticality",
    "expires_at",
    "requested_by",
]


def reject(raw: object, **kw: Any) -> RequestRejected:
    with pytest.raises(RequestRejected) as info:
        validate_request(raw, **kw)
    return info.value


# ---------------------------------------------------------------- IN-61: the contract


def test_a_valid_request_is_accepted_and_keeps_every_field() -> None:
    got = validate_request(good_request())
    req = got.request
    assert req.schema_ == "approval-request/1.0"
    assert req.action_identity == IDENTITY
    assert req.expires_at == EXPIRES
    assert req.class_ == "irreversible"
    assert req.ctx.session_id == "s1"
    assert req.requested_by.name == "claude"
    assert req.alternatives == ["fs.read"]
    assert req.model_dump()["class"] == "irreversible"  # the wire name stays `class`


def test_the_default_cap_is_256_kib() -> None:
    assert DEFAULT_MAX_REQUEST_BYTES == 262_144 == 256 * 1024


@pytest.mark.parametrize("name", ["action_identity", "expires_at"])
def test_a_request_without_identity_or_expiry_is_rejected(name: str) -> None:
    raw = good_request()
    del raw[name]
    err = reject(raw)
    assert err.field == name
    assert f"`{name}`" in err.message
    assert err.reason == "request_invalid"
    assert err.code is ExitCode.USAGE


@pytest.mark.parametrize("name", REQUIRED)
def test_every_required_field_is_named_when_missing(name: str) -> None:
    raw = good_request()
    del raw[name]
    err = reject(raw)
    assert err.field == name
    assert f"`{name}`" in err.message


def test_optional_blocks_default_to_honest_unknowns() -> None:
    raw = good_request()
    for name in ("blast_radius", "session_tail", "alternatives", "decision_ref", "policy_ref", "server"):
        raw.pop(name, None)
    req = validate_request(raw).request
    assert req.blast_radius.reversibility == "unknown"
    assert req.blast_radius.resource == "unknown"
    assert req.blast_radius.affected_estimate == "unknown"
    assert req.blast_radius.credential_class == "unknown"
    assert (req.session_tail, req.alternatives, req.decision_ref, req.policy_ref) == ([], [], None, None)


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"schema": "approval-request/2.0"}, "schema"),
        ({"action_identity": "sha256:abc"}, "action_identity"),
        ({"action_identity": "md5:" + "a" * 32}, "action_identity"),
        ({"expires_at": "2030-01-01T00:05:00"}, "expires_at"),  # naive
        ({"expires_at": "2030-01-01T00:05:00+02:00"}, "expires_at"),  # not UTC
        ({"expires_at": "tomorrow"}, "expires_at"),
        ({"expires_at": 1893456300}, "expires_at"),
        ({"criticality": "extreme"}, "criticality"),
        ({"reason_code": "not_a_registered_code"}, "reason_code"),
        ({"class": "Bad Class!"}, "class"),
        ({"tool": 5}, "tool"),
        ({"arguments": ["not", "an", "object"]}, "arguments"),
        ({"action": {"domain": "db", "verb": "nonesuch"}}, "action"),
        ({"alternatives": ["not-a-pair"]}, "alternatives.0"),
        ({"ctx": {**good_request()["ctx"], "run_id": "nope"}}, "ctx.run_id"),
        ({"requested_by": {"kind": "hook", "name": "claude"}}, "requested_by.version"),
        ({"blast_radius": {"reversibility": "maybe"}}, "blast_radius.reversibility"),
        ({"session_tail": [{"title": "x"}]}, "session_tail.0.outcome"),
        ({"decision_ref": {"ledger_id": "L1"}}, "decision_ref.seq"),
    ],
)
def test_a_malformed_field_is_named(patch: dict[str, Any], field: str) -> None:
    err = reject(good_request(**patch))
    assert err.field == field
    assert f"`{field}`" in err.message
    assert "Nothing was stored" in err.message


def test_an_unknown_field_is_named() -> None:
    err = reject(good_request(surprise=1))
    assert err.field == "surprise"
    nested = good_request()
    nested["requested_by"]["extra"] = 1
    assert reject(nested).field == "requested_by.extra"


def test_a_producer_cannot_supply_trust() -> None:
    err = reject(good_request(trust={"reason_code": "trusted"}))
    assert err.field == "trust"
    assert "computed" in err.message


@pytest.mark.parametrize("raw", [None, "text", 5, [1], b"{}"])
def test_a_request_that_is_not_an_object_is_rejected(raw: object) -> None:
    err = reject(raw)
    assert err.field == "$"


def test_a_non_string_key_is_rejected() -> None:
    assert reject({1: "x"}).field == "$"


def test_a_request_object_is_revalidated_not_trusted() -> None:
    req = validate_request(good_request()).request
    assert validate_request(req).request == req


def test_the_error_is_a_registered_three_sentence_error() -> None:
    err = reject(good_request(tool=5))
    assert isinstance(err, AgentgovernError)
    assert err.message.count(". ") == 2
    assert err.message.endswith(".")


def test_a_diagnostic_never_holds_the_value() -> None:
    for canary in CANARIES:
        for field in ("expires_at", "reason_code", "criticality", "class", "action_identity"):
            err = reject(good_request(**{field: canary.text}))
            assert canary.marker not in err.message
            assert canary.marker not in err.field
    nested = good_request()
    nested["arguments"] = {"ok": 1}
    nested[CANARIES[0].text] = 1  # a secret used as a field NAME is redacted in the message too
    err = reject(nested)
    assert CANARIES[0].marker not in err.message


# ---------------------------------------------------------------- IN-64: size and floats


def _size(raw: dict[str, Any]) -> int:
    return len(canonical_bytes(validate_request(raw).request.model_dump()))


def test_the_cap_is_on_the_canonical_json_of_the_whole_request() -> None:
    raw = good_request()
    size = _size(raw)
    got = validate_request(raw, max_bytes=size)
    assert got.size == size
    err = reject(raw, max_bytes=size - 1)
    assert err.reason == "request_invalid"
    assert str(size) in err.message
    assert str(size - 1) in err.message


def test_an_oversize_request_names_its_largest_field() -> None:
    raw = good_request(arguments={"blob": "x" * 5000, "small": 1})
    err = reject(raw, max_bytes=2000)
    assert err.field == "arguments"
    assert "`arguments`" in err.message
    raw = good_request(session_tail=[{"title": "t" * 5000, "outcome": "allow"}])
    assert reject(raw, max_bytes=2000).field == "session_tail"


def test_default_cap_rejects_over_256_kib() -> None:
    raw = good_request(arguments={"blob": "x" * (DEFAULT_MAX_REQUEST_BYTES + 1)})
    err = reject(raw)
    assert err.field == "arguments"
    assert str(DEFAULT_MAX_REQUEST_BYTES) in err.message


def test_a_float_is_rejected_naming_its_field() -> None:
    err = reject(good_request(arguments={"a": {"b": [1, 2.5]}}))
    assert err.field == "arguments.a.b.1"
    assert "float" in err.message


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "10"])
def test_a_bad_cap_is_a_programming_error(bad: object) -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        validate_request(good_request(), max_bytes=bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------- order: shape, redact, size, trust


def test_free_text_is_redacted_and_the_receipts_say_where() -> None:
    secret = CANARIES[0]
    raw = good_request(tool=f"psql {secret.text}")
    raw["requested_by"]["name"] = secret.text
    raw["blast_radius"]["resource"] = secret.text
    raw["blast_radius"]["credential_class"] = secret.text
    raw["session_tail"] = [{"title": secret.text, "outcome": secret.text}]
    raw["arguments"] = {"nested": [secret.text]}
    got = validate_request(raw)
    assert secret.marker not in json.dumps(got.request.model_dump(mode="json"))
    paths = {r.field_path for r in got.receipts}
    assert {
        "$.tool",
        "$.requested_by.name",
        "$.blast_radius.resource",
        "$.blast_radius.credential_class",
        "$.session_tail[0].title",
        "$.session_tail[0].outcome",
        "$.arguments.nested[0]",
    } <= paths
    assert all(secret.marker not in repr(r) for r in got.receipts)


def test_every_other_free_text_field_is_redacted_too() -> None:
    """§5.4: the free text a producer supplies is redacted wherever it sits (M6-CR-LEAD-9)."""
    secret = CANARIES[0]
    raw = good_request(environment=secret.text, data_class=secret.text)
    raw["matched_rule"] = secret.text
    got = validate_request(raw)
    assert secret.marker not in json.dumps(got.request.model_dump(mode="json"))
    paths = {r.field_path for r in got.receipts}
    assert {"$.environment", "$.data_class", "$.matched_rule"} <= paths


def test_alternatives_go_through_the_one_redactor(monkeypatch: pytest.MonkeyPatch) -> None:
    """``alternatives`` are ``domain.verb`` names, so a real secret never fits the shape; but the redactor
    still runs over them, and an alternative it would change is refused, never stored (§5.4, I9)."""
    probe = Redactor((*DEFAULT_RULES, Rule("probe", "probe", r"forbidden_word")))
    monkeypatch.setattr(contract, "DEFAULT", probe)
    assert validate_request(good_request(alternatives=["fs.read"])).request.alternatives == ["fs.read"]
    err = reject(good_request(alternatives=["fs.read", "fs.forbidden_word"]))
    assert err.reason == "request_invalid"
    assert err.field == "alternatives.1"
    assert "forbidden_word" not in err.message


def test_redaction_runs_before_the_size_check() -> None:
    """A secret that is long before redaction and short after must not push the request over the cap."""
    pem = "-----BEGIN RSA PRIVATE KEY-----\n" + "A" * 300_000 + "\n-----END RSA PRIVATE KEY-----"
    raw = good_request(session_tail=[{"title": pem, "outcome": "allow"}])
    got = validate_request(raw)  # default cap
    assert "AAAA" not in got.request.session_tail[0].title
    assert got.size < DEFAULT_MAX_REQUEST_BYTES


def test_shape_is_checked_before_redaction() -> None:
    """A request that is both malformed and secret-bearing is rejected for its shape; nothing is echoed."""
    secret = CANARIES[1]
    raw = good_request(tool=secret.text)
    del raw["action_identity"]
    err = reject(raw)
    assert err.field == "action_identity"
    assert secret.marker not in err.message


def test_validation_has_no_side_effect_on_its_input() -> None:
    raw = good_request(tool=f"x {CANARIES[0].text}")
    before = copy.deepcopy(raw)
    validate_request(raw)
    assert raw == before
    broken = good_request(arguments={"b": "x" * 5000})
    before = copy.deepcopy(broken)
    reject(broken, max_bytes=100)
    assert broken == before


# ---------------------------------------------------------------- fuzz: truncated and mutated requests

JUNK: list[Any] = [
    None,
    0,
    -1,
    2**70,
    "",
    "x" * 300,
    [],
    {},
    [None],
    {"a": 1},
    True,
    "sha256:",
    "\x00\x1b[31m",
]


def _mutate(rng: random.Random, doc: Any, depth: int = 0) -> Any:
    if isinstance(doc, dict) and doc:
        out = dict(doc)
        key = rng.choice(sorted(out, key=str))
        roll = rng.random()
        if roll < 0.3:
            del out[key]
        elif roll < 0.6 and depth < 3:
            out[key] = _mutate(rng, out[key], depth + 1)
        else:
            out[key] = rng.choice(JUNK)
        return out
    if isinstance(doc, list) and doc:
        out_list = list(doc)
        i = rng.randrange(len(out_list))
        out_list[i] = rng.choice(JUNK) if rng.random() < 0.5 else _mutate(rng, out_list[i], depth + 1)
        return out_list
    return rng.choice(JUNK)


def _try(raw: object) -> RequestRejected | None:
    try:
        validate_request(raw, max_bytes=4096)
    except RequestRejected as err:
        return err
    return None


def test_fuzz_every_rejection_names_a_field_and_nothing_else_escapes() -> None:
    rng = random.Random(61)  # noqa: S311 - committed seed
    rejected = accepted = 0
    for _ in range(600):
        raw: Any = good_request()
        for _ in range(rng.randint(1, 3)):
            raw = _mutate(rng, raw)
        outcome = _try(raw)
        if outcome is None:
            accepted += 1
            continue
        rejected += 1
        assert outcome.field
        assert outcome.reason == "request_invalid"
        assert "Nothing was stored" in outcome.message
    assert rejected > 100
    assert accepted + rejected == 600


def test_fuzz_truncated_json_documents_never_validate() -> None:
    text = json.dumps(good_request())
    for cut in range(1, len(text), 37):
        try:
            doc = json.loads(text[:cut])
        except ValueError:
            continue
        if isinstance(doc, dict):
            assert reject(doc).field


# ---------------------------------------------------------------- the stored record (§5.2, §8.3)


def _record(**over: Any) -> dict[str, Any]:
    got = validate_request(good_request())
    body: dict[str, Any] = {
        **got.request.model_dump(exclude={"schema_"}),
        "request_id": "req_0123456789abcdef",
        "state": "pending",
        "tier": 1,
        "trust": {k: v.value for k, v in got.trust.items()},
        "created_at": "2030-01-01T00:00:00+00:00",
        "session_id": "s1",
        "run_id": got.request.ctx.run_id,
        "graph_version": 1,
    }
    body.update(over)
    return body


def test_the_stored_record_has_its_schema_id_and_round_trips() -> None:
    assert ApprovalRecord.SCHEMA_ID == "agentgovern.approval.v1"
    rec = ApprovalRecord(**_record())
    again = ApprovalRecord.model_validate_json(rec.model_dump_json())
    assert again == rec
    assert rec.state == "pending"
    assert rec.consumed_at is None
    assert rec.tx_pending is None
    assert rec.answers == []


def test_a_later_version_field_survives_a_read() -> None:
    doc = ApprovalRecord(**_record()).model_dump()
    doc["from_the_future"] = {"a": 1}
    assert ApprovalRecord.model_validate(doc).model_dump()["from_the_future"] == {"a": 1}


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"request_id": "req_short"}, "request_id"),
        ({"request_id": "REQ_0123456789abcdef"}, "request_id"),
        ({"state": "needs_changes"}, "state"),  # not in graph version 1
        ({"tier": 0}, "tier"),
        ({"graph_version": 0}, "graph_version"),
        ({"trust": {"reason_code": "very-trusted"}}, "trust.reason_code"),
        ({"consumed_at": "yesterday"}, "consumed_at"),
        ({"warn_at": "2030-01-01T00:04:00"}, "warn_at"),
        ({"session_id": "other"}, "session_id"),
        ({"run_id": "01JAAAAAAAAAAAAAAAAAAAAAAA"}, "run_id"),
    ],
)
def test_the_record_rejects_bad_fields(patch: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field.split(".", maxsplit=1)[0]):
        ApprovalRecord(**_record(**patch))


def test_the_record_holds_the_timers_and_the_answer_log() -> None:
    rec = ApprovalRecord(
        **_record(
            warn_at="2030-01-01T00:04:00+00:00",
            escalate_at="2030-01-01T00:02:00+00:00",
            consumed_at="2030-01-01T00:03:00+00:00",
            decided_at="2030-01-01T00:02:30+00:00",
            tx_pending="tx_1",
            quorum={"required": 2, "of": 3},
            state="approved",
            answers=[
                {
                    "principal": "alice",
                    "value": "approve",
                    "at": "2030-01-01T00:02:30+00:00",
                    "channel": "terminal",
                    "tier": 1,
                    "claim_id": "cl_0123456789ab",
                    "rationale_hash": None,
                }
            ],
        )
    )
    assert rec.answers[0].principal == "alice"
    assert rec.quorum is not None
    assert rec.quorum.required == 2


def test_the_request_model_is_strict_and_the_module_exports_the_contract_names() -> None:
    assert contract.REQUEST_SCHEMA == "approval-request/1.0"
    with pytest.raises(ValueError, match="unknown field"):
        Request(**good_request(), nope=1)
