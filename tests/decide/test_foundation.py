"""Decide foundation: reason codes, the environment key, decide events and the results model.

design/decide.md §20 and §21 items 1 to 3 and 9 (3.1, #255).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agentgovern import schemas
from agentgovern.config import load_config
from agentgovern.decision import PolicyRef
from agentgovern.errors import AgentgovernError, ExitCode, Stage, reason, reason_code_doc
from agentgovern.record.events.definitions_decide import PolicyLoaded
from agentgovern.record.events.registry import EventValidationError, default_registry, resolve
from agentgovern.results import Metric, Results

pytestmark = pytest.mark.req("DE-7", "DE-12", "IV-19")

ROOT = Path(__file__).resolve().parents[2]

# ---- reason codes (§20) -------------------------------------------------------------------------

NEW_CODES = {
    "default_ask": None,
    "policy_evaluation_error": ExitCode.FAIL_CLOSED,
    "policy_invalid": ExitCode.USAGE,
    "policy_findings": ExitCode.LINT_FINDINGS,
    "tools_unresolved": ExitCode.USAGE,
}


@pytest.mark.parametrize(("code", "exit_code"), NEW_CODES.items())
def test_new_decide_codes_are_registered_with_their_exit(code: str, exit_code: ExitCode | None) -> None:
    rc = reason(code)
    assert rc.stage is Stage.DECIDE
    assert rc.exit is exit_code
    assert rc.summary


def test_reason_code_reference_lists_the_new_codes() -> None:
    doc = reason_code_doc()
    for code in NEW_CODES:
        assert f'<a id="{code}"></a>`{code}`' in doc
    assert (ROOT / "docs" / "reference" / "reason-codes.md").read_text(encoding="utf-8") == doc


def test_rego_backend_stays_reserved() -> None:
    assert reason("rego_backend_unavailable").exit is ExitCode.FAIL_CLOSED


# ---- config: [policy] environment (Q9) ---------------------------------------------------------


def _load(project: Path | None = None, env: dict[str, str] | None = None) -> Any:
    return load_config(system=None, user=None, project=project, env=env or {}, flags={}).config


def test_environment_defaults_to_unknown() -> None:
    assert _load().policy.environment == "unknown"


@pytest.mark.parametrize("value", ["dev", "test", "staging", "prod", "unknown"])
def test_environment_accepts_the_five_values(value: str, tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(f'[policy]\nenvironment = "{value}"\n', encoding="utf-8")
    assert _load(project=path).policy.environment == value


def test_environment_from_the_environment_variable() -> None:
    assert _load(env={"AGENTGOVERN_POLICY__ENVIRONMENT": "prod"}).policy.environment == "prod"


def test_an_unknown_environment_is_a_usage_error(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[policy]\nenvironment = "production"\n', encoding="utf-8")
    with pytest.raises(AgentgovernError) as err:
        _load(project=path)
    assert err.value.reason == "config_invalid"
    assert err.value.code is ExitCode.USAGE


# ---- decide events (§20, Q15) ------------------------------------------------------------------

DECIDE_EVENTS = (
    "agentgovern.policy-loaded.v1",
    "agentgovern.policy-load-failed.v1",
    "agentgovern.policy-changed.v1",
)

_REF = {"version": "1", "hash": "sha256:" + "a" * 64, "posture": "balanced", "packs": []}
_FILES = [{"path": "rules.cedar", "sha256": "sha256:" + "b" * 64}]

PAYLOADS: dict[str, dict[str, Any]] = {
    "agentgovern.policy-loaded.v1": {
        "policy": _REF,
        "source": "files",
        "root_kind": "store",
        "files": _FILES,
        "schema": "agentgovern.cedar-schema.v1",
        "schema_digest": "sha256:" + "c" * 64,
        "pins": {
            "agentgovern": "0.1.0",
            "cedarpy": "4.12.2",
            "cedar": "4.12.0",
            "vocabulary": "sha256:" + "d" * 64,
            "config": "sha256:" + "e" * 64,
        },
        "shadow_requested": False,
    },
    "agentgovern.policy-load-failed.v1": {
        "root_kind": "env",
        "hash": "none",
        "files": [],
        "errors": [
            {"code": "policy_invalid", "file": "a.cedar", "line": 12, "column": 5, "message": "bad token"},
            {"code": "policy_unavailable", "file": None, "line": None, "column": None, "message": "no root"},
        ],
    },
    "agentgovern.policy-changed.v1": {
        "from": {"version": "1", "hash": "sha256:" + "a" * 64},
        "to": {"version": "2", "hash": "sha256:" + "f" * 64},
        "reviewed": False,
        "review": "unsigned",
    },
}


@pytest.mark.parametrize("event", DECIDE_EVENTS)
def test_decide_events_are_registered_as_system_events(event: str) -> None:
    entry = resolve(event)
    assert entry.ctx_nullable  # system events: ctx may be null, like the recorder events
    assert entry.since == "0.1.0"
    default_registry().check_ctx(event, None)


@pytest.mark.parametrize("event", DECIDE_EVENTS)
def test_decide_event_payloads_validate(event: str) -> None:
    default_registry().validate_payload(event, PAYLOADS[event])


@pytest.mark.parametrize("event", DECIDE_EVENTS)
def test_decide_event_schema_requires_the_design_fields(event: str) -> None:
    assert set(resolve(event).schema["required"]) == set(PAYLOADS[event])


@pytest.mark.parametrize(
    ("event", "field", "value"),
    [
        ("agentgovern.policy-loaded.v1", "source", "guess"),
        ("agentgovern.policy-loaded.v1", "root_kind", "repo"),
        ("agentgovern.policy-changed.v1", "reviewed", "no"),
        ("agentgovern.policy-load-failed.v1", "errors", [{"code": "x"}]),
    ],
)
def test_decide_event_payloads_refuse_a_bad_field(event: str, field: str, value: object) -> None:
    with pytest.raises(EventValidationError):
        default_registry().validate_payload(event, {**PAYLOADS[event], field: value})


def test_policy_changed_uses_from_and_to_on_the_wire() -> None:
    schema = resolve("agentgovern.policy-changed.v1").schema
    assert {"from", "to"} <= set(schema["properties"])


def test_policy_loaded_policy_is_the_decision_policy_ref() -> None:
    loaded = PolicyLoaded.model_validate(PAYLOADS["agentgovern.policy-loaded.v1"])
    assert isinstance(loaded.policy, PolicyRef)


def test_decide_event_schemas_are_committed_with_changelogs() -> None:
    files = schemas.generated_files()
    for event in DECIDE_EVENTS:
        rel = f"schemas/{event}.json"
        assert (ROOT / rel).read_text(encoding="utf-8") == files[rel], f"{rel} is stale: run make generate"
        changelog = (ROOT / "schemas" / f"CHANGELOG.{event}.md").read_text(encoding="utf-8")
        assert "## v1 - 0.1.0" in changelog


# ---- results model (Q26, PRD 14 §10) ----------------------------------------------------------


def _results(**over: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "experiment": "decide-latency",
        "version": "1",
        "generated_at": "2026-12-04T00:00:00Z",
        "code_rev": "0" * 40,
        "manifest_ref": None,
        "models": [],
        "seeds": [7],
        "n": 10000,
        "metrics": [
            {
                "name": "decide_p99",
                "value": "0.062",
                "unit": "ms",
                "ci_low": None,
                "ci_high": None,
                "ci_method": None,
                "n": 10000,
            }
        ],
        "baselines": [],
        "cost": {"tokens": 0, "money": "0"},
        "does_not_prove": ["latency on other hardware"],
    }
    doc.update(over)
    return doc


def test_results_round_trip_with_decimal_values() -> None:
    results = Results.model_validate(_results())
    assert results.metrics[0].value == Decimal("0.062")
    out = json.loads(results.model_dump_json())
    assert out["metrics"][0]["value"] == "0.062"  # a decimal string, never a float
    assert out["schema"] == "agentgovern.results.v1"


@pytest.mark.parametrize("bad", [[], [""], ["   "]])
def test_results_without_does_not_prove_is_invalid(bad: list[str]) -> None:
    with pytest.raises(ValidationError):
        Results.model_validate(_results(does_not_prove=bad))


def test_results_missing_does_not_prove_is_invalid() -> None:
    doc = _results()
    del doc["does_not_prove"]
    with pytest.raises(ValidationError):
        Results.model_validate(doc)


def test_results_refuses_another_schema_id() -> None:
    with pytest.raises(ValidationError):
        Results.model_validate(_results(schema="agentgovern.results.v2"))


def test_metric_n_is_not_negative() -> None:
    with pytest.raises(ValidationError):
        Metric(name="x", value=Decimal(1), unit="ms", n=-1)


def test_results_schema_is_committed_with_a_changelog() -> None:
    files = schemas.generated_files()
    rel = "schemas/agentgovern.results.v1.json"
    assert (ROOT / rel).read_text(encoding="utf-8") == files[rel], f"{rel} is stale: run make generate"
    doc = json.loads(files[rel])
    assert doc["$id"] == "agentgovern.results.v1"
    assert "does_not_prove" in doc["required"]
    assert doc["properties"]["does_not_prove"]["minItems"] == 1
    changelog = (ROOT / "schemas" / "CHANGELOG.agentgovern.results.v1.md").read_text(encoding="utf-8")
    assert "## v1 - 0.1.0" in changelog
