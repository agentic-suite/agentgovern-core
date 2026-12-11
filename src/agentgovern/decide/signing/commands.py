"""Policy signing commands (0.1.0-M4, 4.11; design/decision-controls.md §5.6, §5.7).

``agentgovern policy sign [--policy PATH] [--key KEY_ID] [--new-key] [--dry-run]``
    Loads the policy first (content that does not load is refused, exit 2: a signature for a deny-all helps
    nobody), then signs the files as read with a ``policy`` key and writes ``policy.sig.toml``. It replaces
    its own entry, drops entries signed before the files changed (and says which), and keeps other
    reviewers' current entries. ``--new-key`` makes a ``policy`` key, prints the public ``[[key]]`` stanza
    for the owner to add to ``$AGENTGOVERN_HOME/trust.toml`` (this command never edits a trust file), and
    signs with it. Exit 0 signed, 2 for content that does not load or a bad argument, 4 when the key is
    missing.

``agentgovern policy verify [--policy PATH] [--trust FILE] [--json]``
    Runs the load-time check (§5.3) without loading the result into an engine, and prints the content digest,
    the reviewer count and one line per signature. Exit 0 for ``signed`` or ``single-signer``, 4 for
    ``unsigned`` or ``under-signed``, 6 for an invalid or untrusted signature. ``--trust`` is a pin: the only
    trust file read.

Neither command prints key material: a signer only signs, and a trust stanza holds the public key id.
``init`` and ``policy init`` never sign (decision C12): the owner runs ``policy sign``, and an unsigned store
denies everything until then.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from agentgovern.canonical import sorted_json
from agentgovern.clock import Clock, SystemClock
from agentgovern.decide.policy.load import Failed, Snapshot, load, read_root
from agentgovern.decide.policy.root import PolicyRoot, resolve_root
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing import sign as signing
from agentgovern.decide.signing.format import SignatureError
from agentgovern.decide.signing.history import ever_signed
from agentgovern.decide.signing.verify import Inspection, SignatureGate
from agentgovern.errors import AgentgovernError, ExitCode, reason
from agentgovern.record.sign import Signer, create_signer, open_signer
from agentgovern.record.sign.keys import PurposeError, key_missing, list_keys
from agentgovern.record.sign.trust import TRUST_FILE, user_trust_dir

if TYPE_CHECKING:
    from agentgovern.decide.engine import Settings

SCHEMA = "agentgovern.policy-verify.v1"

#: What a signature does not prove (§5.9); printed by ``policy verify``.
DOES_NOT_PROVE = (
    "A signature proves these keys signed these bytes. It does not prove two different people signed, "
    "and a single key on the account an agent runs as does not stop that agent from signing.",
    "It does not cover the shipped gate or the schema.",
)


@dataclass(frozen=True)
class _Where:
    """Where the commands look: the store, the user overlay and the policy root of this run."""

    store: Path
    user_dir: Path
    root: PolicyRoot
    settings: Settings
    env: dict[str, str]


def _where(args: argparse.Namespace) -> _Where:
    from agentgovern import layout  # noqa: PLC0415 - lazy: the CLI stays light
    from agentgovern.decide.engine import load_settings  # noqa: PLC0415

    env = dict(os.environ)
    flag = Path(args.home) if getattr(args, "home", None) else None
    store = layout.resolve_store(flag=flag, env=env, cwd=Path.cwd(), home=Path.home()).path
    root = PolicyRoot(Path(args.policy), "env") if args.policy else resolve_root(store=store, env=env)
    return _Where(store, user_trust_dir(env, Path.home()), root, load_settings(store, env), env)


# ---- policy sign --------------------------------------------------------------------------------------


def _unusable(what: str, next_step: str) -> AgentgovernError:
    return AgentgovernError("policy_invalid", what=what, now="Nothing was signed", next_step=next_step)


def _content_to_sign(root: PolicyRoot, settings: Settings) -> dict[str, str]:
    """The digests of the files as one load reads them. Content that does not load is refused."""
    result = load(root, settings)
    if isinstance(result, Failed):
        first = result.errors[0].message if result.errors else "it could not be read"
        raise _unusable(
            f"The policy in {root.path} does not load ({first})",
            "Run agentgovern check, fix what it names, and sign again",
        )
    if not isinstance(result, Snapshot) or result.source == "preset":
        raise _unusable(
            f"There are no policy files in {root.path}, so there is nothing to sign",
            "Write policy.toml and .cedar files there (agentgovern policy init), then sign them",
        )
    return {f.path: f.sha256 for f in result.files}


def _signer_for(store: Path, key_id: str | None) -> Signer:
    """The ``policy`` key to sign with: the named one, or the newest. No key fails closed."""
    try:
        if key_id is None and not list_keys(store, "policy"):
            raise key_missing(
                "No policy signing key exists in the store",
                now="Nothing was signed",
                next_step="Run agentgovern policy sign --new-key to make one",
            )
        return open_signer(store, "policy", key_id)
    except PurposeError:
        raise key_missing(
            f"The key {key_id} is not a policy signing key",
            now="Nothing was signed",
            next_step="Name a policy key with --key, or make one with agentgovern policy sign --new-key",
        ) from None


def _stanza(key_id: str, at: datetime) -> str:
    return (
        "[[key]]\n"
        f'key_id     = "{key_id}"\n'
        'purpose    = "policy"\n'
        'signer     = "<the reviewer\'s name>"\n'
        f'not_before = "{fmt.timestamp(at)}"\n'
    )


def run_sign(  # noqa: PLR0913 - one keyword per seam a test may inject
    *,
    store: Path,
    root: PolicyRoot,
    settings: Settings,
    user_dir: Path,
    key_id: str | None = None,
    new_key: bool = False,
    dry_run: bool = False,
    clock: Clock | None = None,
    out: TextIO | None = None,
) -> int:
    """``agentgovern policy sign`` as a function: the exit code, with the report written to ``out``."""
    out = out or sys.stdout
    clock = clock or SystemClock()
    if key_id is not None and new_key:
        raise AgentgovernError(
            "config_invalid",
            what="--key and --new-key were both given",
            now="Nothing was signed and no key was made",
            next_step="Use --key to sign with a key that exists, or --new-key to make one",
        )
    digests = _content_to_sign(root, settings)
    try:
        existing = signing.read_existing(root.path)
        signing.check_extendable(existing)  # before a key is made: a key is not made for nothing
        stanza = ""
        if new_key and dry_run:
            print(
                "would create a policy signing key and sign with it (--dry-run: nothing was made)", file=out
            )
            return int(ExitCode.OK)
        signer = create_signer(store, "policy", clock) if new_key else _signer_for(store, key_id)
        plan = signing.plan_signature(existing, digests, signer, clock.now())
    except SignatureError as exc:
        raise _unusable(exc.message, f"Fix or move {fmt.SIGNATURE_FILE} and sign again") from None
    if new_key:
        stanza = _stanza(signer.key_id, clock.now())
        print(f"created the policy signing key {signer.key_id}", file=out)
        print(
            f"To trust it, add this to {user_dir / TRUST_FILE} and set signer to the reviewer's name "
            "(agentgovern never edits a trust file):",
            file=out,
        )
        print(stanza, file=out)
    target = root.path / fmt.SIGNATURE_FILE
    if dry_run:
        print(f"would write {target} (--dry-run: nothing was written):", file=out)
        print(plan.text, file=out)
        return int(ExitCode.OK)
    signing.write_signature(root.path, plan.text)
    print(f"signed {plan.content} with {signer.key_id}", file=out)
    print(f"wrote {target}", file=out)
    if plan.replaced:
        print("replaced this key's earlier signature", file=out)
    for other in plan.kept:
        print(f"kept the current signature by {other}", file=out)
    for stale in plan.dropped:
        print(f"dropped the signature by {stale}: it signed files that have since changed", file=out)
    print("Run agentgovern policy verify to see whether enough reviewers have signed.", file=out)
    return int(ExitCode.OK)


def cmd_sign(args: argparse.Namespace) -> int:
    """``agentgovern policy sign``."""
    where = _where(args)
    return run_sign(
        store=where.store,
        root=where.root,
        settings=where.settings,
        user_dir=where.user_dir,
        key_id=args.key,
        new_key=bool(args.new_key),
        dry_run=bool(getattr(args, "dry_run", False)),
    )


# ---- policy verify ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    """What ``policy verify`` found: the state, the first failure and one line per signature."""

    root: Path
    content: str
    required_signers: int
    state: str
    code: str | None
    message: str | None
    lines: tuple[dict[str, str | None], ...]
    files: tuple[tuple[str, str], ...]

    @property
    def exit(self) -> int:
        return int(ExitCode.OK) if self.code is None else int(reason(self.code).exit or ExitCode.USAGE)

    def document(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "root": str(self.root),
            "content": self.content,
            "required_signers": self.required_signers,
            "result": self.state,
            "exit": self.exit,
            "reason": None if self.code is None else {"code": self.code, "message": self.message},
            "signatures": list(self.lines),
            "files": [{"path": p, "sha256": d} for p, d in self.files],
            "does_not_prove": list(DOES_NOT_PROVE),
        }

    def text(self) -> str:
        out = [f"policy root: {self.root}", f"content: {self.content}"]
        out.append(f"required signers: {self.required_signers}")
        out.append("signatures:" if self.lines else "signatures: none")
        for line in self.lines:
            who = line["signer"] or "-"
            detail = f": {line['detail']}" if line["detail"] else ""
            out.append(f"  {who}  {line['key_id']}  {line['status']}{detail}")
        out.append(f"result: {self.state}")
        if self.code is not None:
            out.append(f"reason: {self.code}: {self.message}")
        out.extend(DOES_NOT_PROVE)
        return "\n".join(out) + "\n"


def _report_of(root: PolicyRoot, found: Inspection, digests: dict[str, str]) -> Report:
    failure = found.failure
    lines = tuple(
        {
            "signer": line.signer,
            "key_id": line.key_id,
            "status": line.status,
            "detail": line.detail if line.status != "valid" else "",
        }
        for line in found.lines
    )
    return Report(
        root.path,
        found.content,
        found.required_signers,
        found.state,
        None if failure is None else failure.code,
        None if failure is None else failure.message,
        lines,
        tuple(sorted(digests.items())),
    )


def _denied_preset(gate: SignatureGate) -> tuple[str, str] | None:
    """``(code, why)`` when the loader would deny every call for a root with no policy files because the store
    held signed policy (or cannot say whether it did), else ``None``: the preset applies (M4-CR-SIG-3)."""
    if gate.ever_signed is None:
        return None
    try:
        if not gate.ever_signed():
            return None
    except Exception as exc:  # whatever the ledger reader raises: the loader fails closed
        return (
            "policy_unavailable",
            f"whether this store ever held signed policy cannot be read from its ledger "
            f"({type(exc).__name__}), so the loader denies every call and applies no preset",
        )
    return (
        "policy_unsigned",
        "this store has held signed policy and now holds no policy files, so the loader denies every call "
        "and applies no preset",
    )


def build_report(root: PolicyRoot, settings: Settings, gate: SignatureGate) -> Report:
    """Run §5.3 on ``root`` as the loader would. A trust file or config that cannot be read raises."""
    data = read_root(root, settings)
    if data.errors:
        raise AgentgovernError(
            "policy_unavailable",
            what=f"The policy in {root.path} cannot be read ({data.errors[0].message})",
            now="Nothing was verified",
            next_step="Run agentgovern check to see what is wrong with the policy root",
        )
    if data.preset:
        required = gate.required_signers()
        content = fmt.content_digest(fmt.KIND_POLICY, {})
        denied = _denied_preset(gate)
        if denied is not None:
            return Report(root.path, content, required, "unsigned", denied[0], denied[1], (), ())
        why = (
            f"There are no policy files in {root.path}: the shipped {settings.posture} preset applies, "
            "needs no signature, and there is nothing to sign"
        )
        return Report(root.path, content, required, "unsigned", "policy_unsigned", why, (), ())
    digests = fmt.file_digests(data.files)
    return _report_of(root, gate.inspect(fmt.KIND_POLICY, digests, data.signature), digests)


def run_verify(
    *,
    root: PolicyRoot,
    settings: Settings,
    gate: SignatureGate,
    as_json: bool = False,
    out: TextIO | None = None,
) -> int:
    """``agentgovern policy verify`` as a function: the exit code, with the report written to ``out``."""
    out = out or sys.stdout
    found = build_report(root, settings, gate)
    out.write(sorted_json(found.document()) + "\n" if as_json else found.text())
    return found.exit


def cmd_verify(args: argparse.Namespace) -> int:
    """``agentgovern policy verify``."""
    where = _where(args)
    pin = Path(args.trust) if args.trust else None
    gate = SignatureGate(
        where.store, where.user_dir, where.env, pin=pin, ever_signed=lambda: ever_signed(where.store)
    )
    return run_verify(root=where.root, settings=where.settings, gate=gate, as_json=bool(args.json))


# ---- the one line check and explain print ----------------------------------------------------------------


def signature_state(root: PolicyRoot, settings: Settings, gate: SignatureGate) -> tuple[str, str]:
    """``(state, detail)``: state is ``signed``, ``single-signer``, ``unsigned`` or ``unchecked``.

    ``detail`` says why in a short line. ``unchecked`` means the state could not be worked out (or there
    are no policy files to sign), never that it is fine; an under-signed or invalid policy is ``unsigned``,
    as the loader refuses it. Nothing here gates a command. Never raises.
    """
    try:
        data = read_root(root, settings)
        if data.errors:
            return "unchecked", "the policy root could not be read"
        if data.preset:
            denied = _denied_preset(gate)
            if denied is not None:
                return "unsigned", f"{denied[0]}: {denied[1]}"
            return "unchecked", "no policy files: the shipped preset applies and needs no signature"
        found = gate.inspect(fmt.KIND_POLICY, fmt.file_digests(data.files), data.signature)
    except (AgentgovernError, OSError) as exc:
        return "unchecked", exc.message if isinstance(exc, AgentgovernError) else type(exc).__name__
    verified, failure = found.verified, found.failure
    if verified is not None:
        names = ", ".join(s.signer for s in verified.signers)
        return verified.label, f"{len(verified.signers)} of {verified.required_signers} required: {names}"
    code = failure.code if failure is not None else "policy_invalid"
    message = failure.message if failure is not None else "the signature check gave no result"
    return "unsigned", f"{code}: {message}; the loader refuses this policy"


def signature_line(root: PolicyRoot, settings: Settings, gate: SignatureGate) -> str:
    """``signature: signed | single-signer | unsigned | unchecked (...)`` for ``check``."""
    state, detail = signature_state(root, settings, gate)
    return f"signature: {state} ({detail})"
