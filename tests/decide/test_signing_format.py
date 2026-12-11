"""4.11 The signature file model and the content digest (design/decision-controls.md §5.2)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agentgovern.canonical import bytes_digest, digest
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing.format import Entry, SignatureError, SignatureFile

pytestmark = pytest.mark.req("DE-85")

CONTENT = "sha256:" + "a" * 64
ENTRY = Entry("k1", "ed25519", "2026-12-10T09:00:00.000000Z", "c2ln")


def test_the_content_digest_covers_kind_and_files_sorted_by_path() -> None:
    a, b = bytes_digest(b"a"), bytes_digest(b"b")
    assert fmt.content_digest("policy", {"b.cedar": b, "a.cedar": a}) == digest(
        {"kind": "policy", "files": [["a.cedar", a], ["b.cedar", b]]}
    )


def test_the_content_digest_does_not_depend_on_order_but_on_every_byte_and_the_kind() -> None:
    one = fmt.file_digests({"policy.toml": b"x", "r.cedar": b"y"})
    two = fmt.file_digests({"r.cedar": b"y", "policy.toml": b"x"})
    assert fmt.content_digest("policy", one) == fmt.content_digest("policy", two)
    assert fmt.content_digest("policy", one) != fmt.content_digest("roster", one)
    changed = fmt.file_digests({"policy.toml": b"x", "r.cedar": b"z"})
    assert fmt.content_digest("policy", one) != fmt.content_digest("policy", changed)
    renamed = fmt.file_digests({"policy.toml": b"x", "s.cedar": b"y"})
    assert fmt.content_digest("policy", one) != fmt.content_digest("policy", renamed)


def test_the_subject_carries_everything_that_says_who_signed_what_and_when() -> None:
    assert fmt.subject("policy", CONTENT, ENTRY) == {
        "format": "agentgovern.policy-sig.v1",
        "kind": "policy",
        "content": CONTENT,
        "key_id": "k1",
        "alg": "ed25519",
        "signed_at": "2026-12-10T09:00:00.000000Z",
    }


def test_the_purpose_alg_and_names_are_the_ones_the_design_gives() -> None:
    assert (fmt.SIGNATURE_FILE, fmt.PURPOSE, fmt.ALG) == ("policy.sig.toml", "policy", "ed25519")
    assert fmt.timestamp(datetime(2026, 12, 10, 9, 0, tzinfo=UTC)) == "2026-12-10T09:00:00.000000Z"


def test_render_then_parse_gives_the_same_file() -> None:
    found = SignatureFile(
        fmt.FORMAT, CONTENT, (ENTRY, Entry("k2", "ed25519", "2026-12-10T10:00:00.000000Z", "ZZ"))
    )
    assert fmt.parse(fmt.render(found).encode()) == found


def test_a_file_with_no_signature_table_parses_to_no_entries() -> None:
    text = f'format = "{fmt.FORMAT}"\ncontent = "{CONTENT}"\n'
    assert fmt.parse(text.encode()).entries == ()


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ('format = "x"\ncontent = "y"\nextra = 1\n', "unknown key extra"),
        ('content = "y"\n', "no text value for format"),
        ('format = "x"\n', "no text value for content"),
        ('format = 1\ncontent = "y"\n', "no text value for format"),
        ('format = "x"\ncontent = "y"\nsignature = "no"\n', "list of [[signature]]"),
        ('format = "x"\ncontent = "y"\nsignature = [1]\n', "signature #1 is not a table"),
        (
            'format = "x"\ncontent = "y"\n[[signature]]\nkey_id = "k"\nalg = "a"\n'
            'signed_at = "t"\nsig = "s"\nz = 1\n',
            "unknown key z",
        ),
        ('format = "x"\ncontent = "y"\n[[signature]]\nkey_id = "k"\nalg = "a"\nsigned_at = "t"\n', "sig"),
        ("not = = toml", "not valid TOML"),
    ],
)
def test_a_file_that_is_not_well_formed_is_unsigned_and_invalid(text: str, why: str) -> None:
    with pytest.raises(SignatureError) as caught:
        fmt.parse(text.encode())
    assert caught.value.codes == ("policy_unsigned", "policy_invalid")
    assert why in caught.value.message


def test_a_file_that_is_not_utf8_is_unsigned_and_invalid() -> None:
    with pytest.raises(SignatureError) as caught:
        fmt.parse(b"\xff\xfe")
    assert caught.value.codes == ("policy_unsigned", "policy_invalid")
    assert "not UTF-8" in caught.value.message


def test_a_file_nested_too_deeply_is_unsigned_and_invalid() -> None:
    with pytest.raises(SignatureError) as caught:
        fmt.parse(("a = " + "[" * 100_000 + "]" * 100_000).encode())
    assert caught.value.codes == ("policy_unsigned", "policy_invalid")


def test_an_unquoted_date_is_not_a_text_value() -> None:
    text = (
        f'format = "{fmt.FORMAT}"\ncontent = "{CONTENT}"\n[[signature]]\nkey_id = "k"\nalg = "ed25519"\n'
        'signed_at = 2026-12-10T09:00:00Z\nsig = "s"\n'
    )
    with pytest.raises(SignatureError):
        fmt.parse(text.encode())


def test_a_key_id_is_safe_only_as_the_one_identifier_rule_says() -> None:
    assert fmt.safe_key_id("ab12-_") is True
    assert fmt.safe_key_id("../x") is False
    assert fmt.safe_key_id("") is False


def test_a_signature_error_lists_its_codes_and_keeps_the_count() -> None:
    err = SignatureError("policy_under_signed", "m", also=("policy_invalid",), required_signers=2)
    assert (err.codes, err.required_signers, err.file) == (
        ("policy_under_signed", "policy_invalid"),
        2,
        "policy.sig.toml",
    )
