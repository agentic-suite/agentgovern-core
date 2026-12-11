"""6.10 The card renderer (AP-10, AP-11, AP-14, IN-62; design/approve.md §11.1 to §11.3, §14.2, §21, I3).

One structured :class:`Card` of four blocks, built once from the stored record. Channels format it; they never
build one. The assurance line and the shared-OS-user limit sit in the Policy block.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from agentgovern.approve.card import (
    ASSURANCE_LINE,
    BLOCK_NAMES,
    UNKNOWN_MARK,
    UNTRUSTED_PREFIX,
    Block,
    Card,
    Line,
    TextOptions,
    format_text,
    render,
)
from agentgovern.approve.contract import BlastRadius
from tests.approve.card_support import NOW, MemoryCardChannel, TerminalSink, make_record, trusted_record

pytestmark = pytest.mark.req("AP-10", "AP-11", "AP-14")

SNAPSHOTS = Path(__file__).parent / "snapshots"
RADIUS = BlastRadius(resource="prod db", reversibility="irreversible", affected_estimate=1)
ASCII = TextOptions()
PLAIN = TextOptions(plain=True)


def block(card: Card, name: str) -> Block:
    return next(b for b in card.blocks if b.name == name)


def find(blk: Block, label: str) -> Line:
    return next(line for line in blk.lines if line.label == label)


def values(text: str, prefix: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip().startswith(prefix)]


# ---------------------------------------------------------------------------- AP-10: four blocks


def test_ap10_a_card_has_the_four_blocks_in_order() -> None:
    card = render(make_record(), now=NOW)
    assert BLOCK_NAMES == ("Action", "Policy", "Blast radius", "Session")
    assert tuple(b.name for b in card.blocks) == BLOCK_NAMES


def test_ap10_each_line_is_a_label_a_value_and_a_trusted_or_untrusted_flag() -> None:
    card = render(make_record(), now=NOW)
    for line in card.all_lines():
        assert isinstance(line, Line)
        assert line.label.strip()
        assert isinstance(line.trusted, bool)
        assert isinstance(line.value, str)


def test_ap10_the_action_block_names_tool_verb_arguments_environment_and_data_class() -> None:
    action = block(render(make_record(), now=NOW), "Action")
    labels = [ln.label for ln in action.lines]
    for want in ("tool", "action", "argument", "environment", "data class"):
        assert want in labels, want
    assert find(action, "action").value == "db.drop"
    assert find(action, "action").trusted is True
    assert find(action, "tool").trusted is False
    assert find(action, "argument").trusted is False
    assert "drop table t" in find(action, "argument").value


def test_ap10_the_policy_block_names_rule_reason_version_hash_criticality_and_freeze() -> None:
    policy = block(render(make_record(), now=NOW), "Policy")
    labels = [ln.label for ln in policy.lines]
    for want in (
        "matched rule",
        "reason code",
        "policy version",
        "policy hash",
        "criticality",
        "freeze flags",
    ):
        assert want in labels, want
    assert find(policy, "reason code").value == "irreversible_action"
    assert find(policy, "criticality").value == "high"


def test_ap10_the_blast_radius_block_names_resource_count_reversibility_and_credential_class() -> None:
    radius = block(render(make_record(), now=NOW), "Blast radius")
    assert [ln.label for ln in radius.lines] == [
        "resource",
        "affected",
        "reversibility",
        "credential class",
    ]
    assert find(radius, "reversibility").value == "irreversible"
    assert find(radius, "affected").value == "1"


def test_ap10_the_session_block_names_agent_session_requester_and_the_recent_calls() -> None:
    session = block(render(make_record(), now=NOW), "Session")
    labels = [ln.label for ln in session.lines]
    for want in ("agent", "session", "requested by", "recent call 1", "counters", "earlier requests"):
        assert want in labels, want
    assert "db.query" in find(session, "recent call 1").value


def test_q13_the_session_block_shows_the_last_five_calls_only() -> None:
    tail = [{"title": f"t{i}", "outcome": "allow"} for i in range(8)]
    session = block(render(make_record(request={"session_tail": tail}), now=NOW), "Session")
    calls = [ln for ln in session.lines if ln.label.startswith("recent call")]
    assert [ln.label for ln in calls] == [f"recent call {i}" for i in range(1, 6)]
    assert "t3" in calls[0].value
    assert "t7" in calls[-1].value


def test_the_header_has_the_request_state_class_deadline_and_time_left() -> None:
    card = render(make_record(), now=NOW)
    head = {ln.label: ln for ln in card.header.lines}
    assert head["id"].value == "req_00112233445566ff"
    assert head["state"].value == "pending"
    assert head["class"].value == "irreversible"
    assert head["expires"].value == "2030-01-01T00:05:00Z"
    assert head["time left"].value == "5m 00s"
    assert all(ln.trusted for ln in head.values())


@pytest.mark.parametrize(
    ("delta", "want"),
    [
        (timedelta(seconds=0), "5m 00s"),
        (timedelta(seconds=4 * 60 + 12), "0m 48s"),
        (timedelta(minutes=5), "expired"),
        (timedelta(minutes=9), "expired"),
        (timedelta(minutes=-60), "1h 05m"),
    ],
)
def test_time_left_is_a_word_and_a_count(delta: timedelta, want: str) -> None:
    card = render(make_record(), now=NOW + delta)
    assert find(card.header, "time left").value == want


def test_time_left_is_unknown_without_a_clock_and_not_applicable_once_resolved() -> None:
    assert find(render(make_record()).header, "time left").unknown is True
    done = render(make_record(state="denied"), now=NOW)
    assert find(done.header, "time left").value == "none (resolved)"
    assert find(done.header, "state").value == "denied"


# ---------------------------------------------------------------------------- AP-11: unknown, never blank


def test_ap11_every_line_has_a_value_never_blank() -> None:
    for record in (
        make_record(),
        trusted_record(),
        make_record(request={"blast_radius": {}, "session_tail": []}),
    ):
        for line in render(record, now=NOW).all_lines():
            assert line.value.strip(), (line.label, line)


def test_ap11_a_field_the_request_does_not_carry_shows_the_unknown_marker() -> None:
    card = render(make_record(), now=NOW)
    policy = block(card, "Policy")
    for label in ("matched rule", "freeze flags"):
        line = find(policy, label)
        assert line.unknown is True
        assert line.value == UNKNOWN_MARK == "[unknown]"
    session = block(card, "Session")
    for label in ("counters", "earlier requests"):
        assert find(session, label).unknown is True


@pytest.mark.req("IN-60")
def test_in60_the_matched_rule_from_the_decision_stage_shows_on_the_card() -> None:
    line = find(block(render(trusted_record(), now=NOW), "Policy"), "matched rule")
    assert (line.value, line.unknown, line.unverified) == ("gate.destructive_shell", False, False)


@pytest.mark.req("IN-60", "IN-62")
def test_in60_a_matched_rule_the_stage_did_not_vouch_for_is_marked_unverified() -> None:
    card = render(make_record(request={"matched_rule": "some.rule"}), now=NOW)
    line = find(block(card, "Policy"), "matched rule")
    assert (line.value, line.unknown, line.unverified) == ("some.rule", False, True)


def test_i3_a_card_with_no_blast_radius_source_shows_unknown_for_each_member() -> None:
    card = render(make_record(request={"blast_radius": {}}), now=NOW)
    radius = block(card, "Blast radius")
    assert [ln.unknown for ln in radius.lines] == [True] * 4
    text = format_text(card, ASCII)
    assert text.count(UNKNOWN_MARK) >= 4


def test_ap11_an_unknown_member_among_known_ones_is_marked_alone() -> None:
    card = render(
        make_record(request={"blast_radius": {"resource": "prod db", "reversibility": "irreversible"}}),
        now=NOW,
    )
    radius = block(card, "Blast radius")
    assert find(radius, "resource").unknown is False
    assert find(radius, "reversibility").value == "irreversible"
    assert find(radius, "affected").unknown is True
    assert find(radius, "credential class").unknown is True


def test_ap11_an_empty_session_tail_and_a_missing_server_are_unknown_not_blank() -> None:
    card = render(make_record(request={"session_tail": [], "server": None}), now=NOW)
    assert find(block(card, "Session"), "recent calls").unknown is True
    assert find(block(card, "Action"), "server").unknown is True


def test_ap11_the_unknown_marker_is_text_so_it_survives_no_color() -> None:
    text = format_text(render(make_record(), now=NOW), PLAIN)
    assert "[unknown]" in text


def test_ap11_a_literal_unknown_from_a_producer_is_the_marker_too() -> None:
    card = render(make_record(request={"environment": "unknown"}), now=NOW)
    assert find(block(card, "Action"), "environment").unknown is True


# ---------------------------------------------------------------------------- IN-62: unverified


def test_in62_trusted_fields_a_producer_supplied_show_the_word_unverified() -> None:
    card = render(make_record(), now=NOW)
    action, policy = block(card, "Action"), block(card, "Policy")
    assert find(card.header, "class").unverified is True
    for label in ("reason code", "policy version", "policy hash", "criticality"):
        assert find(policy, label).unverified is True, label
    for label in ("environment", "data class"):
        assert find(action, label).unverified is True, label
    text = format_text(card, ASCII)
    assert "reason code: irreversible_action (unverified)" in text
    assert "criticality: high (unverified)" in text


def test_in62_fields_the_decision_stage_vouches_for_carry_no_unverified_word() -> None:
    card = render(trusted_record(RADIUS), now=NOW)
    for label in ("reason code", "policy version", "policy hash", "criticality"):
        assert find(block(card, "Policy"), label).unverified is False
    assert find(card.header, "class").unverified is False
    assert find(block(card, "Action"), "environment").unverified is False
    assert "unverified" not in format_text(card, ASCII)


def test_in62_forged_trusted_fields_render_unverified_through_the_library_path() -> None:
    forged = {
        "reason_code": "allow_approved",
        "criticality": "none",
        "class": "bulk",
        "environment": "dev",
        "data_class": "public",
    }
    card = render(make_record(request=forged), now=NOW)
    text = format_text(card, ASCII)
    assert "reason code: allow_approved (unverified)" in text
    assert "criticality: none (unverified)" in text
    assert "class: bulk (unverified)" in text
    assert text.count("(unverified)") >= 7


def test_in62_a_trusted_blast_radius_from_the_stage_shows_no_unverified_word() -> None:
    card = render(trusted_record(RADIUS), now=NOW)
    assert not any(ln.unverified for ln in block(card, "Blast radius").lines)
    assert any(ln.unverified for ln in block(render(make_record(), now=NOW), "Blast radius").lines)


# ---------------------------------------------------------------------------- §14.2, §21 (Q24)


def test_ap27_the_policy_block_carries_the_assurance_line() -> None:
    policy = block(render(make_record(), now=NOW), "Policy")
    line = find(policy, "answer channel")
    assert line.trusted is True
    assert f"{line.label}: {line.value}" == ASSURANCE_LINE == "answer channel: terminal (OS user + TTY, T1)"
    assert "answer channel: terminal (OS user + TTY, T1)" in format_text(
        render(make_record(), now=NOW), ASCII
    )


def test_q24_the_policy_block_states_that_the_agent_and_the_approver_share_one_os_user() -> None:
    text = format_text(render(make_record(), now=NOW), ASCII)
    [limit] = values(text, "limit:")
    assert "the agent and the approver share one OS user" in limit
    assert block(render(make_record(), now=NOW), "Policy").lines[-1].label == "limit"


# ---------------------------------------------------------------------------- AP-14: the formatter


def test_ap14_untrusted_values_sit_under_the_fixed_label_in_quotes() -> None:
    text = format_text(render(make_record(), now=NOW), ASCII)
    [tool] = values(text, "tool:")
    assert tool.strip() == f'tool: {UNTRUSTED_PREFIX} "psql"'
    assert UNTRUSTED_PREFIX == "untrusted (from the agent):"


def test_ap14_output_is_ascii_unless_told_it_is_utf8() -> None:
    record = make_record(request={"arguments": {"note": "café ☃"}})
    card = render(record, now=NOW)
    ascii_text = format_text(card, TextOptions())
    assert ascii_text.isascii()
    assert "caf\\xe9 \\u2603" in ascii_text
    utf8_text = format_text(card, TextOptions(utf8=True))
    assert "café ☃" in utf8_text


def test_ap14_one_fact_per_line_and_no_cursor_movement() -> None:
    card = render(make_record(), now=NOW)
    for options in (TextOptions(), TextOptions(plain=True), TextOptions(utf8=True)):
        text = format_text(card, options)
        assert text.endswith("\n")
        assert "\r" not in text
        assert "\x1b" not in text
        fact_lines = [ln for ln in text.splitlines() if ": " in ln]
        assert len(fact_lines) == len(list(card.all_lines()))


def test_ap14_the_human_layout_has_a_heading_per_block_and_the_plain_layout_does_not() -> None:
    card = render(make_record(), now=NOW)
    human = format_text(card, ASCII)
    for name in BLOCK_NAMES:
        assert f"\n{name}\n" in human
    plain = format_text(card, PLAIN)
    assert not any(ln in BLOCK_NAMES for ln in plain.splitlines())
    assert "policy.reason code: irreversible_action (unverified)" in plain
    assert "blast-radius.reversibility: irreversible" in plain


def test_ap14_criticality_is_a_word_never_colour_alone() -> None:
    card = render(make_record(), now=NOW)
    for options in (TextOptions(color=True), TextOptions(color=False)):
        assert "criticality: high" in format_text(card, options).replace("\x1b[33m", "").replace(
            "\x1b[0m", ""
        )


def test_ap14_colour_is_only_sgr_and_every_coloured_fact_also_has_its_text_marker() -> None:
    card = render(make_record(), now=NOW)
    coloured = format_text(card, TextOptions(color=True))
    assert "\x1b[" in coloured
    stripped = coloured
    for code in ("\x1b[1m", "\x1b[33m", "\x1b[0m"):
        stripped = stripped.replace(code, "")
    assert "\x1b" not in stripped
    assert stripped == format_text(card, TextOptions(color=False))


def test_ap14_no_color_env_and_plain_remove_all_colour() -> None:
    card = render(make_record(), now=NOW)
    on = TextOptions.resolve(isatty=True, env={})
    assert on.color is True
    for opts in (
        TextOptions.resolve(isatty=True, env={"NO_COLOR": "1"}),
        TextOptions.resolve(isatty=True, env={}, no_color=True),
        TextOptions.resolve(isatty=True, env={}, plain=True),
        TextOptions.resolve(isatty=False, env={}),
    ):
        assert opts.color is False
        assert "\x1b" not in format_text(card, opts)


def test_ap14_an_empty_no_color_variable_does_not_count() -> None:
    assert TextOptions.resolve(isatty=True, env={"NO_COLOR": ""}).color is True


def test_ap14_utf8_is_taken_from_the_stream_encoding_only() -> None:
    assert TextOptions.resolve(encoding="UTF-8").utf8 is True
    assert TextOptions.resolve(encoding="utf8").utf8 is True
    assert TextOptions.resolve(encoding="latin-1").utf8 is False
    assert TextOptions.resolve(encoding=None).utf8 is False


def test_ap14_plain_output_matches_the_committed_snapshot() -> None:
    text = format_text(render(make_record(), now=NOW, can_answer=True, typed_confirmation=True), PLAIN)
    assert text == (SNAPSHOTS / "card_plain.txt").read_text(encoding="utf-8")


def test_ap14_human_output_matches_the_committed_snapshot() -> None:
    text = format_text(render(make_record(), now=NOW, can_answer=True, typed_confirmation=True), ASCII)
    assert text == (SNAPSHOTS / "card_human.txt").read_text(encoding="utf-8")


def test_ap14_the_same_card_gives_identical_text_on_the_terminal_and_a_memory_channel() -> None:
    """6.10 acceptance: one request rendered for the terminal and for a MemoryChannel, identical content."""
    for record in (make_record(), trusted_record(), make_record(state="expired")):
        card = render(record, now=NOW)
        for options in (TextOptions(), TextOptions(plain=True), TextOptions(utf8=True)):
            terminal, memory = TerminalSink(options), MemoryCardChannel(options)
            terminal.deliver(card)
            memory.deliver(card)
            assert memory.delivered == [terminal.text]
            assert terminal.text == format_text(card, options)


def test_ap14_rendering_twice_gives_the_same_card() -> None:
    record = make_record()
    assert render(record, now=NOW) == render(record, now=NOW)


def test_ap14_the_card_never_holds_the_record_so_a_channel_cannot_read_a_raw_field() -> None:
    card = render(make_record(request={"tool": "x\x1b[31mred"}), now=NOW)
    assert all("\x1b" not in ln.value for ln in card.all_lines())


# ---------------------------------------------------------------------------- Q13: the arguments block


def lines_of(card: Card, label: str) -> list[Line]:
    return [ln for ln in block(card, "Action").lines if ln.label == label]


def test_q13_each_argument_is_one_line_in_key_order_and_nested_values_are_canonical_json() -> None:
    args = {"b": {"y": 2, "x": [1, "z"]}, "a": "first", "n": 3}
    got = lines_of(render(make_record(request={"arguments": args}), now=NOW), "argument")
    assert [ln.value for ln in got] == ["a: first", 'b: {\\"x\\":[1,\\"z\\"],\\"y\\":2}', "n: 3"]
    assert not any(ln.trusted for ln in got)


def test_q13_no_arguments_is_a_stated_none_not_a_blank() -> None:
    [only] = lines_of(render(make_record(request={"arguments": {}}), now=NOW), "argument")
    assert (only.value, only.trusted) == ("none", True)


def test_q13_one_argument_is_capped_at_200_characters_and_says_how_many_were_omitted() -> None:
    [only] = lines_of(render(make_record(request={"arguments": {"k": "A" * 500}}), now=NOW), "argument")
    assert only.value == "k: " + "A" * 197 + "[+303 chars omitted]"


def test_q13_the_arguments_block_is_capped_at_1024_characters_and_the_rest_is_counted() -> None:
    args = {f"k{i:02d}": "B" * 200 for i in range(10)}
    got = lines_of(render(make_record(request={"arguments": args}), now=NOW), "argument")
    shown = [ln for ln in got if not ln.trusted]
    assert len(shown) == 6
    assert got[-1].trusted is True
    assert got[-1].value == "4 more omitted (the arguments block is capped at 1024)"
