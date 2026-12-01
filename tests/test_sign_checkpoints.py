"""1.13 Signed checkpoints and attestation labels (RE-21, design ledger §8.1-8.2, §11.3-11.4, §11.6)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from agentgovern import cli
from agentgovern import config as cfgmod
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_store
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.writer import open_ledger
from agentgovern.record.sign import PurposeError, create_signer
from agentgovern.record.sign.checkpoints import (
    LedgerCheckpointSigner,
    SignatureResult,
    ledger_checkpoint_signer,
    verify_checkpoint_signature,
    verify_segment_signature,
    weakest,
)
from agentgovern.record.sign.keys import SECRETS_DIR, b64u_decode, b64u_encode, list_keys
from tests.checkpoint_support import SINKS, START, fill
from tests.checkpoint_support import open_ledger as open_test_ledger

pytestmark = pytest.mark.req("RE-21")

HEAD = "sha256:" + "a" * 64
AT = "2026-11-30T12:00:00.000000Z"


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    ensure_store(path)
    return path


def _point() -> cp.Checkpoint:
    return cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=AT)


def _seg() -> cp.Segment:
    return cp.Segment(
        id="00000001", first_seq=0, last_seq=4, head_hash=HEAD, anchor_prev="sha256:" + "0" * 64, sealed_at=AT
    )


class Trust:
    """A stand-in for the 1.14 trust store: it records what it was asked."""

    def __init__(self, accept: bool) -> None:
        self.accept = accept
        self.asked: list[tuple[str, str, str]] = []

    def accepts(self, key_id: str, purpose: str, at: str) -> bool:
        self.asked.append((key_id, purpose, at))
        return self.accept


def _keyed(store: Path) -> tuple[LedgerCheckpointSigner, bytes]:
    signer = create_signer(store, "ledger", FakeClock(START))
    return LedgerCheckpointSigner(signer, signer_name="release-bot"), b64u_decode(signer.record.public_key)


def _self(store: Path) -> tuple[LedgerCheckpointSigner, bytes]:
    signer = create_signer(store, "ledger", FakeClock(START))
    return LedgerCheckpointSigner(signer), b64u_decode(signer.record.public_key)


# ------------------------------------------------------------------------------ signing and labels


def test_a_named_signer_signs_keyed_and_an_unnamed_one_self(store: Path) -> None:
    keyed, _ = _keyed(store)
    own, _ = _self(store)
    assert keyed.sign_checkpoint(_point()).attestation == "keyed"
    assert own.sign_checkpoint(_point()).attestation == "self"
    assert own.sign_segment(_seg()).attestation == "self"
    assert keyed.sign_segment(_seg()).attestation == "keyed"


def test_a_signed_checkpoint_carries_key_id_alg_and_an_unpadded_signature(store: Path) -> None:
    signer, _ = _self(store)
    signed = signer.sign_checkpoint(_point())
    assert signed.key_id == signer.signer.key_id
    assert signed.alg == "ed25519"
    assert signed.sig is not None
    assert "=" not in signed.sig
    assert len(b64u_decode(signed.sig)) == 64
    assert signed.core() == _point().core()  # a signature adds fields; it changes no chain fact


def test_a_blank_signer_name_is_not_a_name(store: Path) -> None:
    signer = create_signer(store, "ledger", FakeClock(START))
    assert LedgerCheckpointSigner(signer, signer_name="  ").sign_checkpoint(_point()).attestation == "self"


def test_only_a_ledger_key_can_sign_checkpoints(store: Path) -> None:
    other = create_signer(store, "release", FakeClock(START))
    with pytest.raises(PurposeError):
        LedgerCheckpointSigner(other)


# ------------------------------------------------------------------------------ verification labels


def test_keyed_needs_the_trust_store_to_accept_the_key_at_signing_time(store: Path) -> None:
    signer, pub = _keyed(store)
    signed = signer.sign_checkpoint(_point())
    trust = Trust(accept=True)
    result = verify_checkpoint_signature(signed, pub, trust)
    assert (result.label, result.display) == ("keyed", "verified (keyed)")
    assert trust.asked == [(signed.key_id, "ledger", AT)]


def test_a_keyed_label_is_never_trusted_on_its_own(store: Path) -> None:
    signer, pub = _keyed(store)
    signed = signer.sign_checkpoint(_point())
    for trust in (Trust(accept=False), None):
        result = verify_checkpoint_signature(signed, pub, trust)
        assert (result.label, result.display) == ("untrusted_key", "untrusted key")
        assert result.failing


def test_self_is_integrity_only_and_never_attribution(store: Path) -> None:
    signer, pub = _self(store)
    signed = signer.sign_checkpoint(_point())
    trust = Trust(accept=True)  # even a trust store that would accept the key does not upgrade it
    for t in (trust, None):
        result = verify_checkpoint_signature(signed, pub, t)
        assert result.label == "self"
        assert result.display == "integrity only (self-attested)"
        assert not result.failing
        assert "keyed" not in result.display
        assert "verified" not in result.display
    assert trust.asked == []  # self-attested results never depend on the trust store (§11.5)


def test_unsigned_is_valid_and_labelled() -> None:
    result = verify_checkpoint_signature(_point(), None, None)
    assert (result.label, result.display, result.failing) == ("unsigned", "unsigned", False)


def test_a_missing_public_key_is_key_unavailable_not_invalid(store: Path) -> None:
    signer, _ = _self(store)
    result = verify_checkpoint_signature(signer.sign_checkpoint(_point()), None, None)
    assert (result.label, result.display) == ("key_unavailable", "key unavailable")
    assert result.failing


@pytest.mark.parametrize("field", ["seq", "head_hash", "count", "at"])
def test_editing_any_signed_field_is_bad_signature(store: Path, field: str) -> None:
    signer, pub = _self(store)
    signed = signer.sign_checkpoint(_point())
    new = {"seq": 5, "head_hash": "sha256:" + "b" * 64, "count": 6, "at": "2026-11-30T12:00:01.000000Z"}
    forged = signed.model_copy(update={field: new[field]})
    assert verify_checkpoint_signature(forged, pub, None).label == "bad_signature"


def test_flipping_the_label_breaks_the_signature_in_both_directions(store: Path) -> None:
    own, own_pub = _self(store)
    named, named_pub = _keyed(store)
    up = own.sign_checkpoint(_point()).model_copy(update={"attestation": "keyed"})
    down = named.sign_checkpoint(_point()).model_copy(update={"attestation": "self"})
    assert verify_checkpoint_signature(up, own_pub, Trust(accept=True)).label == "bad_signature"
    assert verify_checkpoint_signature(down, named_pub, Trust(accept=True)).label == "bad_signature"


def test_a_tampered_or_garbled_signature_is_caught(store: Path) -> None:
    signer, pub = _self(store)
    signed = signer.sign_checkpoint(_point())
    raw = bytearray(b64u_decode(signed.sig or ""))
    raw[0] ^= 1
    for sig in (b64u_encode(bytes(raw)), "not base64 !!", "", b64u_encode(b"short")):
        forged = signed.model_copy(update={"sig": sig})
        assert verify_checkpoint_signature(forged, pub, None).label == "bad_signature"


def test_stripping_the_signature_or_the_key_id_is_not_unsigned(store: Path) -> None:
    signer, pub = _keyed(store)
    signed = signer.sign_checkpoint(_point())
    no_sig = signed.model_copy(update={"sig": None})
    no_key = signed.model_copy(update={"key_id": None})
    assert verify_checkpoint_signature(no_sig, pub, None).label == "bad_signature"
    assert verify_checkpoint_signature(no_key, pub, None).label == "bad_signature"


def test_an_unsigned_checkpoint_cannot_claim_keyed() -> None:
    claim = _point().model_copy(update={"attestation": "keyed"})
    assert verify_checkpoint_signature(claim, None, Trust(accept=True)).label == "bad_signature"


def test_a_wrong_key_a_short_key_or_an_unknown_alg_is_bad_signature(store: Path) -> None:
    signer, _ = _self(store)
    _, other_pub = _self(store)
    signed = signer.sign_checkpoint(_point())
    assert verify_checkpoint_signature(signed, other_pub, None).label == "bad_signature"  # key_id mismatch
    assert verify_checkpoint_signature(signed, b"\x00" * 7, None).label == "bad_signature"  # not 32 bytes
    odd = signed.model_copy(update={"alg": "hmac-sha256"})
    assert verify_checkpoint_signature(odd, other_pub, None).label == "bad_signature"


def test_segment_seals_verify_the_same_way(store: Path) -> None:
    signer, pub = _self(store)
    signed = signer.sign_segment(_seg())
    assert verify_segment_signature(signed, pub, None).label == "self"
    forged = signed.model_copy(update={"last_seq": 9})
    assert verify_segment_signature(forged, pub, None).label == "bad_signature"
    keyed, kpub = _keyed(store)
    trust = Trust(accept=True)
    assert verify_segment_signature(keyed.sign_segment(_seg()), kpub, trust).label == "keyed"
    assert trust.asked[0][2] == AT  # a seal is judged at sealed_at


def test_the_headline_is_the_weakest_result() -> None:
    def r(label: str) -> SignatureResult:
        return SignatureResult(label, "")  # type: ignore[arg-type]

    order = ["bad_signature", "untrusted_key", "key_unavailable", "unsigned", "self", "keyed"]
    for i, label in enumerate(order):
        assert weakest([r(x) for x in order[i:]]).label == label
    assert weakest([]).label == "unsigned"


# ------------------------------------------------------------------------------ through the writer


@pytest.mark.parametrize("kind", SINKS)
def test_the_writer_signs_checkpoints_and_seals_and_the_private_key_stays_out(
    tmp_path: Path, kind: str
) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    signer = create_signer(store, "ledger", FakeClock(START))
    pub = b64u_decode(signer.record.public_key)
    ledger_dir = tmp_path / "ledger"
    ledger_dir.mkdir()
    wrapped = LedgerCheckpointSigner(signer)
    with open_test_ledger(ledger_dir, kind, every=5, segment_checkpoints=1, signer=wrapped) as ledger:
        fill(ledger, 10)
        assert ledger.health.state == "recording"
    side = cp.read_sidecars(ledger_dir)
    assert len(side.checkpoints) == 2
    assert len(side.seals) == 2
    for point in side.checkpoints:
        assert verify_checkpoint_signature(point, pub, None).label == "self"
    for seal in side.seals:
        assert verify_segment_signature(seal, pub, None).label == "self"
    # the private key is in no ledger file, checkpoint or seal
    pem = (store / SECRETS_DIR / f"key-{signer.key_id}.pem").read_bytes()
    seed = b"".join(pem.splitlines()[1:-1])
    for path in ledger_dir.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert seed not in data
            assert b"PRIVATE KEY" not in data
    assert "PRIVATE" not in repr(wrapped)
    assert seed.decode() not in repr(wrapped)


@pytest.mark.parametrize("kind", SINKS)
def test_a_tampered_label_on_a_stored_checkpoint_is_caught_by_the_reader(tmp_path: Path, kind: str) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    signer = create_signer(store, "ledger", FakeClock(START))
    pub = b64u_decode(signer.record.public_key)
    ledger_dir = tmp_path / "ledger"
    ledger_dir.mkdir()
    with open_test_ledger(
        ledger_dir, kind, every=5, segment_checkpoints=99, signer=LedgerCheckpointSigner(signer)
    ) as ledger:
        fill(ledger, 5)
    point = cp.read_sidecars(ledger_dir).checkpoints[0]
    assert verify_checkpoint_signature(point, pub, None).label == "self"
    swapped = point.model_copy(update={"attestation": "keyed"})
    assert verify_checkpoint_signature(swapped, pub, Trust(accept=True)).label == "bad_signature"


# ------------------------------------------------------------------------------ open_ledger


def _config() -> cfgmod.Config:
    return cfgmod.Config(ledger=cfgmod.Ledger(sink="jsonl", checkpoint_every=5, segment_checkpoints=99))


def _run(store: Path, signer: LedgerCheckpointSigner | None = None) -> list[cp.Checkpoint]:
    guard = TimeGuard(FakeClock(START))
    with open_ledger(
        store, _config(), guard=guard, is_registered=lambda _t: True, checkpoint_signer=signer
    ) as ledger:
        fill(ledger, 5)
    return cp.read_sidecars(store / "ledger").checkpoints


def test_open_ledger_signs_with_the_stores_ledger_key_when_present(store: Path) -> None:
    key = create_signer(store, "ledger", FakeClock(START))
    points = _run(store)
    assert points[0].key_id == key.key_id
    assert verify_checkpoint_signature(points[0], b64u_decode(key.record.public_key), None).label == "self"


def test_open_ledger_without_a_key_writes_unsigned_checkpoints(store: Path) -> None:
    points = _run(store)
    assert points[0].sig is None
    assert points[0].key_id is None
    assert verify_checkpoint_signature(points[0], None, None).label == "unsigned"


def test_open_ledger_takes_an_explicit_signer_over_the_store_key(store: Path) -> None:
    create_signer(store, "ledger", FakeClock(START))
    other = create_signer(store, "ledger", FakeClock(START))
    points = _run(store, LedgerCheckpointSigner(other, signer_name="bot"))
    assert (points[0].key_id, points[0].attestation) == (other.key_id, "keyed")


def test_an_unreadable_ledger_key_fails_closed_instead_of_writing_unsigned(store: Path) -> None:
    key = create_signer(store, "ledger", FakeClock(START))
    os.chmod(store / SECRETS_DIR / f"key-{key.key_id}.pem", 0o644)
    with pytest.raises(AgentgovernError) as err:
        ledger_checkpoint_signer(store)
    assert err.value.reason == "signing_key_missing"
    with pytest.raises(AgentgovernError):
        _run(store)
    assert not (store / "ledger" / "checkpoints").exists()


def test_the_newest_ledger_key_signs(store: Path) -> None:
    create_signer(store, "ledger", FakeClock(START))
    newer = create_signer(store, "ledger", FakeClock(START.replace(hour=13)))
    signer = ledger_checkpoint_signer(store)
    assert signer is not None
    assert signer.signer.key_id == newer.key_id


# ------------------------------------------------------------------------------ init (Q22)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: False)
    return tmp_path


def test_init_creates_one_private_ledger_key(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["init", "--yes"]) == 0
    store = project / ".agentgovern"
    keys = list_keys(store, "ledger")
    assert len(keys) == 1
    pem = store / SECRETS_DIR / f"key-{keys[0].key_id}.pem"
    assert stat.S_IMODE(pem.stat().st_mode) == 0o600
    out = capsys.readouterr()
    assert "PRIVATE KEY" not in out.out + out.err
    assert b"".join(pem.read_bytes().splitlines()[1:-1]).decode() not in out.out + out.err


def test_init_again_keeps_the_key_and_makes_no_second_one(project: Path) -> None:
    assert cli.main(["init", "--yes"]) == 0
    first = list_keys(project / ".agentgovern", "ledger")
    assert cli.main(["init", "--yes"]) == 0
    assert list_keys(project / ".agentgovern", "ledger") == first


def test_init_dry_run_and_the_plan_name_the_key_but_create_none(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["init", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "ledger signing key" in out
    assert "0600" in out
    assert not (project / ".agentgovern").exists()


def test_after_init_the_ledger_signs_with_that_key(project: Path) -> None:
    assert cli.main(["init", "--yes"]) == 0
    store = project / ".agentgovern"
    points = _run(store)
    assert points[0].key_id == list_keys(store, "ledger")[0].key_id
    assert points[0].attestation == "self"  # init makes a self-attested key, never a named one


def test_uninstall_never_deletes_the_signing_key(project: Path) -> None:
    assert cli.main(["init", "--yes"]) == 0
    key_id = list_keys(project / ".agentgovern", "ledger")[0].key_id
    assert cli.main(["uninstall", "--yes"]) == 0
    assert (project / ".agentgovern" / SECRETS_DIR / f"key-{key_id}.pem").is_file()
