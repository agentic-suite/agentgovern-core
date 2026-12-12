"""0.13 `doctor` framework (X-3): ordered checks, ok / warn / fail fixtures, no secret in output."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from agentgovern import doctor, layout
from agentgovern.canonical import sorted_json
from agentgovern.cli import main
from agentgovern.clock import FakeClock
from agentgovern.doctor import (
    Check,
    CheckResult,
    DoctorContext,
    Outcome,
    Status,
    build_context,
    exit_code,
    run_checks,
)
from agentgovern.errors import ExitCode
from agentgovern.record.sign.keys import generate_key
from tests.canary import CANARIES, assert_no_canary

pytestmark = pytest.mark.req("X-3")

IDS = [
    "config.loads",
    "store.resolved",
    "store.owner",
    "store.writable",
    "store.modes",
    "keys.files",
    "keys.ledger",
    "store.disk_free",
    "ledger.chain",
    "sockets.dir_modes",
    "clock.skew",
    "python.version",
    "os.supported",
    "hooks.claude_code.installed",
    "hooks.claude_code.effective",
    "hooks.claude_code.version",
    "hooks.claude_code.drift",
    "adapters.langgraph.version",
    "approve.ladder",
    "approve.roster",
]


@pytest.fixture(autouse=True)
def _no_real_harness(monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI injects the live probe and managed paths; tests never touch the real ones."""
    from agentgovern.intake.claude_code import health  # noqa: PLC0415

    monkeypatch.setattr(health, "default_managed_dirs", lambda _platform: ())
    monkeypatch.setattr(health, "probe_claude_version", lambda: None)


def ctx_for(
    tmp_path: Path,
    env: Mapping[str, str] | None = None,
    *,
    python: tuple[int, int] | None = None,
    platform: str | None = None,
    free_bytes: Callable[[Path], int] | None = None,
) -> DoctorContext:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    environ = {"AGENTGOVERN_HOME": str(tmp_path / "store"), "XDG_RUNTIME_DIR": str(tmp_path / "run")}
    environ.update(env or {})
    ctx = build_context(env=environ, cwd=tmp_path, home=home, clock=FakeClock(), system=None)
    if python is not None:
        ctx = replace(ctx, python=python)
    if platform is not None:
        ctx = replace(ctx, platform=platform)
    if free_bytes is not None:
        ctx = replace(ctx, free_bytes=free_bytes)
    return ctx


def make_store(tmp_path: Path) -> Path:
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    store.chmod(0o700)
    return store


def fixed(status: Status, detail: str, fix: str | None = None) -> Callable[[DoctorContext], Outcome]:
    return lambda _c: (status, detail, fix)


def result(ctx: DoctorContext, check_id: str) -> CheckResult:
    return next(r for r in run_checks(ctx) if r.id == check_id)


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for current, dirs, files in os.walk(root):
        for name in (*dirs, *files):
            p = Path(current) / name
            st = p.lstat()
            out[str(p.relative_to(root))] = (st.st_mode, st.st_size)
    return out


# --- framework -------------------------------------------------------------------------------


