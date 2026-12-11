"""``verify_signed()`` and the load-time check (§5.3). Ticket 4.11, DE-85, G40, D-74.

Verification runs before any policy file is parsed (PRD 06 section 6a): the loader reads the bytes once,
hands them to :meth:`SignatureGate.check`, and parses them only if that returns. The steps, in order:

1. compute ``content`` from the bytes;
2. read and parse ``policy.sig.toml`` (missing or unreadable: ``policy_unsigned``);
3. ``format`` must be ours (``policy_invalid``), ``content`` must match (``policy_signature_invalid``);
4. for each signature: ``alg`` is ``ed25519``, ``key_id`` is a safe identifier, a repeated ``key_id``
   counts once, the public key resolves (``signing_key_missing``) and is the key named
   (``policy_signature_invalid``);
5. the signature verifies under the ``policy`` purpose (``policy_signature_invalid``);
6. the key is trusted for ``policy`` **at load time** by a trust entry of the user overlay or a pin
   (``trust_untrusted_key``; decisions C9, C10);
7. the trust entries' ``signer`` names are counted; fewer than ``required_signers`` is
   ``policy_under_signed``.

The first failure's code is the one reported: a later signature that would have passed does not rescue an
earlier bad one. The label is ``signed`` when ``required_signers`` is 2 or more and ``single-signer`` when it
is 1 (decision C11). A single signer on the agent's own account is a record of who signed, not a barrier.

:func:`inspect` walks every step without stopping so ``policy verify`` can print one line per signature;
:func:`verify_signed` is :func:`inspect` that raises the first failure.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from agentgovern.clock import SystemClock
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing.format import SignatureError
from agentgovern.errors import AgentgovernError
from agentgovern.record.sign.keys import key_id_of
from agentgovern.record.sign.signer import verify_signature
from agentgovern.record.sign.trust import TrustStore, parse_time, resolve_public_key, user_trust_dir

Label = Literal["signed", "single-signer"]
State = Literal["signed", "single-signer", "under-signed", "unsigned", "invalid"]
#: The reviewer count a refusal reports when the configured number could not be read.
DEFAULT_REQUIRED: Final = 2


@dataclass(frozen=True)
class SignerInfo:
    """One accepted reviewer: the trust entry's ``signer`` name and the key that signed."""

    signer: str
    key_id: str


@dataclass(frozen=True)
class Verified:
    """A signature check that passed: what was covered, the label and who signed."""

    kind: str
    content: str
    label: Label
    required_signers: int
    signers: tuple[SignerInfo, ...]


@dataclass(frozen=True)
class Line:
    """One signature as ``policy verify`` prints it. ``status`` is ``valid``, ``duplicate`` or the reason
    code the signature failed with."""

    key_id: str
    signer: str | None
    status: str
    detail: str = ""


@dataclass(frozen=True)
class Inspection:
    """Every step of §5.3, run without stopping. ``failure`` is the first one that failed."""

    kind: str
    content: str
    required_signers: int
    lines: tuple[Line, ...]
    failure: SignatureError | None
    verified: Verified | None

    @property
    def state(self) -> State:
        if self.verified is not None:
            return self.verified.label
        code = self.failure.code if self.failure is not None else "policy_invalid"
        if code == "policy_unsigned":
            return "unsigned"
        return "under-signed" if code == "policy_under_signed" else "invalid"


def label_for(required_signers: int) -> Label:
    return "signed" if required_signers >= 2 else "single-signer"


@dataclass(frozen=True)
class _Judge:
    """What every signature of one file is judged against."""

    kind: str
    content: str
    format_: str
    store: Path
    trust: TrustStore
    at: datetime


