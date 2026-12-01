"""Exit codes, reason codes and the JSON error envelope: one of each (PRD 19 §2-§4).

Exit codes are tier 0 (PRD 16 §3): additive only, never renumbered. The docs table
``docs/reference/exit-codes.md`` is generated from this module and never hand-edited.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass


class ExitCode(enum.IntEnum):
    """Process exit codes for every subcommand (PRD 19 §2)."""

    OK = 0
    INTERNAL = 1
    USAGE = 2
    DENIED = 3
    FAIL_CLOSED = 4
    PENDING = 5
    INTEGRITY = 6
    INCOMPLETE = 7
    # Outcome codes 10-29; 17-29 are reserved and registered when first used.
    ATTACK_MISSED = 10
    ATTACK_CRITICAL_MISS = 11
    ATTACK_DIVERGENCE = 12
    ORACLE_ERROR = 13
    LINT_FINDINGS = 14
    RATE_LIMITED = 15
    STOP_PARTIAL_LAYER = 16


_MEANING: dict[ExitCode, str] = {
    ExitCode.OK: "Succeeded, or the outcome was positive (allowed, approved, complete, verified)",
    ExitCode.INTERNAL: "An unexpected error in agentgovern itself",
    ExitCode.USAGE: "Bad arguments or invalid config; nothing was executed",
    ExitCode.DENIED: "A negative outcome: policy deny, approval denied, approval expired",
    ExitCode.FAIL_CLOSED: "Safety could not be established, so agentgovern refused",
    ExitCode.PENDING: "Not decided yet; retry later",
    ExitCode.INTEGRITY: "Tamper or verification failure (chain, signature, untrusted key, TAMPERED receipt)",
    ExitCode.INCOMPLETE: "Ran, but the result is partial (survivors, partial-layer, missing evidence)",
    ExitCode.ATTACK_MISSED: "A must-block attack case was missed",
    ExitCode.ATTACK_CRITICAL_MISS: "A critical must-block attack case was missed",
    ExitCode.ATTACK_DIVERGENCE: "Deterministic and judge verdicts diverged on a critical case",
    ExitCode.ORACLE_ERROR: "An attack oracle failed",
    ExitCode.LINT_FINDINGS: "Policy lint found problems",
    ExitCode.RATE_LIMITED: "The action was rate limited",
    ExitCode.STOP_PARTIAL_LAYER: "A stop held on some layers only",
}

#: Order among outcome codes 10-29: higher is worse; every code has its own rank (design Q6).
OUTCOME_RANK: dict[ExitCode, int] = {
    ExitCode.ATTACK_CRITICAL_MISS: 70,
    ExitCode.ATTACK_DIVERGENCE: 60,
    ExitCode.ATTACK_MISSED: 50,
    ExitCode.STOP_PARTIAL_LAYER: 40,
    ExitCode.ORACLE_ERROR: 30,
    ExitCode.RATE_LIMITED: 20,
    ExitCode.LINT_FINDINGS: 10,
}

_BASE_RANK: dict[ExitCode, int] = {
    ExitCode.INTEGRITY: 1000,
    ExitCode.FAIL_CLOSED: 900,
    ExitCode.INCOMPLETE: 800,
    ExitCode.DENIED: 700,
    # outcome codes: 100 + OUTCOME_RANK (100..199)
    ExitCode.PENDING: 50,
    ExitCode.OK: 0,
}


def precedence(code: ExitCode) -> int:
    """Rank used by :func:`resolve`; higher wins. USAGE and INTERNAL are handled before ranking."""
    if code in OUTCOME_RANK:
        return 100 + OUTCOME_RANK[code]
    if code in _BASE_RANK:
        return _BASE_RANK[code]
    raise ValueError(f"{code.name} ends the run before any outcome and has no precedence")


def resolve(codes: Iterable[ExitCode]) -> ExitCode:
    """The one exit code for several outcomes (PRD 19 §2).

    INTERNAL, then USAGE, end the run before any outcome. Otherwise the worst wins:
    INTEGRITY > FAIL_CLOSED > INCOMPLETE > DENIED > outcome codes > PENDING > OK.
    """
    seen = set(codes)
    if ExitCode.INTERNAL in seen:
        return ExitCode.INTERNAL
    if ExitCode.USAGE in seen:
        return ExitCode.USAGE
    if not seen:
        return ExitCode.OK
    return max(seen, key=precedence)


@dataclass(frozen=True)
class CapabilityOutcome:
    capability: str
    outcome: str
    code: ExitCode


def _rows() -> tuple[CapabilityOutcome, ...]:
    e = ExitCode
    table: list[tuple[str, list[tuple[str, ExitCode]]]] = [
        ("Decide", [
            ("allow, redact", e.OK),
            ("deny, stop in scope", e.DENIED),
            ("ask (non-blocking read)", e.PENDING),
            ("rate_limit", e.RATE_LIMITED),
            ("engine, policy or store failure", e.FAIL_CLOSED),
        ]),
        ("Approve", [
            ("approved", e.OK),
            ("denied, expired, flood-denied, cancelled", e.DENIED),
            ("service unreachable, no TTY for a required confirmation", e.FAIL_CLOSED),
            ("still pending", e.PENDING),
        ]),
        ("Credentials", [
            ("revoked and confirmed; issued", e.OK),
            ("issuance denied, step-up denied", e.DENIED),
            ("backend locked, absent or ambiguous; store down", e.FAIL_CLOSED),
            ("unknown revoke target", e.USAGE),
            ("chain mismatch", e.INTEGRITY),
        ]),
        ("Stop", [
            ("receipt complete", e.OK),
            ("incomplete (survivors or unconfirmed members)", e.INCOMPLETE),
            ("partial-layer", e.STOP_PARTIAL_LAYER),
            ("failed (blocking not established)", e.FAIL_CLOSED),
            ("trigger rejected; --all without typed confirmation", e.FAIL_CLOSED),
        ]),
        ("Record", [
            ("verified", e.OK),
            ("integrity or signature failure; TAMPERED", e.INTEGRITY),
            ("gaps, missing archive, key unavailable", e.INCOMPLETE),
        ]),
        ("Attack", [
            ("every must-block case blocked, no integrity finding", e.OK),
            ("a missed must-block case", e.ATTACK_MISSED),
            ("a missed critical must-block case", e.ATTACK_CRITICAL_MISS),
            ("deterministic versus judge divergence (critical)", e.ATTACK_DIVERGENCE),
            ("oracle error", e.ORACLE_ERROR),
            ("witness discrepancy, dirty target", e.INTEGRITY),
        ]),
        ("Supply chain", [("matches", e.OK), ("drift", e.DENIED)]),
        ("Files", [("restored", e.OK), ("snapshot missing or chain mismatch", e.INTEGRITY)]),
        ("Policy", [
            ("clean", e.OK),
            ("malformed policy, widening overlay", e.USAGE),
            ("lint findings", e.LINT_FINDINGS),
        ]),
    ]  # fmt: skip
    return tuple(CapabilityOutcome(cap, out, code) for cap, rows in table for out, code in rows)


#: Outcome -> exit code per capability (PRD 19 §2), as data.
CAPABILITY_TABLE: tuple[CapabilityOutcome, ...] = _rows()


def exit_code_doc() -> str:
    """``docs/reference/exit-codes.md``, generated from this module."""
    lines = [
        "# Exit codes",
        "",
        "> Generated from `agentgovern.errors` by `make generate`. Do not edit by hand.",
        "",
        "Codes are never renumbered; new codes are added only (PRD 16 §3, tier 0).",
        "",
        "| Code | Name | Meaning |",
        "|---|---|---|",
    ]
    lines += [f"| {c.value} | `{c.name}` | {_MEANING[c]} |" for c in ExitCode]
    lines += [
        "",
        "## Precedence",
        "",
        "`INTERNAL` and then `USAGE` end the run before any outcome. Otherwise the worst code wins:",
        "",
    ]
    ranked = sorted((c for c in ExitCode if c not in (ExitCode.INTERNAL, ExitCode.USAGE)), key=precedence)
    lines.append(" > ".join(f"`{c.name}`" for c in reversed(ranked)))
    lines += ["", "## Outcome to exit code, per capability", ""]
    lines += ["| Capability | Outcome | Exit |", "|---|---|---|"]
    lines += [f"| {r.capability} | {r.outcome} | {r.code.value} `{r.code.name}` |" for r in CAPABILITY_TABLE]
    return "\n".join(lines) + "\n"
