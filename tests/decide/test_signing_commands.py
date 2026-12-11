"""4.11 ``agentgovern policy sign`` and ``policy verify`` (design/decision-controls.md §5.6, §5.7, §5.9).

Exit codes: sign 0, 2 (content that does not load, bad input), 4 (key missing); verify 0 (signed,
single-signer), 4 (unsigned, under-signed), 6 (invalid or untrusted). No key material is ever printed.
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path

import pytest

from agentgovern import cli
from agentgovern.clock import FakeClock
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decide.signing import commands
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing import sign as signing
from agentgovern.decide.signing.commands import run_sign, run_verify, signature_line
from agentgovern.decide.signing.format import SignatureError
from agentgovern.decide.signing.verify import SignatureGate
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record.sign.keys import list_keys, read_record
from agentgovern.record.sign.signer import create_signer
from tests.decide.signing_support import NOW, Rig, make_rig, trust_text

pytestmark = pytest.mark.req("DE-85", "DE-12")

SETTINGS = Settings()


def sign_cmd(rig: Rig, **kw: object) -> tuple[int, str]:
    out = io.StringIO()
    code = run_sign(
        store=rig.store,
        root=PolicyRoot(rig.root, "env"),
        settings=SETTINGS,
        user_dir=rig.user_dir,
        clock=FakeClock(NOW),
        out=out,
        **kw,  # type: ignore[arg-type]
    )
    return code, out.getvalue()


def verify_cmd(
    rig: Rig, required: int = 2, *, as_json: bool = False, gate: SignatureGate | None = None
) -> tuple[int, str]:
    out = io.StringIO()
    code = run_verify(
        root=PolicyRoot(rig.root, "env"),
        settings=SETTINGS,
        gate=gate or rig.gate(required),
        as_json=as_json,
        out=out,
    )
    return code, out.getvalue()


def private_text(rig: Rig, key_id: str) -> str:
    return (rig.store / "secrets" / f"key-{key_id}.pem").read_text(encoding="utf-8")


def body_of(pem: str) -> str:
    return "".join(line for line in pem.splitlines() if "-----" not in line)


# ---- policy sign ---------------------------------------------------------------------------------


def test_sign_writes_the_signature_file_and_exits_zero(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    code, text = sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert code == ExitCode.OK
    target = rig.root / fmt.SIGNATURE_FILE
    assert target.is_file()
    assert f"signed {fmt.content_digest('policy', rig.digests())} with {rig.signers['ana'].key_id}" in text
    assert f"wrote {target}" in text
    found = fmt.parse(target.read_bytes())
    assert [e.key_id for e in found.entries] == [rig.signers["ana"].key_id]
    assert verify_cmd(rig, 1)[0] == ExitCode.OK


def test_sign_without_a_key_option_uses_the_newest_policy_key(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    older = create_signer(rig.store, "policy", FakeClock())
    newer = create_signer(rig.store, "policy", FakeClock(NOW))
    sign_cmd(rig)
    found = fmt.parse((rig.root / fmt.SIGNATURE_FILE).read_bytes())
    assert [e.key_id for e in found.entries] == [newer.key_id]
    assert older.key_id != newer.key_id


def test_signing_twice_replaces_the_signers_own_entry(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    code, text = sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert code == ExitCode.OK
    assert "replaced this key's earlier signature" in text
    assert len(fmt.parse((rig.root / fmt.SIGNATURE_FILE).read_bytes()).entries) == 1


def test_another_reviewers_current_signature_is_kept(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    _, text = sign_cmd(rig, key_id=rig.signers["bo"].key_id)
    assert f"kept the current signature by {rig.signers['ana'].key_id}" in text
    found = fmt.parse((rig.root / fmt.SIGNATURE_FILE).read_bytes())
    assert {e.key_id for e in found.entries} == {rig.signers["ana"].key_id, rig.signers["bo"].key_id}
    assert verify_cmd(rig, 2)[0] == ExitCode.OK


def test_a_signature_on_files_that_changed_is_dropped_and_named(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    (rig.root / "rules.cedar").write_text(
        (rig.root / "rules.cedar").read_text() + "\n// edit\n", encoding="utf-8"
    )
    _, text = sign_cmd(rig, key_id=rig.signers["bo"].key_id)
    assert f"dropped the signature by {rig.signers['ana'].key_id}" in text
    found = fmt.parse((rig.root / fmt.SIGNATURE_FILE).read_bytes())
    assert [e.key_id for e in found.entries] == [rig.signers["bo"].key_id]


def test_dry_run_prints_the_file_and_writes_nothing(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    code, text = sign_cmd(rig, key_id=rig.signers["ana"].key_id, dry_run=True)
    assert code == ExitCode.OK
    assert "would write" in text
    assert "[[signature]]" in text
    assert not (rig.root / fmt.SIGNATURE_FILE).exists()
    assert sorted(p.name for p in rig.root.iterdir()) == ["policy.toml", "rules.cedar", "tools.cedar"]


def test_new_key_makes_a_key_prints_the_public_stanza_and_edits_no_trust_file(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    before = list_keys(rig.store, "policy")
    code, text = sign_cmd(rig, new_key=True)
    assert code == ExitCode.OK
    made = [k for k in list_keys(rig.store, "policy") if k not in before]
    assert len(made) == 1
    key_id = made[0].key_id
    assert "[[key]]" in text
    assert f'key_id     = "{key_id}"' in text
    assert 'purpose    = "policy"' in text
    assert f"{rig.user_dir / 'trust.toml'}" in text
    assert not (rig.user_dir / "trust.toml").exists()  # never edited, never created
    assert not (rig.store / "trust.toml").exists()
    found = fmt.parse((rig.root / fmt.SIGNATURE_FILE).read_bytes())
    assert [e.key_id for e in found.entries] == [key_id]
    assert read_record(rig.store, key_id).purpose == "policy"


def test_new_key_never_prints_key_material(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    _, text = sign_cmd(rig, new_key=True)
    key_id = list_keys(rig.store, "policy")[0].key_id
    pem = private_text(rig, key_id)
    assert body_of(pem) not in text
    assert "PRIVATE" not in text
    assert (rig.store / "secrets" / f"key-{key_id}.pem").stat().st_mode & 0o777 == 0o600


def test_a_key_created_here_is_not_trusted_until_the_owner_adds_it(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    sign_cmd(rig, new_key=True)
    code, text = verify_cmd(rig, 1)
    assert code == ExitCode.INTEGRITY
    assert "trust_untrusted_key" in text
    key_id = list_keys(rig.store, "policy")[0].key_id
    (rig.user_dir / "trust.toml").write_text(trust_text([("ana", key_id)]), encoding="utf-8")
    assert verify_cmd(rig, 1)[0] == ExitCode.OK


def test_new_key_with_dry_run_makes_nothing(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    code, text = sign_cmd(rig, new_key=True, dry_run=True)
    assert code == ExitCode.OK
    assert "would create" in text
    assert list_keys(rig.store, "policy") == []
    assert not (rig.root / fmt.SIGNATURE_FILE).exists()


def test_key_and_new_key_together_are_a_usage_error(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id=rig.signers["ana"].key_id, new_key=True)
    assert caught.value.code == ExitCode.USAGE


def test_sign_with_no_policy_key_fails_closed_with_exit_four(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig)
    assert (caught.value.reason, caught.value.code) == ("signing_key_missing", ExitCode.FAIL_CLOSED)
    assert "--new-key" in caught.value.message
    assert not (rig.root / fmt.SIGNATURE_FILE).exists()


def test_sign_with_an_unknown_key_is_a_missing_key(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id="0" * 64)
    assert (caught.value.reason, caught.value.code) == ("signing_key_missing", ExitCode.FAIL_CLOSED)


def test_sign_with_a_key_of_another_purpose_is_a_missing_policy_key(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    release = create_signer(rig.store, "release", FakeClock())
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id=release.key_id)
    assert caught.value.reason == "signing_key_missing"
    assert "not a policy signing key" in caught.value.message


def test_content_that_does_not_load_is_not_signed(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    (rig.root / "rules.cedar").write_text("not cedar at all\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert (caught.value.reason, caught.value.code) == ("policy_invalid", ExitCode.USAGE)
    assert "does not load" in caught.value.message
    assert not (rig.root / fmt.SIGNATURE_FILE).exists()


def test_a_root_with_no_policy_files_has_nothing_to_sign(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    with pytest.raises(AgentgovernError) as caught:
        run_sign(
            store=rig.store,
            root=PolicyRoot(tmp_path / "none", "store"),
            settings=SETTINGS,
            user_dir=rig.user_dir,
            key_id=rig.signers["ana"].key_id,
            clock=FakeClock(NOW),
            out=io.StringIO(),
        )
    assert caught.value.reason == "policy_invalid"
    assert "nothing to sign" in caught.value.message


def test_an_existing_signature_file_that_cannot_be_read_is_left_alone(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    target = rig.root / fmt.SIGNATURE_FILE
    target.write_text("= not toml", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert caught.value.reason == "policy_invalid"
    assert target.read_text(encoding="utf-8") == "= not toml"


def test_an_existing_signature_file_of_another_format_is_left_alone(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    target = rig.root / fmt.SIGNATURE_FILE
    target.write_text('format = "agentgovern.policy-sig.v9"\ncontent = "x"\n', encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert "v9" in caught.value.message


def test_a_signature_file_that_is_a_link_is_not_followed_or_replaced(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    real = tmp_path / "real.sig.toml"
    real.write_text("x", encoding="utf-8")
    (rig.root / fmt.SIGNATURE_FILE).symlink_to(real)
    with pytest.raises(AgentgovernError) as caught:
        sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert caught.value.reason == "policy_invalid"
    assert real.read_text(encoding="utf-8") == "x"
    assert (rig.root / fmt.SIGNATURE_FILE).is_symlink()


def test_a_signature_file_that_cannot_be_stat_ed_or_read_is_left_alone(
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
    with pytest.raises(SignatureError):
        signing.read_existing(rig.root)
    monkeypatch.undo()

    def lstat(self: Path, **kw: object) -> os.stat_result:
        raise PermissionError("no")

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(SignatureError):
        signing.read_existing(rig.root)


def test_the_write_is_a_rename_and_leaves_no_temp_file(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert sorted(p.name for p in rig.root.iterdir()) == sorted(
        ["policy.toml", "rules.cedar", "tools.cedar", fmt.SIGNATURE_FILE]
    )
    assert (rig.root / fmt.SIGNATURE_FILE).stat().st_mode & 0o777 == 0o644


def test_a_failed_write_removes_its_temp_file_and_leaves_the_old_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    before = (rig.root / fmt.SIGNATURE_FILE).read_bytes()

    def boom(src: object, dst: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disk"):
        signing.write_signature(rig.root, "new text\n")
    assert (rig.root / fmt.SIGNATURE_FILE).read_bytes() == before
    assert not (rig.root / f".{fmt.SIGNATURE_FILE}.tmp").exists()


def test_sign_never_prints_key_material_with_an_existing_key(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    _, text = sign_cmd(rig, key_id=rig.signers["ana"].key_id)
    assert body_of(private_text(rig, rig.signers["ana"].key_id)) not in text
    assert "PRIVATE" not in text


# ---- policy verify -------------------------------------------------------------------------------


def test_verify_a_signed_policy_exits_zero_and_lists_each_signature(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    code, text = verify_cmd(rig, 2)
    assert code == ExitCode.OK
    assert "result: signed\n" in text
    assert f"content: {fmt.content_digest('policy', rig.digests())}" in text
    assert "required signers: 2" in text
    assert f"  ana  {rig.signers['ana'].key_id}  valid" in text
    assert f"  bo  {rig.signers['bo'].key_id}  valid" in text


def test_verify_a_single_signer_policy_is_labelled_and_exits_zero(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    code, text = verify_cmd(rig, 1)
    assert code == ExitCode.OK
    assert "result: single-signer" in text


def test_verify_always_says_what_a_signature_does_not_prove(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    _, text = verify_cmd(rig, 1)
    assert "does not prove two different people signed" in text
    assert "single key on the account an agent runs as does not stop that agent from signing" in text
    assert "does not cover the shipped gate or the schema" in text


def test_verify_an_unsigned_policy_exits_four(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    code, text = verify_cmd(rig, 1)
    assert code == ExitCode.FAIL_CLOSED
    assert "result: unsigned" in text
    assert "reason: policy_unsigned" in text
    assert "signatures: none" in text


def test_verify_an_under_signed_policy_exits_four(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    code, text = verify_cmd(rig, 2)
    assert code == ExitCode.FAIL_CLOSED
    assert "result: under-signed" in text
    assert "reason: policy_under_signed" in text


def test_verify_an_untrusted_signature_exits_six(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.reviewer("mallory", trusted=False)
    rig.sign("mallory")
    code, text = verify_cmd(rig, 1)
    assert code == ExitCode.INTEGRITY
    assert "result: invalid" in text
    assert f"  -  {rig.signers['mallory'].key_id}  trust_untrusted_key: " in text


def test_verify_files_changed_after_signing_exits_six(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.root / "rules.cedar").write_text("// changed\n", encoding="utf-8")
    code, text = verify_cmd(rig, 1)
    assert code == ExitCode.INTEGRITY
    assert "reason: policy_signature_invalid" in text


def test_verify_a_file_of_another_format_exits_two(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    (rig.root / fmt.SIGNATURE_FILE).write_text(
        f'format = "agentgovern.policy-sig.v9"\ncontent = "{fmt.content_digest("policy", rig.digests())}"\n',
        encoding="utf-8",
    )
    assert verify_cmd(rig, 1)[0] == ExitCode.USAGE


def test_verify_a_missing_key_exits_four(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    ghost = create_signer(_other_store(tmp_path), "policy", FakeClock())
    rig.signers["ghost"] = ghost
    rig.trust("ghost")
    rig.sign("ghost")
    assert verify_cmd(rig, 1)[0] == ExitCode.FAIL_CLOSED


def _other_store(tmp_path: Path) -> Path:
    from agentgovern.layout import ensure_store  # noqa: PLC0415

    other = tmp_path / "elsewhere"
    ensure_store(other)
    return other


def test_verify_json_document(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    code, text = verify_cmd(rig, 2, as_json=True)
    doc = json.loads(text)
    assert code == ExitCode.FAIL_CLOSED
    assert doc["schema"] == "agentgovern.policy-verify.v1"
    assert (doc["result"], doc["exit"], doc["required_signers"]) == ("under-signed", 4, 2)
    assert doc["reason"]["code"] == "policy_under_signed"
    assert doc["signatures"] == [
        {"signer": "ana", "key_id": rig.signers["ana"].key_id, "status": "valid", "detail": ""}
    ]
    assert [f["path"] for f in doc["files"]] == ["policy.toml", "rules.cedar", "tools.cedar"]
    assert doc["content"] == fmt.content_digest("policy", rig.digests())
    assert len(doc["does_not_prove"]) == 2


def test_verify_json_of_a_signed_policy_has_no_reason(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    doc = json.loads(verify_cmd(rig, 1, as_json=True)[1])
    assert (doc["result"], doc["reason"], doc["exit"]) == ("single-signer", None, 0)


def test_verify_never_prints_key_material(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    for as_json in (False, True):
        text = verify_cmd(rig, 1, as_json=as_json)[1]
        assert body_of(private_text(rig, rig.signers["ana"].key_id)) not in text
        assert "PRIVATE" not in text


def test_verify_with_a_pin_uses_only_that_file(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.user_dir / "trust.toml").write_text("", encoding="utf-8")
    assert verify_cmd(rig, 1)[0] == ExitCode.INTEGRITY
    pin = tmp_path / "anchor.toml"
    pin.write_text(trust_text([("ana", rig.signers["ana"].key_id)]), encoding="utf-8")
    pinned = SignatureGate(rig.store, rig.user_dir, {}, pin=pin, required=1, now=lambda: NOW)
    assert verify_cmd(rig, gate=pinned)[0] == ExitCode.OK


def test_verify_a_root_with_no_policy_files_is_unsigned_because_there_is_nothing_signed(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path)
    out = io.StringIO()
    code = run_verify(
        root=PolicyRoot(tmp_path / "none", "store"), settings=SETTINGS, gate=rig.gate(), out=out
    )
    assert code == ExitCode.FAIL_CLOSED
    assert "shipped balanced preset applies, needs no signature" in out.getvalue()
    assert "result: unsigned" in out.getvalue()


def test_verify_an_unreadable_root_is_policy_unavailable(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    with pytest.raises(AgentgovernError) as caught:
        run_verify(
            root=PolicyRoot(tmp_path / "none", "env"), settings=SETTINGS, gate=rig.gate(), out=io.StringIO()
        )
    assert (caught.value.reason, caught.value.code) == ("policy_unavailable", ExitCode.FAIL_CLOSED)


def test_verify_a_trust_file_that_cannot_be_read_is_a_usage_error(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.user_dir / "trust.toml").write_text("[[key]\n", encoding="utf-8")
    with pytest.raises(AgentgovernError) as caught:
        verify_cmd(rig, 1)
    assert caught.value.code == ExitCode.USAGE


# ---- the command line, end to end ----------------------------------------------------------------


def cli_env(rig: Rig, monkeypatch: pytest.MonkeyPatch, required: int = 1) -> list[str]:
    monkeypatch.setenv("AGENTGOVERN_HOME", str(rig.user_dir))
    monkeypatch.setenv("AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS", str(required))
    monkeypatch.setenv("HOME", str(rig.user_dir))
    monkeypatch.chdir(rig.user_dir)
    return ["--policy", str(rig.root), "--home", str(rig.store)]


def test_the_command_line_signs_and_verifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(tmp_path, "ana")
    flags = cli_env(rig, monkeypatch)
    assert cli.main(["policy", "verify", *flags]) == ExitCode.FAIL_CLOSED  # unsigned
    assert cli.main(["policy", "sign", *flags, "--key", rig.signers["ana"].key_id]) == ExitCode.OK
    capsys.readouterr()
    assert cli.main(["policy", "verify", *flags]) == ExitCode.OK
    assert "result: single-signer" in capsys.readouterr().out
    assert cli.main(["policy", "verify", *flags, "--json"]) == ExitCode.OK
    assert json.loads(capsys.readouterr().out)["result"] == "single-signer"


def test_the_command_line_sign_dry_run_and_new_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(tmp_path)
    flags = cli_env(rig, monkeypatch)
    assert cli.main(["policy", "sign", *flags, "--new-key", "--dry-run"]) == ExitCode.OK
    assert not (rig.root / fmt.SIGNATURE_FILE).exists()
    assert cli.main(["policy", "sign", *flags, "--new-key"]) == ExitCode.OK
    assert (rig.root / fmt.SIGNATURE_FILE).exists()
    assert "[[key]]" in capsys.readouterr().out


def test_the_command_line_reports_a_missing_key_with_exit_four(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(tmp_path)
    flags = cli_env(rig, monkeypatch)
    assert cli.main(["policy", "sign", *flags]) == ExitCode.FAIL_CLOSED
    assert "No policy signing key exists" in capsys.readouterr().err


def test_the_command_line_pin_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = make_rig(tmp_path, "ana")
    flags = cli_env(rig, monkeypatch)
    rig.sign("ana")
    (rig.user_dir / "trust.toml").write_text("", encoding="utf-8")
    assert cli.main(["policy", "verify", *flags]) == ExitCode.INTEGRITY
    pin = tmp_path / "anchor.toml"
    pin.write_text(trust_text([("ana", rig.signers["ana"].key_id)]), encoding="utf-8")
    assert cli.main(["policy", "verify", *flags, "--trust", str(pin)]) == ExitCode.OK


def test_the_commands_resolve_the_policy_root_of_the_store_when_none_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig(tmp_path, "ana")
    cli_env(rig, monkeypatch)
    (rig.store / "policy").symlink_to(rig.root)
    args = argparse.Namespace(policy=None, home=str(rig.store), key=rig.signers["ana"].key_id, new_key=False)
    assert commands.cmd_sign(args) == ExitCode.OK
    assert (rig.root / fmt.SIGNATURE_FILE).exists()
    check = argparse.Namespace(policy=None, home=str(rig.store), trust=None, json=False)
    assert commands.cmd_verify(check) == ExitCode.OK


# ---- the line check and explain print ------------------------------------------------------------


def line(rig: Rig, required: int = 1) -> str:
    return signature_line(PolicyRoot(rig.root, "env"), SETTINGS, rig.gate(required))


def test_the_signature_line_names_a_signed_policy(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    rig.sign("ana")
    rig.sign("bo")
    assert line(rig, 2) == "signature: signed (2 of 2 required: ana, bo)"


def test_the_signature_line_names_a_single_signer_policy(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    assert line(rig) == "signature: single-signer (1 of 1 required: ana)"


def test_the_signature_line_of_an_unsigned_or_under_signed_policy_is_unsigned(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana", "bo")
    assert line(rig).startswith("signature: unsigned (policy_unsigned: ")
    rig.sign("ana")
    assert line(rig, 2).startswith("signature: unsigned (policy_under_signed: ")
    assert line(rig, 2).endswith("the loader refuses this policy)")


def test_the_signature_line_of_a_bad_signature_is_unsigned_with_its_code(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    (rig.root / "rules.cedar").write_text("// x\n", encoding="utf-8")
    assert line(rig).startswith("signature: unsigned (policy_signature_invalid: ")


def test_the_signature_line_is_unchecked_when_it_cannot_be_worked_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig(tmp_path, "ana")
    rig.sign("ana")
    absent = signature_line(PolicyRoot(tmp_path / "none", "store"), SETTINGS, rig.gate())
    assert absent.startswith("signature: unchecked (no policy files")
    broken = signature_line(PolicyRoot(tmp_path / "none", "env"), SETTINGS, rig.gate())
    assert broken == "signature: unchecked (the policy root could not be read)"
    (rig.user_dir / "trust.toml").write_text("[[key]\n", encoding="utf-8")
    assert line(rig).startswith("signature: unchecked (The trust file")

    def boom(root: object, settings: object) -> object:
        raise OSError("gone")

    monkeypatch.setattr(commands, "read_root", boom)
    assert line(rig) == "signature: unchecked (OSError)"


# ---- check prints the state and does not gate on it ----------------------------------------------


def test_run_check_adds_the_signature_note_only_when_given_one(tmp_path: Path) -> None:
    from agentgovern.decide.policy.check import run_check  # noqa: PLC0415

    rig = make_rig(tmp_path)
    root = PolicyRoot(rig.root, "env")
    plain = run_check(root, SETTINGS, cwd=tmp_path)
    noted = run_check(root, SETTINGS, cwd=tmp_path, signature="signature: unchecked (test)")
    assert not [i for i in plain.items if i.message.startswith("signature:")]
    assert [i.message for i in noted.items if i.message.startswith("signature:")] == [
        "signature: unchecked (test)"
    ]
    assert noted.items[-1].level == "note"
    assert noted.exit_code == plain.exit_code


def test_check_prints_the_signature_line_and_still_exits_zero_for_an_unsigned_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(tmp_path, "ana")
    flags = cli_env(rig, monkeypatch)
    assert cli.main(["check", *flags]) == ExitCode.OK
    assert "note: signature: unsigned (policy_unsigned: " in capsys.readouterr().out
    rig.sign("ana")
    assert cli.main(["check", *flags]) == ExitCode.OK
    assert "note: signature: single-signer (1 of 1 required: ana)" in capsys.readouterr().out


def test_check_json_carries_the_signature_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(tmp_path, "ana")
    flags = cli_env(rig, monkeypatch)
    rig.sign("ana")
    assert cli.main(["check", *flags, "--json"]) == ExitCode.OK
    items = json.loads(capsys.readouterr().out)["items"]
    assert [i["message"] for i in items if i["message"].startswith("signature:")] == [
        "signature: single-signer (1 of 1 required: ana)"
    ]


# ---- code review 4.CR (#299): what a hostile policy root can make the commands print or leave ---------


def test_a_signature_file_cannot_write_control_characters_to_the_terminal(tmp_path: Path) -> None:
    """M4-CR-SIG-2: key_id and alg come from a file a cloned repo ships; ESC must not reach the screen."""
    rig = make_rig(tmp_path, "ana")
    (rig.root / fmt.SIGNATURE_FILE).write_text(
        'format = "agentgovern.policy-sig.v1"\ncontent = "sha256:x"\n\n[[signature]]\n'
        'key_id = "\\u001b[2Jevil"\nalg = "ed25519\\u001b[1A\\u009b"\nsigned_at = "x"\nsig = "y"\n',
        encoding="utf-8",
    )
    code, text = verify_cmd(rig, 1)
    assert code != ExitCode.OK
    assert "evil" in text
    assert not [c for c in text if c != "\n" and (ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F)]
    shown = line(rig, 1)
    assert not [c for c in shown if ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F]


def test_a_signed_store_whose_policy_files_are_gone_is_not_reported_as_using_the_preset(
    tmp_path: Path,
) -> None:
    """M4-CR-SIG-3: the loader denies every call there; verify and check must not say the preset applies."""
    rig = make_rig(tmp_path)
    gate = SignatureGate(rig.store, rig.user_dir, {}, required=1, now=lambda: NOW, ever_signed=lambda: True)
    out = io.StringIO()
    code = run_verify(root=PolicyRoot(tmp_path / "none", "store"), settings=SETTINGS, gate=gate, out=out)
    assert code == ExitCode.FAIL_CLOSED
    assert "held signed policy" in out.getvalue()
    assert "needs no signature" not in out.getvalue()
    shown = signature_line(PolicyRoot(tmp_path / "none", "store"), SETTINGS, gate)
    assert shown.startswith("signature: unsigned (")
    assert "held signed policy" in shown


def test_a_signed_store_whose_ledger_cannot_be_read_is_reported_as_denying(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)

    def broken() -> bool:
        raise AgentgovernError("store_unreadable", what="x", now="y", next_step="z")

    gate = SignatureGate(rig.store, rig.user_dir, {}, required=1, now=lambda: NOW, ever_signed=broken)
    out = io.StringIO()
    code = run_verify(root=PolicyRoot(tmp_path / "none", "store"), settings=SETTINGS, gate=gate, out=out)
    assert code == ExitCode.FAIL_CLOSED
    assert "cannot be read" in out.getvalue()


def test_new_key_makes_no_key_when_the_existing_signature_file_cannot_be_extended(tmp_path: Path) -> None:
    """M4-CR-SIG-4: the command said nothing was signed and left a key behind."""
    rig = make_rig(tmp_path)
    (rig.root / fmt.SIGNATURE_FILE).write_text("not toml [[", encoding="utf-8")
    with pytest.raises(AgentgovernError):
        sign_cmd(rig, new_key=True)
    assert list_keys(rig.store, "policy") == []
