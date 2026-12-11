"""Approve config keys (design/approve.md §20.3 under owner decisions Q1, Q3, Q7, Q8, Q16, Q22).

Rosters, ladders, channels, ceilings and the class mapping are read only from the defaults, the system and
user files and the environment, never the project layer; the project layer may only shorten a deadline (Q7).
Config stays strict: an unknown key is an error.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.contract import DEFAULT_MAX_REQUEST_BYTES
from agentgovern.config import (
    approval_routing,
    explain,
    load_config,
)
from agentgovern.errors import AgentgovernError, ExitCode

pytestmark = pytest.mark.req("AP-4", "AP-24", "AP-42", "AP-44", "IN-64", "IN-65")


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def load(**kw: Any) -> Any:
    base: dict[str, Any] = {"system": None, "user": None, "project": None, "env": {}, "flags": {}}
    base.update(kw)
    return load_config(**base)


def routing(
    tmp_path: Path,
    *,
    user: str = "",
    project: str | None = None,
    system: str | None = None,
    env: dict[str, str] | None = None,
) -> Any:
    user_dir = tmp_path / "user"
    user_dir.mkdir(exist_ok=True)
    write(user_dir / "config.toml", user)
    return approval_routing(
        system=write(tmp_path / "system.toml", system) if system is not None else None,
        user_dir=user_dir,
        project=write(tmp_path / "project.toml", project) if project is not None else None,
        env=env or {},
    )


def usage(reason: str, **kw: Any) -> AgentgovernError:
    with pytest.raises(AgentgovernError) as info:
        load(**kw)
    assert info.value.reason == reason
    assert info.value.code is ExitCode.USAGE
    return info.value


USER = """
[approval.roster.buddy]
members = ["alice", "bob"]

[approval.roster.oncall]
members = ["carol"]

[approval.class.irreversible]
ttl = 300
roster = "buddy"
channels = ["terminal"]

[[approval.class.irreversible.ladder]]
delay = 120
roster = "oncall"
channels = ["terminal"]
"""


# ---------------------------------------------------------------- the keys and their defaults


def test_defaults() -> None:
    cfg = load().config
    assert cfg.approval.max_request_bytes == 262_144 == DEFAULT_MAX_REQUEST_BYTES
    assert cfg.approval.roster == {}
    assert (
        cfg.approval.mapping.rule,
        cfg.approval.mapping.reason_code,
        cfg.approval.mapping.declared_class,
    ) == (
        {},
        {},
        {},
    )
    assert cfg.channels.terminal.enabled is True
    assert (cfg.bus.driver, cfg.bus.attempts, cfg.bus.backoff_s) == ("inproc", 3, [1, 5, 25])
    for klass in cfg.approval.class_.values():
        assert (klass.floor_s, klass.ceiling_s, klass.roster) == (None, None, None)
        assert klass.channels == ["terminal"]
        assert klass.ladder == []


def test_q22_adds_no_dedup_key() -> None:
    """Q22 (a): the dedup window is the request's own life, so there is no new knob."""
    assert "dedup_window_s" not in load().config.approval.__class__.model_fields


def test_roster_class_ladder_channels_and_bus_keys_are_read(tmp_path: Path) -> None:
    user = write(
        tmp_path / "user.toml",
        USER
        + """
[channels.terminal]
enabled = true

[bus]
driver = "spool"
attempts = 2
backoff_s = [2, 10]

[approval]
max_request_bytes = 1000

[approval.mapping.rule]
"gate.iam" = "bulk"
""",
    )
    cfg = load(user=user).config
    assert cfg.approval.roster["buddy"].members == ["alice", "bob"]
    klass = cfg.approval.class_["irreversible"]
    assert (klass.roster, klass.channels) == ("buddy", ["terminal"])
    assert [(t.delay, t.roster, t.channels) for t in klass.ladder] == [(120, "oncall", ["terminal"])]
    assert (cfg.bus.driver, cfg.bus.attempts, cfg.bus.backoff_s) == ("spool", 2, [2, 10])
    assert cfg.approval.max_request_bytes == 1000
    assert cfg.approval.mapping.rule == {"gate.iam": "bulk"}
    assert explain(load(user=user), "approval.roster")  # config explain still works with the new tables


