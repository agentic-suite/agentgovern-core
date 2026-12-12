"""The decision engine, one per store (design/decide.md §3, §8, §16; design/intake.md §7.4).

Every intake path (daemon, library, LangGraph adapter) asks a :class:`Decider` and nothing else.
:func:`default_decider` gives the :class:`Engine` of a store, one per resolved store path in the
process.

:meth:`Engine.evaluate` is the pipeline (§3):

1. pre-checks: the policy snapshot (no valid policy fails closed), every pair known, session state;
2. one Cedar request per distinct pair: the action's pair and each shell segment;
3. phase A (owner policy) and phase B (gate set) per request; contributors beside them (§4.3);
4. combine (DE-2), then shape: fields, ``PolicyRef``, factors, explanation.

:meth:`Engine.decide` is the total form (§8): an exception is ``engine_unavailable``, a decision past
50 ms of evaluation is ``evaluation_timeout``, and ``[policy] on_error`` chooses deny or ask. It never
allows on error. Loading settings and policy and opening the collaborators is not evaluation, so it is
kept out of that budget (Q17).

The collaborators are seams, each with one owner: the policy source (``decide/policy/load.py``, 3.6),
the request builder (``decide/context.py``, 3.8) and the session reader (``decide/session.py``, 3.8).
Tests inject them. A store with no policy files decides with its ``[policy] posture`` preset (DE-11).
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Protocol, TypeVar

from agentgovern.action import load_vocabulary
from agentgovern.clock import Clock, SystemClock
from agentgovern.decide import failure
from agentgovern.decide.alternatives import BUDGET_NS as ALTERNATIVES_BUDGET_NS
from agentgovern.decide.alternatives import permitted_alternatives
from agentgovern.decide.candidate import Candidate, Contributor, Request, RuleKind, SessionState
from agentgovern.decide.combine import combine
from agentgovern.decide.shape import shape
from agentgovern.decision import Criticality, Decision, Outcome, PolicyRef

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.config import Config
    from agentgovern.context import RunContext
    from agentgovern.decide.cedar import Handles

#: A pair as the vocabulary spells it; anything else is never echoed into an explanation.
_PAIR = re.compile(r"\A[a-z_]+\.[a-z_]+\Z")

_T = TypeVar("_T")


def _cedar() -> ModuleType:
    """The Cedar module, imported on first use so ``import agentgovern`` stays light (D-78)."""
    from agentgovern.decide import cedar  # noqa: PLC0415 - lazy: the binding loads on first use

    return cedar


class Decider(Protocol):
    """``(action, ctx) -> Decision``. Deterministic; no model, network or randomness (DE-4)."""

    def decide(self, action: Action, ctx: RunContext) -> Decision: ...


@dataclass(frozen=True)
class Settings:
    """The config the engine reads, once per engine: ``[policy]`` and ``[vocabulary]``."""

    posture: str = "balanced"
    on_error: failure.OnError = "deny"
    environment: str = "unknown"
    disabled_domains: frozenset[str] = frozenset()
    #: Org risk overrides, ``"domain.verb" -> level`` (they only raise risk, D-84).
    risk: Mapping[str, Criticality] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: Config) -> Settings:
        return cls(
            posture=config.policy.posture,
            on_error=config.policy.on_error,
            environment=config.policy.environment,
            disabled_domains=frozenset(config.vocabulary.disabled_domains),
            risk=dict(sorted(config.vocabulary.risk.items())),
        )


# ---- seams ----------------------------------------------------------------------------------------


class Snapshot(Protocol):
    """A loaded policy, as the engine reads it. The loader's snapshot holds more (§9.5, §19)."""

    @property
    def policy(self) -> PolicyRef: ...

    @property
    def handles(self) -> Handles: ...

    @property
    def default(self) -> Outcome:
        """The manifest default for an action no owner rule decides: deny or ask (Q4)."""
        ...

    @property
    def declared(self) -> frozenset[str]:
        """Tool names in the declared-tool inventory (§6.3, Q12); empty when none are declared."""
        ...

    @property
    def shadow(self) -> bool:
        """The manifest says shadow: decisions are recorded as shadow and the caller sees them let through
        (0.1.0-M4, 4.3, DE-52; design/decision-controls.md §4.2)."""
        ...


@dataclass(frozen=True)
class Unavailable:
    """No valid policy: every call fails closed with ``code`` (DE-11, §9.5).

    ``policy`` is the reference the decisions carry: version ``unavailable`` and hash ``none`` before
    any load (Q14), or the failing files' hash after a failed one.
    """

    policy: PolicyRef
    code: str = "policy_unavailable"


