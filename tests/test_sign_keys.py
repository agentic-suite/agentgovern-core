"""1.12 Signing keys: key_id, purpose, storage, never in output (RE-20, PRD 20 K1, K6)."""

from __future__ import annotations

import hashlib
import json
import pickle
import stat
from collections.abc import Callable
from copy import copy, deepcopy
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key

from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.layout import create_file, ensure_store
from agentgovern.record.sign import (
    PURPOSES,
    PurposeError,
    create_signer,
    key_id_of,
    open_signer,
    sign_subject,
)
from agentgovern.record.sign.keys import (
    b64u_decode,
    b64u_encode,
    generate_key,
    list_keys,
    load_private,
    read_record,
    scan_keys,
)

pytestmark = pytest.mark.req("RE-20")


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    ensure_store(path)
    return path


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def raw_private(store: Path, key_id: str) -> bytes:
    return load_private(store, key_id).private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )


def test_key_has_id_alg_purpose_creation_time(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    raw = b64u_decode(rec.public_key)
    assert len(raw) == 32
    assert rec.key_id == key_id_of(raw)
    assert len(rec.key_id) == 64
    assert rec.key_id == rec.key_id.lower()
    assert rec.alg == "ed25519"
    assert rec.purpose == "ledger"
    assert rec.created_at.endswith("Z")
    assert "." in rec.created_at
    assert set(rec.to_dict()) == {"key_id", "alg", "purpose", "created_at", "public_key"}


def test_key_id_is_hex_sha256_of_raw_public_key() -> None:
    assert key_id_of(b"\x01" * 32) == hashlib.sha256(b"\x01" * 32).hexdigest()


def test_unpadded_base64url_round_trip_and_rejects_padding() -> None:
    for n in range(6):
        data = bytes(range(n)) + b"\xfb\xff"
        text = b64u_encode(data)
        assert "=" not in text
        assert "+" not in text
        assert "/" not in text
        assert b64u_decode(text) == data
    for bad in ("YQ==", "a+b", "a/b", "é", "a"):
        with pytest.raises(ValueError, match="base64url"):
            b64u_decode(bad)


def test_unknown_purpose_is_refused(store: Path) -> None:
    with pytest.raises(PurposeError):
        generate_key(store, "root", FakeClock())
    assert list_keys(store) == []


def test_every_prd20_purpose_can_hold_a_key(store: Path) -> None:
    assert PURPOSES == ("ledger", "executor", "layer", "webhook", "pack", "attestation", "release", "policy")
    for purpose in PURPOSES:
        assert generate_key(store, purpose, FakeClock()).purpose == purpose
    assert {r.purpose for r in list_keys(store)} == set(PURPOSES)


def test_private_key_is_a_0600_file_in_secrets(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    pem = store / "secrets" / f"key-{rec.key_id}.pem"
    meta = store / "secrets" / f"key-{rec.key_id}.json"
    assert mode_of(pem) == 0o600
    assert mode_of(meta) == 0o600
    assert mode_of(store / "secrets") == 0o700
    assert pem.read_bytes().startswith(b"-----BEGIN PRIVATE KEY-----")
    assert json.loads(meta.read_text()) == rec.sidecar_dict()


def test_metadata_file_has_no_private_material(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    raw = raw_private(store, rec.key_id)
    meta = (store / "secrets" / f"key-{rec.key_id}.json").read_bytes()
    assert raw not in meta
    assert b64u_encode(raw).encode() not in meta


def test_a_key_file_is_never_overwritten(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    pem = store / "secrets" / f"key-{rec.key_id}.pem"
    before = pem.read_bytes()
    with pytest.raises(AgentgovernError):
        create_file(pem, b"x")
    assert pem.read_bytes() == before


def test_load_round_trip_and_newest_wins(store: Path) -> None:
    clock = FakeClock()
    first = generate_key(store, "ledger", clock)
    clock.advance(60)
    second = generate_key(store, "ledger", clock)
    assert [r.key_id for r in list_keys(store, "ledger")] == [first.key_id, second.key_id]
    assert open_signer(store, "ledger").key_id == second.key_id
    assert open_signer(store, "ledger", first.key_id).key_id == first.key_id
    assert read_record(store, first.key_id) == first


def test_open_signer_for_a_key_of_another_purpose_is_refused(store: Path) -> None:
    rec = generate_key(store, "webhook", FakeClock())
    with pytest.raises(PurposeError):
        open_signer(store, "ledger", rec.key_id)


def test_no_key_fails_closed(store: Path) -> None:
    with pytest.raises(AgentgovernError) as err:
        open_signer(store, "ledger")
    assert err.value.code == ExitCode.FAIL_CLOSED
    assert err.value.reason == "signing_key_missing"


def test_loose_private_file_is_refused(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    (store / "secrets" / f"key-{rec.key_id}.pem").chmod(0o644)
    with pytest.raises(AgentgovernError) as err:
        load_private(store, rec.key_id)
    assert err.value.code == ExitCode.FAIL_CLOSED


def test_symlinked_private_file_is_refused(store: Path, tmp_path: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    pem = store / "secrets" / f"key-{rec.key_id}.pem"
    real = tmp_path / "elsewhere.pem"
    real.write_bytes(pem.read_bytes())
    real.chmod(0o600)
    pem.unlink()
    pem.symlink_to(real)
    with pytest.raises(AgentgovernError):
        load_private(store, rec.key_id)


def test_missing_and_garbage_private_file_are_refused(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    pem = store / "secrets" / f"key-{rec.key_id}.pem"
    pem.write_bytes(b"not a key")
    with pytest.raises(AgentgovernError):
        load_private(store, rec.key_id)
    pem.unlink()
    with pytest.raises(AgentgovernError):
        load_private(store, rec.key_id)


def test_key_that_does_not_match_its_id_is_refused(store: Path) -> None:
    a = generate_key(store, "ledger", FakeClock())
    b = generate_key(store, "ledger", FakeClock())
    pem_a = store / "secrets" / f"key-{a.key_id}.pem"
    pem_a.write_bytes((store / "secrets" / f"key-{b.key_id}.pem").read_bytes())
    pem_a.chmod(0o600)
    with pytest.raises(AgentgovernError):
        load_private(store, a.key_id)


def test_non_ed25519_private_file_is_refused(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    other = generate_private_key(SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    (store / "secrets" / f"key-{rec.key_id}.pem").write_bytes(other)
    with pytest.raises(AgentgovernError):
        load_private(store, rec.key_id)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(alg="rsa"),
        lambda d: d.update(purpose="root"),
        lambda d: d.update(public_key="AAAA"),
        lambda d: d.update(key_id="0" * 64),
        lambda d: d.pop("created_at"),
    ],
)
def test_tampered_record_is_refused_and_reported(
    store: Path, mutate: Callable[[dict[str, Any]], object]
) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    meta = store / "secrets" / f"key-{rec.key_id}.json"
    data = json.loads(meta.read_text())
    mutate(data)
    meta.write_text(json.dumps(data))
    with pytest.raises(AgentgovernError):
        read_record(store, rec.key_id)
    assert scan_keys(store).unreadable == (rec.key_id,)
    with pytest.raises(AgentgovernError):
        list_keys(store)


def test_malformed_record_json_is_refused(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock())
    (store / "secrets" / f"key-{rec.key_id}.json").write_text("{")
    with pytest.raises(AgentgovernError):
        read_record(store, rec.key_id)


def test_list_keys_ignores_foreign_names_and_missing_dir(tmp_path: Path, store: Path) -> None:
    assert list_keys(tmp_path / "nowhere") == []
    (store / "secrets").mkdir(exist_ok=True)
    (store / "secrets" / "key-bad name.json").write_text("{}")
    assert list_keys(store) == []


def test_path_traversal_in_key_id_is_refused(store: Path) -> None:
    with pytest.raises(AgentgovernError):
        read_record(store, "../../etc/passwd")


# --- the key never appears anywhere it must not ----------------------------------------------


def test_private_key_bytes_never_appear_in_any_output(
    store: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    raw = raw_private(store, signer.key_id)
    pem_text = (store / "secrets" / f"key-{signer.key_id}.pem").read_text()
    body = "".join(pem_text.splitlines()[1:-1])
    needles = [raw.hex(), raw.hex().upper(), b64u_encode(raw), body]

    outputs = [repr(signer), str(signer), repr(signer.record), json.dumps(signer.record.to_dict())]
    try:
        open_signer(store, "release")
    except AgentgovernError as exc:
        outputs += [str(exc), exc.message, repr(exc)]
    try:
        signer.sign(b"not under the domain")
    except PurposeError as exc:
        outputs.append(str(exc))
    print(signer)
    captured = capsys.readouterr()
    outputs += [captured.out, captured.err, caplog.text]
    for text in outputs:
        for needle in needles:
            assert needle not in text

    for path in store.rglob("*"):
        if path.is_file() and path.name != f"key-{signer.key_id}.pem":
            data = path.read_bytes()
            assert raw not in data
            for needle in needles:
                assert needle.encode() not in data


def test_signer_cannot_be_pickled_or_copied(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    with pytest.raises(TypeError):
        pickle.dumps(signer)
    with pytest.raises(TypeError):
        copy(signer)
    with pytest.raises(TypeError):
        deepcopy(signer)


def test_signature_does_not_contain_the_key(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock())
    raw = raw_private(store, signer.key_id)
    sig = sign_subject(signer, "ledger", {"seq": 1})
    assert b64u_encode(raw) not in sig
    assert raw not in b64u_decode(sig)
