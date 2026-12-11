"""``agentgovern check`` (design/decide.md §9.6, §10.3; 3.6, 3.7; Q24, Q28).

Acceptance: a malformed fixture makes ``check`` name the file, line and column and exit 2 (3.6); a
breaking-change fixture is reported (3.7). Exit codes: 0 clean, 2 would not load or loosened, 4 our
own fault, 14 findings.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from agentgovern.cli import main
from agentgovern.decide import cedar
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy import check as check_mod
from agentgovern.decide.policy import load as load_mod
from agentgovern.decide.policy.check import (
    GoldenResult,
    Replay,
    Report,
    cmd_check,
    document,
    golden_replay,
    render,
    run_check,
)
from agentgovern.decide.policy.load import Snapshot
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decision import Outcome
from agentgovern.errors import ExitCode

pytestmark = pytest.mark.req("DE-11", "DE-63")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy"
GOOD = FIXTURES / "good"
MALFORMED = FIXTURES / "malformed"
SETTINGS = Settings()


def _project(src: Path, tmp_path: Path) -> PolicyRoot:
    """``src`` copied to ``<tmp_path>/.agentgovern/policy``, the store root of a project."""
    dest = tmp_path / ".agentgovern" / "policy"
    shutil.copytree(src, dest)
    return PolicyRoot(dest, "store")


def _check(root: PolicyRoot, cwd: Path, **kw: Any) -> tuple[Report, list[str]]:
    report = run_check(root, SETTINGS, cwd=cwd, **kw)
    return report, render(report, cwd=cwd).splitlines()


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


# ---- clean ----------------------------------------------------------------------------------------


def test_a_good_root_is_clean(tmp_path: Path) -> None:
    root = _project(GOOD, tmp_path)
    report, lines = _check(root, tmp_path)
    assert report.items == ()
    assert report.exit_code is ExitCode.OK
    (summary,) = lines
    assert summary.startswith(".agentgovern/policy: policy 2026.12.1 (sha256:")
    assert summary.endswith("), 4 rules; 0 errors, 0 findings")


def test_with_no_policy_files_the_preset_is_a_note(tmp_path: Path) -> None:
    report, lines = _check(PolicyRoot(tmp_path / ".agentgovern" / "policy", "store"), tmp_path)
    assert report.exit_code is ExitCode.OK
    assert lines[0] == (
        ".agentgovern/policy: note: no policy files: the balanced preset applies "
        "(default ask; write policy.toml and .cedar files to replace it)"
    )


# ---- would not load (3.6 acceptance) --------------------------------------------------------------


def test_a_malformed_fixture_names_the_line_and_exits_2(tmp_path: Path) -> None:
    root = _project(MALFORMED / "parse_error", tmp_path)
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.USAGE
    assert lines == [
        ".agentgovern/policy/rules.cedar:6:37: error policy_invalid: unexpected token `resource`",
        ".agentgovern/policy: the policy does not load (1 error); every call is denied policy_unavailable",
    ]


@pytest.mark.parametrize("case", sorted(p.name for p in MALFORMED.iterdir()))
def test_every_malformed_fixture_exits_2_and_names_its_file(case: str, tmp_path: Path) -> None:
    root = _project(MALFORMED / case, tmp_path)
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.USAGE
    first = report.items[0]
    shown = f".agentgovern/policy/{first.file}"
    if first.line is not None:
        shown += f":{first.line}:{first.column}"
    assert lines[0].startswith(f"{shown}: error {first.code}: ")


def test_a_breaking_change_is_reported(tmp_path: Path) -> None:  # 3.7 acceptance (DE-63)
    root = _project(MALFORMED / "unsupported_schema", tmp_path)
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.USAGE
    assert lines[0].startswith(
        ".agentgovern/policy/policy.toml:2:1: error policy_invalid: breaking change: the rules were "
        "written for schema 'agentgovern.cedar-schema.v2'"
    )


def test_a_rule_reading_an_attribute_the_schema_lacks_is_reported(tmp_path: Path) -> None:
    root = _project(MALFORMED / "unknown_attribute", tmp_path)
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.USAGE
    assert lines[0].startswith(
        ".agentgovern/policy/rules.cedar:3:16: error policy_invalid: rule allow.prod: "
    )


def test_a_missing_root_given_by_flag_exits_2(tmp_path: Path) -> None:
    report, lines = _check(PolicyRoot(tmp_path / "typo", "env"), tmp_path)
    assert report.exit_code is ExitCode.USAGE
    assert lines[0].startswith("typo: error policy_unavailable: the policy path set in ")


def test_our_own_fault_exits_4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> Any:
        raise cedar.BindingUnavailableError("the Cedar binding cannot be imported (ImportError)")

    monkeypatch.setattr(cedar, "_binding", missing)
    report, lines = _check(_project(GOOD, tmp_path), tmp_path)
    assert report.exit_code is ExitCode.FAIL_CLOSED
    assert (
        lines[0]
        == ".agentgovern/policy: error engine_unavailable: the Cedar binding cannot be imported (ImportError)"
    )
    assert lines[-1].endswith("every call is denied engine_unavailable")


def test_owner_errors_win_over_our_fault(tmp_path: Path) -> None:
    def compose(_: bytes | None) -> tuple[str, frozenset[str]]:
        return "namespace Agentgovern { entity A }", frozenset()

    root = _project(MALFORMED / "manifest_default_allow", tmp_path)
    report, _ = _check(root, tmp_path, compose=compose)
    assert {i.code for i in report.items} == {"policy_invalid", "engine_unavailable"}
    assert report.exit_code is ExitCode.USAGE  # PRD 19: USAGE ends the run before any outcome


# ---- notes and findings ---------------------------------------------------------------------------


def test_shadow_is_a_note_and_stays_clean(tmp_path: Path) -> None:  # Q28
    root = _project(GOOD, tmp_path)
    _edit(root.path / "policy.toml", "shadow = false", "shadow = true")
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.OK
    assert lines[0] == (
        ".agentgovern/policy/policy.toml:6:1: note: shadow = true: a call your rules or the default would "
        "deny or ask about runs anyway and is recorded as shadow; gate rules, unknown actions and failures "
        "still enforce. Set shadow = false to enforce"
    )


def test_other_files_are_notes_and_findings_with_strict(tmp_path: Path) -> None:
    root = _project(GOOD, tmp_path)
    (root.path / "README.md").write_text("how we write rules\n", encoding="utf-8")
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.OK
    assert lines[0] == ".agentgovern/policy/README.md: note: README.md is not a policy file and is not read"

    strict, lines = _check(root, tmp_path, strict=True)
    assert strict.exit_code is ExitCode.LINT_FINDINGS
    assert lines[0] == (
        ".agentgovern/policy/README.md: finding policy_findings: README.md is not a policy file and is "
        "not read (--strict)"
    )


def test_a_folder_of_policy_files_is_a_finding(tmp_path: Path) -> None:
    root = _project(GOOD, tmp_path)
    (root.path / "team" / "deep").mkdir(parents=True)
    (root.path / "team" / "deep" / "more.cedar").write_text("// not loaded\n", encoding="utf-8")
    (root.path / "notes").mkdir()
    (root.path / "notes" / "a.md").write_text("x\n", encoding="utf-8")
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.LINT_FINDINGS
    assert lines[:2] == [
        ".agentgovern/policy/notes: note: notes/ is not a policy file and is not read",
        ".agentgovern/policy/team: finding policy_findings: team/ is not read: only the top-level files "
        "of the policy root are loaded",
    ]


# ---- declared tools: a rule on Tool keeps matching, a rule equal to a DeclaredTool never does --------

_DECLARED = '[tools.lookup_order]\naction_class = "read"\nsource = "builder"\n'


def _tool_rule(root: PolicyRoot, rule: str) -> None:
    (root.path / "tools.toml").write_text(_DECLARED, encoding="utf-8")
    (root.path / "owner.cedar").write_text(
        f'// mine\n@id("deny.lookup_order") @reason_code("policy_match")\n{rule}\n', encoding="utf-8"
    )


@pytest.mark.parametrize(
    "rule",
    [
        'forbid (principal, action, resource == Agentgovern::Tool::"lookup_order");',
        'forbid (principal, action, resource in Agentgovern::Tool::"lookup_order");',
        'forbid (principal, action, resource) when { resource == Agentgovern::Tool::"lookup\\u{5f}order" };',
        'forbid (principal, action, resource in Agentgovern::DeclaredTool::"lookup_order");',
        "forbid (principal, action, resource) "
        'unless { !(resource in Agentgovern::DeclaredTool::"lookup_order") };',
    ],
)
def test_a_rule_naming_a_declared_tool_as_tool_or_by_membership_is_clean(tmp_path: Path, rule: str) -> None:
    """M3-CR-T49-1: a declared tool's call is its Tool, in its DeclaredTool: both kinds of rule match it."""
    root = _project(GOOD, tmp_path)
    _tool_rule(root, rule)
    report, _ = _check(root, tmp_path)
    assert report.exit_code is ExitCode.OK, report.items


