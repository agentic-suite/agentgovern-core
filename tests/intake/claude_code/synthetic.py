"""SYNTHETIC Claude Code hook inputs. NOT CAPTURED from a running Claude Code.

Shaped from the hooks reference (code.claude.com/docs/en/hooks, re-checked 2026-12-03, design §3). The
real captured corpus is item 2.17; owner decision Q24: Claude Code is not run live in 0.1.0. These are
this adapter's own unit fixtures and prove nothing about a real harness.
"""

from __future__ import annotations

import json
import random
from typing import Any

from agentgovern.context import Harness, HarnessName, RunContext, new_ulid

SYNTHETIC = True

#: Every built-in tool name in the Claude Code tools reference (2026-12-03). MCP tools are separate.
BUILTIN_TOOLS: tuple[str, ...] = (
    "Agent", "Artifact", "AskUserQuestion", "Bash", "CronCreate", "CronDelete", "CronList", "Edit",
    "EndConversation", "EnterPlanMode", "EnterWorktree", "ExitPlanMode", "ExitWorktree", "Glob", "Grep",
    "ListAgents", "ListMcpResourcesTool", "ListPlugins", "ListSkills", "LSP", "Monitor", "NotebookEdit",
    "PowerShell", "propose_skills", "PushNotification", "Read", "ReadMcpResourceTool", "RemoteTrigger",
    "REPL", "ReportFindings", "ScheduleWakeup", "SearchPlugins", "SearchSkills", "SendFeedback",
    "SendMessage", "SendUserFile", "ShareOnboardingGuide", "Skill", "SubagentHandback",
    "SuggestPluginInstall", "SuggestSkills", "TaskCreate", "TaskGet", "TaskList", "TaskOutput",
    "TaskStop", "TaskUpdate", "TodoWrite", "ToolSearch", "WaitForMcpServers", "WebFetch", "WebSearch",
    "Workflow", "Write",
)  # fmt: skip

SESSION = "11111111-2222-3333-4444-555555555555"


def ctx(agent_id: str = "agent-1") -> RunContext:
    return RunContext(
        run_id=new_ulid(1_700_000_000_000, random.Random(7)),  # noqa: S311 - a fixed seed, deterministic id
        session_id=SESSION,
        agent_id=agent_id,
        harness=Harness(name=HarnessName.CLAUDE_CODE, version="2.1.300"),
        project="/home/user/project",
    )


def common(event: str, **extra: Any) -> dict[str, Any]:
    return {
        "session_id": SESSION,
        "transcript_path": "/home/user/.claude/projects/p/t.jsonl",
        "cwd": "/home/user/project",
        "permission_mode": "default",
        "hook_event_name": event,
        **extra,
    }


def raw(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj).encode()


def pre_tool(tool: str = "Bash", tool_input: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    return common(
        "PreToolUse",
        tool_name=tool,
        tool_input={"command": "ls -la"} if tool_input is None else tool_input,
        tool_use_id="toolu_01SYNTH",
        **extra,
    )


EVENTS: dict[str, dict[str, Any]] = {
    "PreToolUse": pre_tool(),
    "PermissionRequest": common("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"}),
    "PostToolUse": common(
        "PostToolUse",
        tool_name="Bash",
        tool_input={"command": "ls -la"},
        tool_response={"stdout": "x", "stderr": ""},
        tool_use_id="toolu_01SYNTH",
        duration_ms=12,
    ),
    "PostToolUseFailure": common(
        "PostToolUseFailure",
        tool_name="Bash",
        tool_input={"command": "false"},
        tool_use_id="toolu_01SYNTH",
        error="exit 1 token=sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        is_interrupt=True,
    ),
    "PermissionDenied": common(
        "PermissionDenied",
        tool_name="Bash",
        tool_input={"command": "rm -rf /"},
        tool_use_id="toolu_01SYNTH",
        reason="[Irreversible Local Destruction]",
    ),
    "UserPromptSubmit": common("UserPromptSubmit", prompt="please refactor the parser"),
    "SessionStart": common("SessionStart", source="startup", model="claude-synthetic"),
    "SessionEnd": common("SessionEnd", reason="prompt_input_exit"),
    "SubagentStart": common("SubagentStart", agent_id="sub-1", agent_type="Explore"),
    "SubagentStop": common("SubagentStop", agent_id="sub-1", agent_type="Explore", stop_hook_active=False),
    "PreCompact": common("PreCompact", trigger="auto", custom_instructions=""),
    "PostCompact": common("PostCompact", trigger="auto", compact_summary="the summary text"),
    "Notification": common("Notification", notification_type="idle_prompt", message="Claude is waiting"),
    "Stop": common("Stop", stop_hook_active=False, last_assistant_message="all done"),
}
