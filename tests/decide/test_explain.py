"""``agentgovern explain`` (0.1.0-M4, 4.1, #282; design/decision-controls.md §3; DE-3, DE-50).

Every outcome has an explanation: the existing sentence, the factors, the matched rule and the change.
The tests run the real engine, the real loader and the real request builder against small policies written
here and against the shipped presets. The actionability gate (4.2) is ``test_actionability.py``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from agentgovern.cli import main
from agentgovern.decide import explain, failure
from agentgovern.decide.candidate import Candidate, RuleKind
from agentgovern.decide.engine import Engine, Evaluation
from agentgovern.decide.refusal import TEMPLATES
from agentgovern.decide.shape import shape
from agentgovern.decision import Criticality, Outcome
from tests.decide.test_engine import make_action
from tests.decide.test_explain_support import declared, line_of, run, write_policy

pytestmark = pytest.mark.req("DE-3", "DE-50")

DOCUMENT_KEYS = {
    "schema",
    "outcome",
    "reason_code",
    "criticality",
    "explanation",
    "factors",
    "matched_rule",
    "rule",
    "policy",
    "shadow",
    "suggested_change",
    "change",
    "signature",
}


# ---- the document ---------------------------------------------------------------------------------------


def test_an_allow_has_no_suggested_change(tmp_path: Path) -> None:
    doc = run(declared("fs.read", environment="dev"), write_policy(tmp_path / "p")).document()
    assert set(doc) == DOCUMENT_KEYS
    assert doc["schema"] == "agentgovern.explain.v1"
    assert (doc["outcome"], doc["reason_code"], doc["matched_rule"]) == ("allow", "policy_match", "t.reads")
    assert (doc["suggested_change"], doc["change"]) == (None, None)
    assert doc["shadow"] is False
    assert doc["signature"] == "unchecked"
    assert doc["policy"]["version"] == "t-1"
    assert doc["policy"]["hash"].startswith("sha256:")


def test_the_rule_block_says_where_the_rule_is(tmp_path: Path) -> None:
    doc = run(declared("fs.write", environment="prod"), write_policy(tmp_path / "p")).document()
    rule = doc["rule"]
    assert (rule["id"], rule["effect"], rule["file"]) == ("t.no_prod_write", "forbid", "rules.cedar")
    assert rule["line"] == line_of("t.no_prod_write")
    assert rule["column"] == 1
    assert rule["reads"] == ["action", "environment"]
    assert rule["annotations"] == {
        "reason_code": "policy_match",
        "criticality": None,
        "human_gate": False,
        "tags": {},
    }
    factors = {f["dimension"]: f for f in doc["factors"]}
    assert factors["environment"] == {"dimension": "environment", "value": "prod", "contribution": "matched"}
    assert factors["action"]["contribution"] == "matched"
    assert factors["data_class"]["contribution"] == "input"


def test_a_human_gate_rule_carries_its_annotation(tmp_path: Path) -> None:
    doc = run(declared("fs.copy", environment="prod"), write_policy(tmp_path / "p")).document()
    assert doc["outcome"] == "ask"
    assert doc["rule"]["effect"] == "permit"
    assert doc["rule"]["annotations"]["human_gate"] is True


def test_the_default_and_a_failure_have_no_rule_block(tmp_path: Path) -> None:
    doc = run(declared("git.commit"), write_policy(tmp_path / "p")).document()
    assert (doc["outcome"], doc["matched_rule"], doc["rule"]) == ("deny", "engine.default_deny", None)
    unknown = run({"harness": "raw", "tool": "mystery"}, write_policy(tmp_path / "q")).document()
    assert (unknown["matched_rule"], unknown["rule"]) == ("engine.unknown_action", None)


def test_the_gate_rule_block_names_the_shipped_gate(tmp_path: Path) -> None:
    refund = declared("payment.refund", environment="prod")
    refund["declaration"] = {"action_class": "money", "action": "payment.refund"}
    doc = run(refund, tmp_path / "none", kind="store").document()
    assert doc["matched_rule"].startswith("gate.")
    assert doc["rule"]["id"] == doc["matched_rule"]
    assert doc["rule"]["effect"] == "permit"
    assert doc["rule"]["file"] is not None


def test_a_shadow_policy_is_marked_in_the_document(tmp_path: Path) -> None:
    root = write_policy(tmp_path / "p", shadow=True)
    doc = run(declared("fs.write", environment="prod"), root).document()
    assert (doc["outcome"], doc["shadow"]) == (
        "deny",
        True,
    )  # the real outcome; the flag says it is not enforced


def test_the_agent_block_is_the_session_state(tmp_path: Path) -> None:
    rules = (
        '@id("t.probation") @reason_code("agent_probation") @human_gate("required")\n'
        'permit (principal, action, resource) when { context.agent_class == "support" };\n'
    )
    root = write_policy(tmp_path / "p", rules, default="deny")
    agent = {"agent_class": "support", "status": "probation"}
    doc = run(declared("fs.read"), root, agent=agent).document()
    assert doc["matched_rule"] == "t.probation"
    classes = {f["dimension"]: f["value"] for f in doc["factors"]}
    assert classes["agent_class"] == "support"
    assert classes["session_state"] == {"agent_status": "probation", "is_subagent": False}


# ---- suggested_change: action side, then policy side ----------------------------------------------------


def test_a_deny_that_a_different_environment_flips_names_that_environment(tmp_path: Path) -> None:
    doc = run(declared("fs.write", environment="prod"), write_policy(tmp_path / "p")).document()
    assert doc["change"] == {
        "kind": "action",
        "dimension": "environment",
        "from": "prod",
        "to": "dev",
        "verified": True,
    }
    assert (
        doc["suggested_change"]
        == "Make the call in environment dev instead of prod: the policy then allows it."
    )


def test_an_unknown_environment_is_changed_too(tmp_path: Path) -> None:
    rules = (
        '@id("t.no_prod") @reason_code("policy_match")\n'
        'forbid (principal, action, resource) when { context.environment == "unknown" };\n'
        '@id("t.all") @reason_code("policy_match") permit (principal, action, resource);\n'
    )
    doc = run(declared("fs.write"), write_policy(tmp_path / "p", rules)).document()
    assert doc["change"]["from"] == "unknown"
    assert doc["change"]["to"] == "dev"


def test_a_deny_that_a_different_data_class_flips_names_that_class(tmp_path: Path) -> None:
    doc = run(
        declared("fs.append", environment="dev", data_class="secret"), write_policy(tmp_path / "p")
    ).document()
    assert doc["matched_rule"] == "t.no_secret_write"
    assert doc["change"] == {
        "kind": "action",
        "dimension": "data_class",
        "from": "secret",
        "to": "public",
        "verified": True,
    }
    assert doc["suggested_change"] == (
        "Declare the call's data class as public instead of secret: the policy then allows it."
    )


def test_an_ask_that_a_different_environment_flips_names_that_environment(tmp_path: Path) -> None:
    doc = run(declared("fs.copy", environment="prod"), write_policy(tmp_path / "p")).document()
    assert (doc["outcome"], doc["matched_rule"]) == ("ask", "t.ask_prod_copy")
    assert doc["change"]["kind"] == "action"
    assert doc["change"]["to"] == "dev"


def test_a_deny_no_single_change_flips_gets_a_policy_change_that_names_the_rule(tmp_path: Path) -> None:
    """``t.no_prod_move`` and ``t.no_secret_move`` both deny: changing one dimension is not enough."""
    doc = run(
        declared("fs.move", environment="prod", data_class="secret"), write_policy(tmp_path / "p")
    ).document()
    assert doc["matched_rule"] == "t.no_prod_move"
    assert doc["change"] == {"kind": "policy", "dimension": None, "from": None, "to": None, "verified": False}
    assert doc["suggested_change"] == (
        f"Edit rule t.no_prod_move in rules.cedar:{line_of('t.no_prod_move')}, which denies fs.move: "
        "a forbid wins over every permit, so the forbid itself has to change."
    )


def test_a_rule_that_asks_is_edited_so_it_no_longer_asks(tmp_path: Path) -> None:
    rules = (
        '@id("t.ask") @reason_code("human_gate_required") @human_gate("required")\n'
        'permit (principal, action == Agentgovern::Action::"fs.write", resource);\n'
    )
    doc = run(declared("fs.write"), write_policy(tmp_path / "p", rules)).document()
    assert (
        doc["suggested_change"]
        == "Edit rule t.ask in rules.cedar:1, which makes fs.write ask a human, so it no longer asks."
    )


def test_a_default_deny_says_to_add_a_permit_rule(tmp_path: Path) -> None:
    doc = run(declared("git.commit"), write_policy(tmp_path / "p")).document()
    assert doc["change"]["kind"] == "policy"
    assert doc["suggested_change"] == (
        "Add a permit rule for git.commit to the policy: "
        "no rule decides it, so engine.default_deny denies it."
    )


def test_a_default_ask_says_to_add_a_permit_rule(tmp_path: Path) -> None:
    doc = run(declared("git.commit"), write_policy(tmp_path / "p", default="ask")).document()
    assert (doc["outcome"], doc["matched_rule"]) == ("ask", "engine.default_ask")
    assert doc["suggested_change"] == (
        "Add a permit rule for git.commit to the policy: "
        "no rule decides it, so engine.default_ask asks a human."
    )


def test_a_shipped_preset_rule_is_edited_in_a_copy(tmp_path: Path) -> None:
    """A store with no policy files decides with the preset: its rules are not files the owner can edit."""
    doc = run(declared("db.drop", environment="prod"), tmp_path / "none", kind="store").document()
    assert doc["matched_rule"] == "balanced.deny_prod_destructive"
    assert doc["suggested_change"].startswith(
        "Run agentgovern init --posture balanced to copy the preset into the policy root, "
        "then edit rule balanced.deny_prod_destructive, which denies db.drop"
    )
    default = run(declared("http.get"), tmp_path / "none", kind="store", posture="strict").document()
    assert default["suggested_change"] == (
        "Run agentgovern init --posture strict to copy the preset into the policy root, "
        "then add a permit rule for http.get: no rule decides it, so engine.default_deny denies it."
    )


def test_a_shipped_gate_rule_asks_a_person(tmp_path: Path) -> None:
    refund = declared("payment.refund", environment="prod")
    refund["declaration"] = {"action_class": "money", "action": "payment.refund"}
    doc = run(refund, write_policy(tmp_path / "p", default="ask")).document()
    rule = doc["matched_rule"]
    assert rule.startswith("gate.")
    assert doc["change"]["kind"] == "policy"
    assert doc["suggested_change"] == (
        f"Rule {rule} is a shipped gate rule that asks a human about payment.refund, "
        "and no owner rule can lower it, so a person has to run it."
    )


def test_the_gate_forbid_cannot_be_lowered_by_an_owner_rule(tmp_path: Path) -> None:
    root = write_policy(tmp_path / "p")
    write = {"harness": "claude_code", "tool": "Write", "args": {"file_path": str(root / "rules.cedar")}}
    doc = run(write, root).document()
    assert doc["matched_rule"] == "gate.self_protect"
    assert doc["suggested_change"] == (
        "Rule gate.self_protect is a shipped gate rule that denies fs.write, "
        "and no owner rule can lower it, so the call has to change."
    )


# ---- suggested_change: the operator ---------------------------------------------------------------------


def test_an_unknown_action_points_to_the_tool_declaration_page(tmp_path: Path) -> None:
    doc = run({"harness": "raw", "tool": "mystery"}, write_policy(tmp_path / "p")).document()
    assert doc["change"] == {
        "kind": "operator",
        "dimension": None,
        "from": None,
        "to": None,
        "verified": False,
    }
    assert doc["suggested_change"] == (
        f"{TEMPLATES['unknown_action'][1]} See docs/reference/tool-declaration.md."
    )


def test_a_policy_that_does_not_load_is_a_failure_deny_the_operator_can_act_on(tmp_path: Path) -> None:
    root = write_policy(tmp_path / "p", "permit (")
    doc = run(declared("fs.read"), root).document()
    assert (doc["outcome"], doc["reason_code"], doc["matched_rule"]) == (
        "deny",
        "policy_unavailable",
        "engine.policy_unavailable",
    )
    assert doc["change"]["kind"] == "operator"
    assert "agentgovern check" in doc["suggested_change"]


@pytest.mark.parametrize("code", sorted(failure.FAILURE_CODES))
def test_every_failure_code_names_a_command_or_a_path(code: str) -> None:
    candidate = failure.candidate(code, on_error="deny")
    evaluation = Evaluation(shape(candidate, policy=None), candidate, (candidate,), snapshot=None, state=None)
    explained = explain.explain(evaluation, make_action("fs", "read"), lambda _a: pytest.fail("no flip here"))
    doc = explained.document()
    assert doc["change"]["kind"] == "operator"
    assert doc["matched_rule"].startswith("engine.")
    assert explain.names_a_command_or_path(doc["suggested_change"]), doc["suggested_change"]


def test_an_ask_made_by_on_error_ask_is_still_an_operator_change() -> None:
    candidate = failure.candidate("evaluation_timeout", on_error="ask")
    evaluation = Evaluation(shape(candidate, policy=None), candidate, (candidate,), snapshot=None, state=None)
    doc = explain.explain(evaluation, make_action("fs", "read"), lambda _a: pytest.fail("no flip")).document()
    assert (doc["outcome"], doc["change"]["kind"]) == ("ask", "operator")


def test_a_contributor_answer_is_an_operator_change() -> None:
    candidate = Candidate(
        Outcome.RATE_LIMIT,
        "rate_limited",
        "budget.calls",
        Criticality.LOW,
        RuleKind.CONTRIBUTOR,
        retry_after=5,
    )
    evaluation = Evaluation(shape(candidate, policy=None), candidate, (candidate,), snapshot=None, state=None)
    doc = explain.explain(evaluation, make_action("fs", "read"), lambda _a: pytest.fail("no flip")).document()
    assert doc["change"]["kind"] == "operator"
    assert doc["suggested_change"].startswith(TEMPLATES["rate_limited"][1])
    assert explain.names_a_command_or_path(doc["suggested_change"])


def test_a_code_with_no_refusal_template_still_gets_a_sentence() -> None:
    candidate = Candidate(Outcome.DENY, "freeze_active", "freeze.all", Criticality.LOW, RuleKind.CONTRIBUTOR)
    evaluation = Evaluation(shape(candidate, policy=None), candidate, (candidate,), snapshot=None, state=None)
    doc = explain.explain(evaluation, make_action("fs", "read"), lambda _a: pytest.fail("no flip")).document()
    assert doc["suggested_change"]
    assert explain.names_a_command_or_path(doc["suggested_change"])


def test_a_failing_flip_falls_back_to_the_policy_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DE-7: a search that raises changes no outcome; the sentence is the policy-side one."""
    root = write_policy(tmp_path / "p")
    call = declared("fs.write", environment="prod")
    assert run(call, root).document()["change"]["kind"] == "action"

    real = Engine.evaluate_detailed
    calls = 0

    def flaky(self: Engine, action: Any, ctx: Any) -> Evaluation:
        nonlocal calls
        calls += 1
        if calls > 1:  # the first call is the explained one; the search's calls fail
            raise RuntimeError("boom")
        return real(self, action, ctx)

    monkeypatch.setattr(Engine, "evaluate_detailed", flaky)
    doc = run(call, root).document()
    assert (doc["outcome"], doc["change"]["kind"], doc["change"]["verified"]) == ("deny", "policy", False)