#: Rules that compare with a DeclaredTool, the column of that DeclaredTool, and the fix the error names.
#: No request's resource is a DeclaredTool, so each would never match.
_EQUAL_TO_DECLARED = {
    "scope ==": (
        'forbid (principal, action, resource == Agentgovern::DeclaredTool::"lookup_order");',
        40,
        'resource in Agentgovern::DeclaredTool::"lookup_order"',
    ),
    "when ==": (
        "forbid (principal, action, resource) "
        'when { resource == Agentgovern::DeclaredTool::"lookup_order" };',
        57,
        'resource in Agentgovern::DeclaredTool::"lookup_order"',
    ),
    "unless !=": (
        "forbid (principal, action, resource) "
        'unless { Agentgovern::DeclaredTool::"lookup_order" != resource };',
        47,
        '!(resource in Agentgovern::DeclaredTool::"lookup_order")',
    ),
}


@pytest.mark.parametrize("form", sorted(_EQUAL_TO_DECLARED))
def test_a_rule_equal_to_a_declared_tool_is_refused_and_told_to_use_in(tmp_path: Path, form: str) -> None:
    """X-9: what is wrong, what it means now, and the rule to write instead."""
    rule, column, fix = _EQUAL_TO_DECLARED[form]
    root = _project(GOOD, tmp_path)
    _tool_rule(root, rule)
    report, lines = _check(root, tmp_path)
    assert report.exit_code is ExitCode.USAGE
    (item,) = report.items
    assert (item.level, item.code, item.file, item.line, item.column) == (
        "error",
        "policy_invalid",
        "owner.cedar",
        3,
        column,  # at the DeclaredTool it compares with
    )
    assert item.message == (
        'rule deny.lookup_order compares with Agentgovern::DeclaredTool::"lookup_order", which no request\'s '
        "resource is: a call to a declared tool is its Agentgovern::Tool, a member of its "
        "Agentgovern::DeclaredTool. The rule would never match, so the policy does not load. "
        f"Write {fix} instead."
    )
    assert lines[0].startswith(f".agentgovern/policy/owner.cedar:3:{column}: error policy_invalid: rule deny")


