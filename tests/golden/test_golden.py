"""Golden decision snapshots: format, replay, check and record (design/decide.md §17; WBS 3.21, 3.24).

A golden file holds calls and the decision each must keep. The calls become Actions through the code
intake uses (R-7), the policy is loaded like the engine loads it, and the replay is offline and
deterministic. A changed decision fails with a message naming the case, the file and both rules.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from agentgovern.builders import action_from_tool_call
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.load import Snapshot, load
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.intake.claude_code.adapter import ClaudeCodeAdapter
from agentgovern.testing import golden
from agentgovern.testing.golden import (
    GoldenError,
    GoldenMismatch,
    GoldenResult,
    action_for,
    check_golden,
    read_golden,
    record_golden,
    replay,
    state_for,
)
from agentgovern.tool import tool as declare
from tests.golden.support import (
    FLIP,
    FLIPPED_CASE,
    FLIPPED_RULE,
    RENAME,
    SAMPLE_FILE,
    SAMPLE_GOLDEN,
    SAMPLE_POLICY,
    TIGHTEN,
    copy_policy,
    snapshot,
)

pytestmark = pytest.mark.req("BX-15")


def _doc() -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(SAMPLE_FILE.read_text(encoding="utf-8"))
    return doc


def _write(path: Path, doc: object) -> Path:
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


def _one(call: dict[str, Any], **case: Any) -> dict[str, Any]:
    """A golden file with one case, ``call`` and the other case keys given."""
    return {"format": "agentgovern.golden.v1", "cases": [{"name": "one", "call": call, **case}]}


# ---- the format (§17.1, Q23) ----------------------------------------------------------------------


def test_the_sample_file_reads() -> None:
    doc = read_golden(SAMPLE_FILE)
    assert doc.format == "agentgovern.golden.v1"
    assert len(doc.cases) == 11
    first = doc.cases[0]
    assert (first.name, first.call.harness, first.call.tool) == (
        "reading a project file is allowed",
        "claude_code",
        "Read",
    )
    assert first.expect is not None
    assert (first.expect.outcome, first.expect.matched_rule) == (Outcome.ALLOW, "sample.allow_reads")
    lookup = doc.cases[7].call
    assert (lookup.harness, lookup.data_class) == ("raw", "customer")  # raw is the default harness
    assert lookup.declaration is not None
    assert lookup.declaration.source == "builder"


def test_the_design_example_reads(tmp_path: Path) -> None:
    """The two cases of design/decide.md §17.1, as written there."""
    doc = {
        "format": "agentgovern.golden.v1",
        "cases": [
            {
                "name": "refund in prod asks",
                "call": {
                    "tool": "refund",
                    "environment": "prod",
                    "data_class": "customer",
                    "declaration": {"action_class": "money", "human_gate": "default", "source": "builder"},
                },
                "agent": {"agent_class": "support", "status": "classified", "subagent": False},
                "expect": {
                    "outcome": "ask",
                    "reason_code": "irreversible_action",
                    "matched_rule": "gate.irreversible",
                },
            },
            {
                "name": "force push in prod is denied",
                "call": {"harness": "claude_code", "tool": "Bash", "command": "git push --force"},
                "agent": {"agent_class": "unknown", "status": "probation", "subagent": False},
                "expect": {
                    "outcome": "deny",
                    "reason_code": "policy_match",
                    "matched_rule": "balanced.deny_prod_destructive",
                },
            },
        ],
    }
    assert [c.name for c in read_golden(_write(tmp_path / "d.json", doc)).cases] == [
        "refund in prod asks",
        "force push in prod is denied",
    ]


def test_the_module_example_decides_as_it_says_with_the_shipped_preset(tmp_path: Path) -> None:
    """The golden file in ``agentgovern.testing.golden``'s docstring passes against the balanced preset."""
    text = golden.__doc__ or ""
    start = text.index('{"format"')
    example = json.loads(text[start : text.index("\n\n", start)])
    preset = load(PolicyRoot(tmp_path / "no-policy", "store"), Settings())
    assert isinstance(preset, Snapshot)
    assert preset.source == "preset"
    assert len(check_golden(_write(tmp_path / "example.json", example), policy=preset)) == 1


