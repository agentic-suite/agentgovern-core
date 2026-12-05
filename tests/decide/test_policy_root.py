"""Where the policy lives (design/decide.md §9.1, Q2; 3.6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.config import ENV_EXCLUDED
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot, resolve_root

pytestmark = pytest.mark.req("DE-11")

STORE = Path("/srv/project/.agentgovern")


def test_the_environment_variable_wins_when_set() -> None:
    root = resolve_root(store=STORE, env={POLICY_PATH_ENV: "/etc/agentgovern/policy"})
    assert root == PolicyRoot(Path("/etc/agentgovern/policy"), "env")
    assert root.explicit


@pytest.mark.parametrize("env", [{}, {POLICY_PATH_ENV: ""}])
def test_otherwise_the_store_policy_directory(env: dict[str, str]) -> None:
    root = resolve_root(store=STORE, env=env)
    assert root == PolicyRoot(STORE / "policy", "store")
    assert not root.explicit


def test_the_variable_is_not_a_config_key() -> None:
    assert POLICY_PATH_ENV in ENV_EXCLUDED  # config.py:44 keeps it outside the config layers
