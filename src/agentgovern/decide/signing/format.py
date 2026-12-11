"""The signature file model and the content digest (§5.2). Ticket 4.11, DE-85, G40.

The signature lives beside the policy, in ``<policy root>/policy.sig.toml``::

    format  = "agentgovern.policy-sig.v1"
    content = "sha256:<hex>"

    [[signature]]
    key_id    = "<key id>"
    alg       = "ed25519"
    signed_at = "2026-12-10T09:00:00.000000Z"
    sig       = "<unpadded base64url>"

``content`` is the digest of the canonical form of ``{"kind": kind, "files": [[relpath, sha256], ...]}``
over the policy-named files, sorted by relative path. It does not cover the shipped gate or the schema, so a
signature survives an agentgovern upgrade. Each signature signs ``{format, kind, content, key_id, alg,
signed_at}`` under the domain ``agentgovern.sign.policy.v1``; ``signed_at`` sits inside the signed subject, so
it cannot be changed afterwards. The file is read strictly: an unknown key is an error.

Nothing here reads a key or a policy file. The file is not part of the policy hash and is not an "extra" of
the policy root (the loader knows its name).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from agentgovern.canonical import bytes_digest, digest
from agentgovern.config import parse_toml
from agentgovern.layout import is_safe_identifier

#: The signature file's name in a policy root.
SIGNATURE_FILE: Final = "policy.sig.toml"
FORMAT: Final = "agentgovern.policy-sig.v1"
#: What the signed files are. A later loader (rosters, stop and trigger config) signs another kind.
KIND_POLICY: Final = "policy"
#: The key purpose every policy signature is made and judged under (decision C8).
PURPOSE: Final = "policy"
ALG: Final = "ed25519"
TS_FORMAT: Final = "%Y-%m-%dT%H:%M:%S.%fZ"

#: C0 and C1 controls, DEL, and the line and bidirectional-text separators: nothing a terminal acts on.
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")

_TOP = frozenset({"format", "content", "signature"})
_ENTRY = frozenset({"key_id", "alg", "signed_at", "sig"})


def shown(text: str) -> str:
    """``text`` with every control character written as ``\\xNN`` (or ``\\uNNNN``): a signature file comes
    from a repo and its key ids, algorithm names and keys are printed by ``policy verify`` and ``check``, so
    none may move the cursor, clear the screen or end a line (M4-CR-SIG-2)."""
    return _CONTROL.sub(
        lambda m: f"\\x{ord(m.group()):02x}" if ord(m.group()) < 0x100 else f"\\u{ord(m.group()):04x}", text
    )


class SignatureError(Exception):
    """A policy is refused for a signature reason (§5.3). ``code`` is a registered reason code.

    ``also`` lists further codes the same fault carries (a file that cannot be parsed is both
    ``policy_unsigned`` and ``policy_invalid``). ``required_signers`` is set when it is known.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        also: Sequence[str] = (),
        file: str | None = SIGNATURE_FILE,
        required_signers: int | None = None,
    ) -> None:
        message = shown(message)  # it may quote the file: it is printed and recorded
        super().__init__(message)
        self.code = code
        self.message = message
        self.also = tuple(also)
        self.file = file
        self.required_signers = required_signers

    @property
    def codes(self) -> tuple[str, ...]:
        return (self.code, *self.also)


@dataclass(frozen=True)
class Entry:
    """One ``[[signature]]`` table."""

    key_id: str
    alg: str
    signed_at: str
    sig: str


@dataclass(frozen=True)
class SignatureFile:
    """A parsed ``policy.sig.toml``: the format name, the digest it covers and the signatures."""

    format: str
    content: str
    entries: tuple[Entry, ...]


def file_digests(files: Mapping[str, bytes]) -> dict[str, str]:
    """``relative path -> sha256 of its bytes``, the form the loader's ``FileDigest`` holds."""
    return {name: bytes_digest(data) for name, data in files.items()}


def content_digest(kind: str, digests: Mapping[str, str]) -> str:
    """The ``content`` a signature covers: the files' digests, sorted by relative path (§5.2)."""
    listed = [[name, digests[name]] for name in sorted(digests)]
    return digest({"kind": kind, "files": listed})


def subject(kind: str, content: str, entry: Entry, *, format_: str = FORMAT) -> dict[str, str]:
    """What one signature signs: everything that says who signed what, when, and with which key."""
    return {
        "format": format_,
        "kind": kind,
        "content": content,
        "key_id": entry.key_id,
        "alg": entry.alg,
        "signed_at": entry.signed_at,
    }


def timestamp(at: datetime) -> str:
    return at.strftime(TS_FORMAT)


def _unreadable(why: str) -> SignatureError:
    return SignatureError(
        "policy_unsigned",
        f"{SIGNATURE_FILE} cannot be read as a signature file ({why}), so the policy counts as unsigned",
        also=("policy_invalid",),
    )


def _text(table: Mapping[str, Any], name: str, where: str) -> str:
    value = table.get(name)
    if not isinstance(value, str) or not value:
        raise _unreadable(f"{where} has no text value for {name}")
    return value


def parse(data: bytes) -> SignatureFile:
    """The signature file in ``data``. Raises ``SignatureError`` (``policy_unsigned`` with
    ``policy_invalid``) for anything that is not a well formed file. Whether the signatures are right is
    not decided here."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _unreadable("it is not UTF-8 text") from None
    try:
        table = parse_toml(text)
    except ValueError as exc:  # tomllib.TOMLDecodeError
        raise _unreadable(f"it is not valid TOML: {exc}") from None
    except RecursionError:
        raise _unreadable("it is nested too deeply") from None
    unknown = sorted(set(table) - _TOP)
    if unknown:
        raise _unreadable(f"it has the unknown key {unknown[0]}")
    format_ = _text(table, "format", "the file")
    content = _text(table, "content", "the file")
    listed = table.get("signature", [])
    if not isinstance(listed, list):
        raise _unreadable("signature must be a list of [[signature]] tables")
    entries: list[Entry] = []
    for number, item in enumerate(listed, start=1):
        where = f"signature #{number}"
        if not isinstance(item, dict):
            raise _unreadable(f"{where} is not a table")
        extra = sorted(set(item) - _ENTRY)
        if extra:
            raise _unreadable(f"{where} has the unknown key {extra[0]}")
        entries.append(
            Entry(
                key_id=_text(item, "key_id", where),
                alg=_text(item, "alg", where),
                signed_at=_text(item, "signed_at", where),
                sig=_text(item, "sig", where),
            )
        )
    return SignatureFile(format_, content, tuple(entries))


def _quoted(value: str) -> str:
    """A TOML basic string. The values written here are ASCII digests, ids, stamps and base64url."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render(found: SignatureFile) -> str:
    """The file's text, as ``parse`` reads it back. Entries keep their order."""
    lines = [f"format  = {_quoted(found.format)}", f"content = {_quoted(found.content)}"]
    for e in found.entries:
        lines += [
            "",
            "[[signature]]",
            f"key_id    = {_quoted(e.key_id)}",
            f"alg       = {_quoted(e.alg)}",
            f"signed_at = {_quoted(e.signed_at)}",
            f"sig       = {_quoted(e.sig)}",
        ]
    return "\n".join(lines) + "\n"


def safe_key_id(key_id: str) -> bool:
    """A key id that may be turned into a path: the one identifier rule."""
    return is_safe_identifier(key_id)
