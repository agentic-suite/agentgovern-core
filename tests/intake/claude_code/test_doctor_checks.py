"""2.21 `doctor` Claude Code checks (design/intake.md §23, X-3). Fixture directories and a fake probe only."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from agentgovern import doctor
from agentgovern.clock import FakeClock
from agentgovern.doctor import DoctorContext, build_context
from agentgovern.intake.claude_code import health, install

pytestmark = pytest.mark.req("X-3")


def make_ctx(tmp_path: Path, **kw: Any) -> DoctorContext:
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    home.mkdir(exist_ok=True)
    proj.mkdir(exist_ok=True)
    env = {"AGENTGOVERN_HOME": str(tmp_path / "store"), "XDG_RUNTIME_DIR": str(tmp_path / "run")}
    return build_context(env=env, cwd=proj, home=home, clock=FakeClock(), system=None, **kw)


def run(ctx: DoctorContext, check_id: str) -> doctor.CheckResult:
    return next(r for r in doctor.run_checks(ctx) if r.id == check_id)


def write_hooks(ctx: DoctorContext, *, enforce: bool = False, drop: str | None = None) -> Path:
    path = install.settings_path(ctx.cwd)
    store = ctx.cwd / ".agentgovern"
    data = json.loads(install.build_settings(None, store=store, enforce=enforce, path=path))
    if drop:
        del data["hooks"][drop]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def with_enforce(ctx: DoctorContext) -> DoctorContext:
    assert ctx.config is not None
    cap = ctx.config.config.capture.model_copy(update={"enforce": True})
    cfg = SimpleNamespace(config=SimpleNamespace(capture=cap))
    return replace(ctx, config=cast(Any, cfg))


# --- installed ---------------------------------------------------------------------------------


def test_installed_ok_warn_and_fail(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path)
    assert run(ctx, "hooks.claude_code.installed").status == "warn"
    write_hooks(ctx)
    assert run(ctx, "hooks.claude_code.installed").status == "ok"
    write_hooks(ctx, drop="Stop")
    res = run(ctx, "hooks.claude_code.installed")
    assert res.status == "fail"
    assert "Stop" in res.detail


def test_installed_guard_required_when_enforcing(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path)
    write_hooks(ctx)
    assert run(with_enforce(ctx), "hooks.claude_code.installed").status == "fail"
    write_hooks(ctx, enforce=True)
    assert run(with_enforce(ctx), "hooks.claude_code.installed").status == "ok"


def test_installed_ignores_unreadable_and_foreign_entries(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path)
    user = ctx.home / ".claude" / "settings.json"
    user.parent.mkdir(parents=True)
    user.write_text("not json")
    local = install.settings_path(ctx.cwd)
    local.parent.mkdir(parents=True)
    local.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"command": "other"}]}, "x"], "Bad": 1}}))
    assert run(ctx, "hooks.claude_code.installed").status == "warn"
    local.write_text(json.dumps({"hooks": {"Stop": 1}}))
    assert run(ctx, "hooks.claude_code.installed").status == "warn"
    local.write_text("[1]")
    assert run(ctx, "hooks.claude_code.installed").status == "warn"


def test_user_scope_file_counts(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path)
    user = ctx.home / ".claude" / "settings.json"
    user.parent.mkdir(parents=True)
    user.write_bytes(install.build_settings(None, store=tmp_path, enforce=False, path=user))
    assert run(ctx, "hooks.claude_code.installed").status == "ok"


# --- effective: the managed-policy fixture ------------------------------------------------------


@pytest.mark.parametrize("key", ["allowManagedHooksOnly", "disableAllHooks"])
def test_managed_policy_is_never_shown_as_installed(tmp_path: Path, key: str) -> None:
    managed = tmp_path / "managed"
    managed.mkdir()
    (managed / "managed-settings.json").write_text(json.dumps({key: True}))
    ctx = make_ctx(tmp_path, managed_dirs=(managed,))
    write_hooks(ctx)
    res = run(ctx, "hooks.claude_code.effective")
    assert res.status == "fail"
    assert "blocked by managed policy" in res.detail
    assert key in res.detail


def test_managed_dropin_directory_is_read(tmp_path: Path) -> None:
    managed = tmp_path / "managed"
    (managed / "managed-settings.d").mkdir(parents=True)
    (managed / "managed-settings.d" / "10-a.json").write_text(json.dumps({"disableAllHooks": True}))
    (managed / "managed-settings.d" / "20-b.json").write_text(json.dumps({"disableAllHooks": False}))
    ctx = make_ctx(tmp_path, managed_dirs=(managed,))
    assert run(ctx, "hooks.claude_code.effective").status == "fail"


def test_managed_ok_unreadable_and_absent(tmp_path: Path) -> None:
    managed = tmp_path / "managed"
    managed.mkdir()
    ctx = make_ctx(tmp_path, managed_dirs=(managed,))
    res = run(ctx, "hooks.claude_code.effective")
    assert res.status == "ok"
    assert "server-managed" in res.detail
    (managed / "managed-settings.json").write_text(json.dumps({"disableAllHooks": False}))
    assert run(ctx, "hooks.claude_code.effective").status == "ok"
    (managed / "managed-settings.json").write_text("{")
    res = run(ctx, "hooks.claude_code.effective")
    assert res.status == "warn"
    assert res.detail.startswith("unknown")
    (managed / "managed-settings.json").write_text("[]")
    assert run(ctx, "hooks.claude_code.effective").status == "warn"


def test_default_managed_dirs() -> None:
    assert health.default_managed_dirs("darwin") == (Path("/Library/Application Support/ClaudeCode"),)
    assert health.default_managed_dirs("linux") == (Path("/etc/claude-code"),)
    assert health.default_managed_dirs("win32") == ()


# --- version -----------------------------------------------------------------------------------


def probe(value: str | None) -> Any:
    return lambda: value


def test_version_states(tmp_path: Path) -> None:
    check = "hooks.claude_code.version"
    assert run(make_ctx(tmp_path, claude_probe=probe("2.1.300")), check).status == "ok"
    unknown = run(make_ctx(tmp_path, claude_probe=probe(None)), check)
    assert (unknown.status, unknown.detail.startswith("unknown")) == ("warn", True)
    assert run(make_ctx(tmp_path, claude_probe=probe("not-a-version")), check).status == "warn"
    old = make_ctx(tmp_path, claude_probe=probe("2.0.1"))
    assert run(old, check).status == "warn"
    assert run(with_enforce(old), check).status == "fail"
    new = make_ctx(tmp_path, claude_probe=probe("3.0.0"))
    res = run(with_enforce(new), check)
    assert res.status == "warn"
    assert "adapter_degraded" in res.detail


# --- langgraph version (design §23) -------------------------------------------------------------


def lg(langgraph: str | None, prebuilt: str | None = "1.1.3") -> Any:
    return lambda: {"langgraph": langgraph, "langgraph-prebuilt": prebuilt}


def test_langgraph_version_states(tmp_path: Path) -> None:  # M2-CR-CC-5
    check = "adapters.langgraph.version"
    assert run(make_ctx(tmp_path, langgraph_versions=lg("1.2.24")), check).status == "ok"
    old = run(make_ctx(tmp_path, langgraph_versions=lg("1.2.0")), check)
    assert (old.status, "adapter_degraded" in old.detail) == ("warn", True)
    assert run(make_ctx(tmp_path, langgraph_versions=lg("1.3.0")), check).status == "warn"
    assert run(make_ctx(tmp_path, langgraph_versions=lg("1.2.30", "2.0.0")), check).status == "warn"
    assert run(make_ctx(tmp_path, langgraph_versions=lg(None, None)), check).status == "ok"
    assert run(make_ctx(tmp_path, langgraph_versions=lg("1.2.30", None)), check).status == "warn"


def test_langgraph_degraded_never_fails_doctor(tmp_path: Path) -> None:  # M2-CR-CC-5
    ctx = with_enforce(make_ctx(tmp_path, langgraph_versions=lg("9.9.9")))
    assert run(ctx, "adapters.langgraph.version").status == "warn"


# --- drift -------------------------------------------------------------------------------------


def spool_frame(ctx: DoctorContext, n: int, raw: object) -> None:
    d = ctx.store.path / "spool" / "hook"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{1000000000000 + n}-1-{n:020x}.frame").write_text(json.dumps({"payload": {"raw": raw}}))


def test_drift(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path)
    assert run(ctx, "hooks.claude_code.drift").status == "ok"
    spool_frame(ctx, 1, {"session_id": "s", "hook_event_name": "Stop"})
    assert run(ctx, "hooks.claude_code.drift").status == "ok"
    spool_frame(ctx, 2, {"session_id": "s", "brand_new_field": 1})
    spool_frame(ctx, 3, ["not", "an", "object"])
    d = ctx.store.path / "spool" / "hook"
    (d / "1000000000009-1-ffffffffffffffffffff.frame").write_text("garbage")
    res = run(ctx, "hooks.claude_code.drift")
    assert res.status == "warn"
    assert "brand_new_field" in res.detail


def test_drift_looks_only_at_the_last_100_frames(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path)
    spool_frame(ctx, 0, {"old_field": 1})
    for n in range(1, 101):
        spool_frame(ctx, n, {"session_id": "s"})
    assert run(ctx, "hooks.claude_code.drift").status == "ok"


# --- probe -------------------------------------------------------------------------------------


def test_parse_version() -> None:
    assert health.parse_version("2.1.300 (Claude Code)") == "2.1.300"
    assert health.parse_version("nothing") is None


def test_probe_uses_an_argument_list_and_a_two_second_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kw: Any) -> Any:
        seen.update(argv=argv, **kw)
        return SimpleNamespace(returncode=0, stdout="2.1.300 (Claude Code)\n")

    monkeypatch.setattr(shutil, "which", lambda _n: "/fake/claude")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert health.probe_claude_version() == "2.1.300"
    assert seen["argv"] == ["/fake/claude", "--version"]
    assert seen["timeout"] == 2
    assert "shell" not in seen


def test_probe_failures_are_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _n: None)
    assert health.probe_claude_version() is None
    monkeypatch.setattr(shutil, "which", lambda _n: "/fake/claude")

    def timeout(*_a: object, **_k: object) -> Any:
        raise subprocess.TimeoutExpired("claude", 2)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert health.probe_claude_version() is None
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="2.1.300"))
    assert health.probe_claude_version() is None
