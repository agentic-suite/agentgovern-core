"""`agentgovern init` / `uninstall` wired to agentgovern.install (X-2), and error handling in main()."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from agentgovern import cli, doctor
from agentgovern.cli import main
from agentgovern.errors import AgentgovernError

pytestmark = pytest.mark.req("X-2", "X-9")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: False)
    return tmp_path


def snapshot(root: Path) -> dict[str, tuple[int, bytes]]:
    return {
        str(p.relative_to(root)): (p.stat().st_mode, p.read_bytes() if p.is_file() else b"")
        for p in sorted(root.rglob("*"))
    }


def test_init_dry_run_prints_plan_and_writes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = snapshot(project)
    assert main(["init", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert ".agentgovern/config.toml" in out
    assert snapshot(project) == before


def test_init_without_tty_or_yes_writes_nothing_and_fails_closed(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = snapshot(project)
    assert main(["init"]) == 4
    captured = capsys.readouterr()
    assert ".agentgovern/config.toml" in captured.out  # the plan is still shown
    assert "agentgovern init --yes" in captured.err or "--yes" in captured.err
    assert snapshot(project) == before


def test_init_yes_writes_then_uninstall_restores(project: Path) -> None:
    (project / "keep.txt").write_text("untouched")
    before = snapshot(project)
    assert main(["init", "--yes", "--profile", "compliance", "--set", "log.level=DEBUG"]) == 0
    config = (project / ".agentgovern" / "config.toml").read_text()
    assert 'posture = "strict"' in config
    assert 'level = "DEBUG"' in config
    assert main(["uninstall", "--yes"]) == 0
    after = snapshot(project)
    # uninstall never deletes the signing key (1.13): only the store and its secrets/ stay behind
    kept = {k for k in after if k not in before}
    assert {k for k in kept if not k.startswith(".agentgovern/secrets/key-")} == {
        ".agentgovern",
        ".agentgovern/secrets",
    }
    assert {k: v for k, v in after.items() if k not in kept} == before


def _policy_init_from_tools(project: Path, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``policy init --from-tools`` with the shop fixture, run in the fixture's folder like a user would."""
    tools_dir = Path(__file__).resolve().parent / "fixtures" / "decide" / "tools"
    monkeypatch.setenv("AGENTGOVERN_HOME", str(project / ".agentgovern"))
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    monkeypatch.delitem(sys.modules, "shop_tools", raising=False)
    monkeypatch.chdir(tools_dir)
    try:
        assert main(["policy", "init", "--from-tools", "shop_tools:TOOLS", "--policy", str(root)]) == 0
    finally:
        sys.modules.pop("shop_tools", None)
    monkeypatch.chdir(project)


