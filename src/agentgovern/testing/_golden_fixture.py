"""The ``golden_decisions`` pytest fixture (design/decide.md §17.2, Q23).

pytest loads this module with :mod:`agentgovern.testing.golden` when a test suite names that module
in ``pytest_plugins``. Only this module imports pytest, so the golden helpers, and ``agentgovern
check`` which calls them, work without it.
"""

from __future__ import annotations

import pytest

from agentgovern.testing.golden import GoldenDecisions


@pytest.fixture
def golden_decisions() -> GoldenDecisions:
    """The golden decision helpers: ``check``, ``record`` and ``replay`` (design/decide.md §17.2)."""
    return GoldenDecisions()
