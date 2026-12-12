"""Exit codes, reason codes and the JSON error envelope: one of each (PRD 19 §2-§4).

Exit codes are tier 0 (PRD 16 §3): additive only, never renumbered. The docs table
``docs/reference/exit-codes.md`` is generated from this module and never hand-edited.
"""

from __future__ import annotations

import enum
import json
from collections.abc import Iterable
from dataclasses import dataclass

from agentgovern.redact import redact_text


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


class Stage(enum.Enum):
    """The stage that owns a reason code (PRD 19 §4)."""

    DECIDE = "decide"
    APPROVE = "approve"
    CREDENTIALS = "credentials"
    STOP = "stop"
    RECORD = "record"
    INTAKE = "intake"
    SETUP = "setup"
    CLI = "cli"


@dataclass(frozen=True)
class ReasonCode:
    """One registered reason code. ``exit`` is None when the outcome decides the exit code."""

    code: str
    stage: Stage
    exit: ExitCode | None
    summary: str


def _register(stage: Stage, rows: str) -> list[ReasonCode]:
    """Rows are ``code | EXIT or - | summary``, one per line."""
    out: list[ReasonCode] = []
    for line in rows.strip().splitlines():
        code, exit_name, summary = (part.strip() for part in line.split("|", 2))
        out.append(ReasonCode(code, stage, None if exit_name == "-" else ExitCode[exit_name], summary))
    return out


_DECIDE = """
policy_match | - | A policy rule matched; the rule decides the outcome
default_deny | DENIED | No rule allowed the action, so the default deny applied
unknown_action | DENIED | The action is not in the canonical vocabulary
irreversible_action | - | The action cannot be undone; the policy class decides the outcome
human_gate_required | - | A human must confirm before the action may run
budget_exhausted | DENIED | The spend or call budget is used up
rate_limited | RATE_LIMITED | The action was rate limited
secret_detected | - | A secret was found in the action; it is redacted or denied by policy
agent_probation | - | The agent is on probation; stricter rules apply
freeze_active | DENIED | A freeze is active for this scope
engine_unavailable | FAIL_CLOSED | The decision engine could not be reached
policy_unavailable | FAIL_CLOSED | No valid policy could be loaded
evaluation_timeout | FAIL_CLOSED | Policy evaluation took too long
session_store_unavailable | FAIL_CLOSED | The session store could not be read or written
rego_backend_unavailable | FAIL_CLOSED | The Rego backend is not available (reserved, D-36)
manifest_scope_exceeded | DENIED | The action is outside the scope the manifest declares
lock_drift | DENIED | The supply-chain lock no longer matches what is installed
egress_denied | DENIED | Outbound traffic to this destination is not allowed
policy_unsigned | FAIL_CLOSED | The policy is not signed and signing is required
policy_under_signed | FAIL_CLOSED | The policy has fewer distinct trusted reviewer signatures than required
policy_signature_invalid | INTEGRITY | A policy signature does not verify or does not match the policy content
canary_touched | DENIED | The action touched a canary
fleet_budget_exhausted | DENIED | The fleet-wide budget is used up
safe_variant_applied | - | A safer variant of the action was applied
default_ask | - | No rule decided the action, so the posture default asks a human
policy_evaluation_error | FAIL_CLOSED | A policy rule failed to evaluate, so the call is denied
policy_invalid | USAGE | The policy files could not be parsed, validated or loaded
policy_findings | LINT_FINDINGS | check found problems that do not stop the policy loading
tools_unresolved | USAGE | policy init --from-tools could not import or read the tool list
"""

_APPROVE = """
human_approval_required | PENDING | A human must approve before the action may run
human_approval_timeout | DENIED | No approval arrived in time; timeout is deny
allow_approved | OK | A human approved the exact action
deny_denied | DENIED | A human denied the request
deny_request_unknown | DENIED | The approval request does not exist
deny_request_pending | DENIED | The approval request is still pending
deny_action_identity_mismatch | DENIED | The approved action differs from the action attempted
flood_throttled | DENIED | Too many approval requests; the flood was throttled
request_not_decisionable | DENIED | The request is in a state that cannot be decided
stale_reconfirm_required | PENDING | The request is stale and needs confirming again
insufficient_provenance | DENIED | The approval lacks the provenance the policy requires
self_review | DENIED | An approver may not approve their own request
off_roster | DENIED | The approver is not on the roster
bad_signature | INTEGRITY | The approval signature did not verify
used_claim | DENIED | The approval claim was already used
revoked_claim | DENIED | The approval claim was revoked
late | DENIED | The answer arrived after the request was resolved or expired
request_invalid | USAGE | The approval request is malformed or too large; nothing was stored
channel_not_configured | USAGE | No enabled channel can answer for this approval class
request_cancelled | DENIED | The approval request was cancelled by its producer
crash_recovered | DENIED | The answer could not be recorded, so the request was denied on recovery
claim_invalid | DENIED | The approval claim is unknown or does not match
claim_scope_mismatch | DENIED | The approval claim is for another request, channel or tier
approval_store_unavailable | FAIL_CLOSED | The approval store could not be opened or failed its checks
bus_locked | FAIL_CLOSED | Another process owns the job spool, or its lock cannot be trusted
"""

