"""4.11 The loader judges signatures before it parses (G40; design/decision-controls.md §5.3, §5.5, §8).

An unsigned or under-signed policy never loads; a refused change leaves the last good snapshot in force; a
signed but malformed policy still denies everything; nothing is parsed before the check passes.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest

from agentgovern.decide import cedar
from agentgovern.decide.engine import Engine, Settings, Unavailable
from agentgovern.decide.policy import load as load_mod
from agentgovern.decide.policy.load import (
    Failed,
    PolicyLoader,
    Refused,
    Snapshot,
    load,
    open_source,
    read_root,
)
from agentgovern.decide.policy.manifest import parse_manifest
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing.format import SignatureError
from agentgovern.decide.signing.verify import SignatureGate, Verified
from agentgovern.decision import Outcome
from agentgovern.record.events.definitions_decide import (
    PolicyChanged,
    PolicyLoaded,
    PolicyLoadFailed,
    PolicyRefused,
    PolicyVerified,
    PolicyVersion,
)
from agentgovern.record.events.registry import EventPayload
from tests.decide.signing_support import GOOD, NOW, Rig, make_rig
from tests.decide.test_engine import make_action, make_ctx

pytestmark = pytest.mark.req("DE-85", "DE-11", "DE-12")

SETTINGS = Settings()


def loader_for(rig: Rig, required: int = 2, previous: PolicyVersion | None = None) -> PolicyLoader:
    return PolicyLoader(PolicyRoot(rig.root, "env"), SETTINGS, signing=rig.gate(required), previous=previous)


def types(events: list[EventPayload]) -> list[str]:
    return [type(e).__name__ for e in events]


def tamper(rig: Rig) -> None:
    """A change to a rule after it was signed."""
    path = rig.root / "rules.cedar"
    path.write_text(path.read_text(encoding="utf-8") + "\n// a change nobody signed\n", encoding="utf-8")


def snapshot(found: object) -> Snapshot:
    assert isinstance(found, Snapshot)
    return found


# ---- G40: unsigned and under-signed never load ---------------------------------------------------


def test_unsigned_policy_never_loads_and_denies_every_call(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    loader = loader_for(rig)
    found = loader.current()
    assert isinstance(found, Unavailable)
    assert found.code == "policy_unavailable"
    assert isinstance(loader.result, Refused)
    assert loader.refusal is loader.result
    assert loader.refusal.reason == "policy_unsigned"


def test_the_refusal_names_the_reason_code_and_the_file(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    loader = loader_for(rig)
    loader.current()
    refusal = loader.refusal
    assert refusal is not None
    first = refusal.errors[0]
    assert (first.code, first.file) == ("policy_unsigned", fmt.SIGNATURE_FILE)
    assert refusal.required_signers == 2
    assert refusal.attempted.version == "unverified"
    assert refusal.attempted.hash == fmt.content_digest("policy", rig.digests())


def test_under_signed_policy_never_loads(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    loader = loader_for(rig)
    assert isinstance(loader.current(), Unavailable)
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_under_signed"


def test_policy_signed_by_enough_distinct_reviewers_loads(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    loader = loader_for(rig)
    found = snapshot(loader.current())
    assert found.source == "files"
    assert isinstance(found.signature, Verified)
    assert found.signature.label == "signed"
    assert loader.refusal is None


def test_an_untrusted_signer_never_loads(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.reviewer("mallory", trusted=False)
    rig.sign("mallory")
    loader = loader_for(rig, 1)
    assert isinstance(loader.current(), Unavailable)
    assert loader.refusal is not None
    assert loader.refusal.reason == "trust_untrusted_key"


def test_a_policy_decision_with_no_valid_signature_is_denied_by_the_engine(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    engine = Engine(rig.store, settings=SETTINGS, source=loader_for(rig))
    decision = engine.decide(make_action("fs", "read"), make_ctx())
    assert (decision.outcome, decision.reason_code) == (Outcome.DENY, "policy_unavailable")


def test_the_engine_opened_on_a_store_uses_the_gate(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    env = {
        POLICY_PATH_ENV: str(rig.root),
        "AGENTGOVERN_HOME": str(rig.user_dir),
        "AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS": "1",
    }
    engine = Engine(rig.store, settings=SETTINGS, source=open_source(rig.store, SETTINGS, env))
    assert engine.decide(make_action("fs", "read"), make_ctx()).reason_code == "policy_unavailable"
    rig.sign("ana")
    allowed = engine.decide(make_action("fs", "read"), make_ctx())
    assert (allowed.outcome, allowed.reason_code) != (Outcome.DENY, "policy_unavailable")
    assert allowed.policy is not None
    assert allowed.policy.version == "2026.12.1"


def test_open_source_can_be_opened_for_content_only_by_a_test(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    plain = open_source(rig.store, SETTINGS, {POLICY_PATH_ENV: str(rig.root)}, signed=False)
    assert isinstance(plain.current(), Snapshot)
    gated = open_source(
        rig.store, SETTINGS, {POLICY_PATH_ENV: str(rig.root), "AGENTGOVERN_HOME": str(rig.user_dir)}
    )
    assert isinstance(gated.current(), Unavailable)


# ---- §5.5: the last good version stays -----------------------------------------------------------


def test_a_change_nobody_signed_is_refused_and_the_last_good_stays(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    loader = loader_for(rig)
    good = snapshot(loader.current())
    loader.drain_events()
    tamper(rig)
    after = loader.current()
    assert after is good
    assert loader.result is good
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_signature_invalid"
    events = loader.drain_events()
    assert types(events) == ["PolicyRefused"]
    refused = events[0]
    assert isinstance(refused, PolicyRefused)
    assert refused.in_force == PolicyVersion(version=good.policy.version, hash=good.policy.hash)
    assert refused.attempted.version == "unverified"
    assert refused.required_signers == 2
    assert refused.errors[0].code == "policy_signature_invalid"
    assert refused.root_kind == "env"


def test_decisions_go_on_with_the_last_good_policy_after_a_refused_change(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    engine = Engine(rig.store, settings=SETTINGS, source=loader_for(rig))
    before = engine.decide(make_action("db", "drop"), make_ctx())
    tamper(rig)
    (rig.root / "rules.cedar").write_text(
        '@id("x") permit (principal, action, resource);\n', encoding="utf-8"
    )
    after = engine.decide(make_action("db", "drop"), make_ctx())
    assert (after.outcome, after.reason_code, after.matched_rule) == (
        before.outcome,
        before.reason_code,
        before.matched_rule,
    )
    assert after.policy == before.policy


def test_a_refused_change_is_written_once_however_often_it_is_read(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = loader_for(rig, 1)
    loader.current()
    loader.drain_events()
    tamper(rig)
    loader.current()
    loader.reload()
    loader.reload()
    assert types(loader.drain_events()) == ["PolicyRefused"]


def test_a_second_different_refused_change_is_written_again(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = loader_for(rig, 1)
    loader.current()
    loader.drain_events()
    tamper(rig)
    loader.reload()
    tamper(rig)
    loader.reload()
    assert types(loader.drain_events()) == ["PolicyRefused", "PolicyRefused"]


def test_a_signed_change_replaces_the_last_good_with_the_full_event_set(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    loader = loader_for(rig)
    first = snapshot(loader.current())
    loader.drain_events()
    tamper(rig)
    loader.reload()
    loader.drain_events()
    rig.sign("ana")
    rig.sign("bo")
    second = snapshot(loader.reload())
    assert second.policy.hash != first.policy.hash
    assert loader.refusal is None
    events = loader.drain_events()
    assert types(events) == ["PolicyLoaded", "PolicyVerified", "PolicyChanged"]
    changed = events[2]
    assert isinstance(changed, PolicyChanged)
    assert (changed.reviewed, changed.review) == (True, "signed")
    assert changed.from_.hash == first.policy.hash
    assert changed.to.hash == second.policy.hash


def test_a_removed_signature_file_is_a_refused_change(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = loader_for(rig, 1)
    good = snapshot(loader.current())
    (rig.root / fmt.SIGNATURE_FILE).unlink()
    assert loader.reload() is good
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_unsigned"


def test_a_signature_file_that_is_a_link_is_no_signature(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    real = tmp_path / "elsewhere.sig.toml"
    (rig.root / fmt.SIGNATURE_FILE).rename(real)
    (rig.root / fmt.SIGNATURE_FILE).symlink_to(real)
    loader = loader_for(rig, 1)
    assert isinstance(loader.current(), Unavailable)
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_unsigned"


def test_a_signature_file_that_cannot_be_read_is_no_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    real_read = Path.read_bytes

    def read(self: Path) -> bytes:
        if self.name == fmt.SIGNATURE_FILE:
            raise PermissionError("no")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", read)
    loader = loader_for(rig, 1)
    assert isinstance(loader.current(), Unavailable)
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_unsigned"


def test_a_restart_with_a_refused_policy_denies_all(tmp_path: Path) -> None:
    """Decision C13: the last good version is held in memory only."""
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    first = loader_for(rig, 1)
    assert isinstance(first.current(), Snapshot)
    tamper(rig)
    assert isinstance(first.reload(), Snapshot)  # the running process stays on its last good
    restarted = loader_for(rig, 1)
    found = restarted.current()
    assert isinstance(found, Unavailable)
    assert found.code == "policy_unavailable"
    events = restarted.drain_events()
    assert types(events) == ["PolicyRefused"]
    assert isinstance(events[0], PolicyRefused)
    assert events[0].in_force is None


def test_a_refusal_with_no_snapshot_held_is_not_a_load_failure_event(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    loader = loader_for(rig, 1)
    loader.current()
    assert "PolicyLoadFailed" not in types(loader.drain_events())


def test_a_root_that_held_signed_policy_and_now_holds_none_is_refused(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=rig.gate(1))
    good = snapshot(loader.current())
    assert good.source == "files"
    loader.drain_events()
    for entry in rig.root.iterdir():
        entry.unlink()
    assert loader.reload() is good  # not the preset
    assert loader.refusal is not None
    assert loader.refusal.reason == "policy_unsigned"
    events = loader.drain_events()
    assert types(events) == ["PolicyRefused"]
    assert isinstance(events[0], PolicyRefused)
    assert events[0].in_force == PolicyVersion(version=good.policy.version, hash=good.policy.hash)
    assert events[0].attempted.version.startswith("agentgovern-")


def test_the_empty_root_refusal_reports_the_default_count_when_the_config_cannot_be_read(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    gate = SignatureGate(rig.store, rig.user_dir, {}, now=lambda: NOW)
    loader = PolicyLoader(PolicyRoot(rig.root, "store"), SETTINGS, signing=gate)
    snapshot(loader.current())
    (rig.user_dir / "config.toml").write_text("[policy.signing]\nrequired_signers = 0\n", encoding="utf-8")
    for entry in rig.root.iterdir():
        entry.unlink()
    loader.reload()
    assert loader.refusal is not None
    assert loader.refusal.required_signers == 2


def test_a_root_that_never_held_policy_applies_the_preset_with_no_signature(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    empty = tmp_path / "nothing-here"
    loader = PolicyLoader(PolicyRoot(empty, "store"), SETTINGS, signing=rig.gate())
    found = snapshot(loader.current())
    assert found.source == "preset"
    assert found.signature is None
    assert types(loader.drain_events()) == ["PolicyLoaded"]


def test_a_preset_after_a_preset_is_not_refused(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    loader = PolicyLoader(PolicyRoot(tmp_path / "nothing-here", "store"), SETTINGS, signing=rig.gate())
    first = loader.current()
    assert loader.reload() is not None
    assert loader.refusal is None
    assert isinstance(first, Snapshot)


# ---- a signed but malformed policy is not a refusal ----------------------------------------------


def test_a_signed_malformed_policy_denies_everything_and_is_a_load_failure(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = loader_for(rig, 1)
    snapshot(loader.current())
    loader.drain_events()
    (rig.root / "rules.cedar").write_text("this is not cedar\n", encoding="utf-8")
    rig.sign("ana")
    found = loader.reload()
    assert isinstance(found, Unavailable)
    assert isinstance(loader.result, Failed)
    assert not isinstance(loader.result, Refused)
    assert loader.refusal is None
    assert types(loader.drain_events()) == ["PolicyLoadFailed"]


def test_a_signed_malformed_policy_on_first_load_is_a_load_failure(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    (rig.root / "rules.cedar").write_text("this is not cedar\n", encoding="utf-8")
    rig.sign("ana")
    loader = loader_for(rig, 1)
    assert isinstance(loader.current(), Unavailable)
    events = loader.drain_events()
    assert types(events) == ["PolicyLoadFailed"]
    assert isinstance(events[0], PolicyLoadFailed)


# ---- events --------------------------------------------------------------------------------------


def test_a_signed_load_writes_loaded_then_verified(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    loader = loader_for(rig)
    found = snapshot(loader.current())
    events = loader.drain_events()
    assert types(events) == ["PolicyLoaded", "PolicyVerified"]
    assert isinstance(events[0], PolicyLoaded)
    verified = events[1]
    assert isinstance(verified, PolicyVerified)
    assert verified.policy == PolicyVersion(version=found.policy.version, hash=found.policy.hash)
    assert verified.content == fmt.content_digest("policy", rig.digests())
    assert (verified.label, verified.required_signers) == ("signed", 2)
    assert sorted((s.signer, s.key_id) for s in verified.signers) == sorted(
        [("ana", rig.signers["ana"].key_id), ("bo", rig.signers["bo"].key_id)]
    )


def test_the_single_signer_label_travels_in_the_verified_event(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    loader = loader_for(rig, 1)
    loader.current()
    verified = loader.drain_events()[1]
    assert isinstance(verified, PolicyVerified)
    assert verified.label == "single-signer"


def test_a_signed_first_load_after_a_seed_is_a_reviewed_change(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    other = PolicyVersion(version="0", hash="sha256:" + "0" * 64)
    loader = loader_for(rig, 1, previous=other)
    loader.current()
    events = loader.drain_events()
    assert types(events) == ["PolicyLoaded", "PolicyVerified", "PolicyChanged"]
    changed = events[2]
    assert isinstance(changed, PolicyChanged)
    assert (changed.reviewed, changed.review) == (True, "single-signer")


def test_a_load_without_a_gate_is_still_unreviewed(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    other = PolicyVersion(version="0", hash="sha256:" + "0" * 64)
    loader = PolicyLoader(PolicyRoot(rig.root, "env"), SETTINGS, previous=other)
    loader.current()
    events = loader.drain_events()
    assert types(events) == ["PolicyLoaded", "PolicyChanged"]
    changed = events[1]
    assert isinstance(changed, PolicyChanged)
    assert (changed.reviewed, changed.review) == (False, "unsigned")


# ---- the file is not a policy file ---------------------------------------------------------------


def test_the_signature_file_is_not_part_of_the_policy_hash_or_an_extra(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    bare = snapshot(load(PolicyRoot(rig.root, "env"), SETTINGS))
    rig.sign("ana")
    with_sig = snapshot(load(PolicyRoot(rig.root, "env"), SETTINGS))
    assert with_sig.policy.hash == bare.policy.hash
    assert with_sig.extras == ()
    assert fmt.SIGNATURE_FILE not in {f.path for f in with_sig.files}
    assert with_sig.signature is None  # no gate, no judgement


def test_a_signature_in_the_hash_would_change_nothing_a_signed_load_adds(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    plain = snapshot(load(PolicyRoot(rig.root, "env"), SETTINGS))
    signed = snapshot(load(PolicyRoot(rig.root, "env"), SETTINGS, gate=rig.gate(1)))
    assert signed.policy == plain.policy
    assert signed.signature is not None


# ---- verify before parse (§5.3, §5.10) -----------------------------------------------------------


class Spy:
    """A gate that records what it was given and what had been parsed by then."""

    def __init__(self, parsed: list[str], *, passes: bool) -> None:
        self.parsed = parsed
        self.passes = passes
        self.seen: dict[str, bytes] = {}
        self.parsed_at_check: list[str] | None = None

    def check(self, kind: str, files: Mapping[str, bytes], signature: bytes | None) -> Verified:
        self.seen = dict(files)
        self.parsed_at_check = list(self.parsed)
        if not self.passes:
            raise SignatureError("policy_unsigned", "stop")
        return Verified(kind, "sha256:" + "c" * 64, "single-signer", 1, ())


def spied(monkeypatch: pytest.MonkeyPatch, parsed: list[str]) -> None:
    real_manifest, real_cedar = parse_manifest, cedar.parse_json

    def manifest(text: str) -> object:
        parsed.append("manifest")
        return real_manifest(text)

    def cedar_json(text: str) -> object:
        parsed.append("cedar")
        return real_cedar(text)

    real_decode = load_mod._Load._decode

    def decode(self: object, label: str, data: bytes, code: object) -> object:
        parsed.append(f"decode:{label}")
        return real_decode(self, label, data, code)  # type: ignore[arg-type]

    monkeypatch.setattr(load_mod, "parse_manifest", manifest)
    monkeypatch.setattr(cedar, "parse_json", cedar_json)
    monkeypatch.setattr(load_mod._Load, "_decode", decode)


def test_no_policy_file_is_decoded_or_parsed_before_the_check_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig(tmp_path)
    parsed: list[str] = []
    spied(monkeypatch, parsed)
    spy = Spy(parsed, passes=False)
    result = load(PolicyRoot(rig.root, "env"), SETTINGS, gate=spy)  # type: ignore[arg-type]
    assert isinstance(result, Refused)
    assert parsed == []  # a refused policy is never fed to a parser
    assert set(spy.seen) == {"policy.toml", "rules.cedar", "tools.cedar"}


def test_the_checked_bytes_are_the_parsed_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = make_rig(tmp_path)
    parsed: list[str] = []
    spied(monkeypatch, parsed)
    spy = Spy(parsed, passes=True)
    result = load(PolicyRoot(rig.root, "env"), SETTINGS, gate=spy)  # type: ignore[arg-type]
    snap = snapshot(result)
    assert spy.parsed_at_check == []  # nothing parsed when the check ran
    assert parsed  # and then it was
    assert {f.path: f.sha256 for f in snap.files} == fmt.file_digests(spy.seen)


def test_read_root_gives_the_bytes_a_signature_covers(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    found = read_root(PolicyRoot(rig.root, "env"), SETTINGS)
    assert not found.preset
    assert set(found.files) == {"policy.toml", "rules.cedar", "tools.cedar"}
    assert found.signature == (rig.root / fmt.SIGNATURE_FILE).read_bytes()
    assert found.files["rules.cedar"] == (GOOD / "rules.cedar").read_bytes()


def test_read_root_of_a_root_with_no_policy_is_the_preset(tmp_path: Path) -> None:
    found = read_root(PolicyRoot(tmp_path / "none", "store"), SETTINGS)
    assert (found.files, found.signature, found.preset) == ({}, None, True)


def test_read_root_of_an_unusable_explicit_root_gives_the_errors(tmp_path: Path) -> None:
    found = read_root(PolicyRoot(tmp_path / "none", "env"), SETTINGS)
    assert found.files == {}
    assert found.errors
    assert found.errors[0].code == "policy_unavailable"
    assert not found.preset


def test_read_root_names_a_policy_entry_that_is_not_a_file(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    (rig.root / "rules.cedar").unlink()
    (rig.root / "rules.cedar").mkdir()
    assert read_root(PolicyRoot(rig.root, "env"), SETTINGS).errors


def test_a_refusal_dropped_by_a_seed_is_written_again_by_the_next_load(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    loader = loader_for(rig, 1)
    loader.current()
    assert types(loader.drain_events()) == ["PolicyRefused"]
    loader.seed(None)  # the holder of the ledger read it: what was queued before is dropped
    assert loader.refusal is None
    loader.current()
    assert types(loader.drain_events()) == ["PolicyRefused"]