@dataclass(frozen=True)
class Evaluation:
    """A decision with the pieces it was made from, for ``explain`` (0.1.0-M4, 4.1;
    design/decision-controls.md §3.3).

    ``snapshot`` and ``state`` are ``None`` on the paths that fail before they exist: no valid policy
    (``snapshot``) or an unreadable session store (``state``).
    """

    decision: Decision
    winner: Candidate
    candidates: tuple[Candidate, ...]
    snapshot: Snapshot | None
    state: SessionState | None


class PolicySource(Protocol):
    """Gives the current snapshot; asked once per decision (the reload check, Q13)."""

    def current(self) -> Snapshot | Unavailable: ...


class FixedSource:
    """A source whose snapshot never changes."""

    def __init__(self, snapshot: Snapshot | Unavailable) -> None:
        self._snapshot = snapshot

    def current(self) -> Snapshot | Unavailable:
        return self._snapshot


class RequestBuilder(Protocol):
    """Builds the Cedar request for one known pair of an action (§5.3, §6.2)."""

    def request(
        self, action: Action, ctx: RunContext, pair: str, state: SessionState, snapshot: Snapshot
    ) -> Request: ...


class SessionReader(Protocol):
    """Reads the agent's session state once per decision; raising means ``session_store_unavailable``."""

    def read(self, action: Action, ctx: RunContext) -> SessionState: ...


# ---- the engine -----------------------------------------------------------------------------------


@dataclass
class _Seen:
    """What one decision has learnt so far, so a failure carries the right policy and on_error."""

    on_error: failure.OnError = "deny"
    policy: PolicyRef | None = None
    loading_ns: int = 0  # time spent loading settings and policy and opening collaborators (Q17)


def _resolve(store: Path | None, env: Mapping[str, str]) -> Path:
    if store is None:
        from agentgovern.layout import resolve_store  # noqa: PLC0415 - lazy: the engine stays light

        store = resolve_store(flag=None, env=env, cwd=Path.cwd(), home=Path.home()).path
    return store.absolute()


def load_settings(store: Path, env: Mapping[str, str]) -> Settings:
    """The settings of ``store``: its config layered like every other command (PRD 16)."""
    from agentgovern.config import load_default  # noqa: PLC0415
    from agentgovern.layout import check_store_owner  # noqa: PLC0415

    check_store_owner(store)  # AP-79: nothing in another user's store is read
    config = load_default(cwd=Path.cwd(), home=Path.home(), env=env, flags={}, home_flag=store).config
    return Settings.from_config(config)


