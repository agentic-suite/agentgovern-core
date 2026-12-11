"""0.12 Store layout and file modes (RE-6, PRD 14 §10a, §11)."""

from __future__ import annotations

import os
import stat
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentgovern import layout
from agentgovern.errors import AgentgovernError
from agentgovern.layout import (
    M0_DIRS,
    STORE_DIRS,
    check_modes,
    create_file,
    ensure_dir,
    ensure_store,
    resolve_store,
    safe_identifier,
    store_subpath,
    write_file_atomic,
)

pytestmark = pytest.mark.req("RE-6")


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


@pytest.fixture
def open_umask() -> Iterator[None]:
    old = os.umask(0)
    try:
        yield
    finally:
        os.umask(old)


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Path]:
    home = tmp_path / "home"
    outer = tmp_path / "work"
    inner = outer / "a" / "b"
    inner.mkdir(parents=True)
    home.mkdir()
    return {"home": home, "outer": outer, "inner": inner}


# ---- resolution ----


def test_user_store_is_the_fallback(tree: dict[str, Path]) -> None:
    res = resolve_store(flag=None, env={}, cwd=tree["inner"], home=tree["home"])
    assert (res.path, res.source) == (tree["home"] / ".agentgovern", "user")


def test_project_beats_user(tree: dict[str, Path]) -> None:
    (tree["outer"] / ".agentgovern").mkdir()
    res = resolve_store(flag=None, env={}, cwd=tree["inner"], home=tree["home"])
    assert (res.path, res.source) == (tree["outer"] / ".agentgovern", "project")


def test_nearest_project_wins(tree: dict[str, Path]) -> None:
    (tree["outer"] / ".agentgovern").mkdir()
    (tree["inner"].parent / ".agentgovern").mkdir()
    res = resolve_store(flag=None, env={}, cwd=tree["inner"], home=tree["home"])
    assert res.path == tree["inner"].parent / ".agentgovern"


def test_project_marker_must_be_a_directory(tree: dict[str, Path]) -> None:
    (tree["outer"] / ".agentgovern").write_text("x")
    res = resolve_store(flag=None, env={}, cwd=tree["inner"], home=tree["home"])
    assert res.source == "user"


def test_env_beats_project(tree: dict[str, Path], tmp_path: Path) -> None:
    (tree["outer"] / ".agentgovern").mkdir()
    env = {"AGENTGOVERN_HOME": str(tmp_path / "envstore")}
    res = resolve_store(flag=None, env=env, cwd=tree["inner"], home=tree["home"])
    assert (res.path, res.source) == (tmp_path / "envstore", "env")


def test_empty_env_is_ignored(tree: dict[str, Path]) -> None:
    res = resolve_store(flag=None, env={"AGENTGOVERN_HOME": ""}, cwd=tree["inner"], home=tree["home"])
    assert res.source == "user"


def test_flag_beats_everything(tree: dict[str, Path], tmp_path: Path) -> None:
    (tree["outer"] / ".agentgovern").mkdir()
    env = {"AGENTGOVERN_HOME": str(tmp_path / "envstore")}
    flag = tmp_path / "flagstore"
    res = resolve_store(flag=flag, env=env, cwd=tree["inner"], home=tree["home"])
    assert (res.path, res.source) == (flag, "flag")


# ---- creation ----


def test_dirs_are_known() -> None:
    assert set(M0_DIRS) == {"logs", "registry", "install"}
    assert set(M0_DIRS) <= set(STORE_DIRS)
    for name in ("ledger", "index", "rejects", "spool", "policy", "approvals", "credentials", "install"):
        assert name in STORE_DIRS


def test_ensure_store_creates_m0_dirs_0700_under_open_umask(tmp_path: Path, open_umask: None) -> None:
    store = tmp_path / "s" / ".agentgovern"
    ensure_store(store)
    assert mode_of(store) == 0o700
    for name in M0_DIRS:
        assert mode_of(store / name) == 0o700
    assert not (store / "ledger").exists()
    assert os.umask(0) == 0  # umask restored to what the caller had


