# PRD 15 — Interface Contracts

> **BLUF:** the public surfaces of agentgovern and the contract tests any implementation must pass. Library, CLI and local service are bindings of the same operations and return the same results. Extension points (adapters, backends, sinks, channels, executors, drivers, judges) are `typing.Protocol`s, registered through entry points, validated at load, and admitted only by passing the conformance kit.

## 1. Library

```python
import agentgovern

decision = agentgovern.evaluate(action, ctx)                 # -> Decision
request  = agentgovern.ask(action, ctx, expires_in=300)      # -> ApprovalRequest
result   = await request.wait()                           # -> Resolution (timeout = deny)
receipt  = agentgovern.stop(target="agent:abc", mode="pause", reason="...")  # -> Receipt
with agentgovern.trace_agent(name="triage", version="1.2"):  # spans + records
    ...
agentgovern.instrument()                                     # detect and wire frameworks
```

Async first; every call has a sync wrapper. There is no function that returns a secret.

## 2. Local service

| Surface | Endpoints |
|---|---|
| Decisions | `POST /v1/evaluate`, `POST /access/v1/evaluation` (AuthZEN), batched `evaluations[]` |
| Approvals | `POST /v1/requests`, `GET /v1/requests/{id}[?wait=25s]`, `POST /v1/requests/{id}/answer`, `POST /v1/channels/{platform}/interactions` |
| Stops | `POST /v1/stops`, `GET /v1/stops/{id}`, signed trigger receiver |
| Record | `GET /healthz`; read-only query API under `/api/v1`: `/runs`, `/runs/{id}`, `/fleet`, `/compare`, `/anomalies`, `/attribution`; a published OpenAPI document and a generated typed client, drift-checked in CI |
| MCP | MCP server with `evaluate`, `explain`, `stop`, `status`; read-only record tools behind `mcp-serve` |

Loopback only by default, with a socket token for local producers. Answers are POSTs; GET never changes state.

## 3. Extension protocols

```python
class AdapterManifest(Model):                                     # agentgovern.adapter.v1, validated at load
    contract: Literal[1]; name: str; harness: HarnessName; kind: Literal["hook", "framework"]
    version: str; tested_versions: str                            # PEP 440 specifier
    capabilities: frozenset[str]                                  # "<stage>:<surface>", e.g. "guard:PreToolUse"
    known_gaps: frozenset[str]                                    # "<kind>:<what>", e.g. "event:PostToolBatch"

class HookAdapter(Protocol):                                      # bytes in, harness-native answer out
    manifest: AdapterManifest
    def classify(self, raw: bytes, ctx: RunContext) -> Inbound: ...      # ToolCall | Lifecycle | Unknown
    def to_action(self, raw: bytes, ctx: RunContext) -> Action: ...
    def answer(self, decision: Decision, surface: str) -> HookAnswer: ...  # guard mode only: stdout + exit code

class FrameworkAdapter(Protocol):                                 # framework objects in, Action out
    manifest: AdapterManifest
    def to_action(self, call: object, ctx: RunContext) -> Action: ...

class Channel(Protocol):
    name: str; can_answer: bool; assurance: str
    async def deliver(self, card: Card, claim: Claim | None) -> Delivery: ...

class CredentialBackend(Protocol):
    capabilities: frozenset[str]                                  # e.g. "atomic_issue"
    def resolve(self, ref: Reference) -> SecretHandle: ...        # never logged
    def health(self) -> Health: ...

class EgressDriver(Protocol):                                     # env | header | exchange
    def inject(self, issuance: Issuance, target: Target) -> None: ...

class StopExecutor(Protocol):
    layer: Literal["process", "credentials", "proxy", "sandbox", "hooks"]
    async def act(self, step: StopStep) -> Confirmation: ...      # confirmed | requested | unsupported | failed

class ApprovalStore(Protocol):                                    # the only way the approval stage touches state
    capabilities: frozenset[str]                                  # single_writer, multi_writer, cluster_safe
    def create_or_get_by_identity(self, req: Request) -> Request: ...   # idempotent within the dedup window
    def cas_status(self, request_id: str, expect: str, new: str) -> bool: ...  # first answer wins
    def issue_claim(self, request_id: str, channel: str, tier: int) -> Claim: ...
    def consume_claim(self, claim_id: str, secret: bytes) -> ClaimResult: ...  # atomic, single use
    def list_pending(self) -> list[Request]: ...
    def append_event(self, event: Event) -> int: ...              # monotonic, gapless seq
    def export_session(self, session_id: str) -> Iterator[Event]: ...

class Bus(Protocol):                                              # movement, never truth
    def publish(self, job: Job) -> None: ...                      # deliver | renotify | escalate | digest | expire
    def consume(self) -> Iterator[Job]: ...                       # at-least-once; consumers idempotent

class LedgerSink(Protocol):
    capabilities: frozenset[str]                                  # single_writer, cluster_safe, ...
    def append(self, event: Event) -> int: ...
    def head(self) -> Head: ...

class AttackDriver(Protocol):
    def run(self, invocation: Invocation) -> RunEnvelope: ...    # never sees the oracle

class Judge(Protocol):
    def score(self, item: JudgedItem, rubric: Rubric) -> Score: ...

class Oracle(Protocol):                                           # deterministic attack verdicts
    name: str; version: str; tier: Literal["calibrated", "reviewed", "experimental"]
    def verdict(self, case: Case, evidence: Evidence) -> Verdict: ...

class Witness(Protocol):                                          # effect observed outside the defended stack
    kind: Literal["fs", "sinkhole", "honey_credential", "process", "ledger", "human_surface"]
    def arm(self, run_id: str) -> None: ...
    def observed(self, effect: Effect) -> WitnessResult: ...

class Detector(Protocol):                                         # signals only, never enforcement
    name: str; version: str
    def scan(self, records: Iterable[Record]) -> list[Anomaly]: ...

class PolicyCompiler(Protocol):                                   # Cedar -> harness-native artifact
    target: str
    def compile(self, policy: Policy) -> Artifact: ...
    def drift(self, installed: bytes) -> list[Drift]: ...

class Signer(Protocol): ...                                       # PRD 20
```