class Engine:
    """The decider of one store. Collaborators not given are opened from their owning modules on first
    use, inside :meth:`decide`, so a failure to open one fails that decision closed."""

    def __init__(  # noqa: PLR0913 - one keyword per seam a test may inject
        self,
        store: Path | None = None,
        *,
        settings: Settings | None = None,
        source: PolicySource | None = None,
        requests: RequestBuilder | None = None,
        session: SessionReader | None = None,
        contributors: Sequence[Contributor] = (),
        clock: Clock | None = None,
        env: Mapping[str, str] | None = None,
        alternatives: bool = True,
    ) -> None:
        self._alternatives = alternatives  # False: a deny gets no permitted alternatives (the bench's parts)
        self._store = store
        self._settings = settings
        self._source = source
        self._requests = requests
        self._session = session
        self._contributors = tuple(contributors)
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._env = dict(os.environ if env is None else env)
        self._lock = threading.Lock()

    @property
    def store(self) -> Path | None:
        """The store this engine decides for; ``None`` until it is resolved."""
        return self._store

    # ---- the total form ------------------------------------------------------------------------

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        """The Decision for ``action``. Never raises; never allows on error (§8, R-1)."""
        seen = _Seen()

        def on_failure(code: str) -> Decision:
            return failure.decision(code, on_error=seen.on_error, policy=seen.policy)

        return failure.total(
            lambda: self._evaluate(action, ctx, seen).decision,
            clock=self._clock,
            on_failure=on_failure,
            excluded_ns=lambda: seen.loading_ns,
        )

    def evaluate(self, action: Action, ctx: RunContext) -> Decision:
        """The pipeline alone: pure, records nothing, and may raise."""
        return self._evaluate(action, ctx, _Seen()).decision

    def evaluate_detailed(self, action: Action, ctx: RunContext) -> Evaluation:
        """:meth:`evaluate` with the winning and the losing candidates, for ``explain`` (M4, 4.1).

        The same code path as :meth:`evaluate`; may raise.
        """
        return self._evaluate(action, ctx, _Seen())

    def policy_source(self) -> PolicySource:
        """The policy source this engine decides with, opened on first use (§9.5). The holder of the
        ledger seeds it, writes its events and forces a reload through it (§10.4, §20). May raise."""
        return self._get_source(self._get_settings())

    # ---- the pipeline --------------------------------------------------------------------------

    def _loading(self, seen: _Seen, load: Callable[[], _T]) -> _T:
        """``load()``, its time kept out of the evaluation budget (Q17): loading is not evaluation."""
        start = self._clock.monotonic_ns()
        try:
            return load()
        finally:
            seen.loading_ns += self._clock.monotonic_ns() - start

    def _evaluate(self, action: Action, ctx: RunContext, seen: _Seen, *, enrich: bool = True) -> Evaluation:
        start = self._clock.monotonic_ns()
        found = self._decided(action, ctx, seen)
        if not (enrich and self._alternatives):
            return found
        spent = self._clock.monotonic_ns() - start - seen.loading_ns
        return self._enriched(action, ctx, found, seen, left_ns=failure.BUDGET_NS - spent)

    def _enriched(
        self, action: Action, ctx: RunContext, found: Evaluation, seen: _Seen, *, left_ns: int
    ) -> Evaluation:
        """Fill ``permitted_alternatives`` of a deny (0.1.0-M4, 4.14; design/decision-controls.md §6.3).

        Best effort and after ``shape()``: nothing but that one field changes, and nothing here raises. Each
        candidate is decided by this engine with ``enrich=False``, so it is never enriched in turn. The step
        gets the lesser of its own sub-budget and what is left of the evaluation budget, and its time is not
        counted against that budget: running out of it gives no alternatives, never an
        ``evaluation_timeout`` in place of the decision the policy made (M4-CR-DEC-2).
        """
        if found.decision.outcome is not Outcome.DENY or left_ns <= 0:
            return found
        start = self._clock.monotonic_ns()
        try:
            alternatives = permitted_alternatives(
                action,
                found,
                lambda candidate: self._evaluate(candidate, ctx, _Seen(), enrich=False).decision,
                monotonic_ns=self._clock.monotonic_ns,
                budget_ns=min(ALTERNATIVES_BUDGET_NS, left_ns),
            )
            if not alternatives:
                return found
            decision = found.decision.model_copy(update={"permitted_alternatives": alternatives})
            return Evaluation(decision, found.winner, found.candidates, found.snapshot, found.state)
        except Exception:  # an alternative is never worth failing a decision for
            return found
        finally:
            seen.loading_ns += self._clock.monotonic_ns() - start

    def _decided(self, action: Action, ctx: RunContext, seen: _Seen) -> Evaluation:
        settings = self._loading(seen, self._get_settings)
        on_error = seen.on_error = settings.on_error
        seen.policy = failure.unavailable_policy(settings.posture)
        snapshot = self._loading(seen, lambda: self._get_source(settings).current())
        seen.policy = snapshot.policy
        if isinstance(snapshot, Unavailable):
            lost = failure.candidate(snapshot.code, on_error=on_error)
            return Evaluation(shape(lost, policy=snapshot.policy), lost, (lost,), snapshot=None, state=None)

        known, candidates = self._pairs(action, settings)
        reader = self._loading(seen, self._get_session)
        try:
            prepare = getattr(reader, "prepare", None)  # opening the store is not evaluation (Q17)
            if callable(prepare):
                self._loading(seen, prepare)
            state = reader.read(action, ctx)
        except Exception:  # any read error (DE-7)
            candidates.append(failure.candidate("session_store_unavailable", on_error=on_error))
            return _evaluation(candidates, snapshot, None)

        for contributor in self._contributors:
            if contributor.first:
                candidates.extend(_contribute(contributor, action, ctx, state, on_error))
        if not any(c.outcome is Outcome.STOP for c in candidates):  # a stop ends evaluation (DE-6)
            cedar = self._loading(seen, _cedar)
            builder = self._loading(seen, lambda: self._get_requests(settings))
            for pair in known:
                request = builder.request(action, ctx, pair, state, snapshot)
                if request.pair != pair:
                    raise ValueError(f"the request builder answered {request.pair!r} for {pair!r}")
                found = cedar.evaluate(snapshot.handles, request, default=snapshot.default, on_error=on_error)
                candidates.extend(found)
            for contributor in self._contributors:
                if not contributor.first:
                    candidates.extend(_contribute(contributor, action, ctx, state, on_error))
        return _evaluation(candidates, snapshot, state)

    @staticmethod
    def _pairs(action: Action, settings: Settings) -> tuple[list[str], list[Candidate]]:
        """Known pairs to evaluate (distinct, sorted) and an ``unknown_action`` candidate per other one.

        The action's own pair and every shell segment are decided (M2-CR-NORM-20), so a segment that
        intake did not pick as the riskiest still counts, and an unknown action pair is never skipped.
        """
        vocabulary = load_vocabulary()
        on_error = settings.on_error
        pairs = {f"{action.action.domain}.{action.action.verb}"}
        unknown: list[Candidate] = []
        segments = action.resource.attributes.get("segments", [])
        if isinstance(segments, list) and all(isinstance(s, str) for s in segments):
            pairs.update(segments)
        else:  # not a list of pair strings: an invalid segment
            unknown.append(failure.candidate("unknown_action", on_error=on_error))
        known: list[str] = []
        for pair in sorted(pairs):
            domain, _, verb = pair.partition(".")
            if _PAIR.match(pair) and vocabulary.is_known(
                domain, verb, disabled_domains=settings.disabled_domains
            ):
                known.append(pair)
            else:
                shown = pair if _PAIR.match(pair) else None
                unknown.append(failure.candidate("unknown_action", on_error=on_error, pair=shown))
        return known, unknown

    # ---- collaborators, opened once ------------------------------------------------------------

    def _store_path(self) -> Path:
        if self._store is None:
            self._store = _resolve(None, self._env)
        return self._store

    def _get_settings(self) -> Settings:
        with self._lock:
            if self._settings is None:
                self._settings = load_settings(self._store_path(), self._env)
            return self._settings

    def _get_source(self, settings: Settings) -> PolicySource:
        with self._lock:
            if self._source is None:
                from agentgovern.decide.policy import load  # noqa: PLC0415 - owned by 3.6

                self._source = load.open_source(self._store_path(), settings, self._env)
            return self._source

    def _get_requests(self, settings: Settings) -> RequestBuilder:
        with self._lock:
            if self._requests is None:
                from agentgovern.decide import context  # noqa: PLC0415 - owned by 3.8

                self._requests = context.open_builder(self._store_path(), settings)
            return self._requests

    def _get_session(self) -> SessionReader:
        with self._lock:
            if self._session is None:
                from agentgovern.decide import session  # noqa: PLC0415 - owned by 3.8

                self._session = session.open_reader(self._store_path(), self._clock)
            return self._session


