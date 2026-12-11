"""2.17 The Claude Code golden corpus (IN-83, design/intake.md §19, Q24)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentgovern.intake.claude_code.adapter import ADAPTER, tool_table
from agentgovern.intake.claude_code.events import EVENTS, KNOWN_EVENT_GAPS
from agentgovern.testing.conformance import load_corpus, run
from tests.approve.stage_harness import StageHarness
from tests.canary import CANARIES
from tests.intake.claude_code import corpus_build
from tests.intake.claude_code.synthetic import BUILTIN_TOOLS

pytestmark = pytest.mark.req("IN-83")

REFERENCE = corpus_build.HARNESS_DIR / corpus_build.VERSION_DIR
ROOT = Path(__file__).resolve().parents[3]


def test_meta_says_the_corpus_is_not_captured() -> None:
    meta = json.loads((REFERENCE / "meta.json").read_text())
    assert meta["source"] == "synthetic-from-hooks-reference"
    assert meta["scrubbed"] is True
    assert "captured_at" not in meta
    assert "Not captured" in meta["note"]


def test_corpus_meets_the_design_minimum() -> None:
    cases = load_corpus(REFERENCE)
    assert len(cases) >= 40
    events = {c.event for c in cases}
    assert set(EVENTS) <= events
    assert set(KNOWN_EVENT_GAPS) <= events


def test_every_builtin_tool_has_a_pre_tool_case() -> None:
    tools = {json.loads(c.raw)["tool_name"] for c in load_corpus(REFERENCE) if c.event == "PreToolUse"}
    assert set(BUILTIN_TOOLS) <= tools
    assert set(tool_table()) <= tools


def test_the_committed_corpus_is_what_the_builder_writes(tmp_path: Path) -> None:
    corpus_build.write(tmp_path / "out")
    committed = sorted(p.relative_to(REFERENCE) for p in REFERENCE.rglob("*.json"))
    rebuilt = sorted(p.relative_to(tmp_path / "out") for p in (tmp_path / "out").rglob("*.json"))
    assert committed == rebuilt
    for rel in committed:
        assert (REFERENCE / rel).read_bytes() == (tmp_path / "out" / rel).read_bytes(), rel


def test_no_canary_marker_and_only_fake_paths_in_the_corpus() -> None:
    markers = [c.marker for c in CANARIES]
    for path in REFERENCE.rglob("*.json"):
        text = path.read_text()
        assert not [m for m in markers if m in text], path
        assert "/Users/" not in text, path


def test_replay_passes_on_every_corpus_version(tmp_path: Path) -> None:
    for version in sorted((corpus_build.HARNESS_DIR).iterdir()):
        # the manifest declares approve (6.24): check 7 replays the approve cases through the real stage
        stage = StageHarness(tmp_path / f"approve-{version.name}")
        try:
            report = run(ADAPTER, version, tmp_path / version.name, approve=stage)
        finally:
            stage.close()
        assert report.passed, report.render()
        assert report.cases >= 40


def test_committed_result_matches_a_fresh_run(tmp_path: Path) -> None:
    result = json.loads((ROOT / "tests" / "results" / "conformance" / "claude_code.json").read_text())
    stage = StageHarness(tmp_path / "approve-store")
    try:
        report = run(ADAPTER, REFERENCE, tmp_path, approve=stage)
    finally:
        stage.close()
    assert report.passed, report.render()
    assert result == {"passed": True, "stages": list(report.stages)}
    assert set(report.stages) == {
        "guard",
        "record",
        "approve",
    }  # approve: fixture-verified, never live (IN-81)