## 4. Contract tests (the conformance kit)

| Contract | An implementation must |
|---|---|
| Intake adapter | Replay its golden fixtures; reject declared gaps explicitly; produce schema-valid Actions; be idempotent on re-delivery; a broken sample adapter must fail |
| Channel | Render from the one renderer; never answer when `can_answer` is false; verify platform signatures before parsing |
| Credential backend | Never log a value; fail closed on locked, absent, ambiguous and slow; declare and honour capability flags |
| Egress driver | Never widen audience or scope; never pass a client token through; enforce audience itself |
| Stop executor | Report confirmations truthfully; respect per-step timeouts; never report `confirmed` without evidence |
| Ledger sink | Pass chain vectors; crash-safe append; refuse unsupported capability requests at load |
| Approval store | Idempotent create; compare-and-set status; atomic single-use claims; gapless seq; durable commit before ack; exactly-once timer recovery |
| Bus | A redelivered job against a resolved request is a no-op; a lost job is an event; a second spool owner refuses to start |
| Attack driver | Return the run envelope; never receive the oracle; honour budgets and timeouts |
| Oracle | Pass the known-answer battery across versions; never score a no-op target `blocked` |
| Witness | Be healthy before a case and verified after; flag itself `witness_unavailable` rather than guess |
| Detector | Fire on its crafted fixture, stay silent on benign data, survive a mutation check; have a catalogue entry |
| Policy compiler | Round-trip: a decision from the compiled artifact equals the Cedar decision on the golden set |
| Any component | Fail closed under the fault matrix; emit only registered events and reason codes |

The kit ships as a pytest plugin with fakes (`FakeClock`, `MemoryLedger`, `MemoryChannel`, `FakeBackend`, `FakeExecutor`, `FakeModel`) so contributors test offline.

## 5. Published local protocols **(new)**

Documented and versioned so other tools can interoperate without importing agentgovern:

| Protocol | Covers |
|---|---|
| Daemon socket protocol | Framing, phases (`pre`, `post`, `event`, `ask`), the hook frame (`adapter`, `adapter_version`, `mode`, `observed_at`, `raw`, `spooled`), hook-error frames, the decision reply, deadlines, backpressure and the spool. Written down in [reference/socket-protocol.md](../reference/socket-protocol.md) |
| Credential channel | Resolve, issue, revoke; the reference and issuance contracts (`credref/1.0`, `issuance/1.0`) |
| Approval contracts | `approval-request/1.0`, `resolution/1.0`, the HTTP endpoints |
| Stop request and trigger | Stop request, signed trigger webhook, receipt and evidence schemas |
| Ledger and bundle format | Envelope, chain, checkpoints, bundle layout, conformance vectors |

Each is marked experimental until it has a written stability commitment, then follows [PRD 16](16-versioning-and-compatibility.md).

## 6. Stability

Contracts are additive within a major version: fields are added, never renumbered or repurposed; unknown fields are preserved. A breaking change needs a major version and a written note ([PRD 16](16-versioning-and-compatibility.md)).
