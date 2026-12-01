"""RE-13a: record_phase and enforced_by on every decision record; unknown unless observed (1.11)."""

from __future__ import annotations

import pytest

from agentgovern.decision import EnforcedBy, RecordPhase
from agentgovern.record.events import default_registry
from agentgovern.record.events.phase import (
    DECISION_EVENT_TYPES,
    DecisionRecord,
    observe_enforcer,
    observe_phase,
    phase_fields,
)

pytestmark = pytest.mark.req("RE-13a")


def test_denial_without_phase_evidence_is_unknown() -> None:
    assert observe_phase(before_execution=None) is RecordPhase.UNKNOWN
    assert phase_fields() == {"record_phase": "unknown", "enforced_by": "unknown"}


def test_phase_follows_observation_only() -> None:
    assert observe_phase(before_execution=True) is RecordPhase.PRE
    assert observe_phase(before_execution=False) is RecordPhase.POST
    assert phase_fields(before_execution=True, layer="hook") == {"record_phase": "pre", "enforced_by": "hook"}


@pytest.mark.parametrize("layer", ["hook", "proxy", "credentials", "stop", "none"])
def test_observed_enforcer_is_kept(layer: str) -> None:
    assert observe_enforcer(layer) == EnforcedBy(layer)


@pytest.mark.parametrize("layer", [None, "", "magic", "HOOK", 3])
def test_unrecognised_enforcer_is_unknown_not_guessed(layer: object) -> None:
    assert observe_enforcer(layer) is EnforcedBy.UNKNOWN


def test_every_decision_event_carries_both_fields_defaulting_to_unknown() -> None:
    reg = default_registry()
    assert len(DECISION_EVENT_TYPES) >= 3
    for event_type in DECISION_EVENT_TYPES:
        entry = reg.resolve(event_type)
        assert entry.model is not None, event_type
        assert issubclass(entry.model, DecisionRecord), event_type
        props = entry.schema["properties"]
        assert props["record_phase"]["default"] == "unknown", event_type
        assert props["enforced_by"]["default"] == "unknown", event_type
        event = entry.model.model_validate({})
        assert event.record_phase == "unknown"
        assert event.enforced_by == "unknown"
        reg.validate_payload(event_type, {"record_phase": "pre", "enforced_by": "hook"})
        with pytest.raises(ValueError, match="record_phase"):
            reg.validate_payload(event_type, {"record_phase": "during"})
        with pytest.raises(ValueError, match="enforced_by"):
            reg.validate_payload(event_type, {"enforced_by": "magic"})


def test_no_other_event_declares_decision_fields_without_being_listed() -> None:
    declared = {
        e.type for e in default_registry().entries() if "record_phase" in e.schema.get("properties", {})
    }
    assert declared == set(DECISION_EVENT_TYPES)