def test_ensure_store_is_idempotent_and_keeps_loose_modes(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    (store / "logs").chmod(0o755)
    ensure_store(store)
    assert mode_of(store / "logs") == 0o755


def test_ensure_dir_lazy(tmp_path: Path, open_umask: None) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    path = ensure_dir(store, "ledger")
    assert path == store / "ledger"
    assert mode_of(path) == 0o700
    assert ensure_dir(store, "ledger") == path


def test_ensure_dir_unknown_name_rejected(tmp_path: Path) -> None:
    ensure_store(tmp_path / "s")
    with pytest.raises(AgentgovernError) as exc:
        ensure_dir(tmp_path / "s", "nope")
    assert exc.value.reason == "identifier_invalid"


def test_store_path_is_a_file(tmp_path: Path) -> None:
    f = tmp_path / "file"
    f.write_text("x")
    with pytest.raises(AgentgovernError) as exc:
        ensure_store(f)
    assert exc.value.reason == "store_unwritable"


def test_store_not_writable(tmp_path: Path) -> None:
    store = tmp_path / "s"
    store.mkdir(mode=0o500)
    store.chmod(0o500)
    try:
        if os.access(store, os.W_OK):
            pytest.skip("running with privileges that ignore directory modes")
        with pytest.raises(AgentgovernError) as exc:
            ensure_store(store)
        assert exc.value.reason == "store_unwritable"
    finally:
        store.chmod(0o700)


def test_create_failure_maps_to_store_unwritable(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as exc:
        create_file(tmp_path / "missing" / "f", b"x")
    assert exc.value.reason == "store_unwritable"
    with pytest.raises(AgentgovernError) as exc2:
        write_file_atomic(tmp_path / "missing" / "f", b"x")
    assert exc2.value.reason == "store_unwritable"


def test_mkdir_failure_maps_to_store_unwritable(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    (store / "ledger").write_text("in the way")
    with pytest.raises(AgentgovernError) as exc:
        ensure_dir(store, "ledger")
    assert exc.value.reason == "store_unwritable"


def test_create_file_mode_and_excl(tmp_path: Path, open_umask: None) -> None:
    path = tmp_path / "f.bin"
    create_file(path, b"one")
    assert mode_of(path) == 0o600
    assert path.read_bytes() == b"one"
    with pytest.raises(AgentgovernError) as exc:
        create_file(path, b"two")
    assert exc.value.reason == "store_unwritable"
    assert path.read_bytes() == b"one"


def test_atomic_write_mode_and_replace(tmp_path: Path, open_umask: None) -> None:
    path = tmp_path / "f.bin"
    write_file_atomic(path, b"one")
    write_file_atomic(path, b"two")
    assert path.read_bytes() == b"two"
    assert mode_of(path) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["f.bin"]


def test_atomic_write_cleans_temp_on_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(src: object, dst: object) -> None:
        raise OSError("nope")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(AgentgovernError):
        write_file_atomic(tmp_path / "f", b"x")
    assert list(tmp_path.iterdir()) == []


def test_mode_verification_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(layout, "_expected_ok", lambda path, want: False)
    with pytest.raises(AgentgovernError) as exc:
        create_file(tmp_path / "f", b"x")
    assert exc.value.reason == "store_mode_loose"


# ---- check_modes ----


def test_clean_store_has_no_findings(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    create_file(store / "config.toml", b"")
    assert check_modes(store) == []


def test_loose_modes_reported_not_changed(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    cfg = store / "config.toml"
    create_file(cfg, b"")
    cfg.chmod(0o644)
    (store / "logs").chmod(0o755)
    findings = check_modes(store)
    by_path = {f.path: f for f in findings}
    assert set(by_path) == {cfg, store / "logs"}
    assert by_path[cfg].mode == 0o644
    assert by_path[cfg].expected == 0o600
    assert by_path[cfg].fix == f"chmod 600 {cfg}"
    assert by_path[store / "logs"].fix == f"chmod 700 {store / 'logs'}"
    assert mode_of(cfg) == 0o644
    assert mode_of(store / "logs") == 0o755


def test_fix_line_quotes_awkward_paths(tmp_path: Path) -> None:
    store = tmp_path / "my store"
    ensure_store(store)
    store.chmod(0o755)
    (finding,) = check_modes(store)
    assert finding.fix == f"chmod 700 '{store}'"


def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    target = tmp_path / "outside"
    target.mkdir()
    target.chmod(0o755)
    (store / "link").symlink_to(target)
    assert check_modes(store) == []


def test_foreign_owner_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = tmp_path / "s"
    ensure_store(store)
    monkeypatch.setattr(layout, "_current_uid", lambda: os.getuid() + 1)
    findings = check_modes(store)
    assert findings
    assert all("owned by uid" in f.fix for f in findings)
    assert all(f.mode == 0o700 for f in findings)


def test_missing_store_has_no_findings(tmp_path: Path) -> None:
    assert check_modes(tmp_path / "absent") == []


# ---- identifiers ----


@pytest.mark.parametrize("good", ["a", "A_b-9", "stop_01-x"])
def test_safe_identifier_accepts(good: str) -> None:
    assert safe_identifier(good) == good


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "a.b", "..", "naïve", "名前", "a b", "a\n", "x\x00"])
def test_safe_identifier_rejects(bad: str) -> None:
    with pytest.raises(AgentgovernError) as exc:
        safe_identifier(bad)
    assert exc.value.reason == "identifier_invalid"


def test_store_subpath(tmp_path: Path) -> None:
    assert store_subpath(tmp_path, "stops", "s_1", "plan") == tmp_path / "stops" / "s_1" / "plan"
    with pytest.raises(AgentgovernError):
        store_subpath(tmp_path, "stops", "../etc")


def test_parent_is_a_file(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    with pytest.raises(AgentgovernError) as exc:
        ensure_store(blocker / "sub" / "s")
    assert exc.value.reason == "store_unwritable"


def test_symlinked_store_is_refused(tmp_path: Path) -> None:  # M0-CR-01
    outside = tmp_path / "outside"
    outside.mkdir()
    store = tmp_path / "store"
    store.symlink_to(outside)
    with pytest.raises(AgentgovernError) as err:
        ensure_store(store)
    assert err.value.reason == "store_unwritable"
    assert list(outside.iterdir()) == []


def test_symlinked_subdir_is_refused(tmp_path: Path) -> None:  # M0-CR-01
    outside = tmp_path / "outside"
    outside.mkdir()
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    (store / "logs").symlink_to(outside)
    with pytest.raises(AgentgovernError) as err:
        ensure_store(store)
    assert err.value.reason == "store_unwritable"
    with pytest.raises(AgentgovernError):
        ensure_dir(store, "logs")
    assert list(outside.iterdir()) == []


def test_files_never_follow_a_link(tmp_path: Path) -> None:  # M0-CR-01
    victim = tmp_path / "victim"
    victim.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(victim)
    with pytest.raises(AgentgovernError):
        create_file(link, b"x")
    with pytest.raises(AgentgovernError):
        write_file_atomic(link, b"x")
    assert victim.read_text() == "keep"
    assert link.is_symlink()


def test_concurrent_umask_changes_never_leave_the_umask_changed() -> None:
    """Every umask change goes through layout.hold_umask/release_umask, so threads never interleave."""
    start = os.umask(0o022)
    try:
        barrier = threading.Barrier(16)

        def churn() -> None:
            barrier.wait()
            for _ in range(200):
                old = layout.hold_umask(0o077)
                try:
                    pass
                finally:
                    layout.release_umask(old)

        threads = [threading.Thread(target=churn) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert os.umask(0o022) == 0o022
    finally:
        os.umask(start)
