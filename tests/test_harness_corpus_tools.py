"""2.17 capture tool, scrubber and drift check (IN-83, design/intake.md §19). Temp directories only."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from agentgovern.intake.claude_code.adapter import ADAPTER
from agentgovern.testing.conformance import expected_case, load_corpus
from tests.canary import CANARIES
from tests.intake.claude_code.synthetic import SESSION, common, pre_tool

pytestmark = pytest.mark.req("IN-83")

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cap = _load("capture_harness")
drift = _load("check_harness_drift")


# ---- scrubber -------------------------------------------------------------------------------------


def _scrubber(tmp_path: Path) -> Any:
    return cap.Scrubber(project=tmp_path / "proj", home=tmp_path / "home")


def test_paths_become_fake_paths(tmp_path: Path) -> None:
    s = _scrubber(tmp_path)
    payload = pre_tool(
        "Read",
        {"file_path": f"{tmp_path}/proj/src/a.py"},
        cwd=str(tmp_path / "proj"),
        extra=f"{tmp_path}/home/x",
    )
    payload["transcript_path"] = f"{tmp_path}/home/.claude/projects/-tmp-proj/{SESSION}.jsonl"
    payload["note"] = "see /Users/someone/secret/file and /home/other/y"
    out = s.scrub(payload)
    assert out["cwd"] == "/home/user/project"
    assert out["tool_input"]["file_path"] == "/home/user/project/src/a.py"
    assert out["extra"] == "/home/user/x"
    assert out["transcript_path"].startswith("/home/user/.claude/projects/p/")
    assert out["note"] == "see /home/user/secret/file and /home/user/y"
    assert str(tmp_path) not in json.dumps(out)


def test_ids_are_fake_keep_their_shape_and_are_stable(tmp_path: Path) -> None:
    s = _scrubber(tmp_path)
    a = s.scrub(pre_tool("Bash", {"command": "ls"}))
    first = a["tool_use_id"]
    assert first.startswith("toolu_")
    assert len(first) == len("toolu_01SYNTH")
    b = s.scrub(common("PostToolUse", tool_use_id="toolu_01AbCdEf12", agent_id="sub-7"))
    assert a["session_id"] == b["session_id"] == "00000000-0000-4000-8000-000000000001"
    assert b["tool_use_id"].startswith("toolu_")
    assert len(b["tool_use_id"]) == len("toolu_01AbCdEf12")
    assert b["tool_use_id"] != "toolu_01AbCdEf12"
    assert b["tool_use_id"][6:8].isdigit()
    assert b["agent_id"] != "sub-7"
    assert b["agent_id"][3] == "-"
    again = s.scrub(common("PostToolUse", tool_use_id="toolu_01AbCdEf12"))
    assert again["tool_use_id"] == b["tool_use_id"]
    assert first != b["tool_use_id"]


def test_content_becomes_a_placeholder_but_enums_and_numbers_stay(tmp_path: Path) -> None:
    s = _scrubber(tmp_path)
    out = s.scrub(common("UserPromptSubmit", prompt="my secret plan"))
    assert out["prompt"] == "<content>"
    end = s.scrub(common("SessionEnd", reason="prompt_input_exit"))
    assert end["reason"] == "prompt_input_exit"
    denied = s.scrub(common("PermissionDenied", reason="free text why", tool_name="Bash"))
    assert denied["reason"] == "<content>"
    post = s.scrub(
        common("PostToolUse", tool_response={"stdout": "x", "nested": {"a": ["y"]}, "n": 3}, duration_ms=12)
    )
    assert post["tool_response"] == {"stdout": "<content>", "nested": {"a": ["<content>"]}, "n": 3}
    assert post["duration_ms"] == 12


def test_keys_that_are_not_field_names_are_content(tmp_path: Path) -> None:
    """AskUserQuestion keys its answers by the question text (#244 capture). Such a key and its value
    become placeholders; the same key gets the same placeholder in the input and the response."""
    s = _scrubber(tmp_path)
    question = f"Step 4 lists the files in {tmp_path}/proj. Which model?"
    out = s.scrub(
        common(
            "PostToolUse",
            tool_name="AskUserQuestion",
            tool_input={
                "questions": [
                    {
                        "question": question,
                        "header": "Subagent",
                        "multiSelect": False,
                        "options": [{"label": "Yes, use Haiku", "description": "why"}],
                    }
                ],
                "answers": {question: "Yes, use Haiku"},
            },
            tool_response={"answers": {question: "Yes, use Haiku"}},
        )
    )
    text = json.dumps(out)
    for leaked in ("Step 4", "Which model", "Haiku", "Subagent", str(tmp_path)):
        assert leaked not in text
    (key,) = out["tool_input"]["answers"]
    assert out["tool_input"]["answers"] == {key: "<content>"}
    assert out["tool_response"]["answers"] == {key: "<content>"}
    first = out["tool_input"]["questions"][0]
    assert first["multiSelect"] is False
    assert first["options"] == [{"label": "<content>", "description": "<content>"}]
    two = s.scrub(common("Stop", other={"first key?": "a", "second key?": "b"}))
    assert len(two["other"]) == 2
    assert set(two["other"].values()) == {"<content>"}


def test_temp_paths_lose_their_machine_parts_and_stay_consistent(tmp_path: Path) -> None:
    s = _scrubber(tmp_path)
    scratch = "/private/tmp/claude-777/s/123456789012/scratchpad"
    out = s.scrub(
        pre_tool("Bash", {"command": f"ls {scratch}/a.txt /var/folders/xy/k9q2/T/f"}, scratchpad_dir=scratch)
    )
    fake = out["scratchpad_dir"]
    parts = fake.split("/")
    assert (parts[1], parts[3], parts[5]) == ("tmp", "s", "scratchpad")  # segments with digits are faked
    text = json.dumps(out)
    for leaked in ("777", "123456789012", "k9q2", "/private", "/var/folders"):
        assert leaked not in text
    assert f"ls {fake}/a.txt /tmp/xy/" in out["tool_input"]["command"]


def test_secrets_in_kept_strings_are_redacted(tmp_path: Path) -> None:
    s = _scrubber(tmp_path)
    secret = next(c for c in CANARIES if c.cls == "github-token")
    out = s.scrub(pre_tool("Bash", {"command": f"echo {secret.text}"}))
    assert secret.marker not in json.dumps(out)


# ---- corpus build and scans ---------------------------------------------------------------------------


def _raw(tmp_path: Path, payloads: list[dict[str, Any]]) -> Path:
    raw = tmp_path / "raw"
    raw.mkdir()
    for i, payload in enumerate(payloads, 1):
        (raw / f"{i:04d}.json").write_text(json.dumps(payload))
    return raw


def test_build_corpus_scrubs_and_replays(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    raw = _raw(
        tmp_path,
        [
            pre_tool("Bash", {"command": "ls"}, cwd=str(project)),
            {**pre_tool("Bash", {"command": "pwd"}, cwd=str(project)), "tool_use_id": "toolu_02"},
            common("SessionEnd", reason="clear", cwd=str(project)),
            common("PostToolBatch", cwd=str(project)),
        ],
    )
    dest = tmp_path / "corpus" / "claude_code" / "2.1.300"
    meta = {"source": "captured", "scrubbed": True}
    assert cap.build_corpus(raw, dest, project=project, meta=meta, no_gitleaks=True) == 4
    assert json.loads((dest / "meta.json").read_text()) == meta
    assert sorted(p.name for p in (dest / "PreToolUse").iterdir()) == [
        "bash-01.expected.json",
        "bash-01.input.json",
        "bash-02.expected.json",
        "bash-02.input.json",
    ]
    text = "".join(p.read_text() for p in dest.rglob("*.json"))
    assert str(tmp_path) not in text
    assert len(load_corpus(dest)) == 4
    for case in load_corpus(dest):
        assert case.expected == expected_case(ADAPTER, case.raw)
    assert [c.expected["inbound"] for c in load_corpus(dest)] == [
        "unknown",
        "tool_call",
        "tool_call",
        "lifecycle",
    ]
    with pytest.raises(cap.ScrubError, match="already exists"):
        cap.build_corpus(raw, dest, project=project, meta=meta)


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({}, "no raw payloads"),
        ({"a.json": "{nope"}, "is not JSON"),
        ({"a.json": "[1]"}, "not a hook payload"),
        ({"a.json": '{"x": 1}'}, "not a hook payload"),
    ],
)
def test_build_corpus_rejects_bad_raw(tmp_path: Path, files: dict[str, str], message: str) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    for name, body in files.items():
        (raw / name).write_text(body)
    with pytest.raises(cap.ScrubError, match=message):
        cap.build_corpus(raw, tmp_path / "out", project=None, meta={})
    assert not (tmp_path / "out").exists()


def test_a_canary_that_survives_the_scrub_blocks_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = CANARIES[0].marker
    # Simulate a scrubber miss: the scrub step leaves the payload as it was.
    monkeypatch.setattr(cap.Scrubber, "scrub", lambda _self, payload: dict(payload))
    raw = _raw(tmp_path, [pre_tool("Bash", {"command": f"echo {marker}"})])
    dest = tmp_path / "corpus" / "x"
    with pytest.raises(cap.ScrubError, match="canary marker"):
        cap.build_corpus(raw, dest, project=None, meta={})
    assert not dest.exists()
    assert not (tmp_path / "corpus").exists()


def test_scan_runs_gitleaks_when_present_and_reports_its_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.json").write_text("{}")
    monkeypatch.setattr(cap.shutil, "which", lambda _n: None)
    assert cap.scan(tmp_path) == [  # M2-CR-CONF-13: fails closed
        "gitleaks is not installed; install it, or pass --no-gitleaks to scan canaries only"
    ]
    assert cap.scan(tmp_path, no_gitleaks=True) == []
    assert "WARNING: gitleaks is not installed" in capsys.readouterr().err

    class Done:
        returncode = 1
        stdout = "leak found"
        stderr = ""

    monkeypatch.setattr(cap.shutil, "which", lambda _n: "/bin/gitleaks")
    monkeypatch.setattr(cap.subprocess, "run", lambda *_a, **_k: Done())
    assert cap.scan(tmp_path) == ["gitleaks exit 1: leak found"]
    Done.returncode = 0
    assert cap.scan(tmp_path) == []


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ('{"q": "files in /Users/someone/proj"}', "a.json: a real home path"),
        ('{"files in /home/someone/proj?": 1}', "a.json: a real home path"),
        ('{"d": "/private/tmp/claude-777/s/1"}', "a.json: a real temp path"),
        ('{"d": "/var/folders/xy/k9/T/f"}', "a.json: a real temp path"),
        ('{"cwd": "/home/user/project", "d": "/tmp/x/1"}', None),
    ],
)
def test_scan_fails_on_a_real_home_or_temp_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, problem: str | None
) -> None:
    """Personal paths are not secrets, so gitleaks and the canaries pass them (#244 capture)."""
    monkeypatch.setattr(cap.shutil, "which", lambda _n: None)
    (tmp_path / "a.json").write_text(body)
    assert cap.scan(tmp_path, no_gitleaks=True) == ([problem] if problem else [])


# ---- install, uninstall, record ----------------------------------------------------------------------


def test_install_and_uninstall_a_throwaway_project(tmp_path: Path) -> None:
    project = tmp_path / "throwaway"
    project.mkdir()
    out = tmp_path / "raw"
    settings = cap.install(project, out)
    assert settings == project / ".claude" / "settings.local.json"
    hooks = json.loads(settings.read_text())["hooks"]
    from agentgovern.intake.claude_code.events import EVENTS  # noqa: PLC0415

    assert set(hooks) == set(EVENTS)
    assert "capture_harness.py record" in hooks["PreToolUse"][0]["hooks"][0]["command"]
    assert out.is_dir()
    with pytest.raises(cap.ScrubError, match="already exists"):
        cap.install(project, out)
    assert cap.uninstall(project) is True
    assert not (project / ".claude").exists()
    assert cap.uninstall(project) is False


def test_uninstall_keeps_files_it_did_not_write(tmp_path: Path) -> None:
    project = tmp_path / "p"
    (project / ".claude").mkdir(parents=True)
    other = project / ".claude" / "settings.local.json"
    other.write_text('{"mine": true}')
    assert cap.uninstall(project) is False
    assert other.read_text() == '{"mine": true}'
    other.unlink()
    cap.install(project, tmp_path / "raw")
    (project / ".claude" / "keep.txt").write_text("x")
    assert cap.uninstall(project) is True
    assert (project / ".claude" / "keep.txt").exists()


def test_install_refuses_home_its_parents_and_raw_dirs_in_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "a" / "home"
    home.mkdir(parents=True)
    monkeypatch.setattr(cap.Path, "home", classmethod(lambda _c: home))
    for bad in (home, home.parent, Path(home.anchor)):
        with pytest.raises(cap.ScrubError, match="home directory or above"):
            cap.install(bad, tmp_path / "raw")
        with pytest.raises(cap.ScrubError, match="home directory or above"):
            cap.uninstall(bad)
    project = home / "project"
    project.mkdir()
    with pytest.raises(cap.ScrubError, match="outside this repository"):
        cap.install(project, ROOT / "raw")
    assert not (home / ".claude").exists()
    assert not (project / ".claude").exists()


def test_record_keeps_the_raw_payload_owner_only_and_in_order(tmp_path: Path) -> None:
    first = cap.record(tmp_path / "raw", b'{"a": 1}')
    second = cap.record(tmp_path / "raw", b'{"b": 2}')
    assert (first.name, second.name) == ("0001.json", "0002.json")
    assert first.read_bytes() == b'{"a": 1}'
    assert first.stat().st_mode & 0o777 == 0o600


def test_record_survives_two_hooks_racing_for_the_same_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parallel tool calls fire hooks at once; both read the same count, only one may win the name."""
    out = tmp_path / "raw"
    cap.record(out, b'{"a": 1}')
    real_glob = cap.Path.glob
    calls: list[int] = []

    def glob(self: Path, pattern: str) -> Any:
        calls.append(1)
        # the first listing is from before the other hook wrote 0001.json
        return iter([]) if len(calls) == 1 else real_glob(self, pattern)

    monkeypatch.setattr(cap.Path, "glob", glob)
    path = cap.record(out, b'{"b": 2}')
    assert path.name == "0002.json"
    assert (out / "0001.json").read_bytes() == b'{"a": 1}'


def test_install_does_not_take_over_an_existing_raw_dir(tmp_path: Path) -> None:
    project = tmp_path / "throwaway"
    project.mkdir()
    out = tmp_path / "existing"
    out.mkdir()
    out.chmod(0o755)
    (out / "keep.txt").write_text("x")
    with pytest.raises(cap.ScrubError, match="not empty"):
        cap.install(project, out)
    assert out.stat().st_mode & 0o777 == 0o755
    assert not (project / ".claude").exists()


def test_the_hook_command_survives_spaces_in_paths(tmp_path: Path) -> None:
    import shlex  # noqa: PLC0415

    project = tmp_path / "my project"
    project.mkdir()
    out = tmp_path / "raw captures"
    settings = cap.install(project, out)
    command = json.loads(settings.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert shlex.split(command)[-1] == str(out.resolve())
    assert cap.uninstall(project) is True


@pytest.mark.parametrize("version", ["../../escape", "a/b", "", ".hidden", "x y"])
def test_scrub_refuses_a_harness_version_that_is_not_a_plain_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], version: str
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "0001.json").write_text(json.dumps(pre_tool(cwd=str(tmp_path))))
    root = tmp_path / "corpus"
    args = ["scrub", str(raw), "--project", str(tmp_path), "--harness-version", version]
    assert cap.main([*args, "--corpus-root", str(root)]) == 1
    assert "harness version" in capsys.readouterr().err
    assert not root.exists()
    assert not (tmp_path / "escape").exists()


def test_main_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    raw = tmp_path / "raw"
    assert cap.main(["script"]) == 0
    assert "Start Claude Code" in capsys.readouterr().out
    assert cap.main(["install", str(project), "--out", str(raw)]) == 0
    assert "installed capture hooks" in capsys.readouterr().out

    class Stdin:
        buffer = type(
            "B", (), {"read": staticmethod(lambda: json.dumps(pre_tool(cwd=str(project))).encode())}
        )()

    monkeypatch.setattr(sys, "stdin", Stdin())
    assert cap.main(["record", "--out", str(raw)]) == 0
    assert capsys.readouterr().out == ""
    assert cap.main(["uninstall", str(project)]) == 0
    assert cap.main(["uninstall", str(project)]) == 0
    assert capsys.readouterr().out.split() == ["removed", "nothing", "to", "remove"]
    root = tmp_path / "corpus"
    args = [
        "scrub",
        str(raw),
        "--project",
        str(project),
        "--harness-version",
        "9.9.9",
        "--corpus-root",
        str(root),
        "--no-gitleaks",
    ]
    assert cap.main(args) == 0
    meta = json.loads((root / "claude_code" / "9.9.9" / "meta.json").read_text())
    assert meta["source"] == "captured"
    assert meta["scrubbed"] is True
    assert meta["harness_version"] == "9.9.9"
    assert meta["captured_at"].endswith("Z")
    assert cap.main(args) == 1
    assert "already exists" in capsys.readouterr().err


# ---- drift: shape comparison ------------------------------------------------------------------------------


def test_shape_lists_keys_and_types_not_values() -> None:
    shape = drift.shape_of({"a": 1, "b": {"c": "x", "d": [1, "y"]}, "e": None, "f": True, "g": 1.5})
    assert shape == {
        "a": {"number"},
        "b": {"object"},
        "b.c": {"string"},
        "b.d": {"array"},
        "b.d[]": {"number", "string"},
        "e": {"null"},
        "f": {"bool"},
        "g": {"number"},
    }


def test_groups_split_tools_but_not_mcp_tools() -> None:
    assert drift.group_of({"hook_event_name": "PreToolUse", "tool_name": "Bash"}) == "PreToolUse:Bash"
    assert drift.group_of({"hook_event_name": "PreToolUse", "tool_name": "mcp__a__b"}) == "PreToolUse"
    assert drift.group_of({"hook_event_name": "Stop"}) == "Stop"
    assert drift.group_of({}) == "?"


def test_compare_reports_added_removed_and_retyped_keys() -> None:
    base = {"Stop": {"a": {"string"}, "b": {"bool"}, "c": {"number"}}, "Only": {"x": {"string"}}}
    cand = {"Stop": {"a": {"string"}, "b": {"string"}, "d": {"string"}}, "New": {"y": {"string"}}}
    diffs, gaps = drift.compare(base, cand)
    assert diffs == [
        "Stop: key `d` is only in the capture",
        "Stop: key `c` is only in the reference",
        "Stop: `b` is string in the capture, bool in the reference",
    ]
    assert gaps == ["Only: only in the reference", "New: only in the capture"]
    assert drift.compare(base, base) == ([], [])


def _corpus(root: Path, name: str, meta: dict[str, Any], payloads: dict[str, dict[str, Any]]) -> Path:
    directory = root / name
    for label, payload in payloads.items():
        path = directory / f"{label}.input.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload))
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "meta.json").write_text(json.dumps(meta))
    return directory


REF = {"source": "synthetic-from-hooks-reference"}


def test_find_picks_the_reference_and_the_newest_capture(tmp_path: Path) -> None:
    ref = _corpus(tmp_path, "ref", REF, {})
    _corpus(tmp_path, "old", {"source": "captured", "captured_at": "2026-01-01T00:00:00Z"}, {})
    new = _corpus(tmp_path, "new", {"source": "captured", "captured_at": "2026-02-01T00:00:00Z"}, {})
    (tmp_path / "stray").mkdir()
    assert drift.find(tmp_path) == (ref, new)


def test_the_committed_reference_has_no_drift_against_itself() -> None:
    ref = ROOT / "tests" / "fixtures" / "harness" / "claude_code" / "reference-2026-12-03"
    assert drift.compare(drift.shapes(ref), drift.shapes(ref)) == ([], [])


def test_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "h"
    (root / "claude_code").mkdir(parents=True)
    args = ["--root", str(root)]
    assert drift.main(args) == 2  # no reference corpus
    assert "no reference corpus" in capsys.readouterr().err

    stop = common("Stop", stop_hook_active=False, last_assistant_message="x")
    _corpus(root / "claude_code", "ref", REF, {"Stop/a": stop})
    assert drift.main(args) == 0
    assert "nothing to compare" in capsys.readouterr().out

    same = {"source": "captured", "captured_at": "2026-02-01T00:00:00Z"}
    _corpus(root / "claude_code", "cap", same, {"Stop/a": stop})
    assert drift.main(args) == 0
    assert "no shape drift" in capsys.readouterr().out

    changed = {**stop, "stop_hook_active": "no", "new_key": 1}
    _corpus(
        root / "claude_code", "cap2", {**same, "captured_at": "2026-03-01T00:00:00Z"}, {"Stop/a": changed}
    )
    assert drift.main(args) == 1
    out = capsys.readouterr().out
    assert "key `new_key` is only in the capture" in out
    assert "`stop_hook_active` is string in the capture, bool in the reference" in out


def test_main_reports_gaps_and_unreadable_corpora(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stop = common("Stop")
    base = _corpus(tmp_path, "ref", REF, {"Stop/a": stop, "Notification/a": common("Notification")})
    cand = _corpus(
        tmp_path, "cap", {"source": "captured"}, {"Stop/a": {**stop, "extra": 1}, "Stop/b": common("Stop")}
    )
    assert drift.main(["--baseline", str(base), "--candidate", str(cand)]) == 1
    assert "Notification: only in the reference" in capsys.readouterr().out
    (cand / "Stop" / "bad.input.json").write_text("[1]")
    assert drift.main(["--baseline", str(base), "--candidate", str(cand)]) == 2
    assert "not a JSON object" in capsys.readouterr().err
    assert drift.main(["--baseline", str(base), "--candidate", str(tmp_path / "missing")]) == 2