_CREDENTIALS = """
unknown_principal | DENIED | The principal is not known
session_revoked | DENIED | The session was revoked
reference_invalid | USAGE | The credential reference is malformed
binding_not_allowed | DENIED | The credential may not be bound to this action
step_up_denied | DENIED | The step-up confirmation was denied
backend_unavailable | FAIL_CLOSED | The credential backend is locked or absent
backend_ambiguous | FAIL_CLOSED | More than one credential backend matched
audience_mismatch | DENIED | The credential audience does not match the target
replay | DENIED | The credential request was replayed
"""

_STOP = """
stop_store_unavailable | FAIL_CLOSED | The stop store could not be read or written
adapter_failed | FAIL_CLOSED | A stop adapter failed
lineage_gap | INCOMPLETE | The process lineage has a gap
lineage_conflict | INTEGRITY | The process lineage is contradictory
head_mismatch | INTEGRITY | The recorded chain head does not match
pause_expired | - | A pause ran out
tamper_store | INTEGRITY | The stop store was tampered with
tamper_hooks | INTEGRITY | The installed hooks were tampered with
tamper_lineage | INTEGRITY | The lineage record was tampered with
tamper_policy | INTEGRITY | The policy was tampered with
kernel_kill | - | The stop escalated to a kernel kill
stuck_loop | - | The agent was stopped for a stuck loop
"""

_RECORD = """
audit_sink_error | FAIL_CLOSED | An audit sink rejected a write
chain_broken | INTEGRITY | The hash chain does not verify
store_full | FAIL_CLOSED | The record store is full
redaction_self_test_failed | FAIL_CLOSED | The redaction self-test failed, so egress is blocked
ledger_locked | FAIL_CLOSED | Another writer holds the ledger lock
ledger_unsupported | FAIL_CLOSED | The configured sink cannot guarantee a required capability
store_format_unsupported | FAIL_CLOSED | The ledger format version is unknown to this build
store_unreadable | FAIL_CLOSED | The ledger could not be read
event_type_unregistered | USAGE | The event type is not in the registry
event_invalid | USAGE | An event's payload or ctx does not satisfy its registered schema
genesis_reserved | USAGE | The genesis record is written by the ledger itself; a caller may not append it
event_type_reserved | USAGE | The event type is written by the ledger itself; a caller may not append it
tombstone_refused | USAGE | The record cannot be tombstoned (missing, already tombstoned, or not allowed)
record_too_large | FAIL_CLOSED | A record exceeds the hard size ceiling
signing_key_missing | FAIL_CLOSED | A key needed to sign is not present
verify_incomplete | INCOMPLETE | Verification ran but is partial: gaps, a truncated tail or an unavailable key
trust_untrusted_key | INTEGRITY | A signature is from a key no trust store accepts
reject_not_found | USAGE | The rejects entry does not exist
reason_required | USAGE | A required reason was missing or blank
"""

_INTAKE = """
daemon_unreachable | FAIL_CLOSED | The hook could not reach the daemon; the frame was spooled
daemon_timeout | FAIL_CLOSED | The daemon did not answer within the hook latency budget
frame_too_large | FAIL_CLOSED | A hook frame exceeded the socket frame cap and was not sent
stdin_invalid | FAIL_CLOSED | The hook input was not a JSON object
spool_failed | FAIL_CLOSED | The hook could not write to the spool
intake_adapter_failed | FAIL_CLOSED | An intake adapter raised an error; the call is denied
adapter_unknown | USAGE | The config names an adapter that is not registered
adapter_invalid | USAGE | An adapter's manifest failed validation at load
adapter_degraded | FAIL_CLOSED | The harness or framework version is outside the adapter's tested range
declaration_unsigned | FAIL_CLOSED | A tool declaration lowers risk below its default and is not signed
already_executed | DENIED | The tool call already ran; it is not run again and its result is in the record
outcome_unknown | DENIED | The tool call started but its outcome was not recorded; it is not run again
tool_call_id_reused | DENIED | The tool call id was used before with other arguments; the call is not run
"""

