"""0.10 Redactor core (RE-40)."""

from __future__ import annotations

import io
import json
import time

import pytest

from agentgovern import redact
from agentgovern.cli import main
from agentgovern.redact import DEFAULT, Receipt, Redactor, Rule
from tests.canary import CANARIES, Canary, assert_no_canary

pytestmark = pytest.mark.req("RE-40")


@pytest.mark.parametrize("canary", CANARIES, ids=lambda c: f"{c.cls}:{c.marker[:12]}")
def test_canary_is_redacted_with_typed_placeholder(canary: Canary) -> None:
    out = DEFAULT.text(canary.text)
    assert canary.marker not in out.value
    assert f":{canary.cls}[redacted" in out.value
    assert any(r.cls == canary.cls for r in out.receipts)


def test_receipts_never_contain_values() -> None:
    for c in CANARIES:
        out = DEFAULT.text(c.text)
        assert_no_canary(repr(out.receipts))
        assert_no_canary(json.dumps([r.as_dict() for r in out.receipts]))


def test_whole_corpus_in_one_field_leaks_nothing() -> None:
    blob = "\n".join(c.text for c in CANARIES)
    assert_no_canary(DEFAULT.text(blob).value)


def test_placeholders_are_typed_secret_or_pii() -> None:
    assert DEFAULT.text("AKIACANARY0000000001").value == "secret:aws-access-key[redacted]"
    assert DEFAULT.text("x@example.com").value == "pii:email[redacted]"


def test_repeat_in_one_field_is_counted() -> None:
    out = DEFAULT.text("AKIAAAAAAAAAAAAAAAAA and AKIABBBBBBBBBBBBBBBB")
    assert out.value == "secret:aws-access-key[redacted x2] and secret:aws-access-key[redacted x2]"
    assert out.receipts == (Receipt("$", "aws-access-key", 2, "aws-access-key"),)


def test_only_the_secret_part_is_replaced() -> None:
    out = DEFAULT.text("postgres://admin:hunter2pass@db:5432/app")
    assert out.value == "postgres://admin:secret:connection-string[redacted]@db:5432/app"
    out = DEFAULT.text("Authorization: Bearer abc.def.ghi")
    assert out.value == "Authorization: Bearer secret:bearer-token[redacted]"


def test_placeholders_are_not_redacted_again() -> None:
    once = DEFAULT.text("password=hunter2hunter2").value
    assert DEFAULT.text(once).value == once


def test_clean_text_is_unchanged() -> None:
    text = "deploy at 2026-11-30 12:00:00, run 1732968000000, ticket #4411, order 12345678"
    out = DEFAULT.text(text)
    assert out.value == text
    assert out.receipts == ()


def test_luhn_and_iban_validators_reject_lookalikes() -> None:
    assert DEFAULT.text("4111 1111 1111 1112").receipts == ()
    assert DEFAULT.text("GB00WEST12345698765432").receipts == ()


def test_structured_values_are_walked_with_paths() -> None:
    out = DEFAULT.value({"args": ["AKIAAAAAAAAAAAAAAAAA", 3], "note": {"to": "a@b.io"}, "n": None})
    assert out.value == {
        "args": ["secret:aws-access-key[redacted]", 3],
        "note": {"to": "pii:email[redacted]"},
        "n": None,
    }
    paths = {(r.field_path, r.cls) for r in out.receipts}
    assert paths == {("$.args[0]", "aws-access-key"), ("$.note.to", "email")}


def test_secret_shaped_keys_are_fully_masked() -> None:
    out = DEFAULT.value({"Password": "plain", "api_key": 12345, "headers": {"Authorization": "x"}})
    assert out.value == {
        "Password": "secret:credential[redacted]",
        "api_key": "secret:credential[redacted]",
        "headers": {"Authorization": "secret:credential[redacted]"},
    }
    assert {r.rule_id for r in out.receipts} == {"secret-key-name"}


