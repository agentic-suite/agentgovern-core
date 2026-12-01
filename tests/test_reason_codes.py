"""0.4 Reason-code registry + error envelope (X-1, X-9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentgovern.errors import (
    REASON_CODES,
    AgentgovernError,
    ExitCode,
    Stage,
    envelope,
    reason,
    reason_code_doc,
)
from tests.canary import CANARIES, Canary, assert_no_canary

pytestmark = pytest.mark.req("X-1", "X-9")

ROOT = Path(__file__).resolve().parents[1]

PRD19_REASON_CODES = {
    Stage.DECIDE: (
        "policy_match default_deny unknown_action irreversible_action human_gate_required "
        "budget_exhausted rate_limited secret_detected agent_probation freeze_active engine_unavailable "
        "policy_unavailable evaluation_timeout session_store_unavailable rego_backend_unavailable "
        "manifest_scope_exceeded lock_drift egress_denied policy_unsigned canary_touched "
        "fleet_budget_exhausted safe_variant_applied"
    ),
    Stage.APPROVE: (
        "human_approval_required human_approval_timeout allow_approved deny_denied deny_request_unknown "
        "deny_request_pending deny_action_identity_mismatch flood_throttled request_not_decisionable "
        "stale_reconfirm_required insufficient_provenance self_review off_roster bad_signature used_claim "
        "revoked_claim late"
    ),
    Stage.CREDENTIALS: (
        "unknown_principal session_revoked reference_invalid binding_not_allowed step_up_denied "
        "backend_unavailable backend_ambiguous audience_mismatch replay"
    ),
    Stage.STOP: (
        "stop_store_unavailable adapter_failed lineage_gap lineage_conflict head_mismatch pause_expired "
        "tamper_store tamper_hooks tamper_lineage tamper_policy kernel_kill stuck_loop"
    ),
    Stage.RECORD: (
        "audit_sink_error chain_broken store_full redaction_self_test_failed ledger_locked "
        "ledger_unsupported store_format_unsupported store_unreadable event_type_unregistered "
        "record_too_large signing_key_missing verify_incomplete trust_untrusted_key reject_not_found"
    ),
}


def test_every_prd19_reason_code_is_registered_with_its_stage() -> None:
    for stage, names in PRD19_REASON_CODES.items():
        for name in names.split():
            assert REASON_CODES[name].stage is stage, name


def test_codes_are_snake_case_and_unique() -> None:
    for code in REASON_CODES:
        assert code.replace("_", "").isalnum()
        assert code == code.lower()


def test_unknown_reason_code_fails() -> None:
    with pytest.raises(KeyError, match="unregistered reason code"):
        reason("made_up")


def test_error_requires_registered_reason() -> None:
    with pytest.raises(KeyError):
        AgentgovernError("made_up", what="x.", now="y.", next_step="z.")


def test_message_is_three_sentences() -> None:
    err = AgentgovernError(
        "config_unknown_key",
        what="The key [policy] postur is not a known config key",
        now="agentgovern did not start",
        next_step="Fix the key, then run: agentgovern doctor",
        hint="agentgovern config explain policy",
    )
    assert err.message == (
        "The key [policy] postur is not a known config key. agentgovern did not start. "
        "Fix the key, then run: agentgovern doctor."
    )
    assert err.code is ExitCode.USAGE


def test_exit_code_defaults_from_reason_and_can_be_overridden() -> None:
    assert (
        AgentgovernError("engine_unavailable", what="a", now="b", next_step="c").code is ExitCode.FAIL_CLOSED
    )
    err = AgentgovernError("policy_match", what="a", now="b", next_step="c", code=ExitCode.DENIED)
    assert err.code is ExitCode.DENIED


def test_reason_without_default_exit_needs_explicit_code() -> None:
    with pytest.raises(ValueError, match="needs an explicit exit code"):
        AgentgovernError("policy_match", what="a", now="b", next_step="c")


def test_empty_sentence_is_rejected() -> None:
    with pytest.raises(ValueError, match="three sentences"):
        AgentgovernError("config_invalid", what="", now="b", next_step="c")


def test_envelope_shape() -> None:
    err = AgentgovernError(
        "config_invalid", what="Bad TOML", now="Nothing ran", next_step="Fix it", hint="agentgovern doctor"
    )
    doc = json.loads(envelope(err))
    assert doc == {
        "error": {
            "code": 2,
            "name": "USAGE",
            "reason": "config_invalid",
            "message": "Bad TOML. Nothing ran. Fix it.",
            "hint": "agentgovern doctor",
            "docs": "docs/reference/reason-codes.md#config_invalid",
        }
    }


@pytest.mark.parametrize("canary", CANARIES, ids=lambda c: c.cls)
def test_no_secret_in_message_hint_or_envelope(canary: Canary) -> None:
    err = AgentgovernError(
        "config_secret_literal",
        what=f"The value {canary.text} looks like a secret",
        now=f"It was not loaded: {canary.text}",
        next_step="Use a reference instead",
        hint=f"echo {canary.text}",
    )
    assert_no_canary(err.message)
    assert_no_canary(str(err))
    assert_no_canary(err.hint or "")
    assert_no_canary(envelope(err))


def test_docs_table_is_generated() -> None:
    doc = ROOT / "docs/reference/reason-codes.md"
    assert doc.read_text() == reason_code_doc(), "stale: run `make generate`"
