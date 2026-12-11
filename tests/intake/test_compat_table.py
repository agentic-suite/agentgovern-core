"""Compatibility table generator (2.19, IN-80, IN-81, design/intake.md §20)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from agentgovern.context import HarnessName
from agentgovern.errors import AgentgovernError
from agentgovern.intake import compat
from agentgovern.intake.compat import Row, build_table, generate, require_labelled
from agentgovern.intake.contract import AdapterManifest
from tests.intake.sample_adapters import make_manifest

ROOT = Path(__file__).resolve().parents[2]
ALL = frozenset({"guard:PreToolUse", "record:SessionEnd", "approve:interrupt", "credential:env", "stop:Stop"})


def _graph(**over: object) -> AdapterManifest:
    fields: dict[str, object] = {
        "name": "graph",
        "harness": HarnessName.LANGGRAPH,
        "kind": "framework",
        "capabilities": ALL,
        "known_gaps": frozenset(),
    }
    fields.update(over)
    return make_manifest(**fields)


def _claude(**over: object) -> AdapterManifest:
    fields: dict[str, object] = {
        "name": "claude",
        "harness": HarnessName.CLAUDE_CODE,
        "capabilities": frozenset({"guard:PreToolUse", "record:SessionEnd", "stop:Stop"}),
        "known_gaps": frozenset({"approve:interrupt", "credential:env"}),
    }
    fields.update(over)
    return make_manifest(**fields)


def _labels(rows: list[Row], name: str) -> dict[str, str | None]:
    row = next(r for r in rows if r.name == name)
    return {c.stage: c.label for c in row.cells}


def _record(adapter: str = "graph", stages: list[str] | None = None) -> dict[str, object]:
    return {
        "adapter": adapter,
        "harness_version": "1.2.3",
        "ci_run_id": "99",
        "date": "2026-12-01",
        "stages": stages or ["guard"],
    }


pytestmark = pytest.mark.req("IN-80", "IN-81")


def test_manifest_only_is_documented_and_gaps_are_not_supported() -> None:
    rows = build_table([_claude()], {}, [])
    assert _labels(rows, "claude") == {
        "guard": "documented",
        "record": "documented",
        "approve": "not supported",
        "credential": "not supported",
        "stop": "documented",
    }


def test_passing_conformance_gives_fixture_verified_failing_does_not() -> None:
    covered = {"claude": {"guard", "record", "stop"}}
    assert _labels(build_table([_claude()], covered, []), "claude")["guard"] == ("fixture-verified")
    assert _labels(build_table([_claude()], {"claude": set()}, []), "claude")["guard"] == ("documented")


def test_a_stage_the_result_does_not_list_is_documented_not_fixture_verified() -> None:
    """IN-81: a result that covered guard and record says nothing about approve (design/approve.md 18.1)."""
    manifest = _claude(
        capabilities=frozenset({"guard:PreToolUse", "record:SessionEnd", "approve:deny_retry"})
    )
    labels = _labels(build_table([manifest], {"claude": {"guard", "record"}}, []), "claude")
    assert labels["guard"] == "fixture-verified"
    assert labels["approve"] == "documented"
    labels = _labels(build_table([manifest], {"claude": {"guard", "record", "approve"}}, []), "claude")
    assert labels["approve"] == "fixture-verified"


def test_a_result_file_without_stages_covers_no_stage(tmp_path: Path) -> None:
    conf = tmp_path / "tests" / "results" / "conformance"
    conf.mkdir(parents=True)
    (conf / "old.json").write_text(json.dumps({"passed": True}))
    (conf / "new.json").write_text(json.dumps({"passed": True, "stages": ["guard", "approve"]}))
    (conf / "red.json").write_text(json.dumps({"passed": False, "stages": ["guard"]}))
    assert compat.load_conformance(tmp_path) == {
        "old": frozenset(),
        "new": frozenset({"guard", "approve"}),
        "red": frozenset(),
    }


def test_a_result_file_naming_an_unknown_stage_is_rejected(tmp_path: Path) -> None:
    conf = tmp_path / "tests" / "results" / "conformance"
    conf.mkdir(parents=True)
    (conf / "x.json").write_text(json.dumps({"passed": True, "stages": ["guard", "launch"]}))
    with pytest.raises(AgentgovernError):
        compat.load_conformance(tmp_path)


def test_a_live_record_for_claude_code_approve_is_rejected() -> None:
    manifest = _claude(capabilities=frozenset({"guard:PreToolUse", "approve:deny_retry"}))
    with pytest.raises(AgentgovernError):
        build_table([manifest], {"claude": {"approve"}}, [_record("claude", ["approve"])])


def test_langgraph_approve_is_live_verified_only_with_a_run_record_naming_it() -> None:
    covered = {"graph": {"guard", "approve"}}
    without = _labels(build_table([_graph()], covered, [_record(stages=["guard"])]), "graph")
    assert without["approve"] == "fixture-verified"
    with_it = _labels(build_table([_graph()], covered, [_record(stages=["guard", "approve"])]), "graph")
    assert with_it["approve"] == "live-verified"


def test_live_verified_needs_a_run_record_and_only_for_its_stages() -> None:
    rows = build_table([_graph()], {"graph": {"guard", "record"}}, [_record()])
    labels = _labels(rows, "graph")
    assert labels["guard"] == "live-verified"
    assert labels["record"] == "fixture-verified"
    cell = next(c for c in rows[0].cells if c.stage == "guard")
    assert "99" in cell.evidence
    assert "1.2.3" in cell.evidence


def test_claude_code_is_never_live_verified() -> None:
    with pytest.raises(AgentgovernError):
        build_table([_claude()], {"claude": {"guard"}}, [_record("claude")])


def test_run_record_for_unknown_adapter_is_rejected() -> None:
    with pytest.raises(AgentgovernError):
        build_table([_graph()], {}, [_record("nobody")])


def test_unlabelled_cell_fails_the_build() -> None:
    rows = build_table([_claude(known_gaps=frozenset())], {}, [])
    assert _labels(rows, "claude")["approve"] is None
    with pytest.raises(AgentgovernError, match=r"claude\.approve"):
        require_labelled(rows)


def test_rows_sorted_and_output_deterministic() -> None:
    rows = build_table([_graph(), _claude()], {}, [])
    assert [r.name for r in rows] == ["claude", "graph"]
    assert compat.render_json(rows) == compat.render_json(rows)
    doc = json.loads(compat.render_json(rows))
    assert doc["rows"][1]["stages"]["guard"]["label"] == "documented"
    md = compat.render_markdown(rows)
    assert "| claude | claude_code |" in md
    assert "**unlabelled**" not in md


def test_empty_table_is_honest() -> None:
    md = compat.render_markdown([])
    assert "No adapters are registered yet" in md
    assert json.loads(compat.render_json([]))["rows"] == []


def test_generate_writes_then_check_detects_drift(tmp_path: Path) -> None:
    assert generate(tmp_path, lambda: [_graph()]) == []
    md = tmp_path / "docs" / "reference" / "compatibility.md"
    assert generate(tmp_path, lambda: [_graph()], check=True) == []
    md.write_text("hand edit")
    assert generate(tmp_path, lambda: [_graph()], check=True) == [md]
    assert not (tmp_path / "docs" / "reference" / "other").exists()


def test_generate_check_reports_missing_outputs(tmp_path: Path) -> None:
    assert len(generate(tmp_path, lambda: [], check=True)) == 2


def test_generate_refuses_unlabelled_without_writing(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError):
        generate(tmp_path, lambda: [_claude(known_gaps=frozenset())])
    assert not (tmp_path / "docs").exists()


def test_generate_reads_records_and_conformance(tmp_path: Path) -> None:
    live = tmp_path / "tests" / "results" / "live"
    conf = tmp_path / "tests" / "results" / "conformance"
    live.mkdir(parents=True)
    conf.mkdir(parents=True)
    (live / "a.json").write_text(json.dumps(_record(stages=["guard", "stop"])))
    (conf / "graph.json").write_text(json.dumps({"passed": True, "stages": ["guard", "record"]}))
    generate(tmp_path, lambda: [_graph()])
    doc = json.loads((tmp_path / "docs" / "reference" / "compatibility.json").read_text())
    stages = doc["rows"][0]["stages"]
    assert stages["guard"]["label"] == "live-verified"
    assert stages["record"]["label"] == "fixture-verified"


def _write_records(root: Path, files: dict[str, dict[str, object]]) -> None:
    live = root / "tests" / "results" / "live"
    live.mkdir(parents=True)
    for name, record in files.items():
        (live / name).write_text(json.dumps(record))


def test_the_newest_run_record_per_stage_wins_whatever_the_file_name(tmp_path: Path) -> None:
    _write_records(
        tmp_path,
        {
            "z-old.json": {**_record(), "date": "2026-01-01", "ci_run_id": "1"},
            "a-new.json": {**_record(), "date": "2026-02-01", "ci_run_id": "2"},
        },
    )
    rows = build_table([_graph()], {}, compat.load_run_records(tmp_path))
    cell = next(c for c in rows[0].cells if c.stage == "guard")
    assert "run 2," in cell.evidence


def test_run_records_on_the_same_date_are_ordered_by_file_name(tmp_path: Path) -> None:
    _write_records(
        tmp_path,
        {
            "b.json": {**_record(), "ci_run_id": "2"},
            "a.json": {**_record(), "ci_run_id": "1"},
        },
    )
    assert [r["ci_run_id"] for r in compat.load_run_records(tmp_path)] == ["1", "2"]


def test_run_record_date_must_be_a_calendar_date(tmp_path: Path) -> None:
    _write_records(tmp_path, {"a.json": {**_record(), "date": "12/04/2026"}})
    with pytest.raises(AgentgovernError):
        compat.load_run_records(tmp_path)


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", json.dumps({"adapter": "graph"}), json.dumps({**_record(), "stages": ["x"]})],
)
def test_bad_run_record_is_rejected(tmp_path: Path, content: str) -> None:
    live = tmp_path / "tests" / "results" / "live"
    live.mkdir(parents=True)
    (live / "bad.json").write_text(content)
    with pytest.raises(AgentgovernError):
        compat.load_run_records(tmp_path)


def test_bad_conformance_result_is_rejected(tmp_path: Path) -> None:
    conf = tmp_path / "tests" / "results" / "conformance"
    conf.mkdir(parents=True)
    (conf / "graph.json").write_text(json.dumps({"passed": "yes"}))
    with pytest.raises(AgentgovernError):
        compat.load_conformance(tmp_path)


def test_load_manifests_reads_the_registry() -> None:
    names = {m.name for m in compat.load_manifests()}
    assert isinstance(names, set)


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gen_compat", ROOT / "scripts" / "gen_compat.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["gen_compat"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_script_writes_checks_and_fails_on_drift(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    assert script.main([str(tmp_path)]) == 0
    assert script.main(["--check", str(tmp_path)]) == 0
    (tmp_path / "docs" / "reference" / "compatibility.json").write_text("{}")
    assert script.main(["--check", str(tmp_path)]) == 1
    assert "out of date" in capsys.readouterr().err


def test_script_fails_on_bad_record(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    live = tmp_path / "tests" / "results" / "live"
    live.mkdir(parents=True)
    (live / "bad.json").write_text("nope")
    assert _script().main([str(tmp_path)]) == 1
    assert "gen_compat" in capsys.readouterr().err


def test_committed_outputs_are_current() -> None:
    assert generate(ROOT, check=True) == []
