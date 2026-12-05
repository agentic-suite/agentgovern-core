"""What a store with no policy files decides with: the posture preset (design/decide.md §9.1, Q3).

The tests that run the default decider on an empty store check that the preset applied and what it
decided. Each names the outcome the preset's rules give for its call, so an engine failure made under
the preset (``evaluation_timeout``, ``engine_unavailable`` and the rest of the fail-closed codes) or a
preset rule that changed fails the test instead of passing on the preset's ``PolicyRef`` alone.
"""

from __future__ import annotations

from agentgovern._version import __version__
from agentgovern.decide.failure import ON_ERROR_CODES
from agentgovern.decision import Decision, Outcome


def preset_pack(posture: str) -> str:
    """The start of the pack name every decision made with the ``posture`` preset carries."""
    return f"agentgovern.preset.{posture}@sha256:"


def assert_preset(decision: Decision, outcome: Outcome, posture: str = "balanced") -> None:
    """``decision`` was made with the ``posture`` preset, came out ``outcome``, and is not a failure."""
    assert decision.reason_code not in ON_ERROR_CODES, decision  # policy_unavailable is one of them
    assert decision.outcome is outcome, decision
    assert decision.policy is not None
    assert decision.policy.version == f"agentgovern-{__version__}"
    assert decision.policy.posture == posture
    assert any(p.startswith(preset_pack(posture)) for p in decision.policy.packs), decision.policy
