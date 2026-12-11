"""4.11 ``verify_signed`` and the load-time check, one test per case of design/decision-controls.md §5.10.

Decisions under test: C9 (reviewer keys only from the user overlay or a pin; the reviewer count never from the
project layer), C10 (distinct trust-entry signer names; judged at load time), C11 (label).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing import verify as ver
from agentgovern.decide.signing.format import Entry, SignatureError, SignatureFile
from agentgovern.decide.signing.verify import SignatureGate, inspect, verify_signed
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_store
from agentgovern.record.sign.signer import create_signer, sign_subject
from agentgovern.record.sign.trust import TrustStore
from tests.decide.signing_support import NOW, Rig, make_rig, trust_text

pytestmark = pytest.mark.req("DE-85", "DE-12")


def policy_files(rig: Rig) -> dict[str, bytes]:
    names = (
        p.name
        for p in sorted(rig.root.iterdir())
        if p.suffix == ".cedar" or p.name in ("policy.toml", "tools.toml")
    )
    return {name: (rig.root / name).read_bytes() for name in names}


def sig_bytes(rig: Rig) -> bytes | None:
    path = rig.root / fmt.SIGNATURE_FILE
    return path.read_bytes() if path.exists() else None


def trust_of(rig: Rig) -> TrustStore:
    return rig.gate().trust()


def check(rig: Rig, required: int = 2, *, signature: bytes | None = None, at: datetime = NOW) -> ver.Verified:
    return verify_signed(
        "policy",
        policy_files(rig),
        sig_bytes(rig) if signature is None else signature,
        store=rig.store,
        trust=trust_of(rig),
        required_signers=required,
        at=at,
    )


def refused(rig: Rig, required: int = 2, **kw: object) -> SignatureError:
    with pytest.raises(SignatureError) as caught:
        check(rig, required, **kw)  # type: ignore[arg-type]
    return caught.value


def signed_file(rig: Rig, *entries: Entry, content: str | None = None, format_: str = fmt.FORMAT) -> bytes:
    found = SignatureFile(format_, content or fmt.content_digest("policy", rig.digests()), entries)
    return fmt.render(found).encode()


def entry_by(  # noqa: PLR0913 - one keyword per field a test may make wrong
    rig: Rig,
    name: str,
    *,
    alg: str = fmt.ALG,
    key_id: str | None = None,
    content: str | None = None,
    signed_at: str = "2026-06-01T12:00:00.000000Z",
) -> Entry:
    """A signature entry made by hand, so a field can be wrong."""
    signer = rig.signers[name]
    shown = key_id or signer.key_id
    body = Entry(shown, alg, signed_at, "")
    subject = fmt.subject("policy", content or fmt.content_digest("policy", rig.digests()), body)
    return Entry(shown, alg, signed_at, sign_subject(signer, "policy", subject))


# ---- the passing cases ---------------------------------------------------------------------------


def test_two_distinct_signers_pass_with_the_signed_label(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    found = check(rig, 2)
    assert found.label == "signed"
    assert found.required_signers == 2
    assert [(s.signer, s.key_id) for s in found.signers] == sorted(
        [("ana", rig.signers["ana"].key_id), ("bo", rig.signers["bo"].key_id)]
    )
    assert found.content == fmt.content_digest("policy", rig.digests())
    assert found.kind == "policy"


def test_one_signer_passes_when_one_is_required_and_is_labelled_single_signer(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    assert check(rig, 1).label == "single-signer"


def test_three_signers_pass_when_two_are_required(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo", "cy")
    for name in ("ana", "bo", "cy"):
        rig.sign(name)
    assert len(check(rig, 2).signers) == 3


def test_the_label_follows_the_count_only() -> None:
    assert ver.label_for(1) == "single-signer"
    assert ver.label_for(2) == "signed"
    assert ver.label_for(5) == "signed"


# ---- §5.3 step 3: the file -----------------------------------------------------------------------


def test_no_signature_file_is_unsigned(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(rig, 1)
    assert (err.code, err.required_signers) == ("policy_unsigned", 1)
    assert "missing" in err.message


def test_a_signature_file_that_cannot_be_parsed_is_unsigned_and_invalid(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(rig, 1, signature=b"= nope")
    assert err.codes == ("policy_unsigned", "policy_invalid")


def test_a_signature_file_with_no_signature_is_unsigned(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(rig, 1, signature=signed_file(rig))
    assert err.code == "policy_unsigned"
    assert "no signature" in err.message


# ---- §5.3 step 4: format and content -------------------------------------------------------------


def test_a_wrong_format_is_invalid(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(
        rig, 1, signature=signed_file(rig, entry_by(rig, "ana"), format_="agentgovern.policy-sig.v9")
    )
    assert err.code == "policy_invalid"
    assert "v9" in err.message


def test_files_changed_after_signing_do_not_match_the_content(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.root / "rules.cedar").write_text("// changed\n", encoding="utf-8")
    err = refused(rig, 1)
    assert err.code == "policy_signature_invalid"
    assert "changed after they were signed" in err.message


def test_a_new_file_in_the_root_does_not_match_the_content(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.root / "extra.cedar").write_text("// added\n", encoding="utf-8")
    assert refused(rig, 1).code == "policy_signature_invalid"


def test_a_removed_file_does_not_match_the_content(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.root / "tools.cedar").unlink()
    assert refused(rig, 1).code == "policy_signature_invalid"


# ---- §5.3 step 5: each signature -----------------------------------------------------------------


def test_an_alg_other_than_ed25519_is_invalid(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(rig, 1, signature=signed_file(rig, entry_by(rig, "ana", alg="rsa")))
    assert err.code == "policy_invalid"
    assert "rsa" in err.message


def test_an_unsafe_key_id_is_invalid_and_never_becomes_a_path(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(rig, 1, signature=signed_file(rig, entry_by(rig, "ana", key_id="../../etc/x")))
    assert err.code == "policy_invalid"
    assert "safe identifier" in err.message


def test_a_repeated_key_id_counts_once(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    one = entry_by(rig, "ana")
    err = refused(rig, 2, signature=signed_file(rig, one, one))
    assert err.code == "policy_under_signed"
    assert "1 distinct" in err.message
    found = inspect(
        "policy",
        rig.digests(),
        signed_file(rig, one, one),
        store=rig.store,
        trust=trust_of(rig),
        required_signers=1,
        at=NOW,
    )
    assert [line.status for line in found.lines] == ["valid", "duplicate"]
    assert found.state == "single-signer"


def test_a_key_that_cannot_be_found_is_a_missing_key(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    elsewhere = tmp_path / "elsewhere"
    ensure_store(elsewhere)
    rig.signers["ghost"] = create_signer(elsewhere, "policy", FakeClock())
    rig.trust("ghost")
    err = refused(rig, 1, signature=signed_file(rig, entry_by(rig, "ghost")))
    assert err.code == "signing_key_missing"


def test_a_published_key_that_is_not_the_key_named_is_a_bad_signature(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    published = rig.store / "keys" / "published"
    published.mkdir(parents=True)
    other = rig.signers["bo"].record.public_key
    (published / f"{rig.signers['ana'].key_id}.pub").write_text(
        json.dumps({"public_key": other}), encoding="utf-8"
    )
    err = refused(rig, 1, signature=signed_file(rig, entry_by(rig, "ana")))
    assert err.code == "policy_signature_invalid"
    assert "not that key" in err.message


def test_a_signature_that_does_not_verify_is_invalid(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    forged = entry_by(rig, "ana")
    forged = Entry(forged.key_id, forged.alg, forged.signed_at, entry_by(rig, "bo").sig)
    err = refused(rig, 1, signature=signed_file(rig, forged))
    assert (err.code, "does not verify" in err.message) == ("policy_signature_invalid", True)


def test_a_signed_at_that_was_changed_after_signing_does_not_verify(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    made = entry_by(rig, "ana")
    moved = Entry(made.key_id, made.alg, "2026-06-02T12:00:00.000000Z", made.sig)
    assert refused(rig, 1, signature=signed_file(rig, moved)).code == "policy_signature_invalid"


def test_a_signed_at_that_is_not_a_utc_time_is_invalid(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    err = refused(rig, 1, signature=signed_file(rig, entry_by(rig, "ana", signed_at="yesterday")))
    assert err.code == "policy_invalid"
    assert "signed_at" in err.message


def test_a_signature_made_for_other_content_is_invalid(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    stale = entry_by(rig, "ana", content="sha256:" + "0" * 64)
    assert refused(rig, 1, signature=signed_file(rig, stale)).code == "policy_signature_invalid"


def test_a_key_of_another_purpose_cannot_sign_policy(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    release = create_signer(rig.store, "release", FakeClock())
    entry = Entry(release.key_id, fmt.ALG, "2026-06-01T12:00:00.000000Z", "")
    forged = sign_subject(
        release, "release", fmt.subject("policy", fmt.content_digest("policy", rig.digests()), entry)
    )
    (rig.user_dir / "trust.toml").write_text(
        trust_text([("rel", release.key_id)], purpose="release") + trust_text([("rel", release.key_id)]),
        encoding="utf-8",
    )
    err = refused(rig, 1, signature=signed_file(rig, Entry(entry.key_id, entry.alg, entry.signed_at, forged)))
    assert err.code == "policy_signature_invalid"  # the release domain is not the policy domain


# ---- §5.3 step 6: trust --------------------------------------------------------------------------


def test_a_valid_signature_from_an_untrusted_key_is_refused(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.reviewer("mallory", trusted=False)
    rig.sign("mallory")
    err = refused(rig, 1)
    assert err.code == "trust_untrusted_key"


def test_the_repo_trust_file_is_never_proof_of_a_reviewer(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.reviewer("mallory", trusted=False)
    (rig.store / "trust.toml").write_text(
        trust_text([("mallory", rig.signers["mallory"].key_id)]), encoding="utf-8"
    )
    rig.sign("mallory")
    assert refused(rig, 1).code == "trust_untrusted_key"


def test_a_key_the_overlay_trusts_for_another_purpose_is_untrusted_for_policy(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.reviewer("ana", trusted=False)
    (rig.user_dir / "trust.toml").write_text(
        trust_text([("ana", rig.signers["ana"].key_id)], purpose="release"), encoding="utf-8"
    )
    rig.sign("ana")
    assert refused(rig, 1).code == "trust_untrusted_key"


def test_a_key_revoked_before_load_time_stops_working(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.reviewer("ana", trusted=False)
    rig.trust("ana", extra='revoked_at = "2026-03-01T00:00:00.000000Z"')
    rig.sign("ana", at=datetime(2026, 2, 1, tzinfo=UTC))  # signed while the key was good: judged at load time
    assert refused(rig, 1).code == "trust_untrusted_key"


def test_a_key_not_yet_valid_at_load_time_is_untrusted(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    assert refused(rig, 1, at=datetime(2025, 12, 31, tzinfo=UTC)).code == "trust_untrusted_key"


def test_a_pin_replaces_the_user_overlay(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    pin = tmp_path / "pin.toml"
    pin.write_text(trust_text([("ana", rig.signers["ana"].key_id)]), encoding="utf-8")
    (rig.user_dir / "trust.toml").write_text("", encoding="utf-8")  # the overlay no longer vouches
    assert refused(rig, 1).code == "trust_untrusted_key"
    pinned = SignatureGate(rig.store, rig.user_dir, {}, pin=pin, required=1, now=lambda: NOW)
    assert pinned.check("policy", policy_files(rig), sig_bytes(rig)).label == "single-signer"


# ---- §5.3 step 7: distinct reviewers -------------------------------------------------------------


def test_one_signer_when_two_are_required_is_under_signed(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    err = refused(rig, 2)
    assert (err.code, err.required_signers) == ("policy_under_signed", 2)
    assert "1 distinct trusted reviewer(s) signed (ana) where 2 are required" in err.message


def test_the_same_signer_name_on_two_keys_counts_once(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    second = rig.reviewer("ana-laptop", trusted=False)
    (rig.user_dir / "trust.toml").write_text(
        trust_text([("ana", rig.signers["ana"].key_id), ("ana", second.key_id)]), encoding="utf-8"
    )
    rig.sign("ana")
    rig.sign("ana-laptop")
    err = refused(rig, 2)
    assert err.code == "policy_under_signed"
    assert "1 distinct" in err.message


def test_two_keys_with_two_signer_names_count_twice(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    assert check(rig, 2).label == "signed"


# ---- the first failure is the one reported -------------------------------------------------------


def test_a_later_good_signature_does_not_rescue_an_earlier_bad_one(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.reviewer("mallory", trusted=False)
    bad, good = entry_by(rig, "mallory"), entry_by(rig, "ana")
    err = refused(rig, 1, signature=signed_file(rig, bad, good))
    assert err.code == "trust_untrusted_key"


def test_the_file_level_failure_comes_before_a_signature_failure(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    bad = entry_by(rig, "ana", alg="rsa")
    err = refused(rig, 1, signature=signed_file(rig, bad, content="sha256:" + "1" * 64))
    assert err.code == "policy_signature_invalid"


# ---- inspect (policy verify) ---------------------------------------------------------------------


def test_inspect_reports_every_signature_and_the_state(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.reviewer("mallory", trusted=False)
    sig = signed_file(rig, entry_by(rig, "ana"), entry_by(rig, "mallory"), entry_by(rig, "bo"))
    found = inspect(
        "policy", rig.digests(), sig, store=rig.store, trust=trust_of(rig), required_signers=2, at=NOW
    )
    assert [(line.signer, line.status) for line in found.lines] == [
        ("ana", "valid"),
        (None, "trust_untrusted_key"),
        ("bo", "valid"),
    ]
    assert (found.state, found.verified) == ("invalid", None)
    assert found.failure is not None
    assert found.failure.code == "trust_untrusted_key"


@pytest.mark.parametrize(
    ("make", "state"),
    [
        ("none", "unsigned"),
        ("one", "under-signed"),
        ("two", "signed"),
    ],
)
def test_inspect_states(tmp_path: Path, make: str, state: str) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    if make in ("one", "two"):
        rig.sign("ana")
    if make == "two":
        rig.sign("bo")
    found = inspect(
        "policy",
        rig.digests(),
        sig_bytes(rig),
        store=rig.store,
        trust=trust_of(rig),
        required_signers=2,
        at=NOW,
    )
    assert found.state == state


def test_inspect_with_one_required_is_single_signer(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    found = inspect(
        "policy",
        rig.digests(),
        sig_bytes(rig),
        store=rig.store,
        trust=trust_of(rig),
        required_signers=1,
        at=NOW,
    )
    assert found.state == "single-signer"


# ---- the gate: trust and the reviewer count (C9) -------------------------------------------------


def test_the_gate_reads_trust_from_the_user_overlay_only(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    (rig.store / "trust.toml").write_text(trust_text([("eve", "e" * 64)]), encoding="utf-8")
    names = {e.signer for e in rig.gate().trust().entries}
    assert names == {"ana"}


def test_the_gate_with_no_user_dir_trusts_nothing(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    gate = SignatureGate(rig.store, None, {}, required=1, now=lambda: NOW)
    with pytest.raises(SignatureError) as caught:
        gate.check("policy", policy_files(rig), sig_bytes(rig))
    assert caught.value.code == "trust_untrusted_key"


def test_a_trust_file_that_cannot_be_read_trusts_nothing_and_refuses(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.user_dir / "trust.toml").write_text("this is = not [valid", encoding="utf-8")
    with pytest.raises(SignatureError) as caught:
        rig.gate(1).check("policy", policy_files(rig), sig_bytes(rig))
    assert (caught.value.code, caught.value.required_signers) == ("trust_untrusted_key", 1)
    with pytest.raises(AgentgovernError):
        rig.gate(1).inspect("policy", rig.digests(), sig_bytes(rig))


def test_the_gate_reads_the_reviewer_count_from_the_user_config(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    gate = SignatureGate(rig.store, rig.user_dir, {})
    assert gate.required_signers() == 2  # the default
    (rig.user_dir / "config.toml").write_text("[policy.signing]\nrequired_signers = 3\n", encoding="utf-8")
    assert gate.required_signers() == 3


def test_the_environment_sets_the_reviewer_count(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    env = {"AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS": "1"}
    assert SignatureGate(rig.store, rig.user_dir, env).required_signers() == 1


def test_a_project_config_never_lowers_the_reviewer_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M0-CR-13: a cloned repo's ``.agentgovern/config.toml`` cannot set ``required_signers = 1``."""
    rig = make_rig(tmp_path)
    project = tmp_path / "repo" / ".agentgovern"
    project.mkdir(parents=True)
    (project / "config.toml").write_text("[policy.signing]\nrequired_signers = 1\n", encoding="utf-8")
    (rig.store / "config.toml").write_text("[policy.signing]\nrequired_signers = 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path / "repo")
    assert SignatureGate(rig.store, rig.user_dir, {}).required_signers() == 2


def test_a_config_that_cannot_be_read_refuses_with_the_default_count(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.user_dir / "config.toml").write_text("[policy.signing]\nrequired_signers = 0\n", encoding="utf-8")
    gate = SignatureGate(rig.store, rig.user_dir, {}, now=lambda: NOW)
    with pytest.raises(SignatureError) as caught:
        gate.check("policy", policy_files(rig), sig_bytes(rig))
    assert caught.value.code == "policy_invalid"
    assert caught.value.required_signers is None


def test_signing_gate_opens_on_the_user_overlay_of_the_environment(tmp_path: Path) -> None:
    gate = ver.signing_gate(tmp_path / "store", {"AGENTGOVERN_HOME": str(tmp_path / "home")})
    assert (gate.store, gate.user_dir) == (tmp_path / "store", tmp_path / "home")
    other = ver.signing_gate(tmp_path / "store", {}, home=tmp_path / "h")
    assert other.user_dir == tmp_path / "h" / ".agentgovern"


def test_the_default_clock_is_utc_now(tmp_path: Path) -> None:
    gate = SignatureGate(tmp_path, None, {})
    assert abs((gate.now() - datetime.now(UTC)).total_seconds()) < 5