def test_a_ladder_tier_defaults_to_the_terminal(tmp_path: Path) -> None:
    user = write(
        tmp_path / "u.toml",
        "[approval.class.irreversible]\nttl = 300\n[[approval.class.irreversible.ladder]]\n"
        'delay = 60\nroster = "r"\n',
    )
    assert load(user=user).config.approval.class_["irreversible"].ladder[0].channels == ["terminal"]


# ---------------------------------------------------------------- config stays strict


@pytest.mark.parametrize(
    ("text", "reason", "key"),
    [
        ("[channels.slack]\nenabled = true\n", "config_unknown_key", "channels.slack"),
        ("[channels.terminal]\nverbose = true\n", "config_unknown_key", "channels.terminal.verbose"),
        ('[bus]\ndriver = "kafka"\n', "config_invalid", "bus.driver"),
        ("[bus]\nattempts = 0\n", "config_invalid", "bus.attempts"),
        ("[bus]\nbackoff_s = []\n", "config_invalid", "bus.backoff_s"),
        ("[bus]\nbackoff_s = [1, 0]\n", "config_invalid", "bus.backoff_s"),
        ("[bus]\nretries = 3\n", "config_unknown_key", "bus.retries"),
        ("[approval.roster.buddy]\nmmbers = []\n", "config_unknown_key", "approval.roster.buddy.mmbers"),
        ('[approval.roster.buddy]\nmembers = ["  "]\n', "config_invalid", "approval.roster.buddy.members"),
        ("[approval.roster.Bad_Name]\nmembers = []\n", "config_invalid", "approval.roster"),
        ("[approval]\nmax_request_bytes = 0\n", "config_invalid", "approval.max_request_bytes"),
        ("[approval]\nmax_request_bytes = 1.5\n", "config_invalid", "approval.max_request_bytes"),
        ("[approval.class.bulk]\nttl = 10\nfloor_s = 0\n", "config_invalid", "approval.class.bulk.floor_s"),
        ("[approval.class.bulk]\nttl = 10\nflor_s = 5\n", "config_unknown_key", "approval.class.bulk.flor_s"),
        ('[approval.mapping.rule]\n"gate.x" = 5\n', "config_invalid", "approval.mapping.rule"),
        ("[approval.mapping]\nrules = {}\n", "config_unknown_key", "approval.mapping.rules"),
    ],
)
def test_a_bad_key_stops_the_load_and_names_the_key(tmp_path: Path, text: str, reason: str, key: str) -> None:
    err = usage(reason, user=write(tmp_path / "u.toml", text))
    assert f"`{key}" in err.message


def test_an_unknown_key_in_the_project_layer_is_still_an_error(tmp_path: Path) -> None:
    err = usage(
        "config_unknown_key", project=write(tmp_path / "p.toml", "[channels.slack]\nenabled = true\n")
    )
    assert "channels.slack" in err.message


@pytest.mark.parametrize(
    "ladder",
    [
        [(0, "a")],  # a delay is positive
        [(120, "a"), (120, "b")],  # strictly increasing
        [(120, "a"), (60, "b")],
    ],
)
def test_ladder_delays_are_positive_and_strictly_increasing(
    tmp_path: Path, ladder: list[tuple[int, str]]
) -> None:
    tiers = "".join(
        f'[[approval.class.irreversible.ladder]]\ndelay = {d}\nroster = "{r}"\n' for d, r in ladder
    )
    err = usage(
        "config_invalid",
        user=write(tmp_path / "u.toml", f"[approval.class.irreversible]\nttl = 300\n{tiers}"),
    )
    assert "approval.class.irreversible" in err.message