@pytest.mark.parametrize(
    ("rule", "column"),
    [
        ("forbid (principal, action, resource is Agentgovern::DeclaredTool);", 40),
        ("forbid (principal, action, resource) when { resource is Agentgovern::DeclaredTool };", 57),
    ],
)
def test_a_rule_testing_for_the_declared_tool_type_is_refused(tmp_path: Path, rule: str, column: int) -> None:
    root = _project(GOOD, tmp_path)
    _tool_rule(root, rule)
    report, _ = _check(root, tmp_path)
    assert report.exit_code is ExitCode.USAGE
    (item,) = report.items
    assert (item.code, item.line, item.column) == ("policy_invalid", 3, column)
    assert item.message.startswith(
        "rule deny.lookup_order tests for Agentgovern::DeclaredTool, which no request's resource is: "
    )
    assert item.message.endswith(
        'Write resource in Agentgovern::DeclaredTool::"<name>" for each declared tool it means instead.'
    )


# ---- golden replay (Q24) --------------------------------------------------------------------------


def _golden_root(tmp_path: Path, *, make: bool = True) -> PolicyRoot:
    root = _project(GOOD, tmp_path)
    _edit(root.path / "policy.toml", "shadow = false", 'shadow = false\ngolden = "tests/golden"')
    if make:
        (tmp_path / "tests" / "golden").mkdir(parents=True)
    return root


