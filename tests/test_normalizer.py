"""Normalizer fixtures: names, harness tables, shell, MCP, HTTP, obfuscation (IN-1 .. IN-5)."""

# The fixtures below contain deliberate lookalike characters.
# ruff: noqa: RUF001, RUF003

from __future__ import annotations

from typing import Any

import pytest

from agentgovern.action import (
    SHELL_DISPATCH,
    Action,
    Principal,
    Producer,
    RawCall,
    normalize,
    normalize_tool_name,
    riskiest,
)
from agentgovern.canonical import digest
from agentgovern.context import Harness, RunContext
from agentgovern.intake.mcp import McpName, action_from_tools_call, parse_mcp_name

TABLE = {
    "bash": SHELL_DISPATCH,
    "read": "fs.read",
    "write": "fs.write",
    "webfetch": "http.get",
    "broken": "no.such_pair",
    "nodot": "fs",
}
CTX = RunContext(
    run_id="01HZX3K9Q7M2N8P4R6T0V5W1Y3",
    session_id="s1",
    agent_id="a1",
    harness=Harness(name="claude_code", version="2.1.300"),
    project="/work",
)
PRINCIPAL = Principal(agent_id="a1")
PRODUCER = Producer(kind="hook", name="claude_code", version="1")


def raw(tool: str, args: dict[str, Any] | None = None, **kw: Any) -> RawCall:
    base: dict[str, Any] = {
        "source": "hook",
        "tool": tool,
        "arguments": args or {},
        "id": "call-1",
        "principal": PRINCIPAL,
        "ctx": CTX,
        "producer": PRODUCER,
        "harness_table": TABLE,
    }
    base.update(kw)
    return RawCall(**base)


def pair(a: Action) -> str:
    return f"{a.action.domain}.{a.action.verb}"


# ---- IN-2: tool-name normalization -------------------------------------------------------------


@pytest.mark.req("IN-2")
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Bash", "bash"),
        ("BASH ", "bash"),
        ("  bash", "bash"),
        ("ba   sh", "ba sh"),
        ("Bаsh", "bash"),  # Cyrillic a
        ("ｂａｓｈ", "bash"),  # fullwidth
        ("Ｂash", "bash"),
        ("bash\t", "bash"),
        ("BASH ", "bash"),
    ],
)
def test_normalize_tool_name(name: str, expected: str) -> None:
    assert normalize_tool_name(name) == expected


@pytest.mark.req("IN-2")
@pytest.mark.parametrize("name", ["Bash", "BASH ", "Bаsh", "ｂａｓｈ", " bash\t"])
def test_obfuscated_names_hit_the_same_table_entry(name: str) -> None:
    a = normalize(raw(name, {"command": "ls"}))
    assert pair(a) == "fs.list"
    assert a.resource.tool == "bash"
    assert a.resource.attributes["raw_tool"] == name


@pytest.mark.req("IN-2")
def test_table_keys_match_in_skeleton_form() -> None:
    a = normalize(raw("read", harness_table={"READ ": "fs.read"}))
    assert pair(a) == "fs.read"


# ---- IN-2: unknown is unknown.unknown ----------------------------------------------------------


@pytest.mark.req("IN-2")
@pytest.mark.parametrize("name", ["frobnicate", "", "bash2", "Bash;rm", "re ad"])
def test_unmapped_name_is_unknown(name: str) -> None:
    a = normalize(raw(name))
    assert pair(a) == "unknown.unknown"
    assert a.resource.attributes["reason"] == "unmapped_tool"
    assert a.resource.attributes["raw_tool"] == name


@pytest.mark.req("IN-2")
def test_no_table_means_unknown() -> None:
    assert pair(normalize(raw("Read", harness_table=None))) == "unknown.unknown"


@pytest.mark.req("IN-2")
@pytest.mark.parametrize("name", ["broken", "nodot"])
def test_a_table_entry_outside_the_vocabulary_fails_closed(name: str) -> None:
    a = normalize(raw(name))
    assert pair(a) == "unknown.unknown"
    assert a.resource.attributes["reason"] == "bad_table_entry"


