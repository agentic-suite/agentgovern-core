"""Signing facility (PRD 02 rule 1; design ledger §11): the one place that signs and verifies."""

from agentgovern.record.sign.keys import PURPOSES, KeyRecord, Purpose, PurposeError, key_id_of
from agentgovern.record.sign.signer import (
    Ed25519Signer,
    Signer,
    create_signer,
    open_signer,
    sign_subject,
    signing_input,
    verify_signature,
)

__all__ = [
    "PURPOSES",
    "Ed25519Signer",
    "KeyRecord",
    "Purpose",
    "PurposeError",
    "Signer",
    "create_signer",
    "key_id_of",
    "open_signer",
    "sign_subject",
    "signing_input",
    "verify_signature",
]