def test_the_environment_can_set_the_new_keys() -> None:
    env = {
        "AGENTGOVERN_BUS__DRIVER": "spool",
        "AGENTGOVERN_APPROVAL__ROSTER__BUDDY__MEMBERS": '["env-user"]',
        "AGENTGOVERN_CHANNELS__TERMINAL__ENABLED": "false",
    }
    cfg = load(env=env).config
    assert cfg.bus.driver == "spool"
    assert cfg.approval.roster["buddy"].members == ["env-user"]
    assert cfg.channels.terminal.enabled is False


# ---------------------------------------------------------------- the trusted reader (Q7)


def test_defaults_give_the_q3_floor_and_ceiling(tmp_path: Path) -> None:
    view = routing(tmp_path)
    irreversible = view.classes["irreversible"]
    assert (irreversible.ttl, irreversible.warning_s, irreversible.floor_s, irreversible.ceiling_s) == (
        300,
        60,
        120,
        300,
    )
    assert irreversible.deadline_s == 300
    assert [(c.name, c.ceiling_s) for c in view.classes.values()] == [
        ("irreversible", 300),
        ("external-send", 900),
        ("bulk", 1800),
    ]
    assert view.max_request_bytes == 262_144


def test_a_user_roster_and_ladder_are_read(tmp_path: Path) -> None:
    tiers = routing(tmp_path, user=USER).classes["irreversible"].tiers
    assert [(t.number, t.delay_s, t.roster, t.members, t.channels) for t in tiers] == [
        (1, 0, "buddy", ("alice", "bob"), ("terminal",)),
        (2, 120, "oncall", ("carol",), ("terminal",)),
    ]


def test_the_system_layer_and_the_environment_are_trusted(tmp_path: Path) -> None:
    view = routing(
        tmp_path,
        system=(
            '[approval.roster.sysr]\nmembers = ["sys"]\n[approval.class.bulk]\nttl = 600\nroster = "sysr"\n'
        ),
        env={"AGENTGOVERN_APPROVAL__ROSTER__ENVR__MEMBERS": '["envu"]'},
    )
    assert view.classes["bulk"].tiers[0].members == ("sys",)
    assert view.rosters["envr"] == ("envu",)


def test_a_project_layer_roster_entry_is_ignored(tmp_path: Path) -> None:
    project = """
[approval.roster.buddy]
members = ["mallory"]

[approval.roster.agent-friend]
members = ["agent"]

[approval.class.irreversible]
ttl = 300
roster = "agent-friend"
"""
    view = routing(tmp_path, user=USER, project=project)
    assert view.rosters == {"buddy": ("alice", "bob"), "oncall": ("carol",)}
    tier = view.classes["irreversible"].tiers[0]
    assert (tier.roster, tier.members) == ("buddy", ("alice", "bob"))
    assert "mallory" not in {m for members in view.rosters.values() for m in members}


def test_a_project_layer_cannot_add_a_ladder_tier_a_channel_or_a_mapping(tmp_path: Path) -> None:
    project = """
[approval.class.irreversible]
ttl = 300
channels = ["terminal"]
[[approval.class.irreversible.ladder]]
delay = 10
roster = "buddy"

[channels.terminal]
enabled = false

[approval.mapping.rule]
"gate.destructive_shell" = "bulk"

[approval]
max_request_bytes = 999999999
"""
    view = routing(tmp_path, user=USER, project=project)
    assert [t.number for t in view.classes["irreversible"].tiers] == [
        1,
        2,
    ]  # the user's ladder, not the project's
    assert view.channels == {"terminal": True}
    assert dict(view.mapping.rule) == {}
    assert view.max_request_bytes == 262_144


def test_a_project_class_that_the_trusted_layers_lack_is_ignored(tmp_path: Path) -> None:
    view = routing(tmp_path, project="[approval.class.sneaky]\nttl = 10\n")
    assert "sneaky" not in view.classes