def _replaying(*results: GoldenResult) -> tuple[Replay, list[tuple[Snapshot, Path]]]:
    calls: list[tuple[Snapshot, Path]] = []
    seen: list[Settings | None] = []

    def replay(snap: Snapshot, path: Path, *, settings: Settings | None = None) -> list[GoldenResult]:
        calls.append((snap, path))
        seen.append(settings)
        return list(results)

    replay.seen = seen  # type: ignore[attr-defined]
    return replay, calls


def test_golden_replay_gets_the_settings_check_loaded_with(tmp_path: Path) -> None:
    """The store's settings (posture, environment, vocabulary risk) reach the replay."""
    settings = Settings(posture="strict")
    replay, calls = _replaying()
    run_check(_golden_root(tmp_path), settings, cwd=tmp_path, replay=replay)
    assert len(calls) == 1
    assert replay.seen == [settings]  # type: ignore[attr-defined]


def test_a_golden_case_that_tightened_is_a_finding_at_the_rule(tmp_path: Path) -> None:
    root = _golden_root(tmp_path)
    replay, calls = _replaying(
        GoldenResult(
            "refund asks", "support.json", Outcome.ASK, Outcome.DENY, "ask.refunds", "deny.prod_db_drop"
        ),
        GoldenResult("reads", "support.json", Outcome.ALLOW, Outcome.ALLOW, "allow.reads", "allow.reads"),
    )
    report, lines = _check(root, tmp_path, replay=replay)
    assert report.exit_code is ExitCode.LINT_FINDINGS
    assert lines[0] == (
        ".agentgovern/policy/rules.cedar:8:1: finding policy_findings: "
        'golden case "refund asks": ask -> deny (rule deny.prod_db_drop)'
    )
    assert len(lines) == 2  # the unchanged case is not listed
    ((snap, path),) = calls
    assert path == tmp_path / "tests" / "golden"
    assert snap.policy == report.result.policy


def test_a_golden_case_that_loosened_exits_2(tmp_path: Path) -> None:
    root = _golden_root(tmp_path)
    replay, _ = _replaying(
        GoldenResult("drop asks", "ops.json", Outcome.ASK, Outcome.ALLOW, "ask.refunds", "allow.reads"),
    )
    report, lines = _check(root, tmp_path, replay=replay)
    assert report.exit_code is ExitCode.USAGE
    assert lines[0] == (
        ".agentgovern/policy/rules.cedar:3:1: error policy_invalid: "
        'golden case "drop asks": ask -> allow (rule allow.reads); it loosened'
    )


@pytest.mark.parametrize(
    ("expected", "actual", "exit_code"),
    [
        (Outcome.DENY, Outcome.ASK, ExitCode.USAGE),
        (Outcome.DENY, Outcome.ALLOW, ExitCode.USAGE),
        (Outcome.ASK, Outcome.REDACT, ExitCode.USAGE),
        (Outcome.ALLOW, Outcome.ASK, ExitCode.LINT_FINDINGS),
        (Outcome.ASK, Outcome.DENY, ExitCode.LINT_FINDINGS),
        (Outcome.DENY, Outcome.STOP, ExitCode.LINT_FINDINGS),
    ],
)
def test_loosening_exits_2_and_tightening_14(
    tmp_path: Path, expected: Outcome, actual: Outcome, exit_code: ExitCode
) -> None:
    replay, _ = _replaying(GoldenResult("c", "g.json", expected, actual, None, None, "x", "y"))
    report, _ = _check(_golden_root(tmp_path), tmp_path, replay=replay)
    assert report.exit_code is exit_code


