"""What a store with no policy files decides with: the posture preset (design/decide.md §9.1, Q3).

The tests that run the default decider on an empty store check that the preset applied, not the
outcome. The outcome is not the loader's: it is ``engine_unavailable`` while the session reader (3.8)
is a stub, the manifest default once it lands (``default_ask`` for ``balanced``), and what the
preset's rules say once they are written (3.10).
"""

from __future__ import annotations

from agentgovern._version import __version__
from agentgovern.decision import Decision


def preset_pack(posture: str) -> str:
    """The start of the pack name every decision made with the ``posture`` preset carries."""
    return f"agentgovern.preset.{posture}@sha256:"


def assert_preset(decision: Decision, posture: str = "balanced") -> None:
    """``decision`` was made with the ``posture`` preset, and not refused for a missing policy."""
    assert decision.reason_code != "policy_unavailable", decision
    assert decision.policy is not None
    assert decision.policy.version == f"agentgovern-{__version__}"
    assert decision.policy.posture == posture
    assert any(p.startswith(preset_pack(posture)) for p in decision.policy.packs), decision.policy