_SETUP = """
config_invalid | USAGE | The config could not be parsed or has a wrong type
config_unknown_key | USAGE | The config has a key agentgovern does not know
config_ambiguous | USAGE | Two config sources disagree
config_secret_literal | USAGE | A config value looks like a secret; use a reference
store_mode_loose | FAIL_CLOSED | A store file or directory has loose permissions
store_unwritable | FAIL_CLOSED | The store cannot be written
store_not_owned | FAIL_CLOSED | The store belongs to another OS user, so nothing in it is read or written
store_ambiguous | FAIL_CLOSED | More than one store location matched
socket_peer_rejected | FAIL_CLOSED | The socket peer is not the owning user
socket_frame_too_large | FAIL_CLOSED | A socket frame exceeded the size limit
socket_protocol_error | FAIL_CLOSED | A socket frame was malformed or had an unknown version
clock_skew | FAIL_CLOSED | The clock moved backwards or jumped
extra_missing | USAGE | An optional extra is not installed
unknown_harness | USAGE | The harness name is not known
identifier_invalid | USAGE | An identifier is malformed
init_conflict | USAGE | init found existing files it will not overwrite
uninstall_nothing_to_restore | USAGE | uninstall found nothing to restore
"""

_CLI = """
command_not_available | USAGE | The command is registered but not built in this release
confirmation_required | FAIL_CLOSED | A required confirmation could not be given (no TTY or no --yes)
internal_error | INTERNAL | An unexpected error in agentgovern itself
"""

#: The one registry of reason codes (PRD 19 §4); docs are generated from it.
REASON_CODES: dict[str, ReasonCode] = {
    rc.code: rc
    for stage, rows in (
        (Stage.DECIDE, _DECIDE),
        (Stage.APPROVE, _APPROVE),
        (Stage.CREDENTIALS, _CREDENTIALS),
        (Stage.STOP, _STOP),
        (Stage.RECORD, _RECORD),
        (Stage.INTAKE, _INTAKE),
        (Stage.SETUP, _SETUP),
        (Stage.CLI, _CLI),
    )
    for rc in _register(stage, rows)
}


def reason(code: str) -> ReasonCode:
    """Look up a registered reason code; an unregistered one is a bug."""
    try:
        return REASON_CODES[code]
    except KeyError:
        raise KeyError(f"unregistered reason code {code!r}") from None


def _sentence(part: str) -> str:
    text = redact_text(part).strip()
    if not text:
        raise ValueError(
            "an error message needs three sentences: what happened, what is true now, what to do"
        )
    return text if text.endswith((".", "!", "?")) else text + "."


class AgentgovernError(Exception):
    """An error with a registered reason and a three-sentence message (X-9).

    Every user-visible string passes through the redactor, so no secret reaches output.
    """

    def __init__(  # noqa: PLR0913 - the constructor enforces the three-sentence rule (X-9)
        self,
        reason_code: str,
        *,
        what: str,
        now: str,
        next_step: str,
        hint: str | None = None,
        code: ExitCode | None = None,
    ) -> None:
        info = reason(reason_code)
        resolved = code if code is not None else info.exit
        if resolved is None:
            raise ValueError(f"reason {reason_code!r} needs an explicit exit code")
        self.reason = reason_code
        self.code = resolved
        self.message = " ".join(_sentence(p) for p in (what, now, next_step))
        self.hint = redact_text(hint) if hint else None
        super().__init__(self.message)


def envelope(err: AgentgovernError) -> str:
    """The JSON error envelope printed on stderr with ``--json`` (design/base.md §6.3)."""
    return json.dumps(
        {
            "error": {
                "code": int(err.code),
                "name": err.code.name,
                "reason": err.reason,
                "message": err.message,
                "hint": err.hint,
                "docs": f"docs/reference/reason-codes.md#{err.reason}",
            }
        }
    )


def reason_code_doc() -> str:
    """``docs/reference/reason-codes.md``, generated from the registry."""
    lines = [
        "# Reason codes",
        "",
        "> Generated from `agentgovern.errors` by `make generate`. Do not edit by hand.",
        "",
        "Codes are stable snake_case names, safe to alert on (PRD 19 §4). Codes are added, never renamed.",
        'An exit of "by outcome" means the decision decides the exit code.',
    ]
    for stage in Stage:
        lines += ["", f"## {stage.value.capitalize()}", "", "| Code | Exit | Meaning |", "|---|---|---|"]
        for rc in REASON_CODES.values():
            if rc.stage is stage:
                exit_text = "by outcome" if rc.exit is None else f"{rc.exit.value} `{rc.exit.name}`"
                lines.append(f'| <a id="{rc.code}"></a>`{rc.code}` | {exit_text} | {rc.summary} |')
    return "\n".join(lines) + "\n"