def test_a_roster_only_the_project_defines_is_dangling_not_trusted(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as info:
        routing(
            tmp_path,
            user='[approval.class.irreversible]\nttl = 300\nroster = "team"\n',
            project='[approval.roster.team]\nmembers = ["mallory"]\n',
        )
    assert info.value.reason == "config_invalid"
    assert "`team`" in info.value.message
    assert info.value.code is ExitCode.USAGE


@pytest.mark.parametrize(
    ("project_ttl", "deadline"),
    [(200, 200), (300, 300), (900, 300), (10, 120), (120, 120)],
)
def test_the_project_layer_may_only_shorten_a_deadline(
    tmp_path: Path, project_ttl: int, deadline: int
) -> None:
    view = routing(tmp_path, project=f"[approval.class.irreversible]\nttl = {project_ttl}\n")
    klass = view.classes["irreversible"]
    assert klass.ttl == 300  # the trusted default is what a ladder is checked against
    assert klass.deadline_s == deadline


def test_the_project_layer_cannot_move_the_floor_the_ceiling_or_the_warning(tmp_path: Path) -> None:
    project = "[approval.class.irreversible]\nttl = 300\nfloor_s = 1\nceiling_s = 99999\nwarning_s = 0\n"
    klass = routing(tmp_path, project=project).classes["irreversible"]
    assert (klass.floor_s, klass.ceiling_s, klass.warning_s) == (120, 300, 60)


def test_an_owner_can_move_the_floor_and_the_ceiling(tmp_path: Path) -> None:
    user = "[approval.class.irreversible]\nttl = 300\nfloor_s = 30\nceiling_s = 600\n"
    klass = routing(tmp_path, user=user).classes["irreversible"]
    assert (klass.floor_s, klass.ceiling_s, klass.deadline_s) == (30, 600, 300)


@pytest.mark.parametrize(
    ("asked", "got"),
    [(1, 120), (119, 120), (120, 120), (200, 200), (300, 300), (301, 300), (10**9, 300)],
)
def test_clamp_keeps_a_producer_deadline_between_floor_and_ceiling(
    tmp_path: Path, asked: int, got: int
) -> None:
    """Q3 (a) with (i): floor = warning_s + 60, ceiling = the class ttl, an out-of-range value is clamped."""
    assert routing(tmp_path).classes["irreversible"].clamp(asked) == got


def test_when_the_ceiling_is_below_the_floor_the_ceiling_wins(tmp_path: Path) -> None:
    klass = routing(tmp_path, user="[approval.class.tiny]\nttl = 100\n").classes["tiny"]
    assert klass.floor_s == 120
    assert (klass.clamp(5), klass.clamp(500), klass.deadline_s) == (100, 100, 100)


def test_the_project_layer_cannot_set_a_mapping_but_an_owner_can(tmp_path: Path) -> None:
    user = '[approval.mapping.reason_code]\nhuman_gate_required = "external-send"\n'
    assert dict(routing(tmp_path, user=user).mapping.reason_code) == {"human_gate_required": "external-send"}


def test_a_mapping_to_an_unknown_class_is_refused(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, user='[approval.mapping.rule]\n"gate.x" = "nonesuch"\n')
    assert info.value.reason == "config_invalid"
    assert "nonesuch" in info.value.message


def test_a_ladder_that_names_an_undefined_roster_is_refused(tmp_path: Path) -> None:
    user = '[approval.class.bulk]\nttl = 600\n[[approval.class.bulk.ladder]]\ndelay = 60\nroster = "ghost"\n'
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, user=user)
    assert "`ghost`" in info.value.message


def test_a_broken_project_file_is_still_an_error(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, project="[approval\n")
    assert info.value.reason == "config_invalid"


def test_the_view_is_not_changed_by_a_project_file_that_sets_nothing_new(tmp_path: Path) -> None:
    assert routing(tmp_path, user=USER, project="").classes == routing(tmp_path, user=USER).classes