#: Candidate kinds a shadow policy may let through (design/decision-controls.md §4.2, owner decision C3): an
#: owner rule or the manifest default. A gate rule, an unknown action, a contributor and every failure still
#: enforce, whether it won the combination or only lost it to a stronger owner deny (M4-CR-DEC-1).
_SHADOWABLE = frozenset({RuleKind.OWNER, RuleKind.DEFAULT})


def _evaluation(candidates: list[Candidate], snapshot: Snapshot, state: SessionState | None) -> Evaluation:
    """Combine ``candidates`` (DE-2) and shape the winner; a shadow policy marks only a shadowable winner."""
    winner = combine(candidates)
    # A stronger owner deny can beat a gate ask, a gate.self_protect forbid, an unknown action or a failure
    # that is also against the call (M4-CR-DEC-1): none of those may be let through, so any one of them,
    # whether it won or lost, keeps the decision enforced.
    shadow = (
        snapshot.shadow
        and winner.kind in _SHADOWABLE
        and all(c.kind in _SHADOWABLE or c.outcome is Outcome.ALLOW for c in candidates)
    )
    decision = shape(winner, policy=snapshot.policy, shadow=shadow)
    return Evaluation(decision, winner, tuple(candidates), snapshot=snapshot, state=state)


def _contribute(
    contributor: Contributor, action: Action, ctx: RunContext, state: SessionState, on_error: failure.OnError
) -> list[Candidate]:
    try:
        return list(contributor.contribute(action, ctx, state))
    except Exception:  # a failing contributor fails closed with its own code (§4.3)
        return [failure.candidate(contributor.failure_code, on_error=on_error)]


# ---- one engine per store -------------------------------------------------------------------------

_ENGINES: dict[Path, Engine] = {}
_ENGINES_LOCK = threading.Lock()


def default_decider(store: Path | None = None) -> Engine:
    """The engine of ``store``, one per resolved store path in the process (§16).

    With no store it resolves one like library mode does (flag, ``AGENTGOVERN_HOME``, the nearest
    project ``.agentgovern/``, then the user store). It never raises: when the store cannot be resolved
    it gives an uncached engine whose decisions fail closed with ``engine_unavailable``.
    """
    try:
        key = _resolve(store, os.environ)
    except Exception:
        return Engine(store)
    with _ENGINES_LOCK:
        engine = _ENGINES.get(key)
        if engine is None:
            engine = _ENGINES[key] = Engine(key)
        return engine
