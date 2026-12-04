"""Shared pytest configuration."""

from __future__ import annotations

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "req(*ids): PRD 05 requirement ids this test covers")
    config.addinivalue_line("markers", "soak: the 10-minute intake soak; runs only with AGENTGOVERN_SOAK=1")