def test_order_is_stable_and_complete(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    assert [c.id for c in doctor.CHECKS] == IDS
    assert [r.id for r in run_checks(ctx)] == IDS
    assert [r.id for r in run_checks(ctx)] == IDS
    orders = [c.order for c in doctor.CHECKS]
    assert orders == sorted(orders)
    assert len(set(orders)) == len(orders)
    assert all(c.explain for c in doctor.CHECKS)


def test_checks_run_by_order_not_registration(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    late = Check("b.late", 20, "why", fixed("ok", "late"))
    early = Check("a.early", 10, "why", fixed("ok", "early"))
    assert [r.id for r in run_checks(ctx, (late, early))] == ["a.early", "b.late"]


def test_raising_check_becomes_fail_without_leak(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)

    def boom(_c: DoctorContext) -> Outcome:
        raise RuntimeError(CANARIES[0].text)

    results = run_checks(
        ctx, (Check("x.boom", 1, "why", boom), Check("x.next", 2, "why", fixed("ok", "fine")))
    )
    assert results[0] == CheckResult("x.boom", "fail", "internal error in check", results[0].fix)
    assert "Traceback" not in (results[0].fix or "")
    assert_no_canary(repr(results))
    assert results[1].status == "ok"  # the run continues


def test_exit_code_fail_is_4_warn_is_0() -> None:
    ok = CheckResult("a", "ok", "d", None)
    warn = CheckResult("b", "warn", "d", "f")
    fail = CheckResult("c", "fail", "d", "f")
    assert int(exit_code([ok, warn])) == 0
    assert exit_code([]) is ExitCode.OK
    assert int(exit_code([ok, warn, fail])) == 4


def test_detail_and_fix_pass_through_the_redactor(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    leaky = Check("x.leak", 1, "why", fixed("warn", CANARIES[0].text, f"run {CANARIES[2].text}"))
    (r,) = run_checks(ctx, (leaky,))
    assert_no_canary(r.detail + (r.fix or ""))
    assert "redacted" in r.detail


# --- config.loads ----------------------------------------------------------------------------


def test_config_ok(tmp_path: Path) -> None:
    r = result(ctx_for(tmp_path), "config.loads")
    assert r.status == "ok"
    assert "digest" in r.detail


def test_config_fail_on_unknown_key(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    (store / "config.toml").write_text("[nonsense]\nx = 1\n")
    r = result(ctx_for(tmp_path), "config.loads")
    assert r.status == "fail"
    assert r.fix


def test_config_secret_value_never_printed(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    secret = CANARIES[3].text.split()[-1]
    (store / "config.toml").write_text(f'[agent]\nname = "{secret}"\n[log]\nlevel = "{CANARIES[4].text}"\n')
    r = result(ctx_for(tmp_path), "config.loads")
    assert r.status == "fail"
    assert_no_canary(r.detail + (r.fix or ""))


# --- store.resolved --------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["env", "project", "user"])
def test_store_resolved_shows_path_and_source(tmp_path: Path, source: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    env: dict[str, str] = {"XDG_RUNTIME_DIR": str(tmp_path / "run")}
    cwd = tmp_path / "proj"
    cwd.mkdir()
    if source == "env":
        env["AGENTGOVERN_HOME"] = str(tmp_path / "envstore")
    if source == "project":
        (cwd / ".agentgovern").mkdir()
    ctx = build_context(env=env, cwd=cwd, home=home, clock=FakeClock(), system=None)
    r = result(ctx, "store.resolved")
    assert r.status == "ok"
    assert f"({source})" in r.detail
    assert str(ctx.store.path) in r.detail


def test_store_resolved_flag_source(tmp_path: Path) -> None:
    ctx = build_context(
        env={}, cwd=tmp_path, home=tmp_path, clock=FakeClock(), system=None, flag=tmp_path / "f"
    )
    assert "(flag)" in result(ctx, "store.resolved").detail


# --- store.writable --------------------------------------------------------------------------


def test_writable_ok_existing_and_missing(tmp_path: Path) -> None:
    assert result(ctx_for(tmp_path), "store.writable").detail.startswith("not created yet")
    make_store(tmp_path)
    r = result(ctx_for(tmp_path), "store.writable")
    assert r.status == "ok"
    assert "writable" in r.detail


def test_writable_fail_when_not_a_directory(tmp_path: Path) -> None:
    (tmp_path / "store").write_text("x")
    r = result(ctx_for(tmp_path), "store.writable")
    assert r.status == "fail"
    assert "not a directory" in r.detail


def test_writable_fail_when_read_only(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.chmod(0o500)
    try:
        if os.access(store, os.W_OK):  # running as root
            pytest.skip("root can write anywhere")
        assert result(ctx_for(tmp_path), "store.writable").status == "fail"
    finally:
        store.chmod(0o700)


def test_writable_fail_when_missing_and_parent_read_only(tmp_path: Path) -> None:
    parent = tmp_path / "ro"
    parent.mkdir()
    parent.chmod(0o500)
    try:
        if os.access(parent, os.W_OK):
            pytest.skip("root can write anywhere")
        ctx = ctx_for(tmp_path, {"AGENTGOVERN_HOME": str(parent / "store")})
        r = result(ctx, "store.writable")
        assert r.status == "fail"
        assert r.fix
    finally:
        parent.chmod(0o700)


# --- store.modes -----------------------------------------------------------------------------


def test_modes_ok_missing_and_tight(tmp_path: Path) -> None:
    assert result(ctx_for(tmp_path), "store.modes").detail.startswith("not created yet")
    make_store(tmp_path)
    assert result(ctx_for(tmp_path), "store.modes").status == "ok"


def test_modes_loose_is_warn_with_exact_chmod_and_changes_nothing(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    loose = store / "ledger"
    loose.mkdir()
    loose.chmod(0o755)
    ctx = ctx_for(tmp_path)
    before = snapshot(tmp_path)
    r = result(ctx, "store.modes")
    assert r.status == "warn"
    assert r.fix is not None
    assert f"chmod 700 {loose}" in r.fix
    assert snapshot(tmp_path) == before
    assert loose.stat().st_mode & 0o777 == 0o755


def test_modes_foreign_owner_is_warn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_store(tmp_path)
    ctx = ctx_for(tmp_path)
    monkeypatch.setattr(layout, "_current_uid", lambda: os.getuid() + 1)
    r = result(ctx, "store.modes")
    assert r.status == "warn"
    assert "owned by uid" in (r.fix or "")


# --- store.disk_free -------------------------------------------------------------------------


def test_disk_free_ok_warn_and_missing_store(tmp_path: Path) -> None:
    make_store(tmp_path)
    ctx = ctx_for(tmp_path, free_bytes=lambda _p: 10 * 1024**3)
    assert result(ctx, "store.disk_free").status == "ok"
    low = replace(ctx, free_bytes=lambda _p: 1024**2)
    r = result(low, "store.disk_free")
    assert r.status == "warn"
    assert r.fix
    assert "100 MiB" in r.detail
    missing = ctx_for(tmp_path, {"AGENTGOVERN_HOME": str(tmp_path / "nope" / "deeper")})
    assert result(missing, "store.disk_free").status == "ok"


def test_disk_free_real_probe(tmp_path: Path) -> None:
    assert doctor._free_bytes(tmp_path) > 0


# --- sockets.dir_modes -----------------------------------------------------------------------


def test_sockets_missing_is_ok_and_not_created(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    r = result(ctx, "sockets.dir_modes")
    assert r.status == "ok"
    assert "not created yet" in r.detail
    assert not (tmp_path / "run").exists()


def test_sockets_ok_loose_foreign_not_dir(tmp_path: Path) -> None:
    run = tmp_path / "run" / "agentgovern"
    run.mkdir(parents=True)
    run.chmod(0o700)
    ctx = ctx_for(tmp_path)
    assert result(ctx, "sockets.dir_modes").status == "ok"
    run.chmod(0o755)
    r = result(ctx, "sockets.dir_modes")
    assert r.status == "fail"
    assert r.fix is not None
    assert "chmod 700" in r.fix
    assert run.stat().st_mode & 0o777 == 0o755  # never changed
    run.chmod(0o700)
    foreign = result(replace(ctx, uid=os.getuid() + 1), "sockets.dir_modes")
    assert foreign.status == "fail"
    assert "owned by uid" in foreign.detail
    run.rmdir()
    run.write_text("x")
    assert "not a directory" in result(ctx, "sockets.dir_modes").detail


@pytest.mark.skipif(os.geteuid() == 0, reason="root can search a 0700 directory")
def test_sockets_under_a_directory_you_cannot_search_is_a_fail_not_an_internal_error(tmp_path: Path) -> None:
    """``sudo -u other`` keeps XDG_RUNTIME_DIR: the runtime path sits in another user's 0700 directory."""
    parent = tmp_path / "run"
    (parent / "agentgovern").mkdir(parents=True)
    parent.chmod(0o000)
    try:
        r = result(ctx_for(tmp_path), "sockets.dir_modes")
    finally:
        parent.chmod(0o700)
    assert r.status == "fail"
    assert r.detail != doctor.INTERNAL_DETAIL
    assert "cannot be read" in r.detail
    assert r.fix is not None
    assert "XDG_RUNTIME_DIR" in r.fix


# --- clock.skew ------------------------------------------------------------------------------


def hw(tmp_path: Path) -> Path:
    return make_store(tmp_path) / doctor.HIGH_WATER_FILE


def test_clock_no_mark_is_ok(tmp_path: Path) -> None:
    r = result(ctx_for(tmp_path), "clock.skew")
    assert r.status == "ok"
    assert "no high-water" in r.detail


def test_clock_ok_and_within_tolerance(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    hw(tmp_path).write_text((ctx.clock.now() + timedelta(seconds=30)).isoformat() + "\n")
    assert result(ctx, "clock.skew").status == "ok"


def test_clock_behind_high_water_warns(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    hw(tmp_path).write_text((ctx.clock.now() + timedelta(seconds=600)).isoformat() + "\n")
    r = result(ctx, "clock.skew")
    assert r.status == "warn"
    assert "600" in r.detail
    assert r.fix


def test_clock_uses_configured_tolerance(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    (store / "config.toml").write_text("[clock]\nskew_tolerance_s = 1000\n")
    ctx = ctx_for(tmp_path)
    (store / doctor.HIGH_WATER_FILE).write_text((ctx.clock.now() + timedelta(seconds=600)).isoformat() + "\n")
    assert result(ctx, "clock.skew").status == "ok"


def test_clock_corrupt_mark_warns_and_is_not_rewritten(tmp_path: Path) -> None:
    path = hw(tmp_path)
    path.write_text("not a time")
    r = result(ctx_for(tmp_path), "clock.skew")
    assert r.status == "warn"
    assert r.fix
    assert "high-water" in r.detail
    assert path.read_text() == "not a time"


# --- python.version / os.supported -----------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "status"),
    [((3, 11), "ok"), ((3, 13), "ok"), ((3, 10), "fail"), ((3, 14), "warn")],
)
def test_python_version(tmp_path: Path, version: tuple[int, int], status: str) -> None:
    r = result(ctx_for(tmp_path, python=version), "python.version")
    assert r.status == status
    assert (r.fix is None) == (status == "ok")


@pytest.mark.parametrize(("platform", "status"), [("darwin", "ok"), ("linux", "ok"), ("win32", "fail")])
def test_os_supported(tmp_path: Path, platform: str, status: str) -> None:
    r = result(ctx_for(tmp_path, platform=platform), "os.supported")
    assert r.status == status
    if status == "fail":
        assert "not supported" in r.detail
        assert r.fix


# --- CLI -------------------------------------------------------------------------------------


def run_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *args: str, env: Mapping[str, str] | None = None
) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.chdir(tmp_path)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)


def test_cli_human_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, tmp_path)
    loose = make_store(tmp_path) / "ledger"
    loose.mkdir()
    loose.chmod(0o755)
    code = main(["doctor"])
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert code == 0  # a warn is not a failure
    assert any(re.match(r"^warn\s+store\.modes\s+\S", line) for line in lines)
    assert any(re.match(r"^ok\s+config\.loads\s+\S", line) for line in lines)
    assert any(line.startswith("    fix: chmod 700 ") for line in lines)
    assert "why:" not in out


def test_cli_explain_adds_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, tmp_path)
    main(["doctor", "--explain"])
    out = capsys.readouterr().out
    assert out.count("    why: ") == len(IDS)


def test_cli_plain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, tmp_path)
    assert main(["doctor", "--plain"]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.split("\t")[:2] == ["ok", "config.loads"]
    main(["doctor", "--plain", "--explain"])
    assert len(re.findall(r"^why\t", capsys.readouterr().out, re.M)) == len(IDS)


def test_cli_json_schema_and_shape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, tmp_path)
    assert main(["doctor", "--json"]) == 0
    text = capsys.readouterr().out
    doc = json.loads(text)
    assert doc["schema"] == "agentgovern.doctor.v1"
    assert [c["id"] for c in doc["checks"]] == IDS
    for c in doc["checks"]:
        assert set(c) == {"id", "status", "detail", "fix"}
        assert c["status"] in {"ok", "warn", "fail"}
    assert text.strip() == sorted_json(doc)
    main(["doctor", "--json", "--explain"])
    explained = json.loads(capsys.readouterr().out)
    assert all(c["explain"] for c in explained["checks"])


def test_cli_exit_4_on_fail(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, tmp_path)
    make_store(tmp_path)
    (tmp_path / "store" / "config.toml").write_text("[nonsense]\nx = 1\n")
    assert main(["doctor"]) == ExitCode.FAIL_CLOSED
    assert re.search(r"^fail\s+config\.loads", capsys.readouterr().out, re.M)


def test_cli_no_canary_in_any_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    odd = store / "AKIACANARY0000000001"
    odd.mkdir(mode=0o755)
    odd.chmod(0o755)
    (store / "config.toml").write_text("[agent]\n" + f'name = "{CANARIES[3].text.split()[-1]}"\n')
    env = {
        "AGENTGOVERN_AGENT__NAME": CANARIES[4].text.split()[-1],
        "SOME_TOKEN": CANARIES[1].marker,
    }
    run_cli(monkeypatch, tmp_path, env=env)
    for args in (["doctor"], ["doctor", "--json", "--explain"], ["doctor", "--plain"]):
        main(args)
        out = capsys.readouterr()
        assert_no_canary(out.out + out.err)
        assert "AKIACANARY0000000001" not in out.out + out.err


def test_cli_secret_in_store_path_is_redacted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odd = tmp_path / "AKIACANARY0000000001"
    run_cli(monkeypatch, tmp_path, env={"AGENTGOVERN_HOME": str(odd)})
    main(["doctor", "--json"])
    out = capsys.readouterr().out
    assert "CANARY0000000001" not in out
    assert "redacted" in out


def test_cli_doctor_creates_and_chmods_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, tmp_path)
    before = snapshot(tmp_path)
    main(["doctor"])
    assert snapshot(tmp_path) == before
    assert not (tmp_path / "store").exists()
    assert not (tmp_path / "run").exists()
    store = make_store(tmp_path)
    (store / "ledger").mkdir()
    (store / "ledger").chmod(0o755)
    (store / doctor.HIGH_WATER_FILE).write_text("junk")
    run = tmp_path / "run" / "agentgovern"
    run.mkdir(parents=True)
    run.chmod(0o755)
    before = snapshot(tmp_path)
    main(["doctor", "--json"])
    capsys.readouterr()
    assert snapshot(tmp_path) == before


def test_cli_reads_project_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ctx = build_context(env={}, cwd=tmp_path, home=tmp_path, clock=FakeClock(), system=None)
    assert ctx.config is not None
    assert ctx.config_error is None


# --- 1.12 keys.* checks ------------------------------------------------------------------------


def test_keys_checks_ok_when_store_or_keys_dir_missing(tmp_path: Path) -> None:
    ctx = ctx_for(tmp_path)
    assert result(ctx, "keys.files").status == "ok"
    assert result(ctx, "keys.ledger").status == "ok"
    make_store(tmp_path)
    assert result(ctx, "keys.files").detail == "no keys yet"
    warn = result(ctx, "keys.ledger")
    assert warn.status == "warn"
    assert warn.fix is not None
    assert "init" in warn.fix


def test_keys_checks_ok_with_a_good_ledger_key(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    layout.ensure_dir(store, "secrets")
    rec = generate_key(store, "ledger", FakeClock())
    ctx = ctx_for(tmp_path)
    assert result(ctx, "keys.files").status == "ok"
    ledger = result(ctx, "keys.ledger")
    assert ledger.status == "ok"
    assert rec.key_id[:12] in ledger.detail


def test_keys_files_fails_on_loose_or_orphan_key_and_never_prints_it(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    rec = generate_key(store, "ledger", FakeClock())
    pem = store / "secrets" / f"key-{rec.key_id}.pem"
    marker = pem.read_text().splitlines()[1]
    pem.chmod(0o644)
    ctx = ctx_for(tmp_path)
    loose = result(ctx, "keys.files")
    assert loose.status == "fail"
    assert marker not in loose.detail
    pem.chmod(0o600)
    (store / "secrets" / "key-orphan.pem").write_bytes(b"x")
    orphan = result(ctx, "keys.files")
    assert orphan.status == "fail"
    assert "key-orphan" in orphan.detail