def test_the_same_outcome_by_another_rule_is_a_finding_at_the_golden_file(tmp_path: Path) -> None:
    replay, _ = _replaying(
        GoldenResult("c", "g.json", Outcome.DENY, Outcome.DENY, "old.rule", None, "a", "b")
    )
    report, lines = _check(_golden_root(tmp_path), tmp_path, replay=replay)
    assert report.exit_code is ExitCode.LINT_FINDINGS
    assert (
        lines[0]
        == '.agentgovern/policy/g.json: finding policy_findings: golden case "c": deny -> deny (reason b)'
    )


def test_a_golden_case_decided_by_the_gate_points_at_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = (
        '@id("gate.money") @reason_code("human_gate_required") @human_gate("required")\n'
        'permit (principal, action == Agentgovern::Action::"payment.refund", resource);\n'
    )
    monkeypatch.setattr(load_mod, "_gate_bytes", gate.encode)
    replay, _ = _replaying(GoldenResult("r", "g.json", Outcome.ALLOW, Outcome.ASK, "x", "gate.money"))
    _, lines = _check(_golden_root(tmp_path), tmp_path, replay=replay)
    assert lines[0].startswith("agentgovern:gate.cedar:1:1: finding policy_findings: ")


def test_a_golden_path_that_does_not_exist_is_a_finding(tmp_path: Path) -> None:
    report, lines = _check(_golden_root(tmp_path, make=False), tmp_path, replay=_replaying()[0])
    assert report.exit_code is ExitCode.LINT_FINDINGS
    assert lines[0] == (
        ".agentgovern/policy/policy.toml:7:1: finding policy_findings: golden = 'tests/golden' does not "
        "exist, so no golden decision was replayed"
    )


def test_without_a_golden_runner_the_golden_path_is_a_note(tmp_path: Path) -> None:
    report, lines = _check(_golden_root(tmp_path), tmp_path, replay=None)
    assert report.exit_code is ExitCode.OK
    assert lines[0].startswith(
        ".agentgovern/policy/policy.toml:7:1: note: the golden decisions in tests/golden"
    )


def test_the_golden_runner_is_found_when_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentgovern.testing import golden  # noqa: PLC0415 - the runner 3.21 ships

    assert golden_replay() is golden.replay
    monkeypatch.setitem(sys.modules, check_mod.GOLDEN_MODULE, None)  # an agentgovern without it
    assert golden_replay() is None
    fake = types.ModuleType(check_mod.GOLDEN_MODULE)

    def replay(_snap: Snapshot, _path: Path, *, settings: Settings | None = None) -> list[GoldenResult]:
        return []

    fake.replay = replay  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, check_mod.GOLDEN_MODULE, fake)
    assert golden_replay() is replay


# ---- output and the command -----------------------------------------------------------------------


def test_the_json_document(tmp_path: Path) -> None:
    root = _project(MALFORMED / "parse_error", tmp_path)
    doc = document(run_check(root, SETTINGS, cwd=tmp_path), cwd=tmp_path)
    assert doc["schema"] == "agentgovern.check.v1"
    assert (doc["root"], doc["explicit"], doc["loaded"], doc["exit"]) == (
        ".agentgovern/policy",
        False,
        False,
        2,
    )
    assert doc["policy"]["version"] == "unavailable"
    assert doc["items"] == [
        {
            "level": "error",
            "code": "policy_invalid",
            "message": "unexpected token `resource`",
            "file": "rules.cedar",
            "path": ".agentgovern/policy/rules.cedar",
            "line": 6,
            "column": 37,
        }
    ]


