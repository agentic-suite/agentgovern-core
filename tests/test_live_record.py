"""Run-record script for the LangGraph version legs (2.20, IN-81): emit, validate, install."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from agentgovern.intake.compat import load_run_records

pytestmark = pytest.mark.req("IN-81")

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("live_record", ROOT / "scripts" / "live_record.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_record"] = mod
    spec.loader.exec_module(mod)
    return mod


lr = _load()

GOOD = {
    "adapter": "langgraph",
    "harness_version": "langgraph 1.2.24, langgraph-prebuilt 1.1.3",
    "ci_run_id": "123456789",
    "date": "2026-12-03",
    "stages": ["guard", "record"],
}


def _write(path: Path, rec: object) -> Path:
    path.write_text(json.dumps(rec), encoding="utf-8")
    return path


def test_install_writes_a_record_the_generator_reads(tmp_path: Path) -> None:
    art = _write(tmp_path / "artifact.json", GOOD)
    dest = lr.install(art, tmp_path)
    assert dest.parent == tmp_path / "tests" / "results" / "live"
    assert dest.name == "langgraph-1.2.24-1.1.3-123456789.json"
    assert load_run_records(tmp_path) == [GOOD]


def test_install_never_overwrites(tmp_path: Path) -> None:
    art = _write(tmp_path / "artifact.json", GOOD)
    lr.install(art, tmp_path)
    with pytest.raises(lr.RecordError, match="already exists"):
        lr.install(art, tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        {"adapter": "claude-code"},
        {"ci_run_id": ""},
        {"ci_run_id": "local"},
        {"date": "yesterday"},
        {"stages": []},
        {"stages": ["bogus"]},
        {"harness_version": "langgraph 1.2.24"},
        {"extra": 1},
    ],
)
def test_install_rejects_invalid_records(tmp_path: Path, change: dict[str, object]) -> None:
    art = _write(tmp_path / "artifact.json", {**GOOD, **change})
    with pytest.raises(lr.RecordError):
        lr.install(art, tmp_path)
    assert not (tmp_path / "tests").exists()


def test_install_rejects_unreadable_and_non_object(tmp_path: Path) -> None:
    with pytest.raises(lr.RecordError, match="not readable"):
        lr.install(tmp_path / "missing.json", tmp_path)
    with pytest.raises(lr.RecordError, match="JSON object"):
        lr.install(_write(tmp_path / "list.json", []), tmp_path)


def test_emit_reads_installed_versions(tmp_path: Path) -> None:
    out = tmp_path / "out" / "rec.json"
    rc = lr.main(["emit", "--run-id", "42", "--out", str(out), "--date", "2026-12-03"])
    assert rc == 0
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec["adapter"] == "langgraph"
    assert rec["ci_run_id"] == "42"
    assert rec["stages"] == ["guard", "record"]
    assert rec["harness_version"].startswith("langgraph ")
    assert ", langgraph-prebuilt " in rec["harness_version"]


def test_emit_names_the_approve_stage_when_the_leg_ran_it(tmp_path: Path) -> None:
    """IN-81: the LangGraph leg runs the approval tests and says so; the table reads approve live-verified."""
    out = tmp_path / "rec.json"
    argv = [
        "emit",
        "--run-id",
        "42",
        "--stages",
        "guard,record,approve",
        "--out",
        str(out),
        "--date",
        "2026-12-10",
    ]
    assert lr.main(argv) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["stages"] == ["guard", "record", "approve"]


def test_the_workflow_runs_the_approve_leg_and_names_the_stage() -> None:
    text = (
        Path(__file__).resolve().parent.parent / ".github" / "workflows" / "langgraph-range.yml"
    ).read_text()
    assert text.count("tests/approve/test_langgraph_live_leg.py") == 2  # both pytest steps: range and nightly
    assert text.count("--stages guard,record,approve") == 2  # the record of each leg that emits one


def test_emit_refuses_a_non_numeric_run_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = lr.main(["emit", "--run-id", "local", "--out", str(tmp_path / "r.json")])
    assert rc == 1
    assert "ci_run_id" in capsys.readouterr().err
    assert not (tmp_path / "r.json").exists()


def test_emit_reports_a_missing_distribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(_: str) -> str:
        raise lr.metadata.PackageNotFoundError

    monkeypatch.setattr(lr.metadata, "version", boom)
    assert lr.main(["emit", "--run-id", "1", "--out", str(tmp_path / "r.json")]) == 1
    assert "not installed" in capsys.readouterr().err


def test_main_install_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    art = _write(tmp_path / "a.json", GOOD)
    assert lr.main(["install", str(art), "--root", str(tmp_path)]) == 0
    assert "wrote" in capsys.readouterr().out
    assert lr.main(["install", str(art), "--root", str(tmp_path)]) == 1