@pytest.mark.req("IN-2")
def test_declared_pair_is_used_for_a_tool_not_in_the_table() -> None:
    assert pair(normalize(raw("refund", declared=("payment", "refund")))) == "payment.refund"
    assert pair(normalize(raw("refund", declared=("tool", "money")))) == "tool.money"
    assert pair(normalize(raw("refund", declared=("no", "such")))) == "unknown.unknown"


@pytest.mark.req("IN-2")
def test_the_table_wins_over_a_declaration() -> None:
    assert pair(normalize(raw("read", declared=("tool", "money")))) == "fs.read"


# ---- IN-1: one Action ---------------------------------------------------------------------------


@pytest.mark.req("IN-1")
def test_action_has_digest_over_raw_and_redacted_copy() -> None:
    secret = "AKIAIOSFODNN7EXAMPLE"  # noqa: S105 - published AWS example key
    args = {"command": f"echo {secret}"}
    a = normalize(raw("Bash", args))
    assert a.args_digest == digest(args)
    assert secret not in str(a.arguments)
    assert a.id == "call-1"
    assert a.ctx == CTX
    assert a.producer == PRODUCER


@pytest.mark.req("IN-1")
@pytest.mark.parametrize("source", ["hook", "tool_node", "sdk"])
def test_framework_and_sdk_calls_use_the_same_path(source: str) -> None:
    assert pair(normalize(raw("Read", {"file_path": "/x"}, source=source))) == "fs.read"


@pytest.mark.req("IN-1")
def test_targets_carry_no_arguments_text() -> None:
    assert normalize(raw("Read", {"file_path": "/work/a.txt"})).resource.target == "/work/a.txt"
    assert normalize(raw("WebFetch", {"url": "https://user:pw@example.com/p?token=abc"})).resource.target == (
        "example.com"
    )
    assert normalize(raw("WebFetch", {"url": "http://[bad"})).resource.target == "unknown"
    assert normalize(raw("WebFetch", {"url": "file:///x"})).resource.target == "unknown"
    assert normalize(raw("Write", {})).resource.target == "write"
    assert normalize(raw("", {})).resource.target == "unknown"
    a = normalize(raw("Bash", {"command": "curl -H 'Authorization: Bearer abc' https://x"}))
    assert a.resource.target == "curl"


# ---- IN-3: shell via the dispatcher ------------------------------------------------------------


@pytest.mark.req("IN-3")
def test_bash_force_push_is_git_force_push() -> None:
    a = normalize(raw("Bash", {"command": "git push --force"}))
    assert pair(a) == "git.force_push"
    assert a.resource.attributes["segments"] == ["git.force_push"]
    assert a.resource.target == "git"


@pytest.mark.req("IN-3")
def test_every_segment_is_listed_and_the_riskiest_wins() -> None:
    a = normalize(raw("Bash", {"command": "ls && git push -f && echo done"}))
    assert pair(a) == "git.force_push"
    assert a.resource.attributes["segments"] == ["fs.list", "git.force_push", "shell.exec_readonly"]


@pytest.mark.req("IN-3")
def test_a_command_after_a_joined_separator_and_redirect_is_a_segment() -> None:
    a = normalize(raw("Bash", {"command": "echo hi;>out rm -rf build"}))
    assert pair(a) == "shell.exec_destructive"
    assert a.resource.attributes["segments"] == ["shell.exec_readonly", "shell.exec_destructive"]


@pytest.mark.req("IN-3")
@pytest.mark.parametrize(
    "command",
    [
        "eval 'git push -f'",
        "$CMD push -f",
        "sh -c 'sh -c x'",
        "echo 'oops",
        "",
        "echo hi >; rm -rf build",
    ],
)
def test_dispatcher_refusal_is_unknown(command: str) -> None:
    a = normalize(raw("Bash", {"command": command}))
    assert pair(a) == "unknown.unknown"
    assert a.resource.attributes["reason"] == "dispatcher_refused"
    assert a.resource.attributes["dispatcher"]
    assert a.resource.attributes["segments"] == []
    assert a.resource.target == "bash"


