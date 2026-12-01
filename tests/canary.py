"""Canary corpus: fake secrets of every class, each carrying a unique marker.

Every M0 output path (errors, logs, config display, doctor, redact) is tested against this
corpus: no marker may ever appear in output (RE-40, design/base.md §10).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Canary:
    cls: str
    marker: str
    text: str


def _c(cls: str, marker: str, template: str) -> Canary:
    return Canary(cls, marker, template.format(m=marker))


CANARIES: tuple[Canary, ...] = (
    _c("aws-access-key", "CANARY0000000001", "key AKIA{m} in use"),
    _c("aws-secret-key", "CANARYawsSecret2", "aws_secret_access_key = {m}abcdefghijklmnopqrstuvwx"),
    _c("github-token", "CANARYgh3", "token ghp_{m}abcdefghijklmnopqrstuvwxyz0123"),
    _c("github-token", "CANARYpat4", "github_pat_11{m}abcdefghijklmnopqrstuv"),
    _c("anthropic-key", "CANARYant5", "sk-ant-api03-{m}abcdefghijklmnopqrstu"),
    _c("openai-key", "CANARYoai6", "OPENAI sk-proj-{m}abcdefghijklmnopqrstu"),
    _c("slack-token", "CANARYslk7", "xoxb-1234567890-{m}abcdef"),
    _c("stripe-key", "CANARYstr8", "sk_live_{m}abcdefghijklmn"),
    _c("google-api-key", "CANARYgoog9abcdefghijklmnopqrstuv", "AIzaSy{m}"),
    _c("bearer-token", "CANARYbear10", "Authorization: Bearer {m}.abc.def"),
    _c("jwt", "CANARYjwt11", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ{m}In0.c2lnbmF0dXJlX2hlcmU"),
    _c(
        "private-key",
        "CANARYpem12",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE{m}AAAA\n-----END RSA PRIVATE KEY-----",
    ),
    _c("connection-string", "CANARYpw13", "postgres://admin:{m}@db.internal:5432/app"),
    _c("azure-storage-key", "CANARYaz14", "AccountKey={m}abcdefghijklmnopqrstuvwxyz0123456789+/==;"),
    _c("credential", "CANARYpwd15", "password={m}"),
    _c("email", "canary16", "mail {m}@example.com now"),
    _c("phone", "555-0199", "call +1 415 {m}"),
    _c("credit-card", "4111 1111 1111 1111", "card {m} exp"),
    _c("iban", "GB82WEST12345698765432", "iban {m}"),
    # M0-CR-03 / M0-CR-14: shapes that real tool arguments and shell strings take.
    _c("credential", "CANARYjsn17", '{{"password":"{m}"}}'),
    _c("credential", "CANARYjsn18", '{{"api_key": "{m} with spaces"}}'),
    _c("credential", "CANARYshp19", "password='{m} with spaces'"),
    _c("credential", "CANARYflg20", "deploy --password {m} --verbose"),
    _c("credential", "CANARYcrl21", "curl -u bob:{m} https://example.org"),
    _c("credential", "CANARYbas22", "Authorization: Basic {m}Zm9vOmJhcg=="),
    _c("credential", "CANARYcml23", "dbPassword={m}"),
    _c("credential", "CANARYcml24", "X-Api-Key: {m}"),
    _c("credential", "CANARYcml25", "clientSecret: {m}"),
    _c("connection-string", "CANARYat26", "postgres://u:p@{m}/w0rd@host/db"),
    _c("connection-string", "CANARYsl27", "postgres://u:pa/{m}@host/db"),
)


def assert_no_canary(text: str) -> None:
    """Fail if any canary marker appears in ``text``."""
    leaked = [c.marker for c in CANARIES if c.marker in text]
    assert not leaked, f"canary leaked: {leaked}"
