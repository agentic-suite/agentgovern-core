"""The real Claude Code hook client against the real daemon (2.3 with 2.5, IN-8, IN-12)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from agentgovern.config import Capture, Config
from agentgovern.decide.engine import NoPolicyDecider
from agentgovern.intake import hookclient
from agentgovern.intake.claude_code.adapter import ClaudeCodeAdapter
from agentgovern.service.daemon import configured_adapters
from tests.intake.claude_code.synthetic import pre_tool
from tests.intake.hook_support import Daemon

pytestmark = pytest.mark.req("IN-8", "IN-12")


def test_the_hook_client_is_answered_by_the_daemon_and_the_deny_is_recorded(rt: Path, tmp_path: Path) -> None:
    store = tmp_path / "s"
    with Daemon(store, decider=NoPolicyDecider(), adapters=None) as d:
        out, err = io.StringIO(), io.StringIO()
        code = hookclient.main(
            ["claude_code", "guard", "--store", str(store), "--deadline-ms", "5000"],
            stdin=io.BytesIO(json.dumps(pre_tool()).encode()),
            stdout=out,
            stderr=err,
            env=dict(os.environ),
        )
    assert code == 0, err.getvalue()
    answer = json.loads(out.getvalue())
    assert answer["hookSpecificOutput"]["permissionDecision"] == "deny"
    denied = [r for r in d.records() if r["type"] == "agentgovern.denied.v1"]
    assert len(denied) == 1
    assert not (store / "spool" / "hook").exists() or not list((store / "spool" / "hook").glob("*.frame"))


def test_the_daemon_builds_claude_code_from_the_store_capture_settings() -> None:
    config = Config(capture=Capture(privacy="full", capture_prompts=True))
    registry = configured_adapters(config, lambda text: "hmac-sha256:" + "0" * 64)
    adapter = registry.get("claude_code")
    assert isinstance(adapter, ClaudeCodeAdapter)
    assert adapter is not registry.get("langgraph")
    from agentgovern.intake.claude_code.adapter import ADAPTER  # noqa: PLC0415

    assert adapter is not ADAPTER
