"""`agentgovern verify` end to end over the golden vectors (WBS 1.9a)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agentgovern.cli import main
from agentgovern.errors import ExitCode
from tests import ledger_vectors as vec

pytestmark = pytest.mark.req("RE-10")


def _store(tmp_path: Path, vector: str) -> Path:
    ledger = tmp_path / "store" / "ledger"
    ledger.mkdir(parents=True)
    shutil.copy(vec.VECTOR_DIR / vector / "ledger.jsonl", ledger / "seg-00000001.jsonl")
    return tmp_path / "store"


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_vector_verdict_and_exit_code(name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, expected = vec.load_vector(vec.VECTOR_DIR / name)
    store = _store(tmp_path, name)
    code = main(["verify", "--home", str(store), "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == expected["exit"]
    assert doc["exit"] == expected["exit"]
    assert doc["verdicts"]["intact"] == ("yes" if expected["intact"] else "no")
    assert doc["verdicts"]["complete"] == expected["complete"]
    assert doc["first_bad_seq"] == expected["first_bad_seq"]
    assert sorted([b["seq"], b["kind"]] for b in doc["breaks"]) == expected["breaks"]
    assert doc["gaps"] == expected["gaps"]
    assert doc["tombstones"] == expected["tombstones"]
    assert doc["purges"] == expected["purges"]


def test_global_home_flag_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _store(tmp_path, "valid")
    assert main(["--home", str(store), "verify"]) == ExitCode.OK
    monkeypatch.setenv("AGENTGOVERN_HOME", str(store))
    assert main(["verify"]) == ExitCode.OK
    assert "intact: yes" in capsys.readouterr().out


def test_human_output_names_first_bad_seq(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = _store(tmp_path, "tampered-payload")
    assert main(["verify", "--home", str(store)]) == ExitCode.INTEGRITY
    assert "first bad seq: 5" in capsys.readouterr().out


def test_plain_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = _store(tmp_path, "gap")
    assert main(["verify", "--home", str(store), "--plain"]) == ExitCode.INCOMPLETE
    assert "gaps=6" in capsys.readouterr().out.splitlines()


def test_missing_store_is_fail_closed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["verify", "--home", str(tmp_path / "none")]) == ExitCode.FAIL_CLOSED
    assert capsys.readouterr().err


def test_run_flag_and_no_children(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = _store(tmp_path, "valid")
    run_id = vec.CTX["run_id"]
    assert main(["verify", "--home", str(store), "--json", "--run", run_id]) == ExitCode.OK
    doc = json.loads(capsys.readouterr().out)
    assert doc["run"]["id"] == run_id
    assert doc["run"]["records"] == 11
    assert main(["verify", "--home", str(store), "--json", "--run", run_id, "--no-children"]) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["run"]["include_children"] is False


def test_unknown_run_is_usage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = _store(tmp_path, "valid")
    code = main(["verify", "--home", str(store), "--run", "01JNOSUCHRUN0000000000000A"])
    assert code == ExitCode.USAGE
    assert capsys.readouterr().err


def test_verify_does_not_modify_the_store(tmp_path: Path) -> None:
    store = _store(tmp_path, "tombstoned")
    before = {p: p.read_bytes() for p in store.rglob("*") if p.is_file()}
    main(["verify", "--home", str(store)])
    assert {p: p.read_bytes() for p in store.rglob("*") if p.is_file()} == before
    assert {p for p in store.rglob("*") if p.is_file()} == set(before)


def test_cli_checks_types_against_the_event_registry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _store(tmp_path, "unregistered-type")
    assert main(["verify", "--home", str(store), "--json"]) == ExitCode.OK
    warnings = json.loads(capsys.readouterr().out)["warnings"]
    assert any(w.get("kind") == "unregistered_type" for w in warnings), warnings