def test_nested_value_under_secret_key_is_masked_leaf_by_leaf() -> None:
    out = DEFAULT.value({"credentials": {"user": "u", "list": ["a", "b"]}})
    assert out.value == {
        "credentials": {
            "user": "secret:credential[redacted]",
            "list": ["secret:credential[redacted]", "secret:credential[redacted]"],
        }
    }


def test_tuple_input_comes_back_as_list() -> None:
    assert DEFAULT.value(("x@y.io",)).value == ["pii:email[redacted]"]


def test_custom_rule_with_group() -> None:
    r = Redactor((Rule("pin", "pin", r"PIN=(\d{4})", kind="secret"),))
    assert r.text("PIN=1234").value == "PIN=secret:pin[redacted]"


def test_rule_kind_must_be_secret_or_pii() -> None:
    with pytest.raises(ValueError, match="kind"):
        Rule("x", "x", "x", kind="other")


def test_redact_text_shortcut() -> None:
    assert redact.redact_text("AKIAAAAAAAAAAAAAAAAA") == "secret:aws-access-key[redacted]"


@pytest.mark.parametrize(
    "evil",
    [
        "a" * 100_000,
        "=" * 100_000,
        "-----BEGIN PRIVATE KEY-----" + "A" * 100_000,
        "1" * 100_000,
        "+1 " + "2 " * 50_000,
        "password=" * 20_000,
        "x://" + "a" * 50_000 + ":" + "b" * 50_000,
        "eyJ" + "a" * 50_000 + ".eyJ" + "b" * 50_000,
        "a://a:" * 20_000,
        "a://a:b@" * 12_000 + "c" * 50_000,
        '{"password":"' * 10_000,
        '"password": "' + "\\" * 50_000,
        "password='" + "a " * 50_000,
        "--password " * 10_000,
        "--" * 50_000 + "-" * 50_000,
        "-u " + "a" * 50_000 + ":" + "b" * 50_000,
        "-u a:" * 20_000,
        "authorization: basic " + "A" * 100_000,
        "token" * 20_000,
        "Authorization: " * 10_000,
    ],
    ids=range(20),
)
def test_rules_stay_linear_on_adversarial_input(evil: str) -> None:
    start = time.perf_counter()
    DEFAULT.text(evil)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ('{"password":"hunter2hunter2"}', "hunter2hunter2"),
        ('{"password": "hunter2hunter2"}', "hunter2hunter2"),
        ("{'token': 'abc def ghi'}", "abc def ghi"),
        ("--password hunter2hunter2", "hunter2hunter2"),
        ("--db-password=hunter2", "hunter2"),
        ('--token "two words"', "two words"),
        ("curl -u bob:hunter2 https://x.io", "hunter2"),
        ("curl --user bob:hunter2 https://x.io", "hunter2"),
        ("Authorization: Basic Ym9iOmh1bnRlcjI=", "Ym9iOmh1bnRlcjI="),
        ("password=abc", "abc"),
        ("pwd: x1", "x1"),
        ("postgres://u:p@ss/w0rd@host/db", "p@ss/w0rd"),
        ("postgres://u:pa/ss@host/db", "pa/ss"),
        ("dbPassword=s3cr3t", "s3cr3t"),
        ("authToken: s3cr3t", "s3cr3t"),
        ("apiKey=s3cr3t", "s3cr3t"),
        ("clientSecret=s3cr3t", "s3cr3t"),
        ("X-Api-Key: s3cr3t", "s3cr3t"),
    ],
)
def test_credential_shapes_are_redacted(text: str, secret: str) -> None:
    out = DEFAULT.text(text).value
    assert secret not in out
    assert ":credential[redacted" in out or ":connection-string[redacted" in out


def test_credential_redaction_keeps_the_surrounding_shape() -> None:
    assert DEFAULT.text('{"password":"hunter2hunter2"}').value == '{"password":"secret:credential[redacted]"}'
    assert DEFAULT.text("curl -u bob:hunter2 x").value == "curl -u bob:secret:credential[redacted] x"
    assert DEFAULT.text("postgres://u:p@ss/w0rd@host/db").value == (
        "postgres://u:secret:connection-string[redacted]@host/db"
    )


