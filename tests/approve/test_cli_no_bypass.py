"""6.15 The search of the CLI finds no approval bypass flag (AP-25, AP-26; design/approve.md §13).

The acceptance of 6.15. The test walks the command registry and the parser built from it, and scans the
source for option definitions. It must fail when someone adds a bypass, so each check is also run against a
copy of the registry (and a copy of the source) that has one injected.
"""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterable
from pathlib import Path

import pytest

from agentgovern import cli
from agentgovern.approve.guard import BANNED_FLAGS, BANNED_STEMS
from agentgovern.cli import Command, common_flags

pytestmark = pytest.mark.req("AP-25", "AP-26")

SRC = Path(cli.__file__).resolve().parent
#: The Approve group is every command under it. ``channels`` is listed in Setup but is the approval channel
#: view, and 6.15 names it, so it is searched too.
ALSO_SEARCHED: frozenset[tuple[str, ...]] = frozenset({("channels",)})
NAMED_BY_THE_TICKET = (
    ("ask",),
    ("approve",),
    ("deny",),
    ("pending",),
    ("checkpoint",),
    ("grant", "list"),
    ("grant", "revoke"),
    ("approvers", "init"),
    ("channels",),
    ("conformance", "approvals"),
)
#: The only places a bypass-shaped flag string may appear in source: the generic ``--yes`` machinery of
#: ``cli.py``, which a ``Command`` may switch on only for Setup and destructive Record commands (one entry in
#: ``common_flags`` and one in the help table), and the banned list in ``approve/guard.py``.
ALLOWED_DEFINITIONS: dict[tuple[str, str], int] = {
    ("cli.py", "--yes"): 2,
    # The banned list itself, once per flag, in its one home.
    **{("approve/guard.py", flag): 1 for flag in sorted(BANNED_FLAGS)},
}


# ---------------------------------------------------------------------------- the walk


def searched(commands: Iterable[Command]) -> list[Command]:
    return [c for c in commands if c.group == "Approve" or c.path in ALSO_SEARCHED]


def banned(option: str) -> bool:
    flag = option.split("=", 1)[0].lower()
    return flag in BANNED_FLAGS or any(stem in flag for stem in BANNED_STEMS)


def option_strings(parser: argparse.ArgumentParser, path: tuple[str, ...]) -> list[str]:
    """Every option string of every parser on the way to ``path``, the last one included."""
    found = [opt for action in parser._actions for opt in action.option_strings]
    for part in path:
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or part not in subs[0].choices:
            raise AssertionError(f"the parser has no subcommand {part!r} on the way to {' '.join(path)}")
        parser = subs[0].choices[part]
        found += [opt for action in parser._actions for opt in action.option_strings]
    return found