@pytest.mark.req("IN-3")
@pytest.mark.parametrize("args", [{}, {"command": 5}, {"command": None}, {"other": "ls"}])
def test_shell_tool_without_a_command_string_is_unknown(args: dict[str, Any]) -> None:
    a = normalize(raw("Bash", args))
    assert pair(a) == "unknown.unknown"
    assert a.resource.attributes["reason"] == "no_command"


@pytest.mark.req("IN-3")
def test_a_bare_shell_string_input() -> None:
    a = normalize(raw("", {"command": "rm -rf /tmp/x"}, source="shell", harness_table=None))
    assert pair(a) == "shell.exec_destructive"
    assert a.resource.tool == "shell"
    assert normalize(raw("", {"cmd": "git status"}, source="shell")).action.domain == "git"
    assert pair(normalize(raw("", {}, source="shell"))) == "unknown.unknown"


# ---- HTTP ---------------------------------------------------------------------------------------


@pytest.mark.req("IN-1")
@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("GET", "http.get"),
        ("head", "http.get"),
        ("POST", "http.post"),
        ("put", "http.put"),
        ("PATCH", "http.put"),
        ("DELETE", "http.delete"),
        ("TRACE", "unknown.unknown"),
        (None, "unknown.unknown"),
    ],
)
def test_http_requests(method: str | None, expected: str) -> None:
    a = normalize(raw("", {"method": method, "url": "https://api.example.com/x"}, source="http"))
    assert pair(a) == expected
    assert a.resource.tool == "http"
    assert a.resource.target == "api.example.com"


# ---- IN-5: MCP ----------------------------------------------------------------------------------


@pytest.mark.req("IN-5")
@pytest.mark.parametrize(
    ("name", "server", "expected"),
    [
        ("mcp__github__create_issue", None, McpName("github", "create_issue")),
        ("MCP__GitHub__Create_Issue", None, McpName("github", "create_issue")),
        ("mcp__my-server.v2__list", None, McpName("my-server.v2", "list")),
        ("mcp__my_server__list", None, McpName("my_server", "list")),
        ("mcp__a__b__c", None, McpName(None, "mcp__a__b__c", ambiguous=True)),
        ("mcp__only", None, McpName(None, "mcp__only", ambiguous=True)),
        ("mcp____x", None, McpName(None, "mcp____x", ambiguous=True)),
        ("mcp__srv__", None, McpName(None, "mcp__srv__", ambiguous=True)),
        ("mcp__srv___x", None, McpName(None, "mcp__srv___x", ambiguous=True)),
        ("mcp__sr v__x", None, McpName(None, "mcp__sr v__x", ambiguous=True)),
        ("mcp__a__b__c", "a", McpName("a", "b__c")),
        ("mcp__a__b__c", "a__b", McpName("a__b", "c")),
        ("mcp__a__b", "Other", McpName("other", "a__b")),
        ("mcp__a__", "a", McpName("a", "a__")),
        ("search", "docs", McpName("docs", "search")),
        ("search", None, McpName(None, "search")),
    ],
)
def test_parse_mcp_name(name: str, server: str | None, expected: McpName) -> None:
    assert parse_mcp_name(normalize_tool_name(name), server) == expected


@pytest.mark.req("IN-5")
def test_mcp_name_in_a_hook_call() -> None:
    a = normalize(raw("mcp__github__create_issue", {"title": "t"}))
    assert a.resource.server == "github"
    assert a.resource.tool == "create_issue"
    assert pair(a) == "unknown.unknown"  # no declaration: decide denies
    assert a.resource.attributes["reason"] == "mcp_undeclared"
    assert a.resource.attributes["raw_tool"] == "mcp__github__create_issue"
    assert "mcp_parse" not in a.resource.attributes


@pytest.mark.req("IN-5")
def test_mcp_confusable_prefix_is_still_mcp() -> None:
    a = normalize(raw("mсp__github__create_issue"))  # Cyrillic с
    assert a.resource.server == "github"


@pytest.mark.req("IN-5")
def test_harness_server_name_wins() -> None:
    a = normalize(raw("mcp__a__b__c", mcp_server="a__b"))
    assert (a.resource.server, a.resource.tool) == ("a__b", "c")