@pytest.mark.parametrize(
    "text",
    [
        "password reset requested",
        "token count: 42",
        "max_tokens=4096",
        "tokenizer=bpe",
        "the secretary: Jo",
        "curl -u",
        "see https://example.org/a@b",
        "--tokens 5",
        "--password",
    ],
)
def test_ordinary_text_stays_unredacted(text: str) -> None:
    assert DEFAULT.text(text).value == text


def test_camel_case_mapping_keys_are_masked() -> None:
    keys = [
        "dbPassword",
        "userPassword",
        "authToken",
        "sessionToken",
        "apiKey",
        "apiSecret",
        "clientSecret",
        "X-Api-Key",
        "secretKey",
        "privateKey",
    ]
    out = DEFAULT.value(dict.fromkeys(keys, "plain")).value
    assert set(out.values()) == {"secret:credential[redacted]"}
    ok = DEFAULT.value({"max_tokens": 4096, "tokenCount": 3, "name": "n"}).value
    assert ok == {"max_tokens": 4096, "tokenCount": 3, "name": "n"}


def test_new_shapes_are_idempotent() -> None:
    for c in CANARIES:
        once = DEFAULT.text(c.text).value
        assert DEFAULT.text(once).value == once


# --- CLI ----------------------------------------------------------------------------------


def _run(monkeypatch: pytest.MonkeyPatch, stdin: str, *args: str) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    return main(["redact", *args])


def test_cli_filters_stdin(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(monkeypatch, "key AKIAAAAAAAAAAAAAAAAA\n") == 0
    assert capsys.readouterr().out == "key secret:aws-access-key[redacted]\n"


def test_cli_preview_lists_receipts_not_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = "\n".join(c.text for c in CANARIES)
    assert _run(monkeypatch, corpus, "--preview") == 0
    out = capsys.readouterr().out
    assert_no_canary(out)
    assert "aws-access-key" in out


def test_cli_json(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(monkeypatch, "a@b.io", "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "agentgovern.redact.v1"
    assert doc["text"] == "pii:email[redacted]"
    assert doc["receipts"] == [{"field_path": "$", "class": "email", "count": 1, "rule_id": "email"}]


def test_cli_rejects_unknown_flag_on_built_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "x", "--bogus")
    assert exc.value.code == 2
    assert "unrecognized arguments: --bogus" in capsys.readouterr().err


@pytest.mark.parametrize(
    "value",
    [
        {"token": "hunter2-opaque"},
        {"source": "rule", "by": "hunter2-opaque"},
        {"source": "human-once", "request_id": "hunter2 opaque secret!"},
        {"source": "human-remembered", "grant_id": "x" * 200},
        {"source": "rule", "taxonomy": "hunter2-opaque"},
    ],
)
def test_an_authorization_object_that_is_not_the_taxonomy_is_masked(value: dict[str, object]) -> None:
    out = DEFAULT.value({"authorization": value}).value
    assert "hunter2" not in json.dumps(out)
    assert out == {"authorization": dict.fromkeys(value, "secret:credential[redacted]")}


def test_an_authorization_object_nested_in_arguments_or_headers_is_masked() -> None:
    shaped = {"source": "human-once", "request_id": "opaque-credential-1"}
    out = DEFAULT.value({"action": {"arguments": {"headers": {"authorization": shaped}}}}).value
    assert "opaque-credential-1" not in json.dumps(out)
    assert DEFAULT.value({"authorization": shaped}).value == {"authorization": shaped}  # the record's own


def test_the_records_own_authorization_object_is_kept() -> None:
    own = {"source": "denied", "by": "policy", "taxonomy": 1}
    assert DEFAULT.value({"authorization": own, "x": 1}).value == {"authorization": own, "x": 1}


def test_cli_preview_with_nothing_found(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(monkeypatch, "hello", "--preview") == 0
    assert "nothing to redact" in capsys.readouterr().out
