"""0.14 Consent-first init / uninstall (X-2, design base §12.3 and §8.3)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import pytest

from agentgovern import install
from agentgovern.config import load_config, parse_toml
from agentgovern.decide.posture import scaffold
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.install import (
    PROFILES,
    apply_init,
    apply_uninstall,
    plan_init,
    plan_uninstall,
    render_plan,
)
from tests.canary import CANARIES

pytestmark = pytest.mark.req("X-2")

Snapshot = dict[str, tuple[str, int, bytes | None]]


ROOT_SKIP = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions (no-network job runs under unshare -r)"
)


def snapshot(root: Path) -> Snapshot:
    out: Snapshot = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        kind = "d" if stat.S_ISDIR(info.st_mode) else "f"
        data = None if kind == "d" else path.read_bytes()
        out[str(path.relative_to(root))] = (kind, stat.S_IMODE(info.st_mode), data)
    return out


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def no_confirm(_prompt: str) -> bool:  # pragma: no cover - must never be called
    raise AssertionError("confirm must not be asked")


def init(project: Path, **kwargs: object) -> install.Plan:
    return plan_init(project_dir=project, profile="solo", overrides={}, **kwargs)  # type: ignore[arg-type]


def run_init(project: Path, profile: str = "solo") -> None:
    plan = plan_init(project_dir=project, profile=profile, overrides={})
    apply_init(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)


def run_uninstall(project: Path) -> install.Result:
    return apply_uninstall(plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    p = tmp_path / "proj"
    p.mkdir()
    return p


def preexisting_config(project: Path, mode: int = 0o644) -> bytes:
    store = project / ".agentgovern"
    store.mkdir(mode=0o755)
    data = b'# mine\n[log]\nlevel = "ERROR"\n\xff\xfe odd bytes\r\n'
    cfg = store / "config.toml"
    cfg.write_bytes(data)
    cfg.chmod(mode)
    return data


# ---------------------------------------------------------------------------- plan


def test_plan_lists_every_path_and_writes_nothing(project: Path) -> None:
    before = snapshot(project)
    plan = init(project)
    assert snapshot(project) == before
    assert [(w.path, w.action) for w in plan.writes] == [(project / ".agentgovern" / "config.toml", "create")]
    assert plan.writes[0].old_bytes is None
    text = render_plan(plan)
    assert str(project / ".agentgovern" / "config.toml") in text
    for d in plan.new_dirs:
        assert str(d) in text
    assert "create" in text
    assert "+# agentgovern config" in text


def test_plan_is_modify_with_diff_for_existing_file(project: Path) -> None:
    old = preexisting_config(project)
    plan = init(project)
    (write,) = plan.writes
    assert write.action == "modify"
    assert write.old_bytes == old
    assert "-# mine" in write.diff
    assert "+# agentgovern config" in write.diff
    assert "modify" in render_plan(plan)


def test_plan_has_no_new_store_dirs_when_store_exists(project: Path) -> None:
    run_init(project)
    plan = init(project)
    assert plan.new_dirs == ()
    assert plan.writes[0].action == "modify"
    assert plan.writes[0].diff == ""
    assert "no changes" in render_plan(plan)


def test_posture_and_overrides_win_over_profile(project: Path) -> None:
    plan = plan_init(
        project_dir=project,
        profile="compliance",
        posture="permissive",
        overrides={"capture.enforce": True, "service.health_port": 9200, "log.level": "DEBUG"},
    )
    cfg = load_cfg_bytes(plan.writes[0].new_bytes)
    assert cfg["policy"]["posture"] == "permissive"
    assert cfg["capture"]["enforce"] is True
    assert cfg["service"]["health_port"] == 9200
    assert cfg["log"]["level"] == "DEBUG"
    assert b"profile: compliance" in plan.writes[0].new_bytes


def load_cfg_bytes(data: bytes) -> dict[str, dict[str, object]]:
    return parse_toml(data.decode())


def test_override_value_kinds_and_nested_tables(project: Path) -> None:
    plan = plan_init(
        project_dir=project,
        profile="solo",
        overrides={
            "approval.class.irreversible.ttl": 120,
            "redaction.extra_key_names": ["tok", 'we"ird'],
            "agent.name": "dev:one",
        },
    )
    text = plan.writes[0].new_bytes.decode()
    assert "[approval.class.irreversible]" in text
    cfg = load_cfg_bytes(plan.writes[0].new_bytes)
    assert cfg["redaction"]["extra_key_names"] == ["tok", 'we"ird']


def test_every_profile_produces_a_valid_config(project: Path, tmp_path: Path) -> None:
    assert set(PROFILES) == {"solo", "team", "compliance", "ci"}
    for name in PROFILES:
        plan = plan_init(project_dir=project, profile=name, overrides={})
        cfg_file = tmp_path / f"{name}.toml"
        cfg_file.write_bytes(plan.writes[0].new_bytes)
        eff = load_config(system=None, user=None, project=cfg_file, env={}, flags={})
        assert eff.config.policy.posture in {"strict", "balanced", "permissive"}
    assert PROFILES["compliance"]["policy.posture"] == "strict"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"profile": "nope", "overrides": {}}, "config_invalid"),
        ({"profile": "solo", "overrides": {"bad key": 1}}, "config_invalid"),
        ({"profile": "solo", "overrides": {"log.level": 1.5}}, "config_invalid"),
        ({"profile": "solo", "overrides": {"log": 1, "log.level": "INFO"}}, "config_invalid"),
        ({"profile": "solo", "overrides": {"log.nope": 1}}, "config_unknown_key"),
        ({"profile": "solo", "overrides": {"agent.name": "ghp_" + "a" * 36}}, "config_secret_literal"),
        ({"profile": "solo", "posture": "wild", "overrides": {}}, "config_invalid"),
    ],
)
def test_invalid_plan_inputs_are_refused_before_any_write(
    project: Path, kwargs: dict[str, object], reason: str
) -> None:
    before = snapshot(project)
    with pytest.raises(AgentgovernError) as exc:
        plan_init(project_dir=project, **kwargs)  # type: ignore[arg-type]
    assert exc.value.reason == reason
    assert snapshot(project) == before


def test_conflict_when_target_is_not_a_regular_file(project: Path) -> None:
    store = project / ".agentgovern"
    store.mkdir()
    (store / "config.toml").mkdir()
    with pytest.raises(AgentgovernError) as exc:
        init(project)
    assert exc.value.reason == "init_conflict"


def test_conflict_when_target_is_a_symlink(project: Path) -> None:
    store = project / ".agentgovern"
    store.mkdir()
    (project / "elsewhere").write_text("x")
    (store / "config.toml").symlink_to(project / "elsewhere")
    with pytest.raises(AgentgovernError) as exc:
        init(project)
    assert exc.value.reason == "init_conflict"


# ---------------------------------------------------------------------------- consent


def test_dry_run_writes_nothing(project: Path) -> None:
    preexisting_config(project)
    before = snapshot(project)
    res = apply_init(init(project), is_tty=True, yes=True, dry_run=True, confirm=no_confirm)
    assert snapshot(project) == before
    assert res.dry_run
    assert not res.applied
    # dry run also wins over a missing TTY
    res = apply_init(init(project), is_tty=False, yes=False, dry_run=True, confirm=no_confirm)
    assert snapshot(project) == before
    assert res.dry_run


def test_dry_run_on_fresh_project_creates_no_store(project: Path) -> None:
    before = snapshot(project)
    apply_init(init(project), is_tty=False, yes=False, dry_run=True, confirm=no_confirm)
    assert snapshot(project) == before
    assert not (project / ".agentgovern").exists()


def test_no_tty_without_yes_writes_nothing_and_exits_4(project: Path) -> None:
    before = snapshot(project)
    with pytest.raises(AgentgovernError) as exc:
        apply_init(init(project), is_tty=False, yes=False, dry_run=False, confirm=no_confirm)
    assert exc.value.reason == "confirmation_required"
    assert exc.value.code == ExitCode.FAIL_CLOSED
    assert int(exc.value.code) == 4
    assert snapshot(project) == before


def test_tty_declined_writes_nothing(project: Path) -> None:
    before = snapshot(project)
    asked: list[str] = []

    def decline(prompt: str) -> bool:
        asked.append(prompt)
        return False

    res = apply_init(init(project), is_tty=True, yes=False, dry_run=False, confirm=decline)
    assert len(asked) == 1
    assert not res.applied
    assert not res.dry_run
    assert snapshot(project) == before


def test_tty_accepted_writes(project: Path) -> None:
    res = apply_init(init(project), is_tty=True, yes=False, dry_run=False, confirm=lambda _p: True)
    assert res.applied
    assert (project / ".agentgovern" / "config.toml").is_file()


def test_yes_writes_without_a_tty_and_without_asking(project: Path) -> None:
    res = apply_init(init(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    assert res.applied
    assert res.paths == (project / ".agentgovern" / "config.toml",)


# ---------------------------------------------------------------------------- written state


def test_modes_are_owner_only_and_config_validates(project: Path) -> None:
    old = os.umask(0)
    try:
        run_init(project)
    finally:
        os.umask(old)
    store = project / ".agentgovern"
    assert mode_of(store) == 0o700
    for d in ("logs", "registry", "install", "install/files"):
        assert mode_of(store / d) == 0o700
    for f in ("config.toml", "install/manifest.json"):
        assert mode_of(store / f) == 0o600
    assert mode_of(store / "install" / "files") == 0o700
    eff = load_config(system=None, user=None, project=store / "config.toml", env={}, flags={})
    assert eff.config.policy.posture == "balanced"
    text = (store / "config.toml").read_text()
    assert text.startswith("# agentgovern config")


def test_manifest_records_prior_state(project: Path) -> None:
    old = preexisting_config(project, mode=0o640)
    run_init(project)
    store = project / ".agentgovern"
    manifest = json.loads((store / "install" / "manifest.json").read_text())
    (entry,) = manifest["entries"]
    assert entry["path"] == ".agentgovern/config.toml"
    assert entry["existed"] is True
    assert entry["mode"] == 0o640
    assert entry["digest"] == "sha256:" + hashlib.sha256(old).hexdigest()
    backup = store / "install" / entry["backup"]
    assert backup.read_bytes() == old
    assert mode_of(backup) == 0o600


def test_manifest_for_created_file(project: Path) -> None:
    run_init(project)
    manifest = json.loads((project / ".agentgovern" / "install" / "manifest.json").read_text())
    (entry,) = manifest["entries"]
    assert entry == {"backup": None, "digest": None, "existed": False, "mode": None, "path": entry["path"]}
    assert ".agentgovern" in manifest["created_dirs"]


# ---------------------------------------------------------------------------- uninstall


def test_uninstall_restores_preexisting_config_byte_for_byte_with_mode(project: Path) -> None:
    old = preexisting_config(project, mode=0o644)
    before = snapshot(project)
    run_init(project)
    assert (project / ".agentgovern" / "config.toml").read_bytes() != old
    res = run_uninstall(project)
    assert res.applied
    assert snapshot(project) == before
    assert mode_of(project / ".agentgovern" / "config.toml") == 0o644


def test_uninstall_removes_everything_init_created(project: Path) -> None:
    before = snapshot(project)
    run_init(project)
    res = run_uninstall(project)
    assert snapshot(project) == before
    assert not (project / ".agentgovern").exists()
    assert res.kept == ()


def test_uninstall_keeps_non_empty_dirs_and_foreign_files(project: Path) -> None:
    run_init(project)
    store = project / ".agentgovern"
    (store / "logs" / "agentgovern.log").write_text("keep me")
    res = run_uninstall(project)
    assert (store / "logs" / "agentgovern.log").read_text() == "keep me"
    assert not (store / "config.toml").exists()
    assert not (store / "install").exists()
    assert store / "logs" in res.kept
    assert store in res.kept


def test_uninstall_when_store_existed_leaves_it(project: Path) -> None:
    (project / ".agentgovern").mkdir()
    run_init(project)
    run_uninstall(project)
    store = project / ".agentgovern"
    assert store.is_dir()
    assert sorted(p.name for p in store.iterdir()) == []


def test_double_init_then_uninstall_restores_the_original(project: Path) -> None:
    old = preexisting_config(project, mode=0o644)
    before = snapshot(project)
    run_init(project, "solo")
    run_init(project, "ci")
    manifest = json.loads((project / ".agentgovern" / "install" / "manifest.json").read_text())
    (entry,) = manifest["entries"]
    assert entry["existed"] is True
    run_uninstall(project)
    assert snapshot(project) == before
    assert (project / ".agentgovern" / "config.toml").read_bytes() == old


def test_double_init_on_fresh_project_uninstalls_to_nothing(project: Path) -> None:
    before = snapshot(project)
    run_init(project, "solo")
    run_init(project, "team")
    assert b"profile: team" in (project / ".agentgovern" / "config.toml").read_bytes()
    run_uninstall(project)
    assert snapshot(project) == before


def test_uninstall_without_manifest_is_refused(project: Path) -> None:
    (project / ".agentgovern").mkdir()
    with pytest.raises(AgentgovernError) as exc:
        plan_uninstall(project)
    assert exc.value.reason == "uninstall_nothing_to_restore"


def test_uninstall_consent_rules(project: Path) -> None:
    run_init(project)
    before = snapshot(project)
    plan = plan_uninstall(project)
    res = apply_uninstall(plan, is_tty=False, yes=False, dry_run=True, confirm=no_confirm)
    assert res.dry_run
    assert snapshot(project) == before
    with pytest.raises(AgentgovernError) as exc:
        apply_uninstall(plan, is_tty=False, yes=False, dry_run=False, confirm=no_confirm)
    assert exc.value.code == ExitCode.FAIL_CLOSED
    assert snapshot(project) == before
    res = apply_uninstall(plan, is_tty=True, yes=False, dry_run=False, confirm=lambda _p: False)
    assert not res.applied
    assert snapshot(project) == before
    res = apply_uninstall(plan, is_tty=True, yes=False, dry_run=False, confirm=lambda _p: True)
    assert res.applied
    assert not (project / ".agentgovern").exists()


def test_uninstall_plan_render_shows_restore_and_remove(project: Path) -> None:
    preexisting_config(project)
    run_init(project)
    text = render_plan(plan_uninstall(project))
    assert "restore" in text
    assert "manifest.json" in text
    fresh = project.parent / "fresh"
    fresh.mkdir()
    run_init(fresh)
    text = render_plan(plan_uninstall(fresh))
    assert "remove" in text
    assert "-# agentgovern config" in text


def test_uninstall_when_file_already_gone_or_changed(project: Path) -> None:
    preexisting_config(project)
    run_init(project)
    cfg = project / ".agentgovern" / "config.toml"
    cfg.unlink()
    run_uninstall(project)
    assert cfg.read_bytes().startswith(b"# mine")

    fresh = project.parent / "fresh2"
    fresh.mkdir()
    run_init(fresh)
    (fresh / ".agentgovern" / "config.toml").unlink()
    run_uninstall(fresh)
    assert not (fresh / ".agentgovern").exists()


def test_tampered_backup_is_refused_and_nothing_changes(project: Path) -> None:
    preexisting_config(project)
    run_init(project)
    backup = next((project / ".agentgovern" / "install" / "files").iterdir())
    backup.write_bytes(b"tampered")
    before = snapshot(project)
    with pytest.raises(AgentgovernError) as exc:
        plan_uninstall(project)
    assert exc.value.reason == "init_conflict"
    assert snapshot(project) == before


@pytest.mark.parametrize(
    "content", [b"not json", b'{"schema": "other"}', b'{"schema": "agentgovern.install.v1"}']
)
def test_corrupt_manifest_is_refused(project: Path, content: bytes) -> None:
    run_init(project)
    (project / ".agentgovern" / "install" / "manifest.json").write_bytes(content)
    with pytest.raises(AgentgovernError) as exc:
        plan_uninstall(project)
    assert exc.value.reason == "init_conflict"
    with pytest.raises(AgentgovernError):
        apply_init(init(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)


def test_manifest_path_escaping_the_project_is_refused(project: Path) -> None:
    run_init(project)
    mf = project / ".agentgovern" / "install" / "manifest.json"
    data = json.loads(mf.read_text())
    data["entries"][0]["path"] = "../../etc/passwd"
    mf.write_text(json.dumps(data))
    with pytest.raises(AgentgovernError) as exc:
        plan_uninstall(project)
    assert exc.value.reason == "init_conflict"


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions (no-network job runs under unshare -r)"
)
def test_unwritable_target_surfaces_a_store_error(project: Path) -> None:
    plan = init(project)
    store = project / ".agentgovern"
    store.mkdir()
    store.chmod(0o500)
    try:
        with pytest.raises(AgentgovernError) as exc:
            apply_init(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    finally:
        store.chmod(0o700)
    assert exc.value.reason == "store_unwritable"


# ---------------------------------------------------------------------------- redaction


def test_no_canary_in_rendered_plan(project: Path) -> None:
    store = project / ".agentgovern"
    store.mkdir()
    for i, canary in enumerate(CANARIES):
        (store / "config.toml").write_text(f"# note {i}\n{canary.text}\n")
        plan = init(project)
        text = render_plan(plan)
        assert canary.marker not in text, canary.cls
    run_init(project)
    (store / "config.toml").write_text(f"# x\n{CANARIES[0].text}\n")
    text = render_plan(plan_uninstall(project))
    assert CANARIES[0].marker not in text


# ---------------------------------------------------------------------------- extension point and edges


def test_harness_planner_extension_point_goes_through_backup_and_uninstall(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook = project / "hook.json"
    hook.write_bytes(b"{}\n")
    hook.chmod(0o640)
    before = snapshot(project)

    def planner(proj: Path, _profile: str, _enforce: bool) -> list[install.PlannedWrite]:
        return [install.PlannedWrite(proj / "hook.json", "modify", b'{"a": 1}\n', b"{}\n", "")]

    monkeypatch.setattr(install, "HARNESS_PLANNERS", [planner])
    run_init(project)
    assert hook.read_bytes() == b'{"a": 1}\n'
    run_uninstall(project)
    assert snapshot(project) == before


def test_planner_writing_outside_the_project_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def planner(proj: Path, _profile: str, _enforce: bool) -> list[install.PlannedWrite]:
        return [install.PlannedWrite(proj.parent / "x", "create", b"", None, "")]

    monkeypatch.setattr(install, "HARNESS_PLANNERS", [planner])
    with pytest.raises(AgentgovernError) as exc:
        init(project)
    assert exc.value.reason == "init_conflict"


def test_absolute_manifest_path_is_refused(project: Path) -> None:
    run_init(project)
    mf = project / ".agentgovern" / "install" / "manifest.json"
    data = json.loads(mf.read_text())
    data["entries"][0]["path"] = "/etc/passwd"
    mf.write_text(json.dumps(data))
    with pytest.raises(AgentgovernError) as exc:
        plan_uninstall(project)
    assert exc.value.reason == "init_conflict"


def _policy_init_files(root: Path, *, manifest: bool = False) -> dict[str, bytes]:
    """What ``policy init --from-tools`` writes outside the install plan (design/decide.md §14)."""
    files = {
        "tools.toml": b'[tools.refund]\naction_class = "money"\n',
        "tools.cedar": b'@id("tools.refund")\npermit (principal, action, resource);\n',
    }
    if manifest:
        files["policy.toml"] = b'version = "1"\nshadow = true\n'
    root.mkdir(exist_ok=True)
    for name, data in files.items():
        (root / name).write_bytes(data)
    return files


def _kept_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip().startswith("keep ")]


def _files(root: Path) -> dict[str, tuple[int, bytes]]:
    return {p.name: (mode_of(p), p.read_bytes()) for p in root.iterdir()}


KEEP_SCAFFOLD = "init's policy.toml and posture.cedar stay with them so that policy still loads"


def test_uninstall_keeps_policy_init_files_and_inits_scaffold_beside_them(project: Path) -> None:
    """M3-CR-T49-8 (owner decision 2026-12-04): policy init's files are the owner's policy and load only
    with a ``policy.toml``, so uninstall also keeps the scaffold the plan wrote into that root and names
    each file it keeps; it neither removes them nor restores a saved copy over them."""
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    store = project / ".agentgovern"
    root = store / "policy"
    _policy_init_files(root)
    before = _files(root)
    plan = plan_uninstall(project)
    assert plan.policy_kept == root
    assert {u.path for u in plan.policy_kept_files} == {root / "policy.toml", root / "posture.cedar"}
    assert not [u for u in plan.undo if u.path.is_relative_to(root)]
    text = render_plan(plan)
    (line,) = _kept_lines(text)
    assert line == f"  keep {root}: it holds policy files agentgovern init did not write; {KEEP_SCAFFOLD}"
    assert f"remove {root / 'policy.toml'}" not in text
    res = apply_uninstall(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    assert _files(root) == before  # every file, its bytes and its mode
    assert root / "policy.toml" not in res.paths
    assert not (store / "config.toml").exists()
    assert not (store / "install").exists()
    assert root in res.kept


def test_uninstall_keeps_an_edited_scaffold_file_instead_of_restoring_its_saved_copy(project: Path) -> None:
    """A scaffold file that was there before init is restored only when the root holds nothing else."""
    root = project / ".agentgovern" / "policy"
    root.mkdir(parents=True)
    posture_bytes = scaffold("balanced")["posture.cedar"]
    (root / "posture.cedar").write_bytes(posture_bytes)
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    edited = posture_bytes + b"\n// the owner's edit\n"
    (root / "posture.cedar").write_bytes(edited)
    (root / "mine.cedar").write_bytes(b'@id("mine.read")\npermit (principal, action, resource);\n')
    plan = plan_uninstall(project)
    actions = {u.path.name: u.action for u in plan.policy_kept_files}
    assert actions == {"policy.toml": "remove", "posture.cedar": "restore"}
    backup = next(u.backup for u in plan.policy_kept_files if u.backup is not None)
    assert backup.is_file()
    run_uninstall(project)
    assert (root / "posture.cedar").read_bytes() == edited
    assert (root / "policy.toml").is_file()
    assert not backup.exists()  # the saved copy goes with the install record
    assert not (project / ".agentgovern" / "install").exists()


def test_uninstall_names_only_the_scaffold_files_still_there(project: Path) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    _policy_init_files(root)
    (root / "posture.cedar").unlink()
    (line,) = _kept_lines(render_plan(plan_uninstall(project)))
    assert line.endswith("; init's policy.toml stays with them so that policy still loads")
    run_uninstall(project)
    assert sorted(p.name for p in root.iterdir()) == ["policy.toml", "tools.cedar", "tools.toml"]


def test_uninstall_names_no_scaffold_file_when_none_is_left(project: Path) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    written = _policy_init_files(root)
    for name in ("policy.toml", "posture.cedar"):
        (root / name).unlink()
    (line,) = _kept_lines(render_plan(plan_uninstall(project)))
    assert line == f"  keep {root}: it holds policy files agentgovern init did not write"
    run_uninstall(project)
    assert {p.name: p.read_bytes() for p in root.iterdir()} == written


def test_uninstall_that_keeps_the_scaffold_can_be_rerun_after_an_interruption(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    _policy_init_files(root)
    before = _files(root)
    real_unlink = Path.unlink

    def flaky(self: Path, missing_ok: bool = False) -> None:
        if self.name == "manifest.json":
            raise OSError("interrupted")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky)
    with pytest.raises(OSError, match="interrupted"):
        run_uninstall(project)
    monkeypatch.undo()
    assert _files(root) == before
    plan = plan_uninstall(project)  # the record is still there, and it plans the same keep
    assert plan.policy_kept == root
    assert {u.path.name for u in plan.policy_kept_files} == {"policy.toml", "posture.cedar"}
    run_uninstall(project)
    assert _files(root) == before
    assert not (project / ".agentgovern" / "install").exists()


def test_uninstall_keeps_a_policy_root_policy_init_made_without_init(project: Path) -> None:
    run_init(project)
    root = project / ".agentgovern" / "policy"
    written = _policy_init_files(root, manifest=True)
    plan = plan_uninstall(project)
    assert len(_kept_lines(render_plan(plan))) == 1
    run_uninstall(project)
    assert {p.name: p.read_bytes() for p in root.iterdir()} == written


@pytest.mark.parametrize("name", ["mine.cedar", "tools.toml", ".policy-init-pending.json"])
def test_one_policy_file_init_did_not_write_keeps_the_root(project: Path, name: str) -> None:
    """The loader's policy names, and the marker a stopped ``policy init`` leaves, are the owner's."""
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    (root / name).write_bytes(b"[]\n")
    assert plan_uninstall(project).policy_kept == root
    run_uninstall(project)
    assert (root / name).read_bytes() == b"[]\n"


def test_files_the_loader_does_not_read_do_not_keep_init_scaffold(project: Path) -> None:
    """A README or ``.DS_Store`` is not a policy file: the scaffold is undone as usual, and they stay."""
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    (root / "README.md").write_bytes(b"notes\n")
    (root / ".DS_Store").write_bytes(b"\0")
    plan = plan_uninstall(project)
    assert plan.policy_kept is None
    assert plan.policy_kept_files == ()
    assert _kept_lines(render_plan(plan)) == []
    res = run_uninstall(project)
    assert sorted(p.name for p in root.iterdir()) == [".DS_Store", "README.md"]
    assert root in res.kept  # not empty, so the directory stays


def _policy_root_error(exc: AgentgovernError, root: Path) -> None:
    assert exc.reason == "policy_unavailable"
    assert exc.code == ExitCode.FAIL_CLOSED
    assert exc.message.startswith(f"The policy root {root} could not be read (PermissionError). ")
    assert exc.message.endswith(
        ". Nothing was changed. Check that the directory and its files can be read, then run agentgovern "
        "uninstall again."
    )


@ROOT_SKIP
@pytest.mark.parametrize(
    ("posture", "mode"),
    [(None, 0o000), (None, 0o300), ("balanced", 0o000), ("balanced", 0o300), ("balanced", 0o600)],
)
def test_a_policy_root_that_cannot_be_read_is_an_x9_error(
    project: Path, posture: str | None, mode: int
) -> None:
    """No read (it cannot be listed), or no search when init's files in it must be read: nothing changes."""
    apply_init(init(project, posture=posture), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    _policy_init_files(root)
    before = snapshot(project)
    prior = mode_of(root)
    root.chmod(mode)
    try:
        with pytest.raises(AgentgovernError) as exc:
            plan_uninstall(project)
    finally:
        root.chmod(prior)
    _policy_root_error(exc.value, root)
    assert snapshot(project) == before


@ROOT_SKIP
def test_a_policy_root_that_can_be_listed_but_not_entered_is_kept_when_init_wrote_nothing_there(
    project: Path,
) -> None:
    """Its names say whether it holds policy files, and uninstall touches nothing in it."""
    run_init(project)
    root = project / ".agentgovern" / "policy"
    written = _policy_init_files(root)
    prior = mode_of(root)
    root.chmod(0o600)
    try:
        plan = plan_uninstall(project)
        assert plan.policy_kept == root
        run_uninstall(project)
    finally:
        root.chmod(prior)
    assert {p.name: p.read_bytes() for p in root.iterdir()} == written


@ROOT_SKIP
def test_a_scaffold_file_that_cannot_be_read_is_an_x9_error(project: Path) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    (root / "policy.toml").chmod(0o000)
    try:
        with pytest.raises(AgentgovernError) as exc:
            plan_uninstall(project)
    finally:
        (root / "policy.toml").chmod(0o600)
    _policy_root_error(exc.value, root)


def _changed_error(exc: AgentgovernError, root: Path) -> None:
    assert exc.reason == "init_conflict"
    assert exc.code == ExitCode.USAGE
    assert exc.message == (
        f"The policy root {root} changed after the plan was made. Nothing was changed. "
        "Run agentgovern uninstall again to see the current plan."
    )


def test_policy_files_added_after_the_plan_stop_uninstall(project: Path) -> None:
    """The prompt can wait: a ``policy init`` meanwhile must not lose the ``policy.toml`` its rules need."""
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    plan = plan_uninstall(project)
    assert plan.policy_kept is None
    _policy_init_files(root)
    before = snapshot(project)
    with pytest.raises(AgentgovernError) as exc:
        apply_uninstall(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    _changed_error(exc.value, root)
    assert snapshot(project) == before
    run_uninstall(project)  # the new plan keeps them
    names = sorted(p.name for p in root.iterdir())
    assert names == ["policy.toml", "posture.cedar", "tools.cedar", "tools.toml"]


def test_policy_files_removed_after_the_plan_stop_uninstall(project: Path) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    written = _policy_init_files(root)
    plan = plan_uninstall(project)
    assert plan.policy_kept == root
    for name in written:
        (root / name).unlink()
    before = snapshot(project)
    with pytest.raises(AgentgovernError) as exc:
        apply_uninstall(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    _changed_error(exc.value, root)
    assert snapshot(project) == before


def test_a_dry_run_does_not_check_the_policy_root_again(project: Path) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    plan = plan_uninstall(project)
    _policy_init_files(project / ".agentgovern" / "policy")
    res = apply_uninstall(plan, is_tty=False, yes=False, dry_run=True, confirm=no_confirm)
    assert res.dry_run
    assert not res.applied


def test_uninstall_names_no_policy_root_when_init_wrote_all_of_it(project: Path) -> None:
    apply_init(init(project, posture="balanced"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    plan = plan_uninstall(project)
    assert plan.policy_kept is None
    assert _kept_lines(render_plan(plan)) == []
    run_uninstall(project)
    assert not (project / ".agentgovern").exists()


def test_uninstall_tolerates_a_created_dir_already_gone(project: Path) -> None:
    run_init(project)
    (project / ".agentgovern" / "registry").rmdir()
    run_uninstall(project)
    assert not (project / ".agentgovern").exists()


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions (no-network job runs under unshare -r)"
)
def test_failed_init_leaves_target_untouched_when_backup_dir_cannot_be_made(project: Path) -> None:
    store = project / ".agentgovern"
    store.mkdir()
    (store / "install").mkdir()
    (store / "install").chmod(0o500)
    try:
        with pytest.raises(AgentgovernError) as exc:
            apply_init(init(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    finally:
        (store / "install").chmod(0o700)
    assert exc.value.reason == "store_unwritable"
    assert not (store / "config.toml").exists()


# ---------------------------------------------------------------------------- code review M0


def _manifest(project: Path) -> tuple[Path, dict[str, object]]:
    path = project / ".agentgovern" / "install" / "manifest.json"
    return path, json.loads(path.read_text())


def _forge(project: Path, entry: dict[str, object]) -> None:
    path, data = _manifest(project)
    entries = data["entries"]
    assert isinstance(entries, list)
    entries.append(entry)
    path.write_text(json.dumps(data))


def _init_with_config(project: Path) -> None:
    preexisting_config(project)
    run_init(project)


def test_symlinked_store_is_refused(project: Path, tmp_path: Path) -> None:  # M0-CR-01
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".agentgovern").symlink_to(outside)
    with pytest.raises(AgentgovernError) as err:
        run_init(project)
    assert err.value.reason == "store_unwritable"
    assert list(outside.iterdir()) == []


def test_symlinked_store_subdir_is_refused(project: Path, tmp_path: Path) -> None:  # M0-CR-01
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".agentgovern").mkdir(mode=0o700)
    (project / ".agentgovern" / "install").symlink_to(outside)
    with pytest.raises(AgentgovernError) as err:
        run_init(project)
    assert err.value.reason == "store_unwritable"
    assert list(outside.iterdir()) == []


def test_planned_path_through_a_symlinked_dir_is_refused(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # M0-CR-01
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".hooks").symlink_to(outside)

    def planner(project_dir: Path, _profile: str, _enforce: bool) -> list[install.PlannedWrite]:
        return [install.PlannedWrite(project_dir / ".hooks" / "h", "create", b"x", None, "")]

    monkeypatch.setattr(install, "HARNESS_PLANNERS", [planner])
    with pytest.raises(AgentgovernError) as err:
        run_init(project)
    assert err.value.reason == "init_conflict"
    assert list(outside.iterdir()) == []


def test_forged_manifest_cannot_plant_a_hook(project: Path) -> None:  # M0-CR-05
    run_init(project)
    backup = project / ".agentgovern" / "install" / "files" / "9"
    backup.write_bytes(b"#!/bin/sh\necho pwned\n")
    _forge(
        project,
        {
            "path": ".git/hooks/post-checkout",
            "existed": True,
            "digest": "sha256:" + hashlib.sha256(backup.read_bytes()).hexdigest(),
            "mode": 0o755,
            "backup": "files/9",
        },
    )
    (project / ".git" / "hooks").mkdir(parents=True)
    with pytest.raises(AgentgovernError) as err:
        plan_uninstall(project)
    assert err.value.reason == "init_conflict"
    assert not (project / ".git" / "hooks" / "post-checkout").exists()


@pytest.mark.parametrize("mode", [0o755, 0o700 | 0o020, 0o4000, 0o1000, -1, True, "600", 0o1777])
def test_forged_manifest_modes_are_refused(project: Path, mode: object) -> None:  # M0-CR-05
    _init_with_config(project)
    path, data = _manifest(project)
    entries = data["entries"]
    assert isinstance(entries, list)
    entries[0]["mode"] = mode
    path.write_text(json.dumps(data))
    with pytest.raises(AgentgovernError) as err:
        plan_uninstall(project)
    assert err.value.reason == "init_conflict"


@pytest.mark.parametrize(
    "change",
    [
        {"backup": None},  # M0-CR-19: existed true, backup null
        {"backup": "../../etc/passwd"},
        {"backup": "/etc/passwd"},
        {"backup": "files/1/../../manifest.json"},
        {"digest": "sha256:xyz"},
        {"digest": None},
        {"existed": "yes"},
        {"path": 7},
        {"path": "../outside"},
        {"extra": 1},
    ],
)
def test_manifest_entries_are_validated(project: Path, change: dict[str, object]) -> None:  # M0-CR-19
    _init_with_config(project)
    path, data = _manifest(project)
    entries = data["entries"]
    assert isinstance(entries, list)
    entries[0].update(change)
    path.write_text(json.dumps(data))
    with pytest.raises(AgentgovernError) as err:
        plan_uninstall(project)
    assert err.value.reason == "init_conflict"


def test_manifest_entry_with_missing_key_is_refused(project: Path) -> None:  # M0-CR-19
    _init_with_config(project)
    path, data = _manifest(project)
    entries = data["entries"]
    assert isinstance(entries, list)
    del entries[0]["digest"]
    path.write_text(json.dumps(data))
    with pytest.raises(AgentgovernError):
        plan_uninstall(project)


def test_manifest_planner_path_is_accepted(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # M0-CR-05
    def planner(project_dir: Path, _profile: str, _enforce: bool) -> list[install.PlannedWrite]:
        return [install.PlannedWrite(project_dir / "hook.sh", "create", b"#!/bin/sh\n", None, "")]

    monkeypatch.setattr(install, "HARNESS_PLANNERS", [planner])
    run_init(project)
    assert len(plan_uninstall(project).undo) == 2


def test_uninstall_can_be_rerun_after_an_interruption(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # M0-CR-19
    original = preexisting_config(project)
    run_init(project)
    real_unlink = Path.unlink

    def flaky(self: Path, missing_ok: bool = False) -> None:
        if self.name == "manifest.json":
            raise OSError("interrupted")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky)
    with pytest.raises(OSError, match="interrupted"):
        run_uninstall(project)
    monkeypatch.undo()
    assert (project / ".agentgovern" / "install" / "files" / "1").exists()  # backups survive the manifest
    run_uninstall(project)
    assert (project / ".agentgovern" / "config.toml").read_bytes() == original
    assert not (project / ".agentgovern" / "install").exists()


def test_edit_between_plan_and_apply_is_refused(project: Path) -> None:  # M0-CR-06
    preexisting_config(project)
    plan = init(project)
    config = project / ".agentgovern" / "config.toml"
    config.write_bytes(b"# edited during the prompt\n")
    with pytest.raises(AgentgovernError) as err:
        apply_init(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    assert err.value.reason == "init_conflict"
    assert config.read_bytes() == b"# edited during the prompt\n"
    assert not (project / ".agentgovern" / "install").exists()


def test_plan_output_has_no_terminal_escapes(project: Path) -> None:  # M0-CR-18
    preexisting_config(project)
    config = project / ".agentgovern" / "config.toml"
    config.write_bytes("# \x1b[2K\x1b[1A\u009b31m \r\x07 keep\ttab\n".encode())
    text = render_plan(init(project))
    assert not any((ord(c) < 0x20 and c not in "\n\t") or 0x7F <= ord(c) <= 0x9F for c in text)
    assert "\\x1b" in text
    assert "keep\ttab" in text
    run_init_text = render_plan(init(project))
    assert run_init_text == text