def test_uninstall_after_policy_init_keeps_a_policy_root_that_still_loads(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """M3-CR-T49-8 (owner decision 2026-12-04): policy init's files are the owner's policy, and they
    load only with a ``policy.toml``, so uninstall keeps the scaffold ``init --posture`` wrote there too
    and names each file it keeps. Removing it would leave rules with no manifest: every call denied
    ``policy_unavailable``."""
    from agentgovern.decide.engine import Settings, Unavailable  # noqa: PLC0415 - decide is lazy
    from agentgovern.decide.policy.load import PolicyLoader  # noqa: PLC0415
    from agentgovern.decide.policy.root import resolve_root  # noqa: PLC0415

    store = project / ".agentgovern"
    root = store / "policy"
    assert main(["init", "--yes", "--posture", "balanced"]) == 0
    _policy_init_from_tools(project, root, monkeypatch)
    before = {p.name: p.read_bytes() for p in root.iterdir() if not p.name.startswith(".")}
    assert set(before) == {"policy.toml", "posture.cedar", "tools.toml", "tools.cedar"}
    capsys.readouterr()
    assert main(["uninstall", "--yes"]) == 0
    out = capsys.readouterr().out
    keep = [line for line in out.splitlines() if line.startswith("  keep ")]
    assert keep == [
        f"  keep {root}: it holds policy files agentgovern init did not write; "
        "init's policy.toml and posture.cedar stay with them so that policy still loads"
    ]
    assert f"remove {root / 'policy.toml'}" not in out
    assert f"remove {root / 'posture.cedar'}" not in out
    assert {p.name: p.read_bytes() for p in root.iterdir() if not p.name.startswith(".")} == before
    current = PolicyLoader(resolve_root(store=store, env={}), Settings(posture="balanced")).current()
    assert not isinstance(current, Unavailable), current.code
    assert current.source == "files"
    assert not (store / "install").exists()  # the install record and its backups are gone
    assert main(["uninstall", "--yes"]) == 2  # nothing left to restore


def test_uninstall_after_plain_init_posture_still_removes_the_scaffold(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no policy init, the root holds only the plan's own files: uninstall removes them as before."""
    root = project / ".agentgovern" / "policy"
    assert main(["init", "--yes", "--posture", "balanced"]) == 0
    capsys.readouterr()
    assert main(["uninstall", "--yes"]) == 0
    out = capsys.readouterr().out
    assert not [line for line in out.splitlines() if line.startswith("  keep ")]
    assert f"  remove {root / 'policy.toml'}\n" in out
    assert f"  remove {root / 'posture.cedar'}\n" in out
    assert not root.exists()


def test_policy_init_while_the_uninstall_prompt_waits_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The plan saw only init's files; policy init ran before the answer. Exit 2, nothing removed."""
    root = project / ".agentgovern" / "policy"
    assert main(["init", "--yes", "--posture", "balanced"]) == 0

    def policy_init_then_yes(_question: str) -> bool:
        _policy_init_from_tools(project, root, monkeypatch)
        return True

    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "_confirm", policy_init_then_yes)
    capsys.readouterr()
    assert main(["uninstall"]) == 2
    err = capsys.readouterr().err
    assert f"The policy root {root} changed after the plan was made. Nothing was changed." in err
    assert "Run agentgovern uninstall again to see the current plan." in err
    assert sorted(p.name for p in root.iterdir() if not p.name.startswith(".")) == [
        "policy.toml",
        "posture.cedar",
        "tools.cedar",
        "tools.toml",
    ]
    assert (project / ".agentgovern" / "install" / "manifest.json").is_file()


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root ignores directory permissions")
def test_uninstall_with_an_unreadable_policy_root_is_an_x9_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project / ".agentgovern" / "policy"
    assert main(["init", "--yes", "--posture", "balanced"]) == 0
    root.chmod(0o000)
    capsys.readouterr()
    try:
        assert main(["uninstall", "--yes"]) == 4
    finally:
        root.chmod(0o700)
    err = capsys.readouterr().err
    assert f"The policy root {root} could not be read (PermissionError). Nothing was changed." in err
    assert "internal_error" not in err
    assert (root / "policy.toml").is_file()


def test_init_posture_and_enforce(project: Path) -> None:
    assert main(["init", "--yes", "--posture", "permissive", "--enforce"]) == 0
    config = (project / ".agentgovern" / "config.toml").read_text()
    assert 'posture = "permissive"' in config
    assert "enforce = true" in config


def ledger_text(project: Path) -> str:
    return "".join(
        p.read_text(errors="replace")
        for p in sorted((project / ".agentgovern" / "ledger").rglob("*"))
        if p.is_file()
    )


def test_init_records_recorder_installed_once_for_claude_code(  # M2-CR-CC-6
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(project / "home"))
    (project / "home").mkdir()
    (project / ".claude").mkdir()
    assert main(["init", "--yes"]) == 0
    text = ledger_text(project)
    assert text.count("recorder-installed") == 1
    assert "claude_code" in text
    assert main(["init", "--yes"]) == 0
    assert ledger_text(project).count("recorder-installed") == 1  # no change, no new record


def test_uninstall_records_recorder_uninstalled_for_claude_code(  # M2-CR-CC-11
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(project / "home"))
    (project / "home").mkdir()
    (project / ".claude").mkdir()
    assert main(["init", "--yes"]) == 0
    assert "recorder-uninstalled" not in ledger_text(project)
    assert main(["uninstall", "--yes"]) == 0
    text = ledger_text(project)
    assert text.count("recorder-uninstalled") == 1
    assert text.count("recorder-installed") == 1


def test_uninstall_without_a_harness_records_no_recorder_uninstalled(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # M2-CR-CC-11
    monkeypatch.setenv("HOME", str(project / "home"))
    (project / "home").mkdir()
    assert main(["init", "--yes"]) == 0
    assert main(["uninstall", "--yes"]) == 0
    assert "recorder-uninstalled" not in ledger_text(project)


def test_init_without_a_harness_records_no_recorder_installed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # M2-CR-CC-6
    monkeypatch.setenv("HOME", str(project / "home"))
    (project / "home").mkdir()
    assert main(["init", "--yes"]) == 0
    assert "recorder-installed" not in ledger_text(project)


def test_init_enforce_writes_the_guard_hook(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # M2-CR-CC-3
    monkeypatch.setenv("HOME", str(project / "home"))
    (project / "home").mkdir()
    (project / ".claude").mkdir()
    assert main(["init", "--yes", "--enforce"]) == 0
    hooks = json.loads((project / ".claude" / "settings.local.json").read_text())["hooks"]
    assert hooks["PreToolUse"][0]["hooks"][0]["onFailure"] == "block"


def test_tty_confirmation_declined_writes_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    before = snapshot(project)
    assert main(["init"]) == 4
    assert snapshot(project) == before


def test_tty_confirmation_accepted_writes(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    assert main(["init"]) == 0
    assert (project / ".agentgovern" / "config.toml").is_file()


def test_uninstall_with_nothing_installed(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["uninstall", "--yes"])
    assert code != 0
    assert capsys.readouterr().err.count(".") >= 3  # three-sentence message


def test_bad_set_value_is_usage_error(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", "--yes", "--set", "nonsense"]) == 2
    assert "key=value" in capsys.readouterr().err
    assert main(["init", "--yes", "--set", "policy.nope=1"]) == 2
    assert "policy.nope" in capsys.readouterr().err


def test_errors_print_the_json_envelope_when_json_is_set(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(**_kw: object) -> object:
        raise AgentgovernError("config_invalid", what="Bad", now="Nothing ran", next_step="Fix it")

    monkeypatch.setattr(doctor, "build_context", boom)
    assert main(["doctor", "--json"]) == 2
    doc = json.loads(capsys.readouterr().err)
    assert doc["error"]["reason"] == "config_invalid"
    assert main(["doctor"]) == 2
    assert capsys.readouterr().err.strip() == "Bad. Nothing ran. Fix it."


def test_set_values_parse_as_toml_scalars() -> None:
    assert cli._parse_set(["a.b=1", "a.c=true", "a.d=x y", 'a.e="q"']) == {
        "a.b": 1,
        "a.c": True,
        "a.d": "x y",
        "a.e": "q",
    }


def _explode(**_kw: object) -> object:
    raise ValueError("boom with secret AKIAIOSFODNN7EXAMPLE inside")


def test_unexpected_exception_is_internal_error_without_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AGENTGOVERN_DEBUG", raising=False)
    monkeypatch.setattr(doctor, "build_context", _explode)
    assert main(["doctor"]) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "AKIAIOSFODNN7EXAMPLE" not in err
    assert "ValueError" in err
    assert err.count(".") >= 3
    assert "AGENTGOVERN_DEBUG" in err


def test_unexpected_exception_prints_the_json_envelope(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(doctor, "build_context", _explode)
    assert main(["doctor", "--json"]) == 1
    doc = json.loads(capsys.readouterr().err)
    assert doc["error"]["reason"] == "internal_error"
    assert doc["error"]["name"] == "INTERNAL"


def test_debug_env_prints_a_redacted_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AGENTGOVERN_DEBUG", "1")
    monkeypatch.setattr(doctor, "build_context", _explode)
    assert main(["doctor"]) == 1
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert "_explode" in err
    assert "AKIAIOSFODNN7EXAMPLE" not in err


def test_keyboard_interrupt_and_system_exit_are_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(**_kw: object) -> object:
        raise KeyboardInterrupt

    monkeypatch.setattr(doctor, "build_context", interrupt)
    with pytest.raises(KeyboardInterrupt):
        main(["doctor"])


def test_declined_prompt_exits_fail_closed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    before = snapshot(project)
    assert main(["init"]) == 4
    err = capsys.readouterr().err
    assert "nothing was written" in err.lower()
    assert snapshot(project) == before
    assert main(["init", "--yes"]) == 0
    assert main(["uninstall"]) == 4
    assert "nothing was" in capsys.readouterr().err.lower()
    assert (project / ".agentgovern" / "config.toml").is_file()


def test_home_flag_reaches_doctor(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def spy(**kw: object) -> object:
        seen.update(kw)
        raise AgentgovernError("config_invalid", what="Stop", now="Nothing ran", next_step="Fix it")

    monkeypatch.setattr(doctor, "build_context", spy)
    assert main(["doctor", "--home", str(tmp_path)]) == 2
    assert seen["flag"] == tmp_path
    seen.clear()
    assert main(["doctor"]) == 2
    assert seen["flag"] is None