def _judge(entry: fmt.Entry, j: _Judge) -> SignerInfo:
    """The checks of §5.3 steps 5 to 7 for one signature that is not a repeat, or ``SignatureError``."""
    if entry.alg != fmt.ALG:
        raise SignatureError(
            "policy_invalid", f"the signature by {entry.key_id} has alg {entry.alg}, not {fmt.ALG}"
        )
    if not fmt.safe_key_id(entry.key_id):
        raise SignatureError("policy_invalid", "a signature names a key id that is not a safe identifier")
    public = resolve_public_key(j.store, entry.key_id)
    if public is None:
        raise SignatureError("signing_key_missing", f"the public key {entry.key_id} that signed is not found")
    if key_id_of(public) != entry.key_id:
        raise SignatureError("policy_signature_invalid", f"the key found for {entry.key_id} is not that key")
    if parse_time(entry.signed_at) is None:
        raise SignatureError(
            "policy_invalid", f"the signature by {entry.key_id} has a signed_at that is not a UTC time"
        )
    signed = fmt.subject(j.kind, j.content, entry, format_=j.format_)
    if not verify_signature(public, fmt.PURPOSE, signed, entry.sig):
        raise SignatureError("policy_signature_invalid", f"the signature by {entry.key_id} does not verify")
    accepted = j.trust.accepted_by(entry.key_id, fmt.PURPOSE, j.at)
    if accepted is None:
        raise SignatureError(
            "trust_untrusted_key",
            f"the key {entry.key_id} is not trusted for policy signing by the user trust file or the pin",
        )
    return SignerInfo(accepted.signer, entry.key_id)


def inspect(  # noqa: PLR0913 - the seams of §5.10: store, trust, count and clock are all given
    kind: str,
    digests: Mapping[str, str],
    signature: bytes | None,
    *,
    store: Path,
    trust: TrustStore,
    required_signers: int,
    at: datetime,
) -> Inspection:
    """Run §5.3 on the files' digests and the signature file's bytes (``None`` when it is missing)."""
    content = fmt.content_digest(kind, digests)

    def result(
        lines: tuple[Line, ...] = (), failure: SignatureError | None = None, who: tuple[SignerInfo, ...] = ()
    ) -> Inspection:
        if failure is not None:
            failure.required_signers = required_signers
            return Inspection(kind, content, required_signers, lines, failure, None)
        verified = Verified(kind, content, label_for(required_signers), required_signers, who)
        return Inspection(kind, content, required_signers, lines, None, verified)

    if signature is None:
        return result(
            failure=SignatureError(
                "policy_unsigned", f"{fmt.SIGNATURE_FILE} is missing, so the policy is not signed"
            )
        )
    try:
        found = fmt.parse(signature)
    except SignatureError as exc:
        return result(failure=exc)
    failures: list[SignatureError] = []
    if found.format != fmt.FORMAT:
        failures.append(
            SignatureError(
                "policy_invalid", f"{fmt.SIGNATURE_FILE} has the format {found.format}, not {fmt.FORMAT}"
            )
        )
    if found.content != content:
        failures.append(
            SignatureError(
                "policy_signature_invalid",
                "the policy files changed after they were signed: the signed content digest does not match",
            )
        )
    lines: list[Line] = []
    seen: set[str] = set()
    signers: dict[str, SignerInfo] = {}
    judge = _Judge(kind, found.content, found.format, store, trust, at)
    for entry in found.entries:
        if entry.key_id in seen:
            lines.append(Line(fmt.shown(entry.key_id), None, "duplicate", "listed again; counted once"))
            continue
        seen.add(entry.key_id)
        try:
            who = _judge(entry, judge)
        except SignatureError as exc:
            lines.append(Line(fmt.shown(entry.key_id), None, exc.code, exc.message))
            failures.append(exc)
            continue
        lines.append(Line(fmt.shown(entry.key_id), who.signer, "valid"))
        signers.setdefault(who.signer, who)
    if failures:
        return result(tuple(lines), failures[0])
    if not found.entries:
        return result(
            tuple(lines), SignatureError("policy_unsigned", f"{fmt.SIGNATURE_FILE} holds no signature")
        )
    if len(signers) < required_signers:
        names = ", ".join(sorted(signers)) or "none"
        return result(
            tuple(lines),
            SignatureError(
                "policy_under_signed",
                f"{len(signers)} distinct trusted reviewer(s) signed ({names}) where "
                f"{required_signers} are required",
            ),
        )
    return result(tuple(lines), None, tuple(signers[name] for name in sorted(signers)))


