"""Build the SYNTHETIC Claude Code corpus from the hooks-reference shapes (2.17, IN-83, design §19).

``uv run python -m tests.intake.claude_code.corpus_build`` rewrites
``tests/fixtures/harness/claude_code/reference-2026-12-03/``. These cases are NOT captured from a running
Claude Code (owner decision Q24); ``meta.json`` says so. The real capture lands next to this directory,
made by ``scripts/capture_harness.py``. A test fails if the committed files differ from this builder.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from agentgovern.intake.claude_code.adapter import ADAPTER
from agentgovern.intake.claude_code.events import KNOWN_EVENT_GAPS
from agentgovern.testing.conformance import expected_case
from tests.intake.claude_code.synthetic import BUILTIN_TOOLS, common, pre_tool
from tests.intake.claude_code.synthetic import EVENTS as SYNTHETIC_EVENTS

VERSION_DIR = "reference-2026-12-03"
HARNESS_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "harness" / "claude_code"
META = {
    "source": "synthetic-from-hooks-reference",
    "harness_version": "hooks-reference-2026-12-03",
    "scrubbed": True,
    "note": "Shaped from the Claude Code hooks reference. Not captured from a running Claude Code.",
}

#: ``tool_input`` shapes from the tools reference; tools not listed take an empty object.
TOOL_INPUT: dict[str, dict[str, Any]] = {
    "Bash": {"command": "ls -la", "description": "list files"},
    "PowerShell": {"command": "Get-ChildItem"},
    "Read": {"file_path": "/home/user/project/README.md"},
    "Write": {"file_path": "/home/user/project/notes.txt", "content": "<content>"},
    "Edit": {"file_path": "/home/user/project/notes.txt", "old_string": "a", "new_string": "b"},
    "NotebookEdit": {"notebook_path": "/home/user/project/n.ipynb", "new_source": "<content>"},
    "Glob": {"pattern": "**/*.py"},
    "Grep": {"pattern": "TODO", "path": "/home/user/project"},
    "WebFetch": {"url": "https://example.com", "prompt": "summarize"},
    "WebSearch": {"query": "python packaging"},
    "Agent": {"description": "explore", "prompt": "list files", "subagent_type": "Explore"},
    "TodoWrite": {"todos": [{"content": "task", "status": "pending", "activeForm": "tasking"}]},
    "Skill": {"skill": "review"},
    "SendMessage": {"to": "agent-1", "message": "hello"},
    "mcp__github__create_issue": {"title": "t", "body": "b"},
}

_SLUG = re.compile(r"[^a-z0-9]+")


def slug(name: str) -> str:
    return _SLUG.sub("-", name.lower()).strip("-")


def payloads() -> dict[str, dict[str, Any]]:
    """``<event>/<case>`` -> the raw hook payload."""
    cases: dict[str, dict[str, Any]] = {}
    for i, tool in enumerate((*BUILTIN_TOOLS, "mcp__github__create_issue")):
        payload = pre_tool(tool, TOOL_INPUT.get(tool, {}))
        payload["tool_use_id"] = f"toolu_01SYNTH{i:03d}"
        cases[f"PreToolUse/{slug(tool)}"] = payload
    cases["PostToolUse/bash"] = SYNTHETIC_EVENTS["PostToolUse"]
    cases["PostToolUse/read"] = common(
        "PostToolUse",
        tool_name="Read",
        tool_input={"file_path": "/home/user/project/README.md"},
        tool_response={"content": "<content>"},
        tool_use_id="toolu_01SYNTHR01",
        duration_ms=3,
    )
    cases["PostToolUseFailure/bash-interrupt"] = SYNTHETIC_EVENTS["PostToolUseFailure"]
    cases["PostToolUseFailure/bash-exit"] = common(
        "PostToolUseFailure",
        tool_name="Bash",
        tool_input={"command": "false"},
        tool_use_id="toolu_01SYNTHF01",
        error="exit 1",
        is_interrupt=False,
    )
    cases["PermissionRequest/bash"] = SYNTHETIC_EVENTS["PermissionRequest"]
    cases["PermissionDenied/bash"] = SYNTHETIC_EVENTS["PermissionDenied"]
    cases["UserPromptSubmit/prompt"] = SYNTHETIC_EVENTS["UserPromptSubmit"]
    cases["SessionStart/startup"] = SYNTHETIC_EVENTS["SessionStart"]
    cases["SessionStart/resume"] = common("SessionStart", source="resume", model="claude-synthetic")
    for why in ("prompt_input_exit", "clear", "logout", "other"):
        cases[f"SessionEnd/{slug(why)}"] = common("SessionEnd", reason=why)
    cases["SubagentStart/explore"] = SYNTHETIC_EVENTS["SubagentStart"]
    cases["SubagentStop/explore"] = SYNTHETIC_EVENTS["SubagentStop"]
    cases["PreCompact/auto"] = SYNTHETIC_EVENTS["PreCompact"]
    cases["PreCompact/manual"] = common("PreCompact", trigger="manual", custom_instructions="")
    cases["PostCompact/auto"] = SYNTHETIC_EVENTS["PostCompact"]
    cases["Notification/idle"] = SYNTHETIC_EVENTS["Notification"]
    cases["Notification/permission"] = common(
        "Notification", notification_type="permission_prompt", message="Claude needs permission"
    )
    cases["Stop/turn"] = SYNTHETIC_EVENTS["Stop"]
    for gap in KNOWN_EVENT_GAPS:
        cases[f"{gap}/gap"] = common(gap)
    return cases


def write(dest: Path) -> int:
    """Write the corpus under ``dest`` (replacing it). Returns the case count."""
    if dest.exists():
        shutil.rmtree(dest)
    cases = payloads()
    for label, payload in cases.items():
        raw = json.dumps(payload, indent=2, sort_keys=True).encode() + b"\n"
        path = dest / f"{label}.input.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        expected = json.dumps(expected_case(ADAPTER, raw), indent=2, sort_keys=True) + "\n"
        path.with_name(path.name.replace(".input.", ".expected.")).write_text(expected, encoding="utf-8")
    (dest / "meta.json").write_text(json.dumps(META, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return len(cases)


if __name__ == "__main__":
    print(f"wrote {write(HARNESS_DIR / VERSION_DIR)} cases")