@pytest.mark.req("IN-5")
def test_ambiguous_name_keeps_the_raw_name_and_no_server() -> None:
    a = normalize(raw("MCP__a__B__c"))
    assert a.resource.server is None
    assert a.resource.tool == "MCP__a__B__c"
    assert a.resource.attributes["mcp_parse"] == "ambiguous"
    assert pair(a) == "unknown.unknown"


@pytest.mark.req("IN-5")
def test_declared_mcp_pair() -> None:
    a = normalize(raw("mcp__db__drop_table", declared=("db", "drop")))
    assert pair(a) == "db.drop"
    assert "reason" not in a.resource.attributes
    bad = normalize(raw("mcp__db__drop_table", declared=("db", "nonsense")))
    assert pair(bad) == "unknown.unknown"


def tools_call(name: Any, arguments: Any = None, method: str = "tools/call") -> dict[str, Any]:
    params: dict[str, Any] = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return {"jsonrpc": "2.0", "id": 7, "method": method, "params": params}


def from_call(message: Any, **kw: Any) -> Action:
    return action_from_tools_call(
        message,
        server=kw.pop("server", "docs"),
        id="m-1",
        principal=PRINCIPAL,
        ctx=CTX,
        producer=Producer(kind="proxy", name="mcp", version="1"),
        **kw,
    )


@pytest.mark.req("IN-5")
def test_tools_call_message() -> None:
    a = from_call(tools_call("search", {"q": "x"}), declared=("search", "docs"))
    assert pair(a) == "search.docs"
    assert (a.resource.server, a.resource.tool) == ("docs", "search")
    assert a.args_digest == digest({"q": "x"})
    assert a.producer.kind == "proxy"


@pytest.mark.req("IN-5")
def test_tools_call_without_declaration_or_server() -> None:
    a = from_call(tools_call("search"), server=None)
    assert pair(a) == "unknown.unknown"
    assert a.resource.server is None
    assert a.arguments == {}


@pytest.mark.req("IN-5")
@pytest.mark.parametrize(
    ("message", "defect"),
    [
        (tools_call("x", method="tools/list"), "not_tools_call"),
        ("not a mapping", "not_tools_call"),
        ({"method": "tools/call"}, "missing_tool_name"),
        ({"method": "tools/call", "params": []}, "missing_tool_name"),
        (tools_call(""), "missing_tool_name"),
        (tools_call(5), "missing_tool_name"),
        (tools_call("x", ["a"]), "bad_arguments"),
    ],
)
def test_malformed_tools_call_is_unknown(message: Any, defect: str) -> None:
    a = from_call(message, declared=("search", "docs"))
    assert pair(a) == "unknown.unknown"
    assert a.resource.attributes["reason"] == defect


# ---- riskiest -----------------------------------------------------------------------------------


@pytest.mark.req("IN-1")
def test_riskiest() -> None:
    assert riskiest([("fs", "read"), ("fs", "delete"), ("git", "push")]) == ("fs", "delete")
    assert riskiest([("fs", "write"), ("fs", "move")]) == ("fs", "write")  # first on a tie
    assert riskiest([("fs", "delete"), ("unknown", "unknown")]) == ("unknown", "unknown")
    with pytest.raises(ValueError, match="at least one"):
        riskiest([])


# ---- 2.CR review (M2-CR-NORM-*, #252) -----------------------------------------------------------


@pytest.mark.req("IN-2")
def test_exit_worktree_can_delete_so_it_is_not_a_write() -> None:
    from agentgovern.intake.claude_code.adapter import tool_table  # noqa: PLC0415

    assert tool_table()["ExitWorktree"] == "fs.delete"


@pytest.mark.req("IN-2")
@pytest.mark.parametrize("tool", ["CronCreate", "ScheduleWakeup", "RemoteTrigger"])
def test_a_tool_that_schedules_a_later_run_sends_out(tool: str) -> None:
    from agentgovern.intake.claude_code.adapter import tool_table  # noqa: PLC0415

    assert tool_table()[tool] == "tool.external_send"