_BAD: dict[str, tuple[Any, str]] = {
    "not json": ("{not json", "is not JSON"),
    "nested too deeply for json": ("[" * 200_000 + "]" * 200_000, "is not JSON (it is nested too deeply)"),
    "another format": ({"format": "agentgovern.golden.v2", "cases": []}, "format"),
    "no cases": ({"format": "agentgovern.golden.v1", "cases": []}, "cases"),
    "a misspelt key": (_one({"tool": "Read"}, expected={}), "cases.0.expected"),
    "an unknown outcome": (
        _one({"tool": "Read"}, expect={"outcome": "maybe", "reason_code": "x", "matched_rule": "y"}),
        "cases.0.expect.outcome",
    ),
    "a string for a bool": (_one({"tool": "Read"}, agent={"subagent": "yes"}), "cases.0.agent.subagent"),
    "an unknown harness": (_one({"harness": "codex", "tool": "Read"}), "cases.0.call.harness"),
    "an empty tool": (_one({"tool": ""}), "cases.0.call.tool"),
    "data class with no declaration": (
        _one({"tool": "lookup", "data_class": "secret"}),
        "data_class is the declared data class",
    ),
    "a declaration on a harness tool": (
        _one({"harness": "claude_code", "tool": "Read", "declaration": {"action_class": "read"}}),
        "a claude_code call is a harness tool",
    ),
    "command twice": (
        _one({"harness": "claude_code", "tool": "Bash", "command": "ls", "args": {"command": "ls"}}),
        "command is given twice",
    ),
}


@pytest.mark.parametrize("name", sorted(_BAD))
def test_a_malformed_file_is_refused_naming_the_file(name: str, tmp_path: Path) -> None:
    content, says = _BAD[name]
    path = tmp_path / "bad.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    with pytest.raises(GoldenError) as err:
        read_golden(path)
    assert isinstance(err.value, AgentgovernError)
    assert (err.value.reason, err.value.code) == ("policy_invalid", ExitCode.USAGE)
    assert str(path) in str(err.value)
    assert says in str(err.value)


def test_two_cases_with_one_name_are_refused(tmp_path: Path) -> None:
    doc = _doc()
    doc["cases"][1]["name"] = doc["cases"][0]["name"]
    with pytest.raises(GoldenError, match="reading a project file is allowed"):
        read_golden(_write(tmp_path / "twice.json", doc))


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(GoldenError, match="cannot be read"):
        read_golden(tmp_path / "absent.json")


# ---- a call becomes an Action through intake's own code (R-7) ---------------------------------------


def test_a_claude_code_call_is_the_adapters_action() -> None:
    case = read_golden(SAMPLE_FILE).cases[3]  # Bash: git push origin main
    action = action_for(case)
    payload = {
        "hook_event_name": "PreToolUse",
        "session_id": action.ctx.session_id,
        "tool_name": "Bash",
        "tool_use_id": action.id,
        "tool_input": {"command": "git push origin main"},
    }
    expected = ClaudeCodeAdapter().to_action(json.dumps(payload).encode(), action.ctx)
    assert action == expected
    assert (action.action.domain, action.action.verb) == ("git", "push")
    assert action.ctx.harness.name == "claude_code"


def test_a_declared_call_is_the_builders_action() -> None:
    case = read_golden(SAMPLE_FILE).cases[2]  # read_api_key, declared secrets.read, data class secret

    class Tool:
        name = "read_api_key"

    tool = declare(action_class="read", action="secrets.read", data_class="secret")(Tool())
    action = action_for(case)
    expected = action_from_tool_call(
        {"name": "read_api_key", "args": {}, "id": action.id}, tool=tool, ctx=action.ctx
    )
    assert action == expected
    assert (action.action.domain, action.action.verb, action.resource.data_class) == (
        "secrets",
        "read",
        "secret",
    )
    assert action.ctx.harness.name == "langgraph"


def test_mcp_hints_are_read_as_mcp_annotations() -> None:
    action = action_for(read_golden(SAMPLE_FILE).cases[10])  # readOnlyHint alone
    assert (action.action.domain, action.action.verb) == ("tool", "write")  # never lower than write
    assert action.resource.attributes["declaration"]["source"] == "mcp_annotation"


def test_an_undeclared_tool_is_unknown(tmp_path: Path) -> None:
    case = read_golden(_write(tmp_path / "u.json", _one({"tool": "mystery"}))).cases[0]
    action = action_for(case)
    assert (action.action.domain, action.action.verb) == ("unknown", "unknown")
    assert action.ctx.harness.name == "raw"


def test_the_agent_block_is_the_session_state() -> None:
    cases = read_golden(SAMPLE_FILE).cases
    probation, subagent = state_for(cases[4]), state_for(cases[6])
    assert (probation.agent_status, probation.agent_class, probation.is_subagent) == (
        "probation",
        "unknown",
        False,
    )
    assert (subagent.agent_status, subagent.agent_class, subagent.is_subagent) == (
        "classified",
        "builder",
        True,
    )
    assert action_for(cases[6]).ctx.parent_run_id is not None  # a subagent's run has a parent


def test_the_same_case_gives_the_same_action_every_time() -> None:
    """No clock and no randomness: ids are fixed, so two replays build equal Actions."""
    for case in read_golden(SAMPLE_FILE).cases:
        assert action_for(case) == action_for(case)


