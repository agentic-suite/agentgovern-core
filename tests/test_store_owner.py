"""One store, one OS user (7.10, AP-79): another uid's store is refused before anything is read or written.

Alice owns the store (the real uid of the test process) and bob is the next uid. Each test opens alice's
store as bob, by injecting the uid or by making ``os.getuid`` answer bob, and expects ``store_not_owned``
(exit 4) with the store's bytes unchanged. The same rule with a real second user is proved by the Linux job
``two-users`` in ``.github/workflows/ci.yml``.
"""

from __future__ import annotations

import hashlib
import json
import os
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from agentgovern import doctor, layout
from agentgovern.cli import main
from agentgovern.clock import FakeClock
from agentgovern.doctor import build_context, exit_code, run_checks
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.intake import library
from agentgovern.layout import OWN_STORE_FIX, check_store_owner, ensure_dir, ensure_store

pytestmark = pytest.mark.req("AP-79")

ALICE = os.getuid()
BOB = ALICE + 1

Snapshot = dict[str, tuple[int, int, str]]


def snapshot(root: Path) -> Snapshot:
    """Every entry under ``root``: mode, mtime and a digest of the bytes. Reading changes none of it."""
    out: Snapshot = {}
    for current, dirs, files in os.walk(root):
        for name in (*dirs, *files):
            path = Path(current) / name
            info = path.lstat()
            digest = "" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
            out[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, digest)
    return out


@pytest.fixture
def alices_store(tmp_path: Path) -> Path:
    """A store alice made: the M0 directories, a ledger directory and two files with bytes in them."""
    store = tmp_path / "alice" / ".agentgovern"
    ensure_store(store)
    ensure_dir(store, "ledger")
    layout.create_file(store / "ledger" / "seg-00000001.jsonl", b'{"seq":1}\n')
    layout.create_file(store / "marker", b"alice was here\n")
    return store


