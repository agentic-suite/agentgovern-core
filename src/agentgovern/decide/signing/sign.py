"""Writing a signature (§5.6). Ticket 4.11, DE-85.

``plan_signature`` decides what ``policy.sig.toml`` should hold after one reviewer signs, and
``write_signature`` puts it on disk. Both are separate from the command so a test can sign without a store
resolver.

* The signer replaces **its own** earlier entry (same ``key_id``).
* Entries whose ``content`` no longer matches the files (stale: signed before the files changed) are dropped
  and reported. A reviewer's entry that is current is never dropped.
* A file that cannot be read is refused, never overwritten: it may hold a reviewer's only signature.

Nothing here prints or stores key material: a signer only signs.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing.format import Entry, SignatureError, SignatureFile
from agentgovern.record.sign.signer import Signer, sign_subject


@dataclass(frozen=True)
class Plan:
    """The signature file after a signing: its text, what it covers and what happened to the old entries."""

    text: str
    content: str
    key_id: str
    #: Other reviewers' current entries that stay.
    kept: tuple[str, ...]
    #: Entries removed because they signed other bytes than the files hold now.
    dropped: tuple[str, ...]
    #: True when this signer already had a current entry, now replaced.
    replaced: bool


def check_extendable(existing: bytes | None) -> None:
    """Raise ``SignatureError`` (``policy_invalid``) when ``existing`` is a file this version cannot extend,
    so a caller can refuse before it makes a key (M4-CR-SIG-4)."""
    if existing is None:
        return
    try:
        found = fmt.parse(existing)
    except SignatureError as exc:
        raise _unreadable(exc.message) from None
    if found.format != fmt.FORMAT:
        raise _unreadable(f"it has the format {found.format}, not {fmt.FORMAT}")


def plan_signature(existing: bytes | None, digests: Mapping[str, str], signer: Signer, at: datetime) -> Plan:
    """The file after ``signer`` signs files with ``digests``. ``existing`` is the file now (``None`` if
    none). Raises ``SignatureError`` (``policy_invalid``) when ``existing`` is not a file this version
    can read, because replacing it could drop a reviewer's only signature."""
    content = fmt.content_digest(fmt.KIND_POLICY, digests)
    old: tuple[Entry, ...] = ()
    if existing is not None:
        try:
            found = fmt.parse(existing)
        except SignatureError as exc:
            raise _unreadable(exc.message) from None
        if found.format != fmt.FORMAT:
            raise _unreadable(f"it has the format {found.format}, not {fmt.FORMAT}")
        old = found.entries if found.content == content else ()
        dropped = () if found.content == content else tuple(e.key_id for e in found.entries)
    else:
        dropped = ()
    entry = Entry(signer.key_id, fmt.ALG, fmt.timestamp(at), "")
    subject = fmt.subject(fmt.KIND_POLICY, content, entry)
    entry = Entry(entry.key_id, entry.alg, entry.signed_at, sign_subject(signer, fmt.PURPOSE, subject))
    replaced = any(e.key_id == signer.key_id for e in old)
    entries = [entry if e.key_id == signer.key_id else e for e in old]
    if not replaced:
        entries.append(entry)
    text = fmt.render(SignatureFile(fmt.FORMAT, content, tuple(entries)))
    kept = tuple(e.key_id for e in old if e.key_id != signer.key_id)
    return Plan(text, content, signer.key_id, kept, dropped, replaced)


def _unreadable(why: str) -> SignatureError:
    return SignatureError(
        "policy_invalid",
        f"the existing {fmt.SIGNATURE_FILE} cannot be extended ({why}); it was left as it is",
    )


def read_existing(root: Path) -> bytes | None:
    """The signature file of ``root`` as bytes, ``None`` when there is none. A link or a folder in its place
    is refused (``policy_invalid``): it is not followed and not replaced."""
    path = root / fmt.SIGNATURE_FILE
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _unreadable(type(exc).__name__) from None
    if not stat.S_ISREG(info.st_mode):
        raise _unreadable("it is not a regular file")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise _unreadable(type(exc).__name__) from None


def write_signature(root: Path, text: str) -> Path:
    """Write ``policy.sig.toml`` into ``root`` by a rename, so a reader sees the old file or the new one."""
    target = root / fmt.SIGNATURE_FILE
    temp = root / f".{fmt.SIGNATURE_FILE}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    fd = os.open(temp, flags, 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return target
