"""CLI wiring for the decide commands (3.1; design/decide.md §21 item 8, §9.6, §13, §14).

``check``, ``posture diff`` and ``policy init`` call a handler in the module that owns them, so the
tickets that built them filled a module and never edited ``cli.py``.
"""

from __future__ import annotations

import argparse

import pytest

from agentgovern import cli
from agentgovern.cli import main

pytestmark = pytest.mark.req("X-9")

#: command -> (owning module, handler name, argv with every flag the design gives it)
WIRING = {
    "check": (
        "agentgovern.decide.policy.check",
        "cmd_check",
        ["check", "--strict", "--policy", "p", "--json"],
    ),
    "posture diff": (
        "agentgovern.decide.posture",
        "cmd_diff",
        ["posture", "diff", "--posture", "strict", "--policy", "p", "--json"],
    ),
    "policy init": (
        "agentgovern.decide.generate",
        "cmd_init",
        [
            "policy",
            "init",
            "--from-tools",
            "app.tools:TOOLS",
            "--posture",
            "strict",
            "--policy",
            "p",
            "--check",
        ],
    ),
}


#: Every decide command's ticket has landed, so each handler runs; their tests live with their modules
#: (check: test_policy_check.py; posture diff: test_posture_diff.py; policy init: test_generate.py).


def _command(name: str) -> cli.Command:
    (cmd,) = [c for c in cli.COMMANDS if c.name == name]
    return cmd


@pytest.mark.parametrize("name", sorted(WIRING))
def test_each_decide_command_has_a_handler(name: str) -> None:
    assert _command(name).handler is not None


@pytest.mark.parametrize("name", sorted(WIRING))
def test_the_handler_lives_in_the_owning_module(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    module, handler, argv = WIRING[name]
    seen: list[argparse.Namespace] = []

    def filled(args: argparse.Namespace) -> int:
        seen.append(args)
        return 0

    monkeypatch.setattr(f"{module}.{handler}", filled)
    assert main(argv) == 0
    (args,) = seen
    assert args.policy == "p"


def test_init_posture_still_writes_the_config_posture() -> None:
    # init --posture keeps going through the install plan; the scaffold step joins it there (3.10).
    assert _command("init").handler is cli._cmd_init
    assert ("--posture", "policy posture: strict, balanced, permissive", False) in _command("init").values