@pytest.fixture
def as_bob(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every path that asks the process for its uid sees bob, and ``pwd`` knows alice by name."""
    import pwd  # noqa: PLC0415

    monkeypatch.setattr(os, "getuid", lambda: BOB)

    def getpwuid(uid: int) -> Any:  # noqa: ANN401 - stands in for pwd.struct_passwd
        if uid == ALICE:
            return types.SimpleNamespace(pw_name="alice")
        raise KeyError(uid)

    monkeypatch.setattr(pwd, "getpwuid", getpwuid)


def refused(err: AgentgovernError, store: Path) -> None:
    """The three sentences of X-9: what happened, what is true now, what to do."""
    assert err.reason == "store_not_owned"
    assert err.code == ExitCode.FAIL_CLOSED == 4
    assert f"The store {store} belongs to uid {ALICE} (alice), not to you (uid {BOB})." in err.message
    assert "Nothing was read or written." in err.message
    assert "`export AGENTGOVERN_HOME=~/.agentgovern`" in err.message
    assert err.message.count(". ") == 2


# ---- the check itself, with an injected uid --------------------------------------------------------------


def test_ap79_a_store_another_uid_owns_is_refused(alices_store: Path, as_bob: None) -> None:
    with pytest.raises(AgentgovernError) as raised:
        check_store_owner(alices_store, BOB)
    refused(raised.value, alices_store)


def test_ap79_the_owner_has_no_name_so_the_uid_stands_alone(
    alices_store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pwd  # noqa: PLC0415

    def nobody(_uid: int) -> Any:  # noqa: ANN401
        raise KeyError(_uid)

    monkeypatch.setattr(pwd, "getpwuid", nobody)
    with pytest.raises(AgentgovernError) as raised:
        check_store_owner(alices_store, BOB)
    assert f"belongs to uid {ALICE}, not to you (uid {BOB})." in raised.value.message


def test_ap79_the_owner_is_let_in(alices_store: Path) -> None:
    check_store_owner(alices_store, ALICE)
    check_store_owner(alices_store)  # the process uid is alice


def test_ap79_a_missing_store_or_a_plain_file_is_not_reported(tmp_path: Path) -> None:
    check_store_owner(tmp_path / "absent", BOB)
    plain = tmp_path / "plain"
    plain.write_bytes(b"x")
    check_store_owner(plain, BOB)


@pytest.mark.skipif(os.getuid() == 0, reason="the store is root's own when root runs the test")
def test_ap79_root_is_one_more_uid(alices_store: Path) -> None:
    with pytest.raises(AgentgovernError) as raised:
        check_store_owner(alices_store, 0)
    assert raised.value.reason == "store_not_owned"
    assert "not to you (uid 0)" in raised.value.message


# ---- every path that opens or creates a store -------------------------------------------------------------


def test_ap79_ensure_store_refuses_and_changes_nothing(alices_store: Path) -> None:
    before = snapshot(alices_store)
    with pytest.raises(AgentgovernError) as raised:
        ensure_store(alices_store, uid=BOB)
    assert raised.value.reason == "store_not_owned"
    assert snapshot(alices_store) == before


def test_ap79_ensure_dir_refuses_and_creates_no_directory(alices_store: Path) -> None:
    before = snapshot(alices_store)
    with pytest.raises(AgentgovernError) as raised:
        ensure_dir(alices_store, "spool", uid=BOB)
    assert raised.value.reason == "store_not_owned"
    assert not (alices_store / "spool").exists()
    assert snapshot(alices_store) == before


def test_ap79_the_ledger_writer_refuses(alices_store: Path, as_bob: None) -> None:
    from agentgovern.record.ledger.writer import open_ledger  # noqa: PLC0415

    before = snapshot(alices_store)
    with pytest.raises(AgentgovernError) as raised:
        open_ledger(alices_store, cast(Any, None), guard=cast(Any, None))
    refused(raised.value, alices_store)
    assert snapshot(alices_store) == before


def test_ap79_the_decide_settings_refuse(alices_store: Path, as_bob: None) -> None:
    from agentgovern.decide.engine import load_settings  # noqa: PLC0415

    before = snapshot(alices_store)
    with pytest.raises(AgentgovernError) as raised:
        load_settings(alices_store, {})
    refused(raised.value, alices_store)
    assert snapshot(alices_store) == before


def test_ap79_a_library_ask_is_denied_with_the_reason(alices_store: Path, as_bob: None) -> None:
    before = snapshot(alices_store)
    engine = library.Library(alices_store, env={"AGENTGOVERN_HOME": str(alices_store)})
    try:
        with pytest.raises(library.LibraryError) as raised:
            engine.call("ask")
    finally:
        engine.close()
    assert raised.value.reason == "store_not_owned"
    assert f"belongs to uid {ALICE} (alice), not to you (uid {BOB})" in str(raised.value)
    assert snapshot(alices_store) == before


# ---- the commands, through the CLI ------------------------------------------------------------------------

REQUEST = "req_0123456789abcdef"

COMMANDS: list[tuple[str, ...]] = [
    ("verify",),
    ("pending",),
    ("approve", REQUEST),
    ("deny", REQUEST),
    ("rejects", "list"),
]


@pytest.mark.parametrize("argv", COMMANDS, ids=[" ".join(argv) for argv in COMMANDS])
def test_ap79_each_command_refuses_another_users_store(
    argv: tuple[str, ...], alices_store: Path, as_bob: None, capsys: pytest.CaptureFixture[str]
) -> None:
    before = snapshot(alices_store)
    code = main(["--home", str(alices_store), *argv])
    out = capsys.readouterr()
    assert code == ExitCode.FAIL_CLOSED
    assert f"belongs to uid {ALICE} (alice), not to you (uid {BOB})." in out.err
    assert "Nothing was read or written." in out.err
    assert out.out == ""
    assert snapshot(alices_store) == before


# ---- doctor ----------------------------------------------------------------------------------------------


def ctx_for(tmp_path: Path, store: Path) -> doctor.DoctorContext:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {"AGENTGOVERN_HOME": str(store), "XDG_RUNTIME_DIR": str(tmp_path / "run")}
    return build_context(env=env, cwd=tmp_path, home=home, clock=FakeClock(), system=None)


def test_ap79_doctor_fails_the_owner_check_and_reads_nothing(
    alices_store: Path, tmp_path: Path, as_bob: None
) -> None:
    before = snapshot(alices_store)
    results = {r.id: r for r in run_checks(ctx_for(tmp_path, alices_store))}
    owner = results["store.owner"]
    assert owner.status == "fail"
    assert owner.detail.startswith("store_not_owned: ")
    assert f"belongs to uid {ALICE} (alice), not to you (uid {BOB})" in owner.detail
    assert owner.fix == OWN_STORE_FIX
    assert results["config.loads"].status == "fail"
    assert results["config.loads"].fix == OWN_STORE_FIX
    for check_id in doctor.READS_STORE:
        assert results[check_id].detail == "not run: the store belongs to another user", check_id
    assert exit_code(list(results.values())) == ExitCode.FAIL_CLOSED
    assert snapshot(alices_store) == before


def test_ap79_doctor_passes_the_owner_check_for_the_owner(alices_store: Path, tmp_path: Path) -> None:
    results = {r.id: r for r in run_checks(ctx_for(tmp_path, alices_store))}
    assert results["store.owner"].status == "ok"
    assert results["store.owner"].fix is None
    assert results["store.modes"].detail != "not run: the store belongs to another user"


def test_ap79_doctor_has_nothing_to_say_about_a_store_not_made_yet(tmp_path: Path) -> None:
    results = {r.id: r for r in run_checks(ctx_for(tmp_path, tmp_path / "later"))}
    assert results["store.owner"].status == "ok"
    assert "not created yet" in results["store.owner"].detail


def test_ap79_doctor_command_exits_4_on_another_users_store(
    alices_store: Path,
    as_bob: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from agentgovern.intake.claude_code import health  # noqa: PLC0415

    monkeypatch.setattr(health, "default_managed_dirs", lambda _platform: ())
    monkeypatch.setattr(health, "probe_claude_version", lambda: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.chdir(tmp_path)
    before = snapshot(alices_store)
    code = main(["doctor", "--json", "--home", str(alices_store)])
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert code == ExitCode.FAIL_CLOSED
    assert checks["store.owner"]["status"] == "fail"
    assert "store_not_owned" in checks["store.owner"]["detail"]
    assert snapshot(alices_store) == before


# ---- rosters ---------------------------------------------------------------------------------------------


@pytest.fixture
def roster_ctx(tmp_path: Path) -> Iterator[Callable[[str], doctor.DoctorContext]]:
    def make(members: str) -> doctor.DoctorContext:
        store = tmp_path / "mine"
        store.mkdir(mode=0o700, exist_ok=True)
        config = (
            f"[approval.roster.buddy]\nmembers = [{members}]\n"
            '[approval.class.irreversible]\nroster = "buddy"\n'
        )
        (store / "config.toml").write_text(config, encoding="utf-8")
        return ctx_for(tmp_path, store)

    yield make


def test_ap79_doctor_warns_when_a_roster_names_someone_who_can_never_answer(
    roster_ctx: Callable[[str], doctor.DoctorContext],
) -> None:
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415

    status, detail, fix = doctor.check_approval_roster(roster_ctx('"someone-else"'))
    me = principal_name(os.getuid())
    assert status == "warn"
    assert "`someone-else`" in detail
    assert f"only the store owner `{me}` reaches the daemon" in detail
    assert "expires to deny" in detail
    assert fix is not None
    assert f"Name `{me}` on the roster" in fix


def test_ap79_doctor_does_not_warn_when_the_roster_is_the_store_owner(
    roster_ctx: Callable[[str], doctor.DoctorContext],
) -> None:
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415

    status, _detail, _fix = doctor.check_approval_roster(roster_ctx(f'"{principal_name(os.getuid())}"'))
    assert status == "ok"