def test_a_root_outside_the_working_folder_is_shown_as_given(tmp_path: Path) -> None:
    root = _project(MALFORMED / "parse_error", tmp_path / "elsewhere")
    (tmp_path / "work").mkdir()
    _, lines = _check(root, tmp_path / "work")
    assert lines[0].startswith(f"{root.path.as_posix()}/rules.cedar:6:37: ")


def _args(**kw: Any) -> argparse.Namespace:
    return argparse.Namespace(**{"strict": False, "policy": None, "json": False, "home": None, **kw})


def test_cmd_check_reads_the_store_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTGOVERN_HOME", raising=False)
    monkeypatch.delenv(POLICY_PATH_ENV, raising=False)
    _project(MALFORMED / "missing_reason_code", tmp_path)
    assert cmd_check(_args()) == 2
    out = capsys.readouterr().out
    assert out.startswith(
        ".agentgovern/policy/rules.cedar:4:1: error policy_invalid: rule allow.lists has no @reason_code"
    )


def test_cmd_check_uses_the_env_root_and_the_policy_flag_over_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))
    monkeypatch.setenv(POLICY_PATH_ENV, str(MALFORMED / "template"))
    assert cmd_check(_args(json=True)) == 2
    assert json.loads(capsys.readouterr().out)["items"][0]["file"] == "rules.cedar"
    assert cmd_check(_args(policy=str(GOOD))) == 0
    assert "4 rules; 0 errors, 0 findings" in capsys.readouterr().out


def test_the_cli_runs_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))
    monkeypatch.delenv(POLICY_PATH_ENV, raising=False)
    assert main(["check", "--strict", "--policy", "p", "--json"]) == 2  # every designed flag parses
    doc = json.loads(capsys.readouterr().out)
    assert (doc["root"], doc["explicit"]) == ("p", True)
    assert doc["items"][0]["code"] == "policy_unavailable"
    assert main(["check", "--policy", str(MALFORMED / "unterminated")]) == 2
    assert "rules.cedar:5:37: error policy_invalid: unexpected end of input" in capsys.readouterr().out


@pytest.mark.parametrize(
    "scope",
    [
        'resource == Agentgovern::Tool::"DropTables"',
        'resource in Agentgovern::Tool::"DropTables"',
        "resource",
    ],
)
def test_a_tool_id_no_call_can_carry_is_a_finding(scope: str, tmp_path: Path) -> None:
    """Intake normalizes tool names (IN-2), so a rule on ``Tool::"DropTables"`` never matches a call:
    an owner forbid written that way would silently do nothing. ``check`` names it (exit 14)."""
    root = _project(GOOD, tmp_path)
    when = ' when { resource == Agentgovern::Tool::"DropTables" }' if scope == "resource" else ""
    (root.path / "zz.cedar").write_text(
        f'@id("deny.drop") @reason_code("policy_match") @criticality("high")\n'
        f"forbid (principal, action, {scope}){when};\n",
        encoding="utf-8",
    )
    report, lines = _check(root, tmp_path)
    found = [i for i in report.items if i.level == "finding" and "DropTables" in i.message]
    assert len(found) == 1, lines
    assert found[0].exit == ExitCode.LINT_FINDINGS
    assert found[0].file is not None
    assert found[0].file.endswith("zz.cedar")
    assert 'Agentgovern::Tool::"droptables"' in found[0].message


def test_a_normalized_tool_id_is_not_a_finding(tmp_path: Path) -> None:
    root = _project(GOOD, tmp_path)
    (root.path / "zz.cedar").write_text(
        '@id("deny.drop") @reason_code("policy_match") @criticality("high")\n'
        'forbid (principal, action, resource == Agentgovern::Tool::"drop_tables");\n',
        encoding="utf-8",
    )
    report, lines = _check(root, tmp_path)
    assert not [i for i in report.items if i.level == "finding" and "drop_tables" in i.message], lines