def verify_signed(  # noqa: PLR0913 - the seams of §5.10
    kind: str,
    files: Mapping[str, bytes],
    signature: bytes | None,
    *,
    store: Path,
    trust: TrustStore,
    required_signers: int,
    at: datetime,
) -> Verified:
    """``files`` (name to bytes) are signed by enough distinct trusted reviewers, or ``SignatureError``.

    This is the one generic check: the policy loader is its first caller; rosters, stop and trigger config
    sign another ``kind`` later. ``at`` is the time a key is judged at (decision C10: load time).
    """
    found = inspect(
        kind,
        fmt.file_digests(files),
        signature,
        store=store,
        trust=trust,
        required_signers=required_signers,
        at=at,
    )
    if found.verified is None:
        raise found.failure or SignatureError("policy_invalid", "the signature check gave no result")
    return found.verified


def _utc_now() -> datetime:
    return SystemClock().now()


@dataclass(frozen=True)
class SignatureGate:
    """What the loader needs to judge a policy: where keys live, which trust to use, how many reviewers.

    ``user_dir`` is the user overlay directory (``$AGENTGOVERN_HOME`` or ``~/.agentgovern``): reviewer keys
    are trusted only from its ``trust.toml`` or from ``pin`` (decision C9). The store's own ``trust.toml``
    is never read, because a repo file is writable by an agent. ``required`` fixes the reviewer count (a
    test seam, and what ``policy verify`` passes); without it the count is read from the user config and the
    environment on every check and never from the project layer (decision C9).
    """

    store: Path
    user_dir: Path | None
    env: Mapping[str, str]
    pin: Path | None = None
    required: int | None = None
    now: Callable[[], datetime] = _utc_now
    #: Whether the store was ever signed, read from its ledger (see ``history``). ``None`` means the loader
    #: trusts only its own memory of a signed load.
    ever_signed: Callable[[], bool] | None = None

    def required_signers(self) -> int:
        """The reviewers needed: ``required``, else the user config and the environment (C9)."""
        if self.required is not None:
            return self.required
        from agentgovern.config import policy_required_signers  # noqa: PLC0415 - config stays lazy

        return policy_required_signers(user_dir=self.user_dir, env=self.env)

    def trust(self) -> TrustStore:
        """The trust a verifier uses: the pin alone, or the user overlay alone. Never the repo file."""
        return TrustStore.load(None, self.user_dir, pin=self.pin)

    def check(self, kind: str, files: Mapping[str, bytes], signature: bytes | None) -> Verified:
        """:func:`verify_signed` with this gate's trust, count and clock. Raises ``SignatureError``;
        a trust file or config that cannot be read refuses too, and trusts nothing."""
        try:
            required = self.required_signers()
        except AgentgovernError as exc:
            raise SignatureError(
                "policy_invalid", f"the reviewer count cannot be read: {exc.message}", file=None
            ) from exc
        try:
            trust = self.trust()
        except AgentgovernError as exc:
            raise SignatureError(
                "trust_untrusted_key",
                f"no reviewer key can be trusted: {exc.message}",
                file=None,
                required_signers=required,
            ) from exc
        return verify_signed(
            kind,
            files,
            signature,
            store=self.store,
            trust=trust,
            required_signers=required,
            at=self.now(),
        )

    def inspect(self, kind: str, digests: Mapping[str, str], signature: bytes | None) -> Inspection:
        """§5.3 without stopping, for ``policy verify`` and ``check``. A trust file or config that cannot be
        read raises its ``AgentgovernError``."""
        return inspect(
            kind,
            digests,
            signature,
            store=self.store,
            trust=self.trust(),
            required_signers=self.required_signers(),
            at=self.now(),
        )


def signing_gate(store: Path, env: Mapping[str, str], home: Path | None = None) -> SignatureGate:
    """The gate of ``store`` as the engine opens it: the user overlay of ``env`` (or ``home``), the user
    config for the reviewer count, the ledger of ``store`` for whether it was ever signed. Nothing is read
    until a policy is loaded."""
    from agentgovern.decide.signing.history import ever_signed  # noqa: PLC0415 - the ledger reader loads on use

    return SignatureGate(
        store,
        user_trust_dir(env, home if home is not None else Path.home()),
        env,
        ever_signed=lambda: ever_signed(store),
    )
