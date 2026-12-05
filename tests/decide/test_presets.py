"""3.10: posture presets and the ``init --posture`` scaffold (design/decide.md §12; DE-15, D-30, D-31;
Q5, Q6, Q29; #264).

Each preset is a commented owner policy whose rules are ``<preset>.<name>``; the G3 matrix
(``tests/decide/test_acceptance_matrix.py``) checks every case of every preset against the §11 and §12
tables. Here: each preset loads and ``check`` is clean on it, every rule has a comment above it, the
moved WBS 2.22 check, and the scaffold: ``init --posture`` writes ``policy.toml`` and ``posture.cedar``
through the install plan (backup, consent, uninstall), and existing different files are
``init_conflict``.
"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

import agentgovern
from agentgovern._version import __version__
from agentgovern.cli import main
from agentgovern.context import RunContext, new_ulid
from agentgovern.decide import posture
from agentgovern.decide.engine import Engine, Settings
from agentgovern.decide.policy.annotations import REASON_CODES
from agentgovern.decide.policy.check import render, run_check
from agentgovern.decide.policy.manifest import PRESET_DEFAULTS, parse_manifest
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decide.policy.split import split
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.install import Plan, apply_init, apply_uninstall, plan_init, plan_uninstall, render_plan
from tests.decide import matrix
from tests.decide.posture_support import call, decide, loaded, preset

pytestmark = pytest.mark.req("DE-15", "D-30", "D-31")

PRESETS = ("strict", "balanced", "permissive")


def no_confirm(_prompt: str) -> bool:  # pragma: no cover - must never be called
    raise AssertionError("confirm must not be asked")


# ---- the presets ------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", PRESETS)
def test_each_preset_loads_with_rules_named_after_it(name: str, tmp_path: Path) -> None:
    snap = preset(name, tmp_path)
    assert snap.source == "preset"
    assert snap.default is Outcome(PRESET_DEFAULTS[name])
    assert snap.rules, "the preset has rules"
    for rule in snap.rules.values():
        assert rule.id.startswith(f"{name}."), rule.id
        assert rule.meta.reason_code in REASON_CODES
        assert rule.file == f"agentgovern:presets/{name}.cedar"


@pytest.mark.parametrize("name", PRESETS)
def test_every_preset_rule_has_a_comment_above_it(name: str) -> None:
    """DE-15: the scaffold is commented; §12: a comment above each rule says what it does and why."""
    text = posture.preset_bytes(name).decode("utf-8")
    lines = text.splitlines()
    assert lines[0].startswith(f"// agentgovern posture preset: {name}")
    for stmt in split(text):
        above = lines[stmt.line - 2] if stmt.line >= 2 else ""
        assert above.startswith("// "), f"{name}: no comment above the rule at line {stmt.line}"


@pytest.mark.parametrize("name", PRESETS)
def test_every_preset_has_the_same_always_deny_rules(name: str, tmp_path: Path) -> None:
    rules = preset(name, tmp_path).rules
    for always in ("deny_prod_destructive", "deny_secret_read", "deny_approval_grant"):
        assert rules[f"{name}.{always}"].meta.effect == "forbid"


@pytest.mark.parametrize("name", PRESETS)
def test_check_is_clean_on_each_preset(name: str, tmp_path: Path) -> None:
    """``agentgovern check`` on a store with no policy files: the preset applies and loads cleanly."""
    root = PolicyRoot(tmp_path / ".agentgovern" / "policy", "store")
    report = run_check(root, Settings(posture=name), cwd=tmp_path)
    assert report.exit_code is ExitCode.OK, render(report, cwd=tmp_path)
    assert f"the {name} preset applies" in render(report, cwd=tmp_path)


#: A webhook tool declared ``external_send`` on a pair outside the gate's list (§14, D-31).
WEBHOOK = call("http.post", kind="declared", action_class="external_send")


@pytest.mark.parametrize(
    ("name", "case", "outcome", "rule"),
    [
        ("strict", call("fs.read"), Outcome.ALLOW, "strict.reads"),
        ("strict", call("fs.write"), Outcome.ASK, "strict.project_writes"),
        ("strict", call("git.push"), Outcome.DENY, "engine.default_deny"),
        ("strict", call("payment.charge"), Outcome.ASK, "gate.money"),
        ("strict", call("fs.write", data_class="secret"), Outcome.DENY, "strict.deny_secret_data"),
        ("balanced", call("fs.write"), Outcome.ALLOW, "balanced.project_writes"),
        ("balanced", call("git.commit"), Outcome.ALLOW, "balanced.local_git"),
        ("balanced", call("git.push"), Outcome.ASK, "engine.default_ask"),
        ("balanced", call("http.get"), Outcome.ASK, "engine.default_ask"),
        ("balanced", call("git.force_push", env="prod"), Outcome.DENY, "balanced.deny_prod_destructive"),
        ("balanced", call("tool.irreversible", kind="declared"), Outcome.ASK, "gate.irreversible"),
        ("balanced", call("fs.write", data_class="secret"), Outcome.ASK, "balanced.ask_secret_data"),
        ("permissive", call("shell.exec"), Outcome.ALLOW, "permissive.allow_all"),
        ("permissive", call("secrets.read"), Outcome.DENY, "permissive.deny_secret_read"),
        ("permissive", call("email.send"), Outcome.ASK, "gate.external_send"),
        ("strict", WEBHOOK, Outcome.ASK, "gate.external_send"),
        ("balanced", WEBHOOK, Outcome.ASK, "gate.external_send"),
        ("permissive", WEBHOOK, Outcome.ASK, "gate.external_send"),
    ],
)
def test_presets_decide_as_the_table_says(
    name: str, case: matrix.Case, outcome: Outcome, rule: str, tmp_path: Path
) -> None:
    d = decide(preset(name, tmp_path), case)
    assert (d.outcome, d.matched_rule) == (outcome, rule)


# ---- WBS 2.22, moved here (design/decide.md §11.2) --------------------------------------------------


def test_a_tool_declared_irreversible_asks_with_no_policy_written(tmp_path: Path) -> None:
    """No policy files: the balanced preset applies (Q3, D-30) and the gate asks."""

    @agentgovern.tool(action_class="irreversible")
    def purge(order_id: str) -> str:
        return order_id

    ctx = RunContext(
        run_id=new_ulid(1_700_000_000_000),
        session_id="s-1",
        agent_id="agent-a",
        harness={"name": "raw", "version": "1"},
        project=str(tmp_path),
    )
    action = agentgovern.action_from_tool_call(
        {"name": "purge", "args": {"order_id": "o1"}, "id": "c1"}, tool=purge, ctx=ctx
    )
    d = Engine(tmp_path / ".agentgovern", settings=Settings()).decide(action, ctx)
    assert d.policy is not None
    assert (d.policy.posture, d.policy.version) == ("balanced", f"agentgovern-{__version__}")
    assert (d.outcome, d.matched_rule, d.reason_code) == (
        Outcome.ASK,
        "gate.irreversible",
        "irreversible_action",
    )


# ---- the scaffold (Q29) ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", PRESETS)
def test_the_scaffold_is_a_manifest_and_the_preset(name: str) -> None:
    files = posture.scaffold(name)
    assert list(files) == ["policy.toml", "posture.cedar"]
    assert files["posture.cedar"] == posture.preset_bytes(name)
    manifest = parse_manifest(files["policy.toml"].decode("utf-8"))
    assert (manifest.version, manifest.posture, manifest.default) == ("1", name, PRESET_DEFAULTS[name])
    assert manifest.shadow is False
    assert manifest.line_of("gate.waive") is not None  # the waiver list is shown, empty
    assert all(
        line.startswith("#") or not line or "=" in line or line.startswith("[")
        for line in files["policy.toml"].decode().splitlines()
    )


def test_the_scaffold_can_ask_for_shadow_mode() -> None:
    """``policy init --from-tools`` writes the scaffold with ``shadow = true`` (design/decide.md §14, Q28)."""
    manifest = parse_manifest(posture.scaffold("balanced", shadow=True)["policy.toml"].decode())
    assert manifest.shadow is True


def test_the_scaffold_refuses_an_unknown_posture() -> None:
    with pytest.raises(ValueError, match="wild"):
        posture.scaffold("wild")


@pytest.mark.parametrize("name", PRESETS)
def test_a_scaffolded_root_loads_checks_clean_and_decides_like_the_preset(name: str, tmp_path: Path) -> None:
    root = tmp_path / "policy"
    root.mkdir()
    for file, data in posture.scaffold(name).items():
        (root / file).write_bytes(data)
    report = run_check(PolicyRoot(root, "env"), Settings(), cwd=tmp_path)
    assert report.exit_code is ExitCode.OK, render(report, cwd=tmp_path)
    mine, shipped = loaded(root), preset(name, tmp_path)
    assert mine.source == "files"
    assert {r: v.parsed for r, v in mine.rules.items()} == {r: v.parsed for r, v in shipped.rules.items()}
    assert mine.default is shipped.default
    for case in (call("fs.write"), call("payment.refund"), call("git.push"), call("secrets.read")):
        assert decide(mine, case).matched_rule == decide(shipped, case).matched_rule


@pytest.fixture
def project(tmp_path: Path) -> Path:
    p = tmp_path / "proj"
    p.mkdir()
    return p


def _init(project: Path, name: str | None = "balanced") -> Plan:
    return plan_init(project_dir=project, profile="solo", posture=name, overrides={})


def test_init_posture_plans_the_scaffold_and_writes_nothing(project: Path) -> None:
    plan = _init(project)
    root = project / ".agentgovern" / "policy"
    by_path = {w.path: w for w in plan.writes}
    assert by_path[root / "policy.toml"].new_bytes == posture.scaffold("balanced")["policy.toml"]
    assert by_path[root / "posture.cedar"].new_bytes == posture.preset_bytes("balanced")
    assert {by_path[root / n].action for n in ("policy.toml", "posture.cedar")} == {"create"}
    assert root in plan.new_dirs
    shown = render_plan(plan)
    assert f"create {root / 'posture.cedar'}" in shown
    assert f"create directory {root}" in shown
    assert not (project / ".agentgovern").exists()


def test_init_without_posture_writes_no_policy(project: Path) -> None:
    plan = _init(project, None)
    assert not [w for w in plan.writes if "policy" in w.path.parts]


def test_init_posture_writes_the_scaffold_owner_only_and_uninstall_removes_it(project: Path) -> None:
    apply_init(_init(project, "strict"), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    root = project / ".agentgovern" / "policy"
    assert (root / "posture.cedar").read_bytes() == posture.preset_bytes("strict")
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    for name in ("policy.toml", "posture.cedar"):
        assert stat.S_IMODE((root / name).stat().st_mode) == 0o600
    snap = loaded(root, kind="store")
    assert (snap.source, snap.policy.posture, snap.default) == ("files", "strict", Outcome.DENY)
    apply_uninstall(plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    assert not root.exists()


def test_init_posture_again_with_the_same_files_is_no_conflict(project: Path) -> None:
    apply_init(_init(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    plan = _init(project)
    root = project / ".agentgovern" / "policy"
    again = [w for w in plan.writes if w.path.parent == root]
    assert {w.action for w in again} == {"modify"}
    assert all(w.diff == "" for w in again)
    apply_init(plan, is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    apply_uninstall(plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    assert not root.exists()  # created by the first init, so removed


def test_an_identical_file_the_owner_wrote_first_is_restored_by_uninstall(project: Path) -> None:
    root = project / ".agentgovern" / "policy"
    root.mkdir(parents=True)
    data = posture.preset_bytes("balanced")
    (root / "posture.cedar").write_bytes(data)
    apply_init(_init(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    apply_uninstall(plan_uninstall(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    assert (root / "posture.cedar").read_bytes() == data
    assert not (root / "policy.toml").exists()


@pytest.mark.parametrize("name", ["policy.toml", "posture.cedar"])
def test_a_different_existing_policy_file_is_init_conflict(project: Path, name: str) -> None:
    root = project / ".agentgovern" / "policy"
    root.mkdir(parents=True)
    (root / name).write_text("// mine\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as err:
        _init(project)
    assert err.value.reason == "init_conflict"
    assert name in str(err.value)
    assert (root / name).read_text(encoding="utf-8") == "// mine\n"


def test_a_different_posture_over_a_scaffold_is_init_conflict(project: Path) -> None:
    apply_init(_init(project), is_tty=False, yes=True, dry_run=False, confirm=no_confirm)
    with pytest.raises(AgentgovernError) as err:
        _init(project, "strict")
    assert err.value.reason == "init_conflict"


def test_a_linked_policy_directory_is_refused(project: Path, tmp_path: Path) -> None:
    store = project / ".agentgovern"
    store.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (store / "policy").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(AgentgovernError):
        _init(project)


def test_init_posture_refuses_when_the_env_names_another_policy_root(project: Path, tmp_path: Path) -> None:
    """The engine reads ``AGENTGOVERN_POLICY_PATH`` first (§9.1), so a scaffold in ``<store>/policy``
    would never be read; and the install plan writes only inside the project, so init refuses."""
    elsewhere = tmp_path / "shared" / "policy"
    with pytest.raises(AgentgovernError) as err:
        plan_init(
            project_dir=project,
            profile="solo",
            posture="strict",
            overrides={},
            env={POLICY_PATH_ENV: str(elsewhere)},
        )
    assert err.value.reason == "init_conflict"
    assert err.value.code == ExitCode.USAGE
    message = err.value.message
    assert f"{POLICY_PATH_ENV} is set to {elsewhere}" in message
    assert str(project / ".agentgovern" / "policy") in message
    assert "Nothing was written." in message
    assert message.endswith(".")
    assert not (project / ".agentgovern").exists()
    assert not elsewhere.exists()


@pytest.mark.parametrize("named", ["", "store root"])
def test_init_posture_goes_ahead_when_the_env_is_empty_or_names_the_store_root(
    project: Path, named: str
) -> None:
    root = project / ".agentgovern" / "policy"
    env = {POLICY_PATH_ENV: str(root) if named else ""}
    plan = plan_init(project_dir=project, profile="solo", posture="strict", overrides={}, env=env)
    assert {root / "policy.toml", root / "posture.cedar"} <= {w.path for w in plan.writes}


def test_init_without_posture_does_not_mind_the_env_root(project: Path, tmp_path: Path) -> None:
    env = {POLICY_PATH_ENV: str(tmp_path / "shared" / "policy")}
    plan = plan_init(project_dir=project, profile="solo", posture=None, overrides={}, env=env)
    assert not [w for w in plan.writes if "policy" in w.path.parts]


def test_cli_init_posture_refuses_when_the_env_names_another_root(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project)
    monkeypatch.setattr("agentgovern.cli._stdin_is_tty", lambda: False)
    monkeypatch.setenv(POLICY_PATH_ENV, str(tmp_path / "shared" / "policy"))
    assert main(["init", "--yes", "--posture", "strict"]) == ExitCode.USAGE
    assert f"{POLICY_PATH_ENV} is set to" in capsys.readouterr().err
    assert not (project / ".agentgovern").exists()


def test_cli_init_posture_writes_the_scaffold(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project)
    monkeypatch.setattr("agentgovern.cli._stdin_is_tty", lambda: False)
    assert main(["init", "--yes", "--posture", "permissive"]) == 0
    root = project / ".agentgovern" / "policy"
    assert (root / "posture.cedar").read_bytes() == posture.preset_bytes("permissive")
    assert "posture.cedar" in capsys.readouterr().out
