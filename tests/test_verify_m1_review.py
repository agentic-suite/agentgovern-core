"""Verify findings of the 0.1.0-M1 code review: M1-CR-SIGN-01, 03, 04 and VER-05, 10, 11, 12, 13, 17."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from agentgovern.cli import main
from agentgovern.clock import FakeClock
from agentgovern.errors import ExitCode
from agentgovern.record import verify
from agentgovern.record.ledger import chain, checkpoint
from agentgovern.record.sign import rotation
from agentgovern.record.sign.signer import create_signer
from tests import ledger_vectors as vec
from tests import signature_vectors as sigvec
from tests.test_verify import _typed_chain
from tests.verify_support import build_store

pytestmark = pytest.mark.req("RE-10", "RE-21", "RE-22")


def _run(store: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, dict[str, Any]]:
    code = main(["verify", "--home", str(store), "--json", *extra])
    return code, json.loads(capsys.readouterr().out)


@pytest.fixture(autouse=True)
def _no_user_trust(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)


def _signature_store(tmp_path: Path, name: str) -> Path:
    return build_store(tmp_path, sigvec.VECTOR_DIR / name, "jsonl")


def _strip_signatures(store: Path) -> None:
    for path in (store / "ledger" / "checkpoints").glob("cp-*.json"):
        body = json.loads(path.read_bytes())
        for name in ("sig", "key_id", "alg"):
            body[name] = None
        body["attestation"] = "self"
        path.write_text(json.dumps(body, sort_keys=True, separators=(",", ":")))


def test_sign01_an_unsigned_checkpoint_in_a_store_with_a_ledger_key_is_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _signature_store(tmp_path, "self-attested")
    _strip_signatures(store)
    code, doc = _run(store, capsys)
    assert (code, doc["signature_result"]) == (ExitCode.OK, "unsigned")  # nothing has ever signed here
    create_signer(store, "ledger", FakeClock())
    code, doc = _run(store, capsys)
    assert (code, doc["signature_result"]) == (ExitCode.INTEGRITY, "invalid")


def test_sign03_and_04_a_self_attested_rotation_with_no_trust_file_is_not_untrusted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _signature_store(tmp_path, "rotation")
    shutil.rmtree(store / "ledger" / "checkpoints")  # nothing claims keyed
    code, doc = _run(store, capsys)
    assert code == ExitCode.OK
    assert [r["label"] for r in doc["rotations"]] == ["self"]


def test_sign04_a_keyed_store_still_consults_trust(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _signature_store(tmp_path, "rotation")
    code, doc = _run(store, capsys)  # keyed checkpoints, no trust file
    assert code == ExitCode.INTEGRITY
    assert [r["label"] for r in doc["rotations"]] == ["untrusted_key"]


def test_sign03_a_forged_rotation_does_not_retire_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retired: list[dict[str, str]] = []
    real = rotation.superseded_at

    def spy(payloads: Any) -> dict[str, str]:
        found = real(payloads)
        retired.append(found)
        return found

    monkeypatch.setattr("agentgovern.record.verify.superseded_at", spy)
    seen = verify._Seen(rotations=[(1, {"old_key_id": "a", "new_key_id": "b", "rotated_at": "x"})])
    report = verify.Report(chain.verify_chain(vec.build_chain(2)))
    verify._check_sidecars(report, seen, verify.Anchors(), [])
    assert report.rotations[0]["label"] == "bad_signature"
    assert retired == [{}]


@pytest.mark.parametrize("kind", ["jsonl", "sqlite"])
def test_ver05_a_mixed_store_does_not_verify(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "valid", "sqlite")
    (store / "ledger" / "seg-00000001.jsonl").write_bytes(b"tampered\n")
    code, doc = _run(store, capsys)
    assert code == ExitCode.INTEGRITY
    assert "store_mixed" in [b["kind"] for b in doc["breaks"]]


def test_ver10_a_wal_without_shm_is_read_and_nothing_is_created(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    con = sqlite3.connect(source)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t(x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    copy = tmp_path / "copy"
    copy.mkdir()
    shutil.copy(source, copy / "ledger.db")
    shutil.copy(tmp_path / "source.db-wal", copy / "ledger.db-wal")
    con.close()
    before = sorted(p.name for p in copy.iterdir())
    reader = checkpoint._sqlite_ro(copy / "ledger.db")
    assert reader.execute("SELECT x FROM t").fetchall() == [(1,)]
    reader.close()
    assert sorted(p.name for p in copy.iterdir()) == before


def test_ver11_a_wrong_run_id_does_not_hide_a_broken_chain(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "tampered-payload", "jsonl")
    code, doc = _run(store, capsys, "--run", "01JNOSUCHRUN0000000000000A")
    assert code == ExitCode.INTEGRITY
    assert doc["run"] is None
    assert "run_not_found" in [w["kind"] for w in doc["warnings"]]


@pytest.mark.parametrize(
    ("vector", "expected"), [("valid", ExitCode.USAGE), ("tampered-payload", ExitCode.INTEGRITY)]
)
def test_ver11_a_damaged_trust_file_does_not_hide_a_broken_chain(
    vector: str, expected: ExitCode, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / vector, "jsonl")
    (store / "trust.toml").write_text("not = [toml")
    assert main(["verify", "--home", str(store)]) == expected
    assert "trust.toml" in capsys.readouterr().err


def test_ver12_a_window_left_open_at_the_tail_is_flagged() -> None:
    doc = verify.verify_lines(_typed_chain(["coverage-window-open"])).to_dict()
    assert "coverage_window_open" in [w["kind"] for w in doc["warnings"]]


def test_ver12_the_statement_names_the_unanchored_tail() -> None:
    assert "after seq 11" in verify.forensic_statement(checkpoints=1, seals=0, anchored_to=11)


def test_ver13_an_unsupported_format_is_not_called_invalid() -> None:
    lines, _ = vec.load_vector(vec.VECTOR_DIR / "unknown-format")
    report = verify.verify_lines(lines)
    assert report.exit_code == ExitCode.FAIL_CLOSED
    assert report.to_dict()["signature_result"] == "unsigned"


@pytest.mark.parametrize("kind", ["jsonl", "sqlite"])
def test_ver17_the_large_vector_has_2500_records_and_two_checkpoints(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "valid-checkpointed", kind)  # type: ignore[arg-type]
    code, doc = _run(store, capsys)
    assert code == ExitCode.OK
    assert doc["records"] == 2500
    assert [c["seq"] for c in doc["checkpoints"]] == [999, 1999]
    assert doc["warnings"] == []
