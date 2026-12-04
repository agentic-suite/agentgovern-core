"""Fixtures for the Claude Code hook client tests."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentgovern.layout import ensure_store
from tests.intake.claude_code.support import Daemon


@pytest.fixture
def env() -> Iterator[dict[str, str]]:
    d = Path(tempfile.mkdtemp(dir="/tmp", prefix="ag"))
    yield {"XDG_RUNTIME_DIR": str(d)}
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def daemon(env: dict[str, str]) -> Iterator[Daemon]:
    d = Daemon(env)
    yield d
    d.close()


@pytest.fixture
def store(tmp_path: Path) -> Path:
    path = tmp_path / ".agentgovern"
    ensure_store(path)
    return path