# ---- the sentence checks of the actionability oracle ----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Run agentgovern doctor.", True),
        ("See docs/reference/tool-declaration.md.", True),
        ("Edit tools.toml first.", True),
        ("Retry the same call.", False),
        ("Ask the owner to run agentgovern.", False),
    ],
)
def test_names_a_command_or_path(text: str, expected: bool) -> None:
    assert explain.names_a_command_or_path(text) is expected


# ---- text form ------------------------------------------------------------------------------------------


def test_the_text_form_prints_the_same_fields(tmp_path: Path) -> None:
    text = run(declared("fs.write", environment="prod"), write_policy(tmp_path / "p")).render()
    lines = text.splitlines()
    assert lines[0] == "Denied by rule t.no_prod_write for fs.write in environment prod."
    assert "outcome: deny (reason policy_match, criticality" in text
    assert f"rule: t.no_prod_write (forbid, rules.cedar:{line_of('t.no_prod_write')})" in text
    assert "  environment = prod (matched)" in text
    assert "policy: t-1 sha256:" in text
    assert (
        "suggested change: Make the call in environment dev instead of prod: the policy then allows it."
        in text
    )
    assert lines[-1] == "signature: unchecked"
    assert text.endswith("\n")


def test_the_text_form_of_an_allow_and_of_a_default(tmp_path: Path) -> None:
    allow = run(declared("fs.read", environment="dev"), write_policy(tmp_path / "p")).render()
    assert "suggested change: none (the outcome is allow)" in allow
    default = run(declared("git.commit"), write_policy(tmp_path / "q")).render()
    assert "rule: engine.default_deny (no rule decided this)" in default
    shadow = run(declared("fs.write", environment="prod"), write_policy(tmp_path / "r", shadow=True)).render()
    assert "shadow: true (recorded, not enforced)" in shadow


