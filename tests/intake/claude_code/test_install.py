"""2.5 Claude Code hook install planner (design/intake.md §9.3, Q4, Q5, Q21). Temp dirs only."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

import pytest

from agentgovern import install
from agentgovern.errors import AgentgovernError
from agentgovern.intake.claude_code import install as cc
from agentgovern.intake.claude_code.events import EVENTS

pytestmark = pytest.mark.req("IN-10", "IN-12")


def no_confirm(_: str) -> bool:  # pragma: no cover - never asked with yes=True
    raise AssertionError("asked")


def run_init(project: Path, **kwargs: object) -> None:
    plan = install.plan_init(project_dir=project, profile="solo", overrides={})
    install.apply_init(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    p = tmp_path / "proj"
    (p / ".claude").mkdir(parents=True)
    return p


def settings(project: Path) -> dict[str, object]:
    return json.loads((project / ".claude" / "settings.local.json").read_text())  # type: ignore[no-any-return]


def test_it_is_registered_and_plans_nothing_for_a_project_without_claude_code(tmp_path: Path) -> None:
    assert install.HARNESS_PLANNERS
    bare = tmp_path / "bare"
    bare.mkdir()
    plan = install.plan_init(project_dir=bare, profile="solo", overrides={})
    assert [w.path.name for w in plan.writes] == ["config.toml"]
    (bare / "CLAUDE.md").write_text("x")
    plan = install.plan_init(project_dir=bare, profile="solo", overrides={})
    assert [w.path.name for w in plan.writes] == ["config.toml", "settings.local.json"]


def test_record_mode_has_one_async_entry_per_event(project: Path) -> None:
    run_init(project)
    data = settings(project)
    hooks = data["hooks"]
    assert isinstance(hooks, dict)
    assert set(hooks) == set(EVENTS)
    for name, groups in hooks.items():
        (entry,) = groups[0]["hooks"]
        assert entry["async"] is True, name
        assert "onFailure" not in entry
        parts = shlex.split(entry["command"])
        assert parts[1:6] == ["-I", "-m", "agentgovern.intake.hookclient", "claude_code", "record"]
        assert parts[parts.index("--store") + 1] == str(project / ".agentgovern")
    assert (project / ".claude" / "settings.local.json").stat().st_mode & 0o077 == 0


def test_enforce_makes_pretooluse_the_sync_guard_with_onfailure_block(project: Path) -> None:
    path = project / ".claude" / "settings.local.json"
    (write,) = cc.plan_hooks(project, "solo", enforce=True)
    path.write_bytes(write.new_bytes)
    hooks = settings(project)["hooks"]
    assert isinstance(hooks, dict)
    (guard,) = hooks["PreToolUse"][0]["hooks"]
    assert guard["timeout"] == 5
    assert guard["onFailure"] == "block"
    assert "async" not in guard
    assert shlex.split(guard["command"])[5] == "guard"
    (other,) = hooks["PostToolUse"][0]["hooks"]
    assert other["async"] is True


def test_other_settings_and_hooks_are_kept_and_init_twice_does_not_duplicate(project: Path) -> None:
    path = project / ".claude" / "settings.local.json"
    mine: dict[str, Any] = {
        "permissions": {"allow": ["Bash(ls)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}]},
    }
    path.write_text(json.dumps(mine))
    first = cc.build_settings(path.read_bytes(), store=project / ".agentgovern", enforce=False, path=path)
    second = cc.build_settings(first, store=project / ".agentgovern", enforce=False, path=path)
    assert first == second
    data: dict[str, Any] = json.loads(first)
    assert data["permissions"] == mine["permissions"]
    assert data["hooks"]["PreToolUse"][0] == mine["hooks"]["PreToolUse"][0]
    assert len(data["hooks"]["PreToolUse"]) == 2
    assert len(cc.entries(data)) == len(EVENTS)


def test_uninstall_restores_the_settings_file_byte_for_byte(project: Path) -> None:
    path = project / ".claude" / "settings.local.json"
    original = b'{ "permissions":{"deny":["Read(.env)"]},\n  "x": 1 }\n'
    path.write_bytes(original)
    path.chmod(0o600)
    run_init(project)
    assert path.read_bytes() != original
    install.apply_uninstall(
        install.plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm
    )
    assert path.read_bytes() == original


def test_uninstall_removes_a_settings_file_init_created(project: Path) -> None:
    path = project / ".claude" / "settings.local.json"
    run_init(project)
    assert path.exists()
    install.apply_uninstall(
        install.plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm
    )
    assert not path.exists()


@pytest.mark.parametrize(
    "content",
    [b"{not json", b"[1]", b'{"hooks": []}', b'{"hooks": {"PreToolUse": {}}}'],
)
def test_an_unreadable_settings_file_is_a_conflict_and_never_overwritten(
    project: Path, content: bytes
) -> None:
    path = project / ".claude" / "settings.local.json"
    path.write_bytes(content)
    with pytest.raises(AgentgovernError) as exc:
        install.plan_init(project_dir=project, profile="solo", overrides={})
    assert exc.value.reason == "init_conflict"
    assert path.read_bytes() == content


def test_an_empty_settings_file_is_treated_as_new(project: Path) -> None:
    path = project / ".claude" / "settings.local.json"
    path.write_bytes(b"  \n")
    assert "hooks" in json.loads(
        cc.build_settings(path.read_bytes(), store=project, enforce=False, path=path)
    )


def test_user_scope_targets_the_home_settings_file_without_reading_or_writing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (write,) = cc.plan_hooks(tmp_path / "proj", "solo", scope="user")
    assert write.path == tmp_path / ".claude" / "settings.json"
    assert write.action == "create"
    assert not write.path.exists()


def uninstall(project: Path) -> None:
    install.apply_uninstall(
        install.plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm
    )


def test_uninstall_works_when_the_settings_file_was_since_broken(project: Path) -> None:  # M2-CR-CC-1
    path = project / ".claude" / "settings.local.json"
    original = b'{"x": 1}\n'
    path.write_bytes(original)
    path.chmod(0o600)
    run_init(project)
    path.write_bytes(b"{ broken by hand")
    uninstall(project)
    assert path.read_bytes() == original


def test_uninstall_works_after_claude_code_files_were_deleted(project: Path) -> None:  # M2-CR-CC-1
    run_init(project)
    (project / ".claude" / "settings.local.json").unlink()
    (project / ".claude").rmdir()
    uninstall(project)
    assert not (project / ".agentgovern").exists()


def test_only_our_entry_is_dropped_from_a_group_that_also_holds_a_user_hook(
    project: Path,
) -> None:  # M2-CR-CC-2
    path = project / ".claude" / "settings.local.json"
    store = project / ".agentgovern"
    data: dict[str, Any] = json.loads(cc.build_settings(None, store=store, enforce=False, path=path))
    data["hooks"]["PreToolUse"][0]["hooks"].insert(0, {"type": "command", "command": "echo mine"})
    second = json.loads(cc.build_settings(json.dumps(data).encode(), store=store, enforce=False, path=path))
    commands = [h["command"] for g in second["hooks"]["PreToolUse"] for h in g["hooks"]]
    assert "echo mine" in commands
    assert sum(cc.MARKER in c for c in commands) == 1


def test_a_project_with_only_claude_md_gets_its_claude_dir_and_uninstall_removes_it(
    tmp_path: Path,
) -> None:  # M2-CR-CC-7
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "CLAUDE.md").write_text("x")
    run_init(bare)
    assert (bare / ".claude" / "settings.local.json").is_file()
    uninstall(bare)
    assert not (bare / ".claude").exists()
    assert (bare / "CLAUDE.md").read_text() == "x"


def test_init_enforce_plans_the_guard_hook(project: Path) -> None:  # M2-CR-CC-3
    plan = install.plan_init(project_dir=project, profile="solo", overrides={"capture.enforce": True})
    (write,) = [w for w in plan.writes if w.path.name == "settings.local.json"]
    guard = json.loads(write.new_bytes)["hooks"]["PreToolUse"][0]["hooks"][0]
    assert guard["onFailure"] == "block"
    assert shlex.split(guard["command"])[5] == "guard"


def test_init_without_enforce_plans_record_mode_only(project: Path) -> None:  # M2-CR-CC-3
    plan = install.plan_init(project_dir=project, profile="solo", overrides={})
    (write,) = [w for w in plan.writes if w.path.name == "settings.local.json"]
    assert "onFailure" not in json.dumps(json.loads(write.new_bytes))