def offences(commands: tuple[Command, ...], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every bypass found for ``commands``: in the registry entry, in its flag set, and in the real parser."""
    monkeypatch.setattr(cli, "COMMANDS", commands)
    parser = cli.build_parser()
    found: list[str] = []
    for cmd in searched(commands):
        if cmd.yes:
            found.append(f"{cmd.name}: registered with yes=True")
        registry_flags = [*common_flags(cmd), *(f for f, _ in cmd.options), *(f for f, _, _ in cmd.values)]
        found += [f"{cmd.name}: registry flag {f}" for f in registry_flags if banned(f)]
        found += [f"{cmd.name}: parser option {o}" for o in option_strings(parser, cmd.path) if banned(o)]
    return found


def scan_source(root: Path) -> dict[tuple[str, str], int]:
    """Option definitions in ``root``: each string constant that is a banned flag, by file and flag."""
    hits: dict[tuple[str, str], int] = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                flag = node.value.split("=", 1)[0]
                if flag in BANNED_FLAGS:
                    key = (path.relative_to(root).as_posix(), flag)
                    hits[key] = hits.get(key, 0) + 1
    return hits


def bad(
    path: str,
    *,
    writes: bool = False,
    options: tuple[tuple[str, str], ...] = (),
    values: tuple[tuple[str, str, bool], ...] = (),
) -> Command:
    return Command(tuple(path.split()), "Approve", "A bypass.", writes=writes, options=options, values=values)


# ---------------------------------------------------------------------------- the real registry


def test_the_ticket_names_commands_the_registry_has() -> None:
    paths = {c.path for c in searched(cli.COMMANDS)}
    assert set(NAMED_BY_THE_TICKET) <= paths


def test_the_banned_list_is_the_one_the_design_names() -> None:
    assert set(BANNED_FLAGS) == {
        "--force",
        "--yes",
        "-y",
        "--assume-approved",
        "--approve",
        "--auto-approve",
        "--no-confirm",
        "--non-interactive-approve",
    }


def test_no_approve_command_has_a_bypass_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """The search of the CLI (6.15 acceptance)."""
    assert offences(cli.COMMANDS, monkeypatch) == []


def test_no_approve_command_is_registered_with_yes() -> None:
    assert [c.name for c in searched(cli.COMMANDS) if c.yes] == []
    assert all("--yes" not in common_flags(c) for c in searched(cli.COMMANDS))


def test_only_setup_and_destructive_record_commands_take_yes() -> None:
    for cmd in cli.COMMANDS:
        if cmd.yes:
            assert cmd.group == "Setup" or (cmd.group == "Record" and cmd.destructive), cmd.name


def test_the_registry_refuses_yes_on_an_approve_command_at_construction() -> None:
    with pytest.raises(ValueError, match="--yes is not allowed on Approve"):
        Command(("approve",), "Approve", "Approve.", yes=True)
    with pytest.raises(ValueError, match="--yes is not allowed"):
        Command(("channels",), "Stop", "x.", yes=True)


@pytest.mark.parametrize("flag", sorted(BANNED_FLAGS))
@pytest.mark.parametrize("path", NAMED_BY_THE_TICKET, ids=" ".join)
def test_the_parser_does_not_take_a_bypass_flag(path: tuple[str, ...], flag: str) -> None:
    """Passing the flag leaves it unconsumed: no namespace value is set by it."""
    cmd = next(c for c in cli.COMMANDS if c.path == path)
    dummies = ["x"] * len(cmd.positionals)  # a later ticket may give the command required arguments
    args, extra = cli.build_parser().parse_known_args([*path, *dummies, flag])
    assert flag in extra
    assert not {"force", "yes", "assume_approved", "approve", "auto_approve", "no_confirm"} & {
        k for k, v in vars(args).items() if v not in (None, False)
    }


# -------------------------------------------------------------- the search fails when a bypass is added


@pytest.mark.parametrize("flag", sorted(BANNED_FLAGS))
def test_a_bypass_added_as_a_command_option_is_found(flag: str, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = cli._registry()
    registry.add(bad("approve everything", options=((flag, "skip the prompt"),)))
    found = offences(registry.all(), monkeypatch)
    assert any(flag in line for line in found), found


@pytest.mark.parametrize("flag", sorted(BANNED_FLAGS))
def test_a_bypass_added_as_a_value_flag_is_found(flag: str, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = cli._registry()
    registry.add(bad("approve all", values=((flag, "answer for me", False),)))
    found = offences(registry.all(), monkeypatch)
    assert any(flag in line for line in found), found


def test_a_bypass_added_to_an_existing_approve_command_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = cli._registry()
    original = next(c for c in registry.all() if c.path == ("deny",))
    swapped = Command(
        original.path,
        original.group,
        original.summary,
        writes=original.writes,
        options=(("--force", "deny without a reason"),),
    )
    commands = tuple(swapped if c.path == original.path else c for c in registry.all())
    assert any("--force" in line for line in offences(commands, monkeypatch))


def test_a_command_forced_to_yes_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """The constructor refuses ``yes=True``; a command smuggled past it is still caught by the search."""
    registry = cli._registry()
    sneaky = bad("grant sneak", writes=True)
    object.__setattr__(sneaky, "yes", True)
    registry.add(sneaky)
    found = offences(registry.all(), monkeypatch)
    assert any("yes=True" in line for line in found), found
    assert any("--yes" in line for line in found), found


def test_a_bypass_added_to_channels_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    commands = tuple(c for c in cli._registry().all() if c.path != ("channels",))
    channels = Command(("channels",), "Setup", "channels.", read=True, options=(("--auto-approve", "x"),))
    assert any("--auto-approve" in line for line in offences((*commands, channels), monkeypatch))


def test_an_abbreviated_or_stem_flag_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = cli._registry()
    registry.add(bad("approve fast", options=(("--force-approve", "x"), ("--yes-to-all", "y"))))
    found = offences(registry.all(), monkeypatch)
    assert any("--force-approve" in line for line in found)
    assert any("--yes-to-all" in line for line in found)


def test_a_bypass_in_another_group_is_not_this_searchs_business(monkeypatch: pytest.MonkeyPatch) -> None:
    """Setup and destructive Record commands may keep ``--yes``; the search leaves them alone."""
    assert any(c.yes for c in cli.COMMANDS)
    assert offences(cli.COMMANDS, monkeypatch) == []


# ---------------------------------------------------------------------------- the source scan


def test_source_defines_a_bypass_flag_only_where_it_is_allowed() -> None:
    assert scan_source(SRC) == ALLOWED_DEFINITIONS


@pytest.mark.parametrize("flag", sorted(BANNED_FLAGS))
def test_the_source_scan_finds_an_added_option_definition(flag: str, tmp_path: Path) -> None:
    (tmp_path / "approve").mkdir()
    (tmp_path / "approve" / "cli_extra.py").write_text(
        f'import argparse\np = argparse.ArgumentParser()\np.add_argument("{flag}", action="store_true")\n',
        encoding="utf-8",
    )
    assert scan_source(tmp_path) == {("approve/cli_extra.py", flag): 1}


def test_the_source_scan_finds_a_flag_defined_with_a_value(tmp_path: Path) -> None:
    (tmp_path / "x.py").write_text('OPTS = ["--approve=all"]\n', encoding="utf-8")
    assert scan_source(tmp_path) == {("x.py", "--approve"): 1}


def test_the_source_scan_ignores_prose_and_a_third_yes_in_cli_is_over_the_allowance(tmp_path: Path) -> None:
    (tmp_path / "cli.py").write_text(
        '"""Pass --yes to skip."""\nMSG = "Run again, or pass --yes"\n'
        'A = "--yes"\nB = "--yes"\nC = "--yes"\n',
        encoding="utf-8",
    )
    got = scan_source(tmp_path)
    assert got == {("cli.py", "--yes"): 3}
    assert got != ALLOWED_DEFINITIONS