# ---- the command ----------------------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTGOVERN_HOME", str(home))
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    return home


def _explain(capsys: pytest.CaptureFixture[str], call: object, *flags: str) -> tuple[int, str, str]:
    text = call if isinstance(call, str) else json.dumps(call)
    code = main(["explain", text, *flags])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_the_command_prints_the_json_document_and_exits_0_for_a_deny(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_policy(tmp_path / "p")
    code, out, err = _explain(
        capsys, declared("fs.write", environment="prod"), "--policy", str(root), "--json"
    )
    assert (code, err) == (0, "")
    doc = json.loads(out)
    assert (doc["schema"], doc["outcome"], doc["matched_rule"]) == (
        "agentgovern.explain.v1",
        "deny",
        "t.no_prod_write",
    )
    assert out == json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"


def test_the_command_prints_the_text_form_without_json(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_policy(tmp_path / "p")
    code, out, _ = _explain(capsys, declared("fs.write", environment="prod"), "--policy", str(root))
    assert code == 0
    assert out.startswith("Denied by rule t.no_prod_write")


def test_the_command_reads_the_call_from_stdin(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_policy(tmp_path / "p")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(declared("fs.read"))))
    code, out, _ = _explain(capsys, "-", "--policy", str(root), "--json")
    assert (code, json.loads(out)["outcome"]) == (0, "allow")


def test_the_call_may_carry_an_agent_and_an_ignored_expect(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_policy(tmp_path / "p")
    flat = {**declared("fs.read"), "agent": {"agent_class": "support", "status": "classified"}, "expect": 1}
    code, out, _ = _explain(capsys, flat, "--policy", str(root), "--json")
    assert code == 0
    assert {f["dimension"]: f["value"] for f in json.loads(out)["factors"]}["agent_class"] == "support"


def test_the_call_may_be_a_whole_golden_case(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_policy(tmp_path / "p")
    case = {
        "name": "a case",
        "call": declared("fs.write", environment="prod"),
        "agent": {"agent_class": "support", "status": "classified"},
        "expect": {"outcome": "allow", "reason_code": "policy_match", "matched_rule": "nothing"},
    }
    code, out, _ = _explain(capsys, case, "--policy", str(root), "--json")
    assert (code, json.loads(out)["outcome"]) == (0, "deny")  # expect is ignored


def test_without_a_policy_root_the_store_policy_or_the_preset_decides(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = _explain(capsys, declared("db.drop", environment="prod"), "--json")
    doc = json.loads(out)
    assert (code, doc["matched_rule"], doc["policy"]["posture"]) == (
        0,
        "balanced.deny_prod_destructive",
        "balanced",
    )


def test_the_environment_variable_names_the_policy_root(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTGOVERN_POLICY_PATH", str(write_policy(tmp_path / "env-root")))
    code, out, _ = _explain(capsys, declared("fs.read"), "--json")
    assert (code, json.loads(out)["matched_rule"]) == (0, "t.reads")


def test_explain_writes_nothing(tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = write_policy(tmp_path / "p")
    before = sorted(p.name for p in tmp_path.iterdir())
    _explain(capsys, declared("fs.write", environment="prod"), "--policy", str(root), "--json")
    assert sorted(p.name for p in tmp_path.iterdir()) == before  # no ledger, no store, no record
    assert not home.exists()


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        "{}",
        '{"tool": "x", "unknown_key": 1}',
        '{"harness": "raw"}',
        '{"harness": "claude_code", "tool": "Write", "data_class": "secret"}',
        '{"call": {"harness": "raw", "tool": "x"}, "agent": {"status": "bogus"}}',
        '{"harness": "raw", "tool": "x", "agent": 3}',
        '{"harness": "raw", "tool": "x", "declaration": {"action_class": "read", "action": "nope.nope"}}',
    ],
)
def test_bad_input_exits_2_and_changes_nothing(
    text: str, tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _explain(capsys, text, "--policy", str(write_policy(tmp_path / "p")), "--json")
    assert (code, out) == (2, "")
    assert json.loads(err)["error"]["reason"] == "policy_invalid"


def test_an_unreadable_policy_exits_4(tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "a-file"
    missing.write_text("not a directory", encoding="utf-8")
    code, out, err = _explain(capsys, declared("fs.read"), "--policy", str(missing), "--json")
    assert (code, out) == (4, "")
    assert json.loads(err)["error"]["reason"] == "policy_unavailable"


def test_a_policy_that_does_not_parse_is_explained_as_the_deny_all_it_is(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = write_policy(tmp_path / "p", "permit (")
    code, out, _ = _explain(capsys, declared("fs.read"), "--policy", str(root), "--json")
    doc = json.loads(out)
    assert (code, doc["reason_code"], doc["change"]["kind"]) == (0, "policy_unavailable", "operator")


def test_an_engine_that_raises_exits_4_and_prints_no_document(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: Engine, action: Any, ctx: Any) -> Evaluation:
        raise RuntimeError("the engine failed")

    monkeypatch.setattr(Engine, "evaluate_detailed", boom)
    code, out, err = _explain(
        capsys, declared("fs.read"), "--policy", str(write_policy(tmp_path / "p")), "--json"
    )
    assert (code, out) == (4, "")
    assert json.loads(err)["error"]["reason"] == "engine_unavailable"


def test_a_policy_load_that_raises_exits_4(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise OSError("disk")

    monkeypatch.setattr("agentgovern.decide.policy.load.load", boom)
    code, _, err = _explain(
        capsys, declared("fs.read"), "--policy", str(write_policy(tmp_path / "p")), "--json"
    )
    assert code == 4
    assert json.loads(err)["error"]["reason"] == "engine_unavailable"


def test_two_runs_give_the_same_document(tmp_path: Path) -> None:
    """The explanation is a pure function of the call and the policy (DE-4)."""
    root = write_policy(tmp_path / "p")
    call = declared("fs.write", environment="prod")
    assert run(call, root).document() == run(call, root).document()


def test_the_text_form_of_a_failure_with_no_policy_reference() -> None:
    candidate = failure.candidate("engine_unavailable", on_error="deny")
    evaluation = Evaluation(shape(candidate, policy=None), candidate, (candidate,), snapshot=None, state=None)
    text = explain.explain(evaluation, make_action("fs", "read"), lambda _a: pytest.fail("no flip")).render()
    assert "rule: engine.engine_unavailable (not a rule in the policy files)" in text
    assert "policy: none" in text
    assert "factors:\n" in text


def test_a_snapshot_that_holds_no_rules_gives_no_rule_block() -> None:
    """A fake snapshot (a test double, or a loader that keeps no source map) has no rule table."""
    candidate = Candidate(
        Outcome.DENY, "policy_match", "t.rule", Criticality.HIGH, RuleKind.OWNER, pair="fs.write"
    )
    snapshot: Any = object()
    evaluation = Evaluation(
        shape(candidate, policy=None), candidate, (candidate,), snapshot=snapshot, state=None
    )
    doc = explain.explain(
        evaluation, make_action("fs", "write"), lambda _a: pytest.fail("no flip")
    ).document()
    assert doc["rule"] is None
    assert doc["change"]["kind"] == "policy"
    assert doc["suggested_change"].startswith("Edit rule t.rule, which denies fs.write")


# ---- the signature line (4.11): reported from the signing check, never a gate ----------------------------


def _signed_home(home: Path, root: Path, monkeypatch: pytest.MonkeyPatch, *, sign: bool) -> None:
    """A store at ``home`` with one trusted policy key; ``root`` is signed with it when ``sign``."""
    from agentgovern.clock import FakeClock  # noqa: PLC0415
    from agentgovern.decide.signing import format as fmt  # noqa: PLC0415
    from agentgovern.decide.signing import sign as signing  # noqa: PLC0415
    from agentgovern.layout import ensure_store  # noqa: PLC0415
    from agentgovern.record.sign.signer import create_signer  # noqa: PLC0415

    ensure_store(home)
    signer = create_signer(home, "policy", FakeClock())
    (home / "trust.toml").write_text(
        f'[[key]]\nkey_id = "{signer.key_id}"\npurpose = "policy"\nsigner = "ana"\n'
        'not_before = "2026-01-01T00:00:00.000000Z"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS", "1")
    if sign:
        files = {p.name: p.read_bytes() for p in root.iterdir()}
        plan = signing.plan_signature(None, fmt.file_digests(files), signer, FakeClock().now())
        signing.write_signature(root, plan.text)


def test_the_signature_line_names_a_signed_policy_and_the_json_carries_it(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_policy(tmp_path / "p")
    _signed_home(home, root, monkeypatch, sign=True)
    call = declared("fs.write", environment="prod")
    code, out, _ = _explain(capsys, call, "--policy", str(root), "--json")
    assert (code, json.loads(out)["signature"]) == (0, "single-signer")
    code, out, _ = _explain(capsys, call, "--policy", str(root))
    assert (code, out.splitlines()[-1]) == (0, "signature: single-signer")


def test_an_unsigned_policy_is_explained_and_reported_unsigned_without_gating(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_policy(tmp_path / "p")
    _signed_home(home, root, monkeypatch, sign=False)
    code, out, _ = _explain(capsys, declared("fs.write", environment="prod"), "--policy", str(root), "--json")
    doc = json.loads(out)
    assert (code, doc["signature"], doc["outcome"]) == (0, "unsigned", "deny")


def test_a_root_with_no_policy_files_is_unchecked(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = _explain(capsys, declared("fs.read"), "--json")
    assert (code, json.loads(out)["signature"]) == (0, "unchecked")
