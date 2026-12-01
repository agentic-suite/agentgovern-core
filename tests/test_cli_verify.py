"""`agentgovern verify` end to end over the golden vectors (WBS 1.9a)."""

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
from agentgovern.record.ledger import chain, checkpoint
from agentgovern.record.sign.checkpoints import LedgerCheckpointSigner
from agentgovern.record.sign.signer import create_signer
from agentgovern.record.sign.trust import publish_key
from tests import checkpoint_support as cs
from tests import ledger_vectors as vec
from tests import signature_vectors as sigvec
from tests.verify_support import Kind, build_store

pytestmark = pytest.mark.req("RE-10", "RE-21", "RE-22")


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


# --- 1.9b: every vector through the CLI, on both sinks ----------------------------------------

SINKS: tuple[Kind, ...] = ("jsonl", "sqlite")


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, Any]]:
    code = main([*args, "--json"])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_chain_vector_on_both_sinks(
    name: str, kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, expected = vec.load_vector(vec.VECTOR_DIR / name)
    store = build_store(tmp_path, vec.VECTOR_DIR / name, kind)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == doc["exit"] == expected["exit"]
    assert doc["verdicts"]["intact"] == ("yes" if expected["intact"] else "no")
    assert doc["verdicts"]["complete"] == expected["complete"]
    assert doc["first_bad_seq"] == expected["first_bad_seq"]
    assert sorted([b["seq"], b["kind"]] for b in doc["breaks"]) == expected["breaks"]


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("name", sorted(vec.STORE_SPECS))
def test_store_vector_on_both_sinks(
    name: str, kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if name == "torn-tail" and kind == "sqlite":
        pytest.skip("a SQLite ledger has no torn tail: a transaction is whole or absent (design §5.4)")
    expected = json.loads((vec.VECTOR_DIR / name / "expected.json").read_text())
    store = build_store(tmp_path, vec.VECTOR_DIR / name, kind)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == doc["exit"] == expected["exit"]
    assert doc["verdicts"]["intact"] == ("yes" if expected["intact"] else "no")
    assert doc["verdicts"]["complete"] == expected["complete"]
    assert doc["signature_result"] == expected["signature_result"]
    assert doc["first_bad_seq"] == expected["first_bad_seq"]
    assert [[b["seq"], b["kind"], b["window"]] for b in doc["breaks"]] == expected["breaks"]
    tail = doc["truncated_tail"]
    assert (None if tail is None else tail["bytes"]) == expected["truncated_tail"]


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("name", sorted(sigvec.SPECS))
def test_signature_vector_on_both_sinks(
    name: str, kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = sigvec.VECTOR_DIR / name
    expected = json.loads((directory / "expected.json").read_text())
    store = build_store(tmp_path, directory, kind)
    args = ["verify", "--home", str(store)]
    if (directory / "trust.toml").exists():
        args += ["--trust", str(directory / "trust.toml")]
    code, doc = _run(args, capsys)
    assert code == doc["exit"] == expected["exit"]
    assert doc["signature_result"] == expected["signature_result"]
    # the forged checkpoint of bad-signature also claims count 99, which is a chain break of its own
    assert doc["verdicts"]["intact"] == ("no" if name == "bad-signature" else "yes")
    got = {f"cp-{c['seq']:012d}.json": c["result"] for c in doc["checkpoints"]}
    assert got == {k: v["result"] for k, v in expected["checkpoints"].items()}
    assert {str(r["seq"]): r["result"] for r in doc["rotations"]} == {
        k: v["result"] for k, v in expected.get("rotations", {}).items()
    }


# --- 1.9b: a store the real writer made, verified through the CLI ------------------------------


def _written_store(root: Path, kind: Kind, *, signer_name: str | None = None, total: int = 12) -> Path:
    """A store ``Ledger`` wrote with a ledger key: checkpoints every 5 records, a seal every 2 of them."""
    store = root / "store"
    (store / "ledger").mkdir(parents=True)
    clock = FakeClock(cs.START)
    key = create_signer(store, "ledger", clock)
    publish_key(store, key.record)
    ledger = cs.open_ledger(
        store / "ledger", kind, clock=clock, signer=LedgerCheckpointSigner(key, signer_name=signer_name)
    )
    cs.fill(ledger, total)
    ledger.close()
    if signer_name is not None:
        (store / "trust.toml").write_text(sigvec.trust_text((key.key_id, {})))
    return store


@pytest.mark.parametrize("kind", SINKS)
def test_self_attested_never_reads_as_attribution(
    kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, kind, total=25)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.OK
    assert doc["signature_result"] == "integrity only (self-attested)"
    assert doc["checkpoints"]
    assert all(c["attestation"] == "self" for c in doc["checkpoints"])
    assert all(c["trust_file"] is None for c in doc["checkpoints"])
    assert doc["segments"], "the writer sealed a segment"
    assert main(["verify", "--home", str(store)]) == ExitCode.OK
    text = capsys.readouterr().out
    assert "integrity only (self-attested)" in text
    assert "verified (keyed)" not in text


@pytest.mark.parametrize("kind", SINKS)
def test_keyed_names_the_trust_file_that_vouched(
    kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, kind, signer_name="release-bot")
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.OK
    assert doc["signature_result"] == "verified (keyed)"
    assert {c["trust_file"] for c in doc["checkpoints"]} == {str(store / "trust.toml")}


def test_user_overlay_vouches_when_the_repo_file_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, "jsonl", signer_name="release-bot")
    overlay = tmp_path / "user"
    overlay.mkdir()
    (store / "trust.toml").rename(overlay / "trust.toml")
    monkeypatch.setenv("AGENTGOVERN_HOME", str(overlay))
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.OK
    assert {c["trust_file"] for c in doc["checkpoints"]} == {str(overlay / "trust.toml")}


def test_a_pinned_trust_file_replaces_the_repo_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, "jsonl", signer_name="release-bot")
    pinned = tmp_path / "mine.toml"
    pinned.write_text(sigvec.trust_text((sigvec.make_signer("someone-else"), {})))
    code, doc = _run(["verify", "--home", str(store), "--trust", str(pinned)], capsys)
    assert code == ExitCode.INTEGRITY
    assert doc["signature_result"] == "untrusted key"


def test_a_missing_pinned_trust_file_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = _written_store(tmp_path, "jsonl")
    assert main(["verify", "--home", str(store), "--trust", str(tmp_path / "none.toml")]) != ExitCode.OK
    assert capsys.readouterr().err


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("seq", [1, 3, 7])
def test_g13_a_seeded_edit_is_detected(
    kind: Kind, seq: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Gate G13: change one record of a written, signed ledger and verify finds it, naming the seq."""
    store = _written_store(tmp_path, kind)
    assert main(["verify", "--home", str(store)]) == ExitCode.OK
    capsys.readouterr()
    cs.corrupt(store / "ledger", kind, seq)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INTEGRITY
    assert doc["first_bad_seq"] == seq
    assert doc["signature_result"] == "invalid"


def _edit_sidecar(  # noqa: PLR0913, PLR0917 - where (store, kind, table, key, file) and what (old, new)
    store: Path, kind: Kind, table: str, key: str, old: bytes, new: bytes, file: str
) -> None:
    if kind == "jsonl":
        path = store / "ledger" / file
        path.write_bytes(path.read_bytes().replace(old, new))
        return
    col = "seq" if table == "checkpoints" else "id"
    con = sqlite3.connect(store / "ledger" / "ledger.db")
    (body,) = con.execute(f"SELECT body FROM {table} WHERE {col} = ?", (key,)).fetchone()  # noqa: S608
    con.execute(f"UPDATE {table} SET body = ? WHERE {col} = ?", (bytes(body).replace(old, new), key))  # noqa: S608
    con.commit()
    con.close()


@pytest.mark.parametrize("kind", SINKS)
def test_a_changed_checkpoint_file_fails_its_signature(
    kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, kind)
    _edit_sidecar(
        store, kind, "checkpoints", "4", b'"count":5', b'"count":6', "checkpoints/cp-000000000004.json"
    )
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INTEGRITY
    assert doc["signature_result"] == "invalid"
    assert doc["verdicts"]["checkpoints"] == "no"


@pytest.mark.parametrize("kind", SINKS)
def test_a_changed_seal_is_a_break(kind: Kind, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = _written_store(tmp_path, kind, total=25)
    _edit_sidecar(
        store, kind, "segments", "00000001", b'"first_seq":0', b'"first_seq":1', "seg-00000001.seal.json"
    )
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INTEGRITY
    assert any(b["kind"].startswith("segment_") for b in doc["breaks"])
    assert any(not s["matches_chain"] for s in doc["segments"])


@pytest.mark.parametrize("kind", SINKS)
def test_a_store_that_is_being_verified_is_not_changed(kind: Kind, tmp_path: Path) -> None:
    store = _written_store(tmp_path, kind)
    before = {p: p.read_bytes() for p in store.rglob("*") if p.is_file()}
    main(["verify", "--home", str(store)])
    assert {p: p.read_bytes() for p in store.rglob("*") if p.is_file()} == before


def test_an_unreadable_database_is_fail_closed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ledger = tmp_path / "store" / "ledger"
    ledger.mkdir(parents=True)
    (ledger / "ledger.db").write_bytes(b"this is not a database" * 50)
    assert main(["verify", "--home", str(tmp_path / "store")]) == ExitCode.FAIL_CLOSED
    assert capsys.readouterr().err


# --- M1 review: tampered stores end in a report and exit 6, never a raw error ------------------


def _rewrite_line(store: Path, kind: Kind, seq: int, change: Any) -> None:
    """Replace stored line ``seq`` with ``change(line)``; a SQLite row may then hold any type."""
    if kind == "jsonl":
        path = next(iter(sorted((store / "ledger").glob("seg-*.jsonl"))))
        lines = path.read_bytes().split(b"\n")
        lines[seq] = change(lines[seq])
        path.write_bytes(b"\n".join(lines))
        return
    con = sqlite3.connect(store / "ledger" / "ledger.db")
    (line,) = con.execute("SELECT line FROM records WHERE seq = ?", (seq,)).fetchone()
    con.execute("UPDATE records SET line = ? WHERE seq = ?", (change(bytes(line)), seq))
    con.commit()
    con.close()


TAMPERS: dict[str, Any] = {
    "float": lambda b: b.replace(b'"n":5', b'"n":5.5'),
    "surrogate": lambda b: b.replace(b'"event 5"', b'"\\ud800"'),
    "deep": lambda b: b.replace(b'"event 5"', b"[" * 100_000 + b"]" * 100_000),
    "extra-field": lambda b: b[:-1] + b',"zz":"data"}',
    "duplicate-key": lambda b: b'{"payload":{},' + b[1:],
    "trailing-space": lambda b: b + b" ",
}


@pytest.mark.parametrize("kind", SINKS)
@pytest.mark.parametrize("change", TAMPERS.values(), ids=TAMPERS.keys())
def test_a_tampered_line_is_a_break_and_exit_6(
    change: Any,
    kind: Kind,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "valid", kind)
    _rewrite_line(store, kind, 5, change)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == doc["exit"] == ExitCode.INTEGRITY
    assert doc["first_bad_seq"] == 5
    assert doc["signature_result"] == "invalid"


SQLITE_VALUES: dict[str, str] = {
    "text": "CAST(line AS TEXT)",
    "text-bad-utf8": "CAST(x'ff' AS TEXT)",
    "integer": "1099511627776",
    "real": "1.5",
}


@pytest.mark.parametrize("value", SQLITE_VALUES.values(), ids=SQLITE_VALUES.keys())
def test_a_sqlite_row_of_the_wrong_type_is_a_break(
    value: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "valid", "sqlite")
    con = sqlite3.connect(store / "ledger" / "ledger.db")
    con.execute(f"UPDATE records SET line = {value} WHERE seq = 5")  # noqa: S608 - fixed test values
    con.commit()
    con.close()
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INTEGRITY
    assert doc["first_bad_seq"] == 5


@pytest.mark.parametrize("value", [7, "{}"], ids=["integer", "text"])
def test_a_sqlite_checkpoint_row_of_the_wrong_type_is_a_break(
    value: object, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, "sqlite")
    con = sqlite3.connect(store / "ledger" / "ledger.db")
    con.execute("UPDATE checkpoints SET body = ? WHERE seq = 4", (value,))
    con.commit()
    con.close()
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INTEGRITY
    assert any(b["kind"] == "checkpoint_invalid" for b in doc["breaks"])


@pytest.mark.parametrize("body", [b"[" * 100_000, b'{"seq":4,"\\ud800":1}'], ids=["deep", "surrogate"])
def test_a_hostile_checkpoint_file_is_a_break(
    body: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, "jsonl")
    (store / "ledger" / "checkpoints" / "cp-000000000004.json").write_bytes(body)
    assert main(["verify", "--home", str(store)]) == ExitCode.INTEGRITY
    out = capsys.readouterr().out
    assert "checkpoint_invalid" in out
    out.encode("utf-8")


def test_a_surrogate_in_a_signed_field_of_a_checkpoint_is_not_a_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, "jsonl")
    path = store / "ledger" / "checkpoints" / "cp-000000000004.json"
    doc = json.loads(path.read_bytes())
    doc["key_id"] = "\ud800"
    path.write_bytes(json.dumps(doc).encode())
    assert main(["verify", "--home", str(store), "--json"]) == ExitCode.INTEGRITY
    capsys.readouterr().out.encode("utf-8")  # printable


def test_a_deeply_nested_published_key_is_not_a_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _written_store(tmp_path, "jsonl")
    pub = next(iter((store / "keys" / "published").glob("*.pub")))
    pub.chmod(0o600)
    pub.write_bytes(b"[" * 100_000)
    assert main(["verify", "--home", str(store)]) == ExitCode.INTEGRITY


@pytest.mark.parametrize("kind", SINKS)
def test_a_tampered_float_stops_the_writer_with_a_reason_and_doctor_sees_it(
    kind: Kind, tmp_path: Path
) -> None:
    store = _written_store(tmp_path, kind)
    _rewrite_line(store, kind, 2, lambda b: b.replace(b'"n":2', b'"n":2.5'))
    found = checkpoint.check_directory(store / "ledger")
    assert any(b.seq == 2 and b.kind == "invalid_record" for b in found.breaks)
    ledger = cs.open_ledger(store / "ledger", kind)
    assert ledger.health.state == "stopped"
    ledger.close()


@pytest.mark.parametrize("kind", SINKS)
def test_an_oversize_line_is_a_break(
    kind: Kind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = build_store(tmp_path, vec.VECTOR_DIR / "valid", kind)
    monkeypatch.setattr(chain, "MAX_LINE_BYTES", 2_000)
    _rewrite_line(store, kind, 5, lambda _b: b"x" * 200_000)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INTEGRITY
    assert doc["first_bad_seq"] == 5
    assert any("longer than" in b["detail"] for b in doc["breaks"])
    assert doc["records"] == 12


def test_an_oversize_torn_tail_is_counted_not_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _store(tmp_path, "valid")
    monkeypatch.setattr(chain, "MAX_LINE_BYTES", 2_000)
    with (store / "ledger" / "seg-00000001.jsonl").open("ab") as handle:
        handle.write(b"x" * 200_000)
    code, doc = _run(["verify", "--home", str(store)], capsys)
    assert code == ExitCode.INCOMPLETE
    assert doc["truncated_tail"]["bytes"] == 200_000