# ---- replay (the seam `check` calls, Q24) -----------------------------------------------------------


def test_the_sample_set_replays_unchanged() -> None:
    results = replay(snapshot(SAMPLE_POLICY), SAMPLE_FILE)
    assert len(results) == 11
    assert all(isinstance(r, GoldenResult) for r in results)
    assert [r for r in results if r.changed] == []
    secret = next(r for r in results if r.case == FLIPPED_CASE)
    assert (secret.file, secret.expected, secret.actual) == (str(SAMPLE_FILE), Outcome.DENY, Outcome.DENY)
    assert (secret.expected_rule, secret.actual_rule) == (FLIPPED_RULE, FLIPPED_RULE)
    assert (secret.expected_reason, secret.actual_reason) == ("policy_match", "policy_match")


def test_a_folder_replays_every_json_file_in_name_order(tmp_path: Path) -> None:
    doc = _doc()
    _write(tmp_path / "b.json", {**doc, "cases": doc["cases"][:1]})
    _write(tmp_path / "a.json", {**doc, "cases": doc["cases"][1:2]})
    (tmp_path / "notes.txt").write_text("not a golden file\n", encoding="utf-8")
    results = replay(snapshot(SAMPLE_POLICY), tmp_path)
    assert [(Path(r.file).name, r.case) for r in results] == [
        ("a.json", "listing files is allowed"),
        ("b.json", "reading a project file is allowed"),
    ]


def test_an_empty_folder_replays_nothing(tmp_path: Path) -> None:
    assert replay(snapshot(SAMPLE_POLICY), tmp_path) == []


def test_a_case_with_no_environment_takes_the_settings_one(tmp_path: Path) -> None:
    """``environment`` stands for ``[policy] environment`` (Q9); with none the settings decide."""
    call = {"tool": "post_webhook", "declaration": {"action_class": "write", "action": "http.post"}}
    expect = {"outcome": "deny", "reason_code": "policy_match", "matched_rule": "sample.no_prod_posts"}
    path = _write(tmp_path / "env.json", _one(call, expect=expect))
    snap = snapshot(SAMPLE_POLICY)
    (unset,) = replay(snap, path, settings=Settings())  # unknown counts as prod in the sample rule
    (dev,) = replay(snap, path, settings=Settings(environment="dev"))
    assert (unset.actual, unset.actual_rule) == (Outcome.DENY, "sample.no_prod_posts")
    assert (dev.actual, dev.actual_rule) == (Outcome.ALLOW, "sample.dev_posts")


def test_replay_refuses_a_case_with_no_expect_block(tmp_path: Path) -> None:
    path = _write(tmp_path / "new.json", _one({"tool": "mystery"}))
    with pytest.raises(GoldenError, match="record_golden"):
        replay(snapshot(SAMPLE_POLICY), path)


def test_a_case_the_builder_refuses_is_named(tmp_path: Path) -> None:
    call = {"tool": "x", "declaration": {"action_class": "write", "action": "nothing.here"}}
    expect = {"outcome": "deny", "reason_code": "unknown_action", "matched_rule": "engine.unknown_action"}
    path = _write(tmp_path / "refused.json", _one(call, expect=expect))
    with pytest.raises(GoldenError, match='has case "one" that cannot be replayed: action'):
        replay(snapshot(SAMPLE_POLICY), path)


# ---- check_golden (3.24) ---------------------------------------------------------------------------


def test_check_golden_passes_on_the_sample_set() -> None:
    results = check_golden(SAMPLE_GOLDEN, policy=SAMPLE_POLICY)
    assert len(results) == 11
    assert check_golden(str(SAMPLE_FILE), policy=snapshot(SAMPLE_POLICY)) == results


def _flip_message(policy: Path) -> str:
    with pytest.raises(GoldenMismatch) as err:
        check_golden(SAMPLE_FILE, policy=policy)
    assert isinstance(err.value, AssertionError)
    return str(err.value)


def test_a_planted_flip_fails_naming_the_rule_and_the_case(tmp_path: Path) -> None:
    """G17: a golden deny that a policy change turns into allow fails, the same way every time."""
    policy = copy_policy(tmp_path / "policy", FLIP)
    digest = snapshot(policy).policy.hash
    messages = {_flip_message(policy) for _ in range(3)}
    assert messages == {
        f'golden flip: case "{FLIPPED_CASE}" ({SAMPLE_FILE}): expected deny by {FLIPPED_RULE}, '
        f"got allow by {FLIPPED_RULE} (policy {digest})"
    }


