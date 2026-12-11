"""4.11 A store that has ever held signed policy never falls back to the preset (owner decision, 2026-12-10).

"Ever signed" comes from the hash-chained ledger (a ``policy-verified`` record) and from the loader's own
memory, never from a file or folder in the store that an agent could write. A ledger that cannot be read
fails closed.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from agentgovern.decide.engine import Settings, Unavailable
from agentgovern.decide.policy.load import PolicyLoader, Refused, open_source
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decide.signing.history import VERIFIED_TYPE, ever_signed
from agentgovern.decide.signing.verify import SignatureGate, signing_gate
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_store
from tests.decide.signing_support import NOW, Rig, make_rig
from tests.decide.test_signing_load import snapshot, types
from tests.tx_participant import open_ledger

pytestmark = pytest.mark.req("DE-85")

SETTINGS = Settings()
OTHER = "agentgovern.test.other.v1"


def ledger_with(store: Path, sink: str, *types_: str, payload: dict[str, object] | None = None) -> None:
    with open_ledger(store / "ledger", sink) as ledger:
        for t in types_:
            ledger.append(t, payload or {"id": "x"})


# ---- ever_signed ---------------------------------------------------------------------------------------


def test_a_store_with_no_ledger_never_signed(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    assert ever_signed(store) is False
    assert ever_signed(tmp_path / "nowhere") is False


@pytest.mark.parametrize("sink", ["jsonl", "sqlite"])
def test_a_ledger_with_a_policy_verified_record_was_signed(tmp_path: Path, sink: str) -> None:
    store = tmp_path / "store"
    ledger_with(store, sink, OTHER, VERIFIED_TYPE, OTHER)
    assert ever_signed(store) is True


@pytest.mark.parametrize("sink", ["jsonl", "sqlite"])
def test_a_ledger_without_one_was_never_signed(tmp_path: Path, sink: str) -> None:
    store = tmp_path / "store"
    ledger_with(store, sink, OTHER, "agentgovern.policy-loaded.v1")
    assert ever_signed(store) is False


def test_the_event_name_inside_another_record_is_not_a_signing(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ledger_with(store, "jsonl", OTHER, payload={"note": VERIFIED_TYPE})
    assert ever_signed(store) is False


def test_a_line_that_names_the_event_and_cannot_be_read_counts_as_signed(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ledger_with(store, "jsonl", OTHER)
    segment = next((store / "ledger").glob("seg-*.jsonl"))
    with segment.open("ab") as handle:
        handle.write(f'{{"type": "{VERIFIED_TYPE}", broken\n'.encode())
    assert ever_signed(store) is True


def test_a_ledger_database_planted_beside_the_segments_does_not_hide_a_signing(tmp_path: Path) -> None:
    """M4-CR-SIG-1: an empty SQLite ledger copied next to the JSON Lines segments must not make the
    store look unsigned (the reader used to read only the database when both were there)."""
    store = tmp_path / "store"
    ledger_with(store, "jsonl", VERIFIED_TYPE)
    other = tmp_path / "other"
    ledger_with(other, "sqlite", OTHER)
    shutil.copy(other / "ledger" / "ledger.db", store / "ledger" / "ledger.db")
    assert ever_signed(store) is True


def test_a_database_with_the_signing_and_planted_segments_is_still_signed(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ledger_with(store, "sqlite", VERIFIED_TYPE)
    other = tmp_path / "other"
    ledger_with(other, "jsonl", OTHER)
    shutil.copy(next((other / "ledger").glob("seg-*.jsonl")), store / "ledger")
    assert ever_signed(store) is True


def test_a_ledger_that_cannot_be_read_raises(tmp_path: Path) -> None:
    store = tmp_path / "store"
    (store / "ledger").mkdir(parents=True)
    (store / "ledger" / "ledger.db").write_bytes(b"not a database at all" * 50)
    with pytest.raises(AgentgovernError):
        ever_signed(store)


def test_a_ledger_database_with_no_records_table_raises(tmp_path: Path) -> None:
    store = tmp_path / "store"
    (store / "ledger").mkdir(parents=True)
    sqlite3.connect(store / "ledger" / "ledger.db").close()
    with pytest.raises(AgentgovernError):
        ever_signed(store)


# ---- the loader ----------------------------------------------------------------------------------------


def empty_the_root(rig: Rig) -> None:
    for entry in rig.root.iterdir():
        entry.unlink()


def gate_with_history(rig: Rig, required: int = 1) -> SignatureGate:
    return SignatureGate(
        rig.store,
        rig.user_dir,
        {},
        required=required,
        now=lambda: NOW,
        ever_signed=lambda: ever_signed(rig.store),
    )


def test_deleted_files_after_a_signed_load_deny_everything_in_the_same_process(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=rig.gate(1))
    good = snapshot(loader.current())
    empty_the_root(rig)
    assert loader.reload() is good  # the held policy stays; the preset is not applied
    assert loader.refusal is not None


def test_deleted_files_after_a_signed_policy_that_failed_to_load_still_deny(tmp_path: Path) -> None:
    """The memory is sticky: a malformed signed policy replaced the snapshot; the store was still signed."""
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=rig.gate(1))
    snapshot(loader.current())
    (rig.root / "rules.cedar").write_text("not cedar\n", encoding="utf-8")
    rig.sign("ana")
    assert isinstance(loader.reload(), Unavailable)
    empty_the_root(rig)
    assert isinstance(loader.reload(), Unavailable)
    assert isinstance(loader.refusal, Refused)
    assert loader.refusal.reason == "policy_unsigned"


def test_a_fresh_loader_on_a_store_that_was_signed_denies_everything_when_the_files_are_gone(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path, "ana")
    ledger_with(rig.store, "jsonl", VERIFIED_TYPE)
    empty_the_root(rig)
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=gate_with_history(rig))
    found = loader.current()
    assert isinstance(found, Unavailable)
    assert found.code == "policy_unavailable"
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_unsigned"
    events = loader.drain_events()
    assert types(events) == ["PolicyRefused"]


def test_a_fresh_store_with_no_signing_history_keeps_the_preset(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    ledger_with(rig.store, "jsonl", OTHER, "agentgovern.policy-loaded.v1")
    empty_the_root(rig)
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=gate_with_history(rig))
    assert snapshot(loader.current()).source == "preset"
    assert loader.refusal is None


def test_a_file_an_agent_can_write_does_not_make_a_store_signed(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    (rig.store / "signed").write_text("yes", encoding="utf-8")
    (rig.store / "keys").mkdir(exist_ok=True)
    rig.sign("ana")  # a signature file in a root that is then emptied
    empty_the_root(rig)
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=gate_with_history(rig))
    assert snapshot(loader.current()).source == "preset"


def test_a_ledger_that_cannot_be_read_denies_everything(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    (rig.store / "ledger").mkdir(exist_ok=True)
    (rig.store / "ledger" / "ledger.db").write_bytes(b"garbage" * 100)
    empty_the_root(rig)
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=gate_with_history(rig))
    found = loader.current()
    assert isinstance(found, Unavailable)
    assert found.code == "policy_unavailable"
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_unavailable"
    assert "cannot be read" in loader.refusal.errors[0].message


def test_a_gate_with_no_history_reader_trusts_only_the_loaders_memory(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    ledger_with(rig.store, "jsonl", VERIFIED_TYPE)
    empty_the_root(rig)
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=rig.gate(1))
    assert snapshot(loader.current()).source == "preset"


def test_the_gate_the_engine_opens_reads_the_ledger_of_its_store(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    gate = signing_gate(rig.store, {"AGENTGOVERN_HOME": str(rig.user_dir)})
    assert gate.ever_signed is not None
    assert gate.ever_signed() is False
    ledger_with(rig.store, "jsonl", VERIFIED_TYPE)
    assert gate.ever_signed() is True


def test_open_source_denies_a_signed_store_whose_policy_files_were_deleted(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    ledger_with(rig.store, "jsonl", VERIFIED_TYPE)
    env = {"AGENTGOVERN_HOME": str(rig.user_dir)}
    store_root = rig.store / "policy"  # nothing there: no policy files
    assert not store_root.exists()
    loader = open_source(rig.store, SETTINGS, env)
    assert isinstance(loader.current(), Unavailable)
    fresh = tmp_path / "fresh"
    ensure_store(fresh)
    assert snapshot(open_source(fresh, SETTINGS, env).current()).source == "preset"
    named = open_source(rig.store, SETTINGS, {**env, POLICY_PATH_ENV: str(rig.root)})
    assert isinstance(named.current(), Unavailable)  # unsigned files in an explicit root: refused as ever
