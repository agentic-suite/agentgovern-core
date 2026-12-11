"""Throwaway reviewers, trust files and signed policy roots for the signed-policy tests (0.1.0-M4, 4.11).

Every key lives in a store under a pytest tmp dir; no real key, trust file or ``$AGENTGOVERN_HOME`` is read.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock
from agentgovern.decide.policy import load as load_mod
from agentgovern.decide.signing import format as fmt
from agentgovern.decide.signing import sign
from agentgovern.decide.signing.verify import SignatureGate
from agentgovern.layout import ensure_store
from agentgovern.record.sign.signer import Ed25519Signer, create_signer

GOOD = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy" / "good"
NOT_BEFORE = "2026-01-01T00:00:00.000000Z"
#: The time the tests judge signatures at: after every key's ``not_before``.
NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def content_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """A store opened in this test loads policy by content, as before signed policy (4.11).

    For tests of events, the daemon and the ledger that write unsigned fixtures; the signature check has
    its own tests (``test_signing_*``). Nothing in the product turns the check off this way.
    """
    monkeypatch.setattr(load_mod, "signing_gate", lambda store, env, home=None: None)


def trust_text(entries: list[tuple[str, str]], *, purpose: str = "policy", extra: str = "") -> str:
    """A ``trust.toml`` trusting ``(signer name, key id)`` for ``purpose``; ``extra`` is appended."""
    out = ""
    for name, key_id in entries:
        out += (
            f'[[key]]\nkey_id = "{key_id}"\npurpose = "{purpose}"\nsigner = "{name}"\n'
            f'not_before = "{NOT_BEFORE}"\n{extra}\n'
        )
    return out


@dataclass
class Rig:
    """A store with keys, a user overlay directory and a copy of the good policy."""

    store: Path
    user_dir: Path
    root: Path
    signers: dict[str, Ed25519Signer] = field(default_factory=dict)

    def reviewer(self, name: str, *, trusted: bool = True) -> Ed25519Signer:
        """A new policy key for ``name``; trusted from the user overlay unless ``trusted`` is false."""
        signer = create_signer(self.store, "policy", FakeClock())
        self.signers[name] = signer
        if trusted:
            self.trust(name)
        return signer

    def trust(self, name: str, *, extra: str = "") -> None:
        path = self.user_dir / "trust.toml"
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        path.write_text(text + trust_text([(name, self.signers[name].key_id)], extra=extra), encoding="utf-8")

    def digests(self) -> dict[str, str]:
        files = {p.name: p.read_bytes() for p in sorted(self.root.iterdir()) if load_mod.policy_name(p.name)}
        return fmt.file_digests(files)

    def sign(self, name: str, *, at: datetime = NOW) -> sign.Plan:
        """``name`` signs the files as they are now and the file is written."""
        sig = self.root / fmt.SIGNATURE_FILE
        existing = sig.read_bytes() if sig.exists() else None
        plan = sign.plan_signature(existing, self.digests(), self.signers[name], at)
        sign.write_signature(self.root, plan.text)
        return plan

    def gate(self, required: int = 2) -> SignatureGate:
        return SignatureGate(self.store, self.user_dir, {}, required=required, now=lambda: NOW)


def make_rig(tmp_path: Path, *names: str) -> Rig:
    store = tmp_path / "store"
    ensure_store(store)
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    root = tmp_path / "policy"
    shutil.copytree(GOOD, root)
    rig = Rig(store, user_dir, root)
    for name in names:
        rig.reviewer(name)
    return rig