# ---------------------------------------------------------------- validation per §15.4


def test_a_valid_ladder_passes(tmp_path: Path) -> None:
    routing(tmp_path, user=USER).validate("irreversible")


def owner_name() -> str:
    """The OS user who runs the daemon: the name the terminal channel authenticates (§14.2)."""
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415

    return principal_name(os.getuid())


def test_a_class_with_no_roster_defaults_to_the_store_owner(tmp_path: Path) -> None:
    """Owner decision 2026-12-10 (AP-79): no roster configured means the one OS user who owns the store."""
    view = routing(tmp_path)  # the shipped defaults load: no roster is configured
    view.validate("irreversible")  # no config_invalid: somebody can answer
    for klass in view.classes.values():
        (tier,) = klass.tiers
        assert tier.members == (owner_name(),)
        assert tier.default is True
        assert tier.roster is None


def test_a_configured_roster_replaces_the_default(tmp_path: Path) -> None:
    user = '[approval.roster.owners]\nmembers = ["alice"]\n[approval.class.irreversible]\nroster = "owners"\n'
    view = routing(tmp_path, user=user)
    tier = view.classes["irreversible"].tiers[0]
    assert (tier.members, tier.default) == (("alice",), False)  # replaced, not added to
    assert view.classes["bulk"].tiers[0].members == (
        owner_name(),
    )  # a class with no roster keeps the default


def test_the_project_layer_cannot_add_anyone_to_the_default_roster(tmp_path: Path) -> None:
    project = (
        '[approval.roster.owners]\nmembers = ["mallory"]\n[approval.class.irreversible]\nroster = "owners"\n'
    )
    view = routing(tmp_path, project=project)
    assert view.classes["irreversible"].tiers[0].members == (owner_name(),)


def test_the_answer_pipeline_roster_of_a_default_class_is_the_store_owner(tmp_path: Path) -> None:
    from agentgovern.approve.answer import ConfigRoster  # noqa: PLC0415

    view = routing(tmp_path)
    assert ConfigRoster(lambda: view).members("irreversible", 1) == (owner_name(),)


def test_a_tier_whose_roster_is_empty_fails(tmp_path: Path) -> None:
    user = '[approval.roster.empty]\nmembers = []\n[approval.class.bulk]\nttl = 600\nroster = "empty"\n'
    with pytest.raises(AgentgovernError, match="roster member"):
        routing(tmp_path, user=user).validate("bulk")


def test_the_last_tier_must_start_before_the_default_deadline(tmp_path: Path) -> None:
    user = USER.replace("delay = 120", "delay = 300")
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, user=user).validate("irreversible")
    assert info.value.reason == "config_invalid"
    assert "300" in info.value.message


def test_a_ladder_is_checked_against_the_trusted_ttl_not_the_shortened_one(tmp_path: Path) -> None:
    """A shorter project deadline drops tiers at run time (§15.4); it does not make the config invalid."""
    view = routing(tmp_path, user=USER, project="[approval.class.irreversible]\nttl = 150\n")
    view.validate("irreversible")
    assert view.classes["irreversible"].deadline_s == 150


def test_a_tier_with_no_enabled_answering_channel_is_channel_not_configured(tmp_path: Path) -> None:
    user = USER + "\n[channels.terminal]\nenabled = false\n"
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, user=user).validate("irreversible")
    assert info.value.reason == "channel_not_configured"
    assert info.value.code is ExitCode.USAGE


def test_a_tier_that_names_only_an_unknown_channel_is_channel_not_configured(tmp_path: Path) -> None:
    user = USER.replace('channels = ["terminal"]\n\n[[', 'channels = ["slack"]\n\n[[')
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, user=user).validate("irreversible")
    assert info.value.reason == "channel_not_configured"


def test_an_unknown_class_is_not_valid(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path).validate("nonesuch")
    assert info.value.reason == "config_invalid"
