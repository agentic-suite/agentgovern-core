"""M1 code-review findings on the signing side (#225): M1-CR-SIGN-01, 02, 05-12."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern import doctor, install, layout
from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.writer import Ledger
from agentgovern.record.sign import PurposeError, create_signer, keys, signer
from agentgovern.record.sign.checkpoints import (
    LedgerCheckpointSigner,
    ledger_checkpoint_signer,
    store_has_ledger_key,
    verify_checkpoint_signature,
    verify_segment_signature,
)
from agentgovern.record.sign.rotation import (
    build_rotation_payload,
    rotate_key,
    rotation_signing_input,
    verify_rotation_chain,
)
from agentgovern.record.sign.trust import TrustStore, parse_time, parse_trust
from tests.checkpoint_support import open_ledger

pytestmark = pytest.mark.req("RE-21", "RE-22")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
AT = "2026-11-30T12:00:00.000000Z"
HEAD = "sha256:" + "a" * 64


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    layout.ensure_store(path)
    return path


def meta(store: Path, key_id: str) -> Path:
    return store / "secrets" / f"key-{key_id}.json"


def pem(store: Path, key_id: str) -> Path:
    return store / "secrets" / f"key-{key_id}.pem"


def code_of(exc: pytest.ExceptionInfo[AgentgovernError]) -> str:
    return exc.value.reason


def ledger_of(store: Path) -> Ledger:
    return open_ledger(layout.ensure_dir(store, "ledger"), "jsonl", every=50)


def point() -> cp.Checkpoint:
    return cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=AT)


def two_keys(store: Path) -> tuple[str, str]:
    clock = FakeClock(START)
    old = create_signer(store, "ledger", clock)
    clock.advance(60)
    new = create_signer(store, "ledger", clock)
    return old.key_id, new.key_id


# --- SIGN-01: a store that requires signatures -------------------------------------------------


def test_sign01_an_unsigned_item_is_bad_signature_when_signatures_are_required() -> None:
    assert verify_checkpoint_signature(point(), None).label == "unsigned"
    required = verify_checkpoint_signature(point(), None, require_signature=True)
    assert required.label == "bad_signature"
    assert required.failing
    seal = cp.Segment(id="00000001", first_seq=0, last_seq=4, head_hash=HEAD, anchor_prev=HEAD, sealed_at=AT)
    assert verify_segment_signature(seal, None, require_signature=True).label == "bad_signature"


def test_sign01_a_signed_item_is_unaffected_by_the_requirement(store: Path) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    signed = LedgerCheckpointSigner(held).sign_checkpoint(point())
    public = held.record.public_raw()
    assert verify_checkpoint_signature(signed, public, require_signature=True).label == "self"


def test_sign01_store_has_ledger_key(store: Path) -> None:
    assert not store_has_ledger_key(store)
    create_signer(store, "executor", FakeClock(START))
    assert not store_has_ledger_key(store)
    held = create_signer(store, "ledger", FakeClock(START))
    assert store_has_ledger_key(store)
    meta(store, held.key_id).write_text("{", encoding="utf-8")
    assert store_has_ledger_key(store)  # unreadable still counts


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_sign01_an_unlistable_secrets_directory_may_hold_a_ledger_key(store: Path) -> None:
    layout.ensure_dir(store, "secrets").chmod(0o000)
    try:
        assert store_has_ledger_key(store)
    finally:
        (store / "secrets").chmod(0o700)


# --- SIGN-02: an unreadable ledger key fails closed --------------------------------------------


def _corrupt(store: Path, key_id: str, how: str) -> None:
    if how == "sidecar-corrupt":
        meta(store, key_id).write_text("{", encoding="utf-8")
    elif how == "sidecar-missing":
        meta(store, key_id).unlink()
    elif how == "pem-loose":
        pem(store, key_id).chmod(0o644)
    else:
        pem(store, key_id).unlink()


HOW = ["sidecar-corrupt", "sidecar-missing", "pem-loose", "pem-missing"]


@pytest.mark.parametrize("how", HOW)
def test_sign02_the_only_key_unreadable_never_means_unsigned(store: Path, how: str) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    _corrupt(store, held.key_id, how)
    for opener in (ledger_checkpoint_signer, lambda s: signer.open_signer(s, "ledger")):
        with pytest.raises(AgentgovernError) as caught:
            opener(store)
        assert code_of(caught) == "signing_key_missing"


@pytest.mark.parametrize("how", HOW)
def test_sign02_no_fallback_to_the_older_key(store: Path, how: str) -> None:
    _, newest = two_keys(store)
    _corrupt(store, newest, how)
    with pytest.raises(AgentgovernError) as caught:
        ledger_checkpoint_signer(store)
    assert code_of(caught) == "signing_key_missing"


def test_sign02_scan_and_list_report_unreadable_keys(store: Path) -> None:
    old, new = two_keys(store)
    meta(store, new).write_text("{", encoding="utf-8")
    found = keys.scan_keys(store)
    assert found.unreadable == (new,)
    assert [r.key_id for r in found.records] == [old]
    with pytest.raises(AgentgovernError) as caught:
        keys.list_keys(store, "ledger")
    assert code_of(caught) == "signing_key_missing"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_sign02_an_unlistable_secrets_directory_is_not_no_keys(store: Path) -> None:
    create_signer(store, "ledger", FakeClock(START))
    (store / "secrets").chmod(0o000)
    try:
        with pytest.raises(AgentgovernError) as caught:
            ledger_checkpoint_signer(store)
    finally:
        (store / "secrets").chmod(0o700)
    assert code_of(caught) == "signing_key_missing"


def _doctor(tmp_path: Path, store: Path) -> doctor.DoctorContext:
    return doctor.DoctorContext(
        store=layout.StoreResolution(store, "flag"),
        env={},
        cwd=tmp_path,
        home=tmp_path,
        clock=FakeClock(START),
        config=None,
        config_error=None,
        runtime_dir=tmp_path / "run",
        uid=os.getuid(),
        python=(3, 12),
        platform="linux",
    )


@pytest.mark.parametrize("how", HOW)
def test_sign02_doctor_fails_on_an_unreadable_ledger_key(tmp_path: Path, store: Path, how: str) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    _corrupt(store, held.key_id, how)
    status, detail, fix = doctor.check_ledger_key(_doctor(tmp_path, store))
    assert status == "fail", detail
    assert fix is not None


def _apply(plan: install.Plan) -> None:
    install.apply_init(plan, is_tty=False, yes=True, dry_run=False, confirm=lambda _: False)


@pytest.mark.parametrize("how", ["sidecar-corrupt", "sidecar-missing"])
def test_sign02_init_does_not_make_a_second_key(tmp_path: Path, how: str) -> None:
    project = tmp_path / "project"
    project.mkdir()
    first = install.plan_init(project_dir=project, profile="solo", overrides={}, ledger_key=True)
    _apply(first)
    (held,) = keys.list_keys(first.store, "ledger")
    _corrupt(first.store, held.key_id, how)
    again = install.plan_init(project_dir=project, profile="solo", overrides={}, ledger_key=True)
    assert not again.creates_ledger_key
    _apply(again)
    assert len(list((first.store / "secrets").glob("key-*.pem"))) == 1


def test_sign02_only_a_pending_ledger_key_is_not_no_key(tmp_path: Path, store: Path) -> None:
    keys.generate_key(store, "ledger", FakeClock(START), pending=True)
    status, detail, _ = doctor.check_ledger_key(_doctor(tmp_path, store))
    assert status == "fail", detail
    with pytest.raises(AgentgovernError) as caught:
        ledger_checkpoint_signer(store)
    assert code_of(caught) == "signing_key_missing"


# --- SIGN-05: hostile trust input fails closed -------------------------------------------------

EXTREME = datetime.fromisoformat("0001-01-01T00:00:00+23:59")


def test_sign05_an_extreme_offset_time_is_not_a_time() -> None:
    assert parse_time(EXTREME) is None
    assert parse_time(datetime.fromisoformat("9999-12-31T23:59:59-23:59")) is None


@pytest.mark.parametrize("name", ["not_before", "not_after", "revoked_at"])
def test_sign05_an_extreme_offset_in_a_trust_file_is_config_invalid(name: str) -> None:
    fields = {"not_before": "2026-01-01T00:00:00Z", name: "0001-01-01T00:00:00+23:59"}
    body = "".join(f"{k} = {v}\n" for k, v in fields.items())
    text = f'[[key]]\nkey_id = "{"a" * 64}"\npurpose = "ledger"\nsigner = "x"\n{body}'
    with pytest.raises(AgentgovernError) as caught:
        parse_trust(text, "repo")
    assert code_of(caught) == "config_invalid"


def test_sign05_deeply_nested_toml_is_config_invalid() -> None:
    with pytest.raises(AgentgovernError) as caught:
        parse_trust("x = " + "[" * 100_000 + "]" * 100_000, "repo")
    assert code_of(caught) == "config_invalid"


def test_sign05_accepts_is_false_for_an_extreme_time() -> None:
    assert TrustStore().accepts("a" * 64, "ledger", EXTREME) is False


# --- SIGN-06: a rotation that failed to append -------------------------------------------------


class Broken:
    def append_reserved(self, *args: Any, **kwargs: Any) -> Any:
        raise OSError("disk full")


def test_sign06_rerun_after_a_failed_append_keeps_the_chain_walkable(store: Path) -> None:
    clock = FakeClock(START)
    root = create_signer(store, "ledger", clock)
    clock.advance(60)
    with pytest.raises(OSError, match="disk full"):
        rotate_key(store, Broken(), clock)  # type: ignore[arg-type]
    held = ledger_checkpoint_signer(store)
    assert held is not None
    assert held.signer.key_id == root.key_id  # the unused key does not sign
    clock.advance(60)
    with ledger_of(store) as ledger:
        done = rotate_key(store, ledger, clock)
    assert done.payload["old_key_id"] == root.key_id
    assert len(list((store / "secrets").glob("key-*.pem"))) == 2  # the unused key was used
    assert not list((store / "secrets").glob("*.pending"))
    chain = verify_rotation_chain([done.payload], root.key_id, root.record.public_raw())
    assert chain.ok
    current = ledger_checkpoint_signer(store)
    assert current is not None
    assert current.signer.key_id == done.payload["new_key_id"]


def test_sign06_a_pending_key_cannot_be_named_as_the_old_key(store: Path) -> None:
    clock = FakeClock(START)
    create_signer(store, "ledger", clock)
    with pytest.raises(OSError, match="disk full"):
        rotate_key(store, Broken(), clock)  # type: ignore[arg-type]
    (unused,) = [p.stem.removeprefix("key-") for p in (store / "secrets").glob("*.pending")]
    with pytest.raises(AgentgovernError) as caught:
        rotate_key(store, Broken(), clock, old_key_id=unused)  # type: ignore[arg-type]
    assert code_of(caught) == "signing_key_missing"


# --- SIGN-07: the chain ------------------------------------------------------------------------


def _chain_parts(store: Path) -> tuple[Any, Any, Any]:
    clock = FakeClock(START)
    a, b, c = (create_signer(store, "ledger", clock) for _ in range(3))
    return a, b, c


def _walk(root: Any, payloads: list[Mapping[str, Any]], **kwargs: Any) -> Any:
    return verify_rotation_chain(payloads, root.key_id, root.record.public_raw(), **kwargs)


T1, T2, T3 = (f"2026-12-0{n}T00:00:00.000000Z" for n in (1, 2, 3))


def test_sign07_rotated_at_must_increase(store: Path) -> None:
    a, b, c = _chain_parts(store)
    first = build_rotation_payload(a, b, T2)
    for at in (T1, T2):
        chain = _walk(a, [first, build_rotation_payload(b, c, at)])
        assert not chain.ok
        assert "rotated_at" in chain.reason
    assert _walk(a, [first, build_rotation_payload(b, c, T3)]).ok


def test_sign07_a_cycle_is_refused(store: Path) -> None:
    a, b, _ = _chain_parts(store)
    chain = _walk(a, [build_rotation_payload(a, b, T1), build_rotation_payload(b, a, T2)])
    assert not chain.ok
    assert "already" in chain.reason


def test_sign07_purpose_does_not_change_along_the_chain(store: Path) -> None:
    clock = FakeClock(START)
    a, b, c = _chain_parts(store)
    x, y = (create_signer(store, "executor", clock) for _ in range(2))
    first = build_rotation_payload(a, b, T1)
    # b's private key signs a record that claims another purpose
    forged = _resigned(b, c, "executor", T2)
    chain = _walk(a, [first, forged])
    assert not chain.ok
    assert "purpose" in chain.reason
    assert not _walk(x, [build_rotation_payload(x, y, T1)], purpose="ledger").ok
    assert _walk(x, [build_rotation_payload(x, y, T1)], purpose="executor").ok


def _resigned(old: Any, new: Any, purpose: str, at: str) -> dict[str, str]:
    subject = {
        "purpose": purpose,
        "old_key_id": old.key_id,
        "new_key_id": new.key_id,
        "new_public_key": new.record.public_key,
        "alg": "ed25519",
        "rotated_at": at,
    }
    data = rotation_signing_input(subject)
    return {
        **subject,
        "sig_old": keys.b64u_encode(old.sign(data)),
        "sig_new": keys.b64u_encode(new.sign(data)),
    }


def test_sign07_a_repeat_of_the_last_link_is_tolerated(store: Path) -> None:
    """A crash after the append and before the marker is cleared appends the same link again."""
    a, b, c = _chain_parts(store)
    chain = _walk(
        a,
        [
            build_rotation_payload(a, b, T1),
            build_rotation_payload(a, b, T2),
            build_rotation_payload(b, c, T3),
        ],
    )
    assert chain.ok, chain.reason
    assert chain.current_key_id == c.key_id


# --- SIGN-08: purpose is bound to the key ------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"), [("purpose", "ledger"), ("created_at", AT.replace("12:", "13:"))]
)
def test_sign08_editing_the_sidecar_makes_the_key_unusable(store: Path, field: str, value: str) -> None:
    held = create_signer(store, "executor", FakeClock(START))
    data = json.loads(meta(store, held.key_id).read_text(encoding="utf-8"))
    data[field] = value
    meta(store, held.key_id).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        signer.open_signer(store, "ledger", held.key_id)
    assert code_of(caught) == "signing_key_missing"


def test_sign08_the_purpose_binding_is_not_a_signable_domain(store: Path) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    with pytest.raises(PurposeError):
        held.sign(keys.PURPOSE_DOMAIN.encode("ascii") + b"\nx")


def test_sign08_published_record_has_no_binding_field(store: Path) -> None:
    record = keys.generate_key(store, "ledger", FakeClock(START))
    assert "purpose_sig" not in record.to_dict()


def test_sign08_a_failed_sidecar_write_leaves_no_orphan_pem(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = layout.create_file

    def failing(path: Path, data: bytes) -> None:
        if path.suffix == ".json":
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(keys, "create_file", failing)
    with pytest.raises(OSError, match="disk full"):
        keys.generate_key(store, "ledger", FakeClock(START))
    assert not list((store / "secrets").glob("key-*.pem"))


# --- SIGN-09: canonical base64url --------------------------------------------------------------


def test_sign09_only_the_canonical_form_decodes() -> None:
    assert keys.b64u_decode("AA") == b"\x00"
    for text in ("AB", "AAF"):
        with pytest.raises(ValueError, match="canonical"):
            keys.b64u_decode(text)


# --- SIGN-10: directory mode, owner, one descriptor --------------------------------------------


@pytest.mark.parametrize("mode", [0o777, 0o750])
def test_sign10_a_loose_secrets_directory_does_not_load(store: Path, mode: int) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    (store / "secrets").chmod(mode)
    with pytest.raises(AgentgovernError) as caught:
        keys.load_private(store, held.key_id)
    assert code_of(caught) == "signing_key_missing"


def test_sign10_a_linked_private_key_does_not_load(store: Path, tmp_path: Path) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    moved = tmp_path / "moved.pem"
    pem(store, held.key_id).rename(moved)
    pem(store, held.key_id).symlink_to(moved)
    with pytest.raises(AgentgovernError):
        keys.load_private(store, held.key_id)


def test_sign10_a_foreign_owner_does_not_load(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    real = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: real + 1)
    with pytest.raises(AgentgovernError, match="owned"):
        keys.load_private(store, held.key_id)


def test_sign10_a_foreign_owned_file_does_not_load(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    real_fstat = os.fstat

    def foreign(fd: int) -> os.stat_result:
        info = list(real_fstat(fd))
        info[4] += 1  # st_uid
        return os.stat_result(info)

    monkeypatch.setattr(os, "fstat", foreign)
    with pytest.raises(AgentgovernError, match="owned"):
        keys.load_private(store, held.key_id)


# --- SIGN-11 and SIGN-12: designed behaviour, pinned -------------------------------------------


def _entry(**fields: str) -> str:
    base = {
        "key_id": "a" * 64,
        "purpose": "ledger",
        "signer": "bot",
        "not_before": "2026-01-01T00:00:00.000000Z",
    }
    return "[[key]]\n" + "".join(f'{k} = "{v}"\n' for k, v in {**base, **fields}.items())


def test_sign11_the_overlay_may_widen_a_window_but_a_revocation_wins() -> None:
    repo = parse_trust(_entry(not_after="2026-02-01T00:00:00.000000Z"), "repo")
    overlay = parse_trust(_entry(), "overlay")
    assert TrustStore([*repo, *overlay]).accepts("a" * 64, "ledger", AT)
    revoked = parse_trust(_entry(revoked_at="2026-03-01T00:00:00.000000Z"), "repo")
    assert not TrustStore([*revoked, *overlay]).accepts("a" * 64, "ledger", AT)


def test_sign12_self_never_consults_revocation(store: Path) -> None:
    held = create_signer(store, "ledger", FakeClock(START))
    signed = LedgerCheckpointSigner(held).sign_checkpoint(point())
    revoked = TrustStore(
        parse_trust(_entry(key_id=held.key_id, revoked_at="2026-02-01T00:00:00.000000Z"), "repo")
    )
    result = verify_checkpoint_signature(signed, held.record.public_raw(), revoked)
    assert result.label == "self"
