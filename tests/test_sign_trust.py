"""1.14 Trust store, published keys and key resolution (RE-22, PRD 20 K5, K8, K11; design ledger §11.5)."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern import layout
from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_store
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.sign import create_signer
from agentgovern.record.sign.checkpoints import (
    LedgerCheckpointSigner,
    TrustCheck,
    verify_checkpoint_signature,
)
from agentgovern.record.sign.keys import KeyRecord, b64u_decode, generate_key, list_keys
from agentgovern.record.sign.trust import (
    TRUST_FILE,
    TrustStore,
    parse_trust,
    publish_key,
    published_path,
    resolve_public_key,
    user_trust_dir,
)

pytestmark = pytest.mark.req("RE-22")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
T0 = "2026-01-01T00:00:00.000000Z"
T1 = "2026-06-01T00:00:00.000000Z"
T2 = "2026-12-01T00:00:00.000000Z"
MID = "2026-03-01T00:00:00.000000Z"
KEY = "a" * 64
HEAD = "sha256:" + "a" * 64


def entry(key_id: str = KEY, purpose: str = "ledger", **extra: str) -> str:
    fields = {"key_id": key_id, "purpose": purpose, "signer": "release-bot", "not_before": T0, **extra}
    body = "\n".join(f'{k} = "{v}"' for k, v in fields.items())
    return f"[[key]]\n{body}\n"


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / "store"
    ensure_store(path)
    return path


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------- file format


def test_a_trust_file_lists_keys_with_purpose_signer_and_window() -> None:
    (one,) = parse_trust(entry(not_after=T2, revoked_at=T1), "repo")
    assert (one.key_id, one.purpose, one.signer) == (KEY, "ledger", "release-bot")
    assert one.not_before == datetime(2026, 1, 1, tzinfo=UTC)
    assert one.not_after == datetime(2026, 12, 1, tzinfo=UTC)
    assert one.revoked_at == datetime(2026, 6, 1, tzinfo=UTC)
    assert one.source == "repo"


def test_not_after_and_revoked_at_are_optional() -> None:
    (one,) = parse_trust(entry(), "repo")
    assert one.not_after is None
    assert one.revoked_at is None


def test_a_toml_datetime_is_read_as_a_time() -> None:
    text = (
        f'[[key]]\nkey_id = "{KEY}"\npurpose = "ledger"\nsigner = "s"\n'
        "not_before = 2026-01-01T00:00:00Z\nrevoked_at = 2026-06-01T00:00:00.5Z\n"
    )
    (one,) = parse_trust(text, "repo")
    assert one.not_before == datetime(2026, 1, 1, tzinfo=UTC)
    assert one.revoked_at == datetime(2026, 6, 1, 0, 0, 0, 500000, tzinfo=UTC)


def test_an_empty_file_is_an_empty_list() -> None:
    assert parse_trust("", "repo") == []


@pytest.mark.parametrize(
    "text",
    [
        "[[key]\n",  # not TOML
        'key = "x"\n',  # wrong shape
        'key = ["x"]\n',  # entries must be tables
        entry(key_id="../etc"),  # unsafe id
        entry(purpose="nonsense"),
        entry(not_before="yesterday"),
        entry(not_after="2026-13-45"),
        entry(revoked_at="soon"),
        f'[[key]]\nkey_id = "{KEY}"\npurpose = "ledger"\nsigner = "s"\n',  # no not_before
        f'[[key]]\npurpose = "ledger"\nsigner = "s"\nnot_before = "{T0}"\n',  # no key_id
        entry(signer=" "),
        entry() + 'extra = "x"\n',  # unknown field
        entry(not_after="2025-01-01T00:00:00.000000Z"),  # window ends before it starts
        "[[key]]\nkey_id = 7\npurpose = 'ledger'\nsigner = 's'\nnot_before = 'x'\n",
        f'[[key]]\nkey_id = "{KEY}"\npurpose = "ledger"\nsigner = "s"\nnot_before = 2026-01-01\n',  # a date
        f'[[key]]\nkey_id = "{KEY}"\npurpose = "ledger"\nsigner = "s"\nnot_before = 2026-01-01T00:00:00\n',
    ],
)
def test_a_malformed_trust_file_is_refused_not_ignored(text: str) -> None:
    with pytest.raises(AgentgovernError) as err:
        parse_trust(text, "repo")
    assert err.value.reason == "config_invalid"


def test_the_error_names_the_file(tmp_path: Path) -> None:
    bad = write(tmp_path / "t.toml", "[[key]\n")
    with pytest.raises(AgentgovernError) as err:
        TrustStore.load(None, None, pin=bad)
    assert str(bad) in str(err.value)


def test_a_trust_file_that_is_not_text_is_refused(tmp_path: Path) -> None:
    bad = tmp_path / "t.toml"
    bad.write_bytes(b"\xff\xfe")
    with pytest.raises(AgentgovernError):
        TrustStore.load(None, None, pin=bad)


# --------------------------------------------------------------------------------- accepts: windows


def test_an_unknown_key_is_not_accepted() -> None:
    assert not TrustStore().accepts(KEY, "ledger", T1)
    assert not TrustStore(parse_trust(entry("b" * 64), "repo")).accepts(KEY, "ledger", T1)


def test_a_key_is_accepted_only_inside_its_window() -> None:
    trust = TrustStore(parse_trust(entry(not_after=T2), "repo"))
    assert trust.accepts(KEY, "ledger", T1)
    assert trust.accepts(KEY, "ledger", T0)  # the start is inclusive
    assert trust.accepts(KEY, "ledger", T2)  # the end is inclusive
    assert not trust.accepts(KEY, "ledger", "2025-12-31T23:59:59.999999Z")
    assert not trust.accepts(KEY, "ledger", "2026-12-01T00:00:00.000001Z")


def test_a_window_with_no_end_runs_on() -> None:
    assert TrustStore(parse_trust(entry(), "repo")).accepts(KEY, "ledger", "2099-01-01T00:00:00.000000Z")


def test_a_key_is_accepted_only_for_the_purpose_it_is_listed_under() -> None:
    trust = TrustStore(parse_trust(entry(purpose="release"), "repo"))
    assert trust.accepts(KEY, "release", T1)
    assert not trust.accepts(KEY, "ledger", T1)


def test_a_time_it_cannot_read_is_not_accepted() -> None:
    trust = TrustStore(parse_trust(entry(), "repo"))
    assert not trust.accepts(KEY, "ledger", "not a time")
    assert not trust.accepts(KEY, "ledger", "2026-06-01T00:00:00")  # no zone: ambiguous, so no
    assert not trust.accepts(KEY, "ledger", datetime(2026, 6, 1))  # naive datetime too


def test_a_datetime_is_accepted_as_a_time() -> None:
    trust = TrustStore(parse_trust(entry(), "repo"))
    assert trust.accepts(KEY, "ledger", datetime(2026, 6, 1, tzinfo=UTC))


# ------------------------------------------------------------------------------ revocation (K11)


def test_a_revoked_key_fails_for_artifacts_signed_at_or_after_the_revocation() -> None:
    trust = TrustStore(parse_trust(entry(revoked_at=T1), "repo"))
    assert trust.accepts(KEY, "ledger", MID)  # signed before: still verifies
    assert not trust.accepts(KEY, "ledger", T1)
    assert not trust.accepts(KEY, "ledger", T2)


def test_a_revocation_applies_to_every_entry_of_the_key() -> None:
    text = entry(revoked_at=T1) + entry(purpose="ledger", signer="other")
    trust = TrustStore(parse_trust(text, "repo"))
    assert not trust.accepts(KEY, "ledger", T2)
    assert trust.accepts(KEY, "ledger", MID)


def test_revoked_at_reports_the_earliest_revocation() -> None:
    text = entry(revoked_at=T2) + entry(revoked_at=T1)
    trust = TrustStore(parse_trust(text, "repo"))
    assert trust.revoked_at(KEY) == datetime(2026, 6, 1, tzinfo=UTC)
    assert trust.revoked_at("b" * 64) is None


# ------------------------------------------------------------------------- the repo file and overlay


def test_load_reads_the_repo_file_and_the_user_overlay(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    user = tmp_path / "user"
    write(repo / TRUST_FILE, entry("a" * 64))
    write(user / TRUST_FILE, entry("b" * 64, signer="me"))
    trust = TrustStore.load(repo, user)
    assert trust.accepts("a" * 64, "ledger", T1)
    assert trust.accepts("b" * 64, "ledger", T1)  # the overlay adds
    assert not trust.accepts("c" * 64, "ledger", T1)


def test_accepted_by_names_the_file_that_vouched_for_the_key(tmp_path: Path) -> None:
    repo, user = tmp_path / "repo", tmp_path / "user"
    write(repo / TRUST_FILE, entry("a" * 64))
    write(user / TRUST_FILE, entry("b" * 64, signer="me"))
    trust = TrustStore.load(repo, user)
    found = trust.accepted_by("a" * 64, "ledger", T1)
    assert found is not None
    assert (found.source, found.signer) == (str(repo / TRUST_FILE), "release-bot")
    other = trust.accepted_by("b" * 64, "ledger", T1)
    assert other is not None
    assert other.source == str(user / TRUST_FILE)
    assert trust.accepted_by("c" * 64, "ledger", T1) is None


def test_the_overlay_never_narrows_a_repo_entry(tmp_path: Path) -> None:
    repo, user = tmp_path / "repo", tmp_path / "user"
    write(repo / TRUST_FILE, entry())
    write(user / TRUST_FILE, entry(not_after=T0))  # a much shorter window for the same key
    assert TrustStore.load(repo, user).accepts(KEY, "ledger", T2)


def test_a_revocation_in_the_overlay_wins(tmp_path: Path) -> None:
    repo, user = tmp_path / "repo", tmp_path / "user"
    write(repo / TRUST_FILE, entry())
    write(user / TRUST_FILE, entry(revoked_at=T1))
    trust = TrustStore.load(repo, user)
    assert not trust.accepts(KEY, "ledger", T2)
    assert trust.accepts(KEY, "ledger", MID)


def test_a_revocation_in_the_repo_wins_over_an_overlay_entry(tmp_path: Path) -> None:
    repo, user = tmp_path / "repo", tmp_path / "user"
    write(repo / TRUST_FILE, entry(revoked_at=T1))
    write(user / TRUST_FILE, entry())
    assert not TrustStore.load(repo, user).accepts(KEY, "ledger", T2)


def test_missing_files_give_an_empty_store_that_accepts_nothing(tmp_path: Path) -> None:
    trust = TrustStore.load(tmp_path / "nope", tmp_path / "nada")
    assert trust.entries == ()
    assert not trust.accepts(KEY, "ledger", T1)
    assert TrustStore.load(None, None).entries == ()


def test_one_directory_given_twice_is_read_once(tmp_path: Path) -> None:
    write(tmp_path / TRUST_FILE, entry())
    assert len(TrustStore.load(tmp_path, tmp_path).entries) == 1


def test_a_pinned_file_replaces_the_repo_file_and_the_overlay(tmp_path: Path) -> None:
    repo, user = tmp_path / "repo", tmp_path / "user"
    write(repo / TRUST_FILE, entry("a" * 64))
    write(user / TRUST_FILE, entry("b" * 64))
    pinned = write(tmp_path / "mine.toml", entry("c" * 64))
    trust = TrustStore.load(repo, user, pin=pinned)
    assert trust.accepts("c" * 64, "ledger", T1)
    assert not trust.accepts("a" * 64, "ledger", T1)  # an attacker's committed file is not consulted
    assert not trust.accepts("b" * 64, "ledger", T1)


def test_a_pinned_file_that_is_missing_is_an_error_not_an_empty_store(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as err:
        TrustStore.load(None, None, pin=tmp_path / "gone.toml")
    assert err.value.reason == "config_invalid"


def test_user_trust_dir_follows_home_the_way_config_does(tmp_path: Path) -> None:
    assert user_trust_dir({"AGENTGOVERN_HOME": str(tmp_path / "h")}, tmp_path / "home") == tmp_path / "h"
    assert user_trust_dir({}, tmp_path / "home") == tmp_path / "home" / ".agentgovern"
    assert user_trust_dir({"AGENTGOVERN_HOME": ""}, tmp_path / "home") == tmp_path / "home" / ".agentgovern"


# ------------------------------------------------------------------------- the TrustCheck contract


def test_the_trust_store_is_the_checkpoint_trust_hook() -> None:
    trust: TrustCheck = TrustStore(parse_trust(entry(), "repo"))
    assert trust.accepts(KEY, "ledger", T1)


def _signed(store: Path, at: str) -> tuple[cp.Checkpoint, bytes, str]:
    signer = create_signer(store, "ledger", FakeClock(START))
    point = LedgerCheckpointSigner(signer, signer_name="release-bot").sign_checkpoint(
        cp.Checkpoint(seq=4, head_hash=HEAD, count=5, at=at)
    )
    return point, b64u_decode(signer.record.public_key), signer.key_id


def test_a_keyed_checkpoint_verifies_with_a_listing_and_fails_without(store: Path) -> None:
    point, pub, key_id = _signed(store, "2026-11-30T12:00:00.000000Z")
    listed = TrustStore(parse_trust(entry(key_id), "repo"))
    assert verify_checkpoint_signature(point, pub, listed).label == "keyed"
    assert verify_checkpoint_signature(point, pub, TrustStore()).label == "untrusted_key"  # fails closed


def test_a_checkpoint_signed_after_revocation_is_an_untrusted_key(store: Path) -> None:
    point, pub, key_id = _signed(store, "2026-11-30T12:00:00.000000Z")
    revoked = TrustStore(parse_trust(entry(key_id, revoked_at="2026-11-30T00:00:00.000000Z"), "repo"))
    assert verify_checkpoint_signature(point, pub, revoked).label == "untrusted_key"
    later = TrustStore(parse_trust(entry(key_id, revoked_at="2026-12-31T00:00:00.000000Z"), "repo"))
    assert verify_checkpoint_signature(point, pub, later).label == "keyed"


# ------------------------------------------------------------------------------- published keys (K8)


def test_keys_is_a_store_directory() -> None:
    assert "keys" in layout.STORE_DIRS


def test_publishing_writes_the_public_record_0600_in_a_0700_directory(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    path = publish_key(store, rec)
    assert path == published_path(store, rec.key_id) == store / "keys" / "published" / f"{rec.key_id}.pub"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((store / "keys").stat().st_mode) == 0o700
    assert stat.S_IMODE((store / "keys" / "published").stat().st_mode) == 0o700
    text = path.read_text(encoding="utf-8")
    assert rec.public_key in text
    assert "PRIVATE" not in text


def test_publishing_twice_is_fine_and_never_changes_the_file(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    path = publish_key(store, rec)
    before = path.read_bytes()
    assert publish_key(store, rec) == path
    assert path.read_bytes() == before


def test_publishing_never_overwrites_a_different_file(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    path = publish_key(store, rec)
    forged = KeyRecord(rec.key_id, "ed25519", "ledger", rec.created_at, "A" * 43)
    with pytest.raises(AgentgovernError):
        publish_key(store, forged)
    assert rec.public_key in path.read_text(encoding="utf-8")


def test_old_published_keys_stay(store: Path) -> None:
    first = publish_key(store, generate_key(store, "ledger", FakeClock(START)))
    publish_key(store, generate_key(store, "ledger", FakeClock(START.replace(hour=13))))
    assert first.exists()
    assert len(list((store / "keys" / "published").glob("*.pub"))) == 2


# ---------------------------------------------------------------------------- resolving a key_id


def test_a_published_key_resolves(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    publish_key(store, rec)
    assert resolve_public_key(store, rec.key_id) == rec.public_raw()


def test_a_local_key_resolves_from_its_sidecar_without_publishing(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    assert resolve_public_key(store, rec.key_id) == rec.public_raw()


def test_published_keys_are_preferred_and_extra_keys_are_a_last_resort(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    other = b"\x01" * 32
    assert resolve_public_key(store, "f" * 64, {"f" * 64: other}) == other
    assert resolve_public_key(store, rec.key_id, {rec.key_id: other}) == rec.public_raw()


def test_an_unknown_key_resolves_to_none_so_the_result_is_key_unavailable(store: Path) -> None:
    assert resolve_public_key(store, "f" * 64) is None
    assert resolve_public_key(store / "no-such-store", "f" * 64) is None
    assert resolve_public_key(store, "../../etc/passwd") is None  # not an identifier: never a path


def test_a_published_file_that_is_not_the_named_key_is_present_but_wrong(store: Path) -> None:
    """It resolves to bytes that do not hash to the key_id, so verification says invalid, not unavailable."""
    rec = generate_key(store, "ledger", FakeClock(START))
    other = generate_key(store, "ledger", FakeClock(START.replace(hour=13)))
    target = published_path(store, rec.key_id)
    layout.ensure_dir(store, "keys")
    layout.make_private_dir(target.parent)
    target.write_text(f'{{"public_key": "{other.public_key}"}}\n', encoding="utf-8")
    assert resolve_public_key(store, rec.key_id) == other.public_raw()
    target.write_text("not json\n", encoding="utf-8")
    assert resolve_public_key(store, rec.key_id) == b""


def test_a_vector_directory_resolves_like_a_store(tmp_path: Path) -> None:
    src = tmp_path / "src"
    ensure_store(src)
    rec = generate_key(src, "ledger", FakeClock(START))
    published = tmp_path / "vec" / "keys" / "published"
    published.mkdir(parents=True)
    (published / f"{rec.key_id}.pub").write_text(
        f'{{"key_id": "{rec.key_id}", "public_key": "{rec.public_key}"}}\n', encoding="utf-8"
    )
    assert resolve_public_key(tmp_path / "vec", rec.key_id) == rec.public_raw()


def test_resolving_and_loading_never_touch_a_private_key_file(store: Path) -> None:
    rec = generate_key(store, "ledger", FakeClock(START))
    pem = store / "secrets" / f"key-{rec.key_id}.pem"
    before = (pem.read_bytes(), os.stat(pem).st_mtime_ns)
    publish_key(store, rec)
    resolve_public_key(store, rec.key_id)
    assert (pem.read_bytes(), os.stat(pem).st_mtime_ns) == before
    assert [r.key_id for r in list_keys(store)] == [rec.key_id]