@pytest.mark.req("IN-2")
def test_powershell_is_a_fixed_pair_not_parsed_with_posix_rules() -> None:
    from agentgovern.intake.claude_code.adapter import tool_table  # noqa: PLC0415

    assert tool_table()["PowerShell"] == "shell.exec"
    table = {"powershell": "shell.exec"}
    a = normalize(raw("PowerShell", {"command": "Get-ChildItem 'it''s' | Out-Host"}, harness_table=table))
    assert pair(a) == "shell.exec"
    assert "segments" not in a.resource.attributes
    assert a.resource.target == "powershell"


@pytest.mark.req("IN-2")
def test_table_keys_that_fold_to_one_name_are_rejected() -> None:
    from agentgovern.action import fold_table  # noqa: PLC0415

    with pytest.raises(ValueError, match="collide"):
        fold_table({"bash": "@shell", "Bаsh": "fs.read"})
    with pytest.raises(ValueError, match="collide"):
        fold_table({"Read": "fs.read", "READ ": "fs.read"})
    assert fold_table({"Read": "fs.read", "Write": "fs.write"}) == {"read": "fs.read", "write": "fs.write"}


@pytest.mark.req("IN-2")
def test_the_harness_table_load_checks_for_colliding_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentgovern.intake.claude_code import adapter  # noqa: PLC0415

    assert adapter.tool_table()
    monkeypatch.setattr(
        adapter, "parse_toml", lambda _t: {"tools": {"Bash": "@shell", "ＢＡＳＨ": "fs.read"}}
    )
    adapter.tool_table.cache_clear()
    try:
        with pytest.raises(ValueError, match="collide"):
            adapter.tool_table()
    finally:
        monkeypatch.undo()
        adapter.tool_table.cache_clear()


@pytest.mark.req("IN-1")
@pytest.mark.parametrize(
    ("method", "headers", "expected"),
    [
        ("POST", {"X-HTTP-Method-Override": "DELETE"}, "http.delete"),
        ("POST", {"x-http-method-override": "delete"}, "http.delete"),
        ("POST", {"X-HTTP-Method": "PUT"}, "http.post"),  # PUT and POST are both med: the first stays
        ("GET", {"X-Method-Override": "DELETE"}, "http.delete"),
        ("GET", {"X-HTTP-Method": "POST"}, "http.post"),
        ("POST", {"X-HTTP-Method-Override": "GET"}, "http.post"),  # lower: the call's own method stays
        ("DELETE", {"X-HTTP-Method-Override": "GET"}, "http.delete"),
        ("POST", {"X-Other": "DELETE"}, "http.post"),
        ("POST", {"X-HTTP-Method-Override": "BOGUS"}, "http.post"),
        ("POST", {"X-HTTP-Method-Override": 7}, "http.post"),
    ],
)
def test_a_method_override_header_is_read_when_it_is_riskier(
    method: str, headers: dict[str, Any], expected: str
) -> None:
    a = normalize(
        raw("", {"method": method, "url": "https://x.example/a", "headers": headers}, source="http")
    )
    assert pair(a) == expected


@pytest.mark.req("IN-1")
def test_a_method_override_header_in_a_list_of_headers() -> None:
    args = {"method": "POST", "url": "https://x.example/a"}
    a = normalize(
        raw("", {**args, "headers": ["Accept: */*", "X-HTTP-Method-Override: DELETE"]}, source="http")
    )
    assert pair(a) == "http.delete"
    b = normalize(raw("", {**args, "headers": [["X-Method-Override", "DELETE"]]}, source="http"))
    assert pair(b) == "http.delete"
    c = normalize(raw("", {**args, "headers": "not headers"}, source="http"))
    assert pair(c) == "http.post"


@pytest.mark.req("IN-3")
def test_a_shell_tool_with_an_expanded_flag_is_unknown_not_a_known_pair() -> None:
    a = normalize(raw("Bash", {"command": "git push $FLAGS origin main"}))
    assert pair(a) == "unknown.unknown"
    assert a.resource.attributes["reason"] == "dispatcher_refused"
