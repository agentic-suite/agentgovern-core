"""0.2 Command registry + CLI skeleton (X-1, X-9)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern import cli
from agentgovern.cli import COMMANDS, GROUPS, Command, CommandRegistry, main

pytestmark = pytest.mark.req("X-1", "X-9")

ROOT = Path(__file__).resolve().parents[1]

# Every group of PRD 19 §1, and a sample of its commands that must be registered.
PRD19_GROUPS = {
    "Setup": ["init", "uninstall", "doctor", "config explain", "channels", "selftest", "runbook", "demo"],
    "Decide": ["evaluate", "explain", "check", "posture diff", "pack validate", "policy sign", "backtest"],
    "Approve": ["ask", "approve", "deny", "pending", "checkpoint", "grant revoke", "conformance approvals"],
    "Credentials": ["credential ref", "credential run", "credential revoke", "credential posture"],
    "Supply chain": ["lock", "lock verify", "canary plant"],
    "Files": ["snapshots list", "restore"],
    "Stop": ["run", "attach", "stop", "pause", "quarantine", "kill", "resume", "journal verify"],
    "Record": ["verify", "redact", "rejects requeue", "purge", "export", "evidence", "evidence verify"],
    "Investigate": ["sessions", "replay", "tail", "search", "index", "mcp-serve", "compliance report"],
    "Attack": ["attack run", "attack pack lint", "attack registry sync", "attack cache stats"],
    "Service": ["serve", "release verify"],
}


def paths() -> set[str]:
    return {" ".join(c.path) for c in COMMANDS}


def test_every_prd19_group_is_registered() -> None:
    assert list(GROUPS) == list(PRD19_GROUPS)
    registered = paths()
    for group, names in PRD19_GROUPS.items():
        for name in names:
            assert name in registered, f"{group}: {name} not registered"


def test_help_lists_every_group(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for group in PRD19_GROUPS:
        assert f"{group}:" in out


def test_command_paths_are_unique() -> None:
    seen = [" ".join(c.path) for c in COMMANDS]
    assert len(seen) == len(set(seen))


def test_duplicate_command_name_is_rejected() -> None:
    reg = CommandRegistry()
    reg.add(Command(("verify",), "Record", "Verify the ledger."))
    with pytest.raises(ValueError, match="duplicate command"):
        reg.add(Command(("verify",), "Record", "Verify something else."))


def test_unknown_group_is_rejected() -> None:
    reg = CommandRegistry()
    with pytest.raises(ValueError, match="unknown group"):
        reg.add(Command(("x",), "Nope", "x"))


@pytest.mark.parametrize("cmd", sorted(paths()))
def test_every_command_has_help(cmd: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main([*cmd.split(), "--help"])
    assert exc.value.code == 0
    assert f"usage: agentgovern {cmd}" in capsys.readouterr().out


def test_unbuilt_command_exits_usage_and_claims_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["attack", "run", "--pack", "x"])
    assert code == 2
    err = capsys.readouterr().err
    assert "agentgovern attack run" in err
    assert "not built yet" in err
    assert "Nothing was run" in err


def test_group_without_subcommand_prints_its_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["credential"]) == 2
    assert "usage: agentgovern credential" in capsys.readouterr().out


# --- common flag scope rules (PRD 19 §1) ---------------------------------------------------


def flags_of(cmd: Command) -> set[str]:
    return set(cli.common_flags(cmd))


def test_yes_never_on_approvals_or_stop() -> None:
    for c in COMMANDS:
        if c.group in {"Approve", "Stop"}:
            assert "--yes" not in flags_of(c), " ".join(c.path)


def test_yes_only_on_setup_and_destructive_record() -> None:
    for c in COMMANDS:
        if "--yes" in flags_of(c):
            assert c.group in {"Setup", "Record"}, " ".join(c.path)
            if c.group == "Record":
                assert c.destructive, " ".join(c.path)


def test_json_on_every_read_command_and_dry_run_on_every_writer() -> None:
    for c in COMMANDS:
        f = flags_of(c)
        if c.read:
            assert "--json" in f, " ".join(c.path)
        if c.writes:
            assert "--dry-run" in f, " ".join(c.path)


def test_plain_and_no_color_everywhere() -> None:
    for c in COMMANDS:
        assert {"--plain", "--no-color"} <= flags_of(c)


def test_command_cannot_be_both_unscoped_yes_and_approval() -> None:
    with pytest.raises(ValueError, match="--yes"):
        Command(("approve",), "Approve", "Approve a request.", yes=True)


# --- generated completions and man page --------------------------------------------------


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
def test_completion_lists_every_top_level_command(shell: str) -> None:
    text = cli.completion(shell)
    for top in {c.path[0] for c in COMMANDS}:
        assert top in text


def test_completion_rejects_unknown_shell() -> None:
    with pytest.raises(ValueError, match="unsupported shell"):
        cli.completion("tcsh")


def test_manpage_lists_every_command() -> None:
    page = cli.manpage()
    assert page.startswith(".TH AGENTGOVERN 1")
    for c in COMMANDS:
        assert c.name.replace("-", "\\-") in page


def test_committed_assets_match_registry() -> None:
    for rel, text in cli.generated_assets().items():
        path = ROOT / rel
        assert path.read_text() == text, f"{rel} is stale: run `make generate`"


def test_yes_on_non_destructive_record_command_is_rejected() -> None:
    with pytest.raises(ValueError, match="destructive"):
        Command(("verify",), "Record", "Verify.", yes=True)


def test_write_generated_assets(tmp_path: Path) -> None:
    cli.write_generated_assets(str(tmp_path))
    for rel, text in cli.generated_assets().items():
        assert (tmp_path / rel).read_text() == text