def test_the_mismatch_carries_the_changed_results(tmp_path: Path) -> None:
    policy = copy_policy(tmp_path / "policy", FLIP)
    with pytest.raises(GoldenMismatch) as err:
        check_golden(SAMPLE_FILE, policy=policy)
    (changed,) = err.value.results
    assert (changed.case, changed.loosened) == (FLIPPED_CASE, True)
    assert err.value.policy == snapshot(policy).policy.hash


def test_a_tightening_also_fails(tmp_path: Path) -> None:
    policy = copy_policy(tmp_path / "policy", TIGHTEN)
    with pytest.raises(GoldenMismatch) as err:
        check_golden(SAMPLE_FILE, policy=policy)
    assert [(r.case, r.expected, r.actual, r.loosened) for r in err.value.results] == [
        ("reading a project file is allowed", Outcome.ALLOW, Outcome.DENY, False),
        ("listing files is allowed", Outcome.ALLOW, Outcome.DENY, False),
    ]
    assert str(err.value).startswith('golden flip: case "reading a project file is allowed"')
    assert len(str(err.value).splitlines()) == 2


def test_the_same_outcome_by_another_rule_fails_as_a_change(tmp_path: Path) -> None:
    policy = copy_policy(tmp_path / "policy", RENAME)
    with pytest.raises(GoldenMismatch) as err:
        check_golden(SAMPLE_FILE, policy=policy)
    message = str(err.value)
    assert message.splitlines()[0] == (
        f'golden change: case "reading a project file is allowed" ({SAMPLE_FILE}): expected allow by '
        "sample.allow_reads with policy_match, got allow by sample.reads with policy_match "
        f"(policy {snapshot(policy).policy.hash})"
    )


def test_check_golden_refuses_a_policy_that_does_not_load(tmp_path: Path) -> None:
    policy = copy_policy(tmp_path / "policy", ('@id("sample.dev_posts") ', ""))
    with pytest.raises(GoldenError) as err:
        check_golden(SAMPLE_FILE, policy=policy)
    assert "does not load" in str(err.value)
    assert "sample.cedar:" in str(err.value)  # the first error, with its place


def test_check_golden_refuses_a_folder_with_no_golden_file(tmp_path: Path) -> None:
    with pytest.raises(GoldenError, match="no golden file"):
        check_golden(tmp_path, policy=SAMPLE_POLICY)


def test_the_replay_is_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No daemon, no network: a replay that opened a socket would fail here (§17.2)."""

    def no_socket(*_args: object, **_kw: object) -> socket.socket:
        raise AssertionError("the golden replay opened a socket")

    monkeypatch.setattr(socket, "socket", no_socket)
    monkeypatch.setattr(socket, "create_connection", no_socket)
    assert len(check_golden(SAMPLE_FILE, policy=SAMPLE_POLICY)) == 11


# ---- record_golden (3.24) --------------------------------------------------------------------------


def test_record_golden_writes_the_expect_blocks(tmp_path: Path) -> None:
    doc = _doc()
    for case in doc["cases"]:
        del case["expect"]
    path = _write(tmp_path / "new.json", doc)
    assert record_golden(path, policy=SAMPLE_POLICY) == [path]
    recorded = json.loads(path.read_text(encoding="utf-8"))
    assert [c["expect"] for c in recorded["cases"]] == [c["expect"] for c in _doc()["cases"]]
    assert list(recorded["cases"][0]) == ["name", "call", "agent", "expect"]  # the case keeps its order
    first = path.read_bytes()
    record_golden(path, policy=SAMPLE_POLICY)
    assert path.read_bytes() == first  # recording again changes nothing
    check_golden(path, policy=SAMPLE_POLICY)


def test_record_golden_overwrites_a_stale_expect(tmp_path: Path) -> None:
    doc = _doc()
    doc["cases"][0]["expect"] = {"outcome": "deny", "reason_code": "default_deny", "matched_rule": "old"}
    path = _write(tmp_path / "stale.json", doc)
    record_golden(path, policy=SAMPLE_POLICY)
    assert json.loads(path.read_text(encoding="utf-8"))["cases"][0]["expect"]["matched_rule"] == (
        "sample.allow_reads"
    )


def test_record_golden_refuses_a_policy_that_does_not_load(tmp_path: Path) -> None:
    doc = _doc()
    path = _write(tmp_path / "g.json", doc)
    before = path.read_bytes()
    policy = copy_policy(tmp_path / "policy", ('@id("sample.dev_posts") ', ""))
    with pytest.raises(GoldenError):
        record_golden(path, policy=policy)
    assert path.read_bytes() == before


def test_the_module_lists_its_api() -> None:
    assert set(golden.__all__) >= {
        "GoldenDecisions",
        "GoldenError",
        "GoldenMismatch",
        "GoldenResult",
        "check_golden",
        "read_golden",
        "record_golden",
        "replay",
    }
