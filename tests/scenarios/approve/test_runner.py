"""7.13 The runner of the scenario catalogue: what it refuses, how it names and compares (design §4.3-4.5).

These tests use inline TOML, not the catalogue files, so the runner is held to its own rules whatever the
catalogue holds.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from tests.scenarios.approve.runner import (
    REPO,
    build_config,
    dump_toml,
    expand,
    parse_scenario,
    play,
    prd_approval_rows,
)
from tests.scenarios.approve.steps import SPECS, class_rule, plan_classes, validate_step
from tests.scenarios.approve.verdict import (
    Normalizer,
    Observed,
    ReceiptItem,
    ScenarioError,
    compare,
    parse_verdict,
    render_mismatches,
)

pytestmark = pytest.mark.req("AP-81")

GOOD = """
id = "AP-3-01"
title = "An unanswered request expires"
requirements = ["AP-3"]
gates = []
blocker = ""

[cast]
owner = "alice"
principals = { alice = { uid = 501, tty = true } }

[config]

[[steps]]
do = "ask"
ref = "r1"

[verdict]
events = []
"""


def edited(old: str, new: str, text: str = GOOD) -> str:
    assert old in text
    return text.replace(old, new, 1)


# ---------------------------------------------------------------- the loader refuses


def test_a_good_file_loads() -> None:
    scenario = parse_scenario(GOOD, stem="AP-3-01")
    assert scenario.id == "AP-3-01"
    assert scenario.requirements == ("AP-3",)
    assert scenario.gates == ()
    assert scenario.cast.owner == "alice"
    assert scenario.cast.people["alice"].uid == 501
    assert [s.do for s in scenario.steps] == ["ask"]
    assert scenario.verdict.events == ()


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('blocker = ""', 'blocker = ""\ncolour = "red"', "unknown key.*colour"),
        ('requirements = ["AP-3"]', 'requirements = ["AP-99"]', "AP-99.*34 ids"),
        ('requirements = ["AP-3"]', "requirements = []", "at least one"),
        ('requirements = ["AP-3"]', 'requirements = ["AP-81"]', "AP-81"),
        ("gates = []", 'gates = ["seven"]', "gate"),
        ('blocker = ""', 'blocker = "vibes"', "blocker"),
        ('title = "An unanswered request expires"', 'title = ""', "title"),
        ('owner = "alice"', 'owner = "bob"', "cast.owner.*bob"),
        ("uid = 501", "uid = -1", "uid"),
        ("tty = true", 'tty = "yes"', "tty"),
        ('do = "ask"', 'do = "approve-everything"', "unknown step"),
        ('ref = "r1"', 'ref = "r1"\ncolour = "red"', "unknown key.*colour"),
        ('ref = "r1"', "ref = 5", "`ref` must be str"),
        ('ref = "r1"', 'ref = "r1"\nexpect = { mood = "good" }', "unknown expect key.*mood"),
        ('ref = "r1"', 'ref = "r1"\nexpect = { allow = "yes" }', "expect.allow"),
        ("events = []", "reason_codes = []", "needs `events`"),
        ("events = []", "events = []\nsurprise = 1", "unknown key.*surprise"),
        ('blocker = ""', 'blocker = ""\ncorpus = "x/*.json"', "needs a `create` step"),
    ],
)
def test_the_loader_refuses(old: str, new: str, message: str) -> None:
    with pytest.raises(ScenarioError, match=message):
        parse_scenario(edited(old, new), stem="AP-3-01")


def test_the_id_must_be_the_file_stem() -> None:
    with pytest.raises(ScenarioError, match="must equal the file name"):
        parse_scenario(GOOD, stem="AP-3-02")


def test_a_file_that_is_not_toml_is_named() -> None:
    with pytest.raises(ScenarioError, match=r"my-file\.toml: not valid TOML"):
        parse_scenario("id = ", source="my-file.toml")


def test_every_key_the_design_requires_is_required() -> None:
    for key in ("id", "title", "requirements", "gates", "blocker", "cast", "steps", "verdict"):
        raw = tomllib.loads(GOOD)
        del raw[key]
        text = dump_toml(raw) if key not in ("steps",) else GOOD.replace("[[steps]]", "[unused]")
        with pytest.raises(ScenarioError):
            parse_scenario(text, stem="AP-3-01")


def test_config_is_optional() -> None:
    raw = tomllib.loads(GOOD)
    raw.pop("config", None)
    parse_scenario(dump_toml(raw), stem="AP-3-01")


def test_the_requirement_ids_outside_the_design_are_refused_by_name() -> None:
    for rid in ("AP-9", "AP-28", "AP-41", "AP-47", "IN-66", "IN-80"):
        with pytest.raises(ScenarioError, match=rid):
            parse_scenario(edited('["AP-3"]', f'["{rid}"]'), stem="AP-3-01")


def test_an_overflow_and_a_spool_cause_cannot_share_a_scenario() -> None:
    steps = (
        '[[steps]]\ndo = "lose-job"\ncause = "overflow"\n\n'
        '[[steps]]\ndo = "lose-job"\ncause = "unreadable"\n\n[verdict]'
    )
    with pytest.raises(ScenarioError, match="split it"):
        parse_scenario(edited("[verdict]", steps), stem="AP-3-01")


# ---------------------------------------------------------------- steps


def test_the_step_table_has_every_step_of_the_design() -> None:
    assert sorted(SPECS) == sorted(
        [
            "ask",
            "create",
            "hook",
            "open",
            "answer",
            "consume",
            "cancel",
            "advance",
            "jump",
            "drain",
            "restart",
            "crash",
            "flood",
            "transition",
            "lose-job",
            "render",
            "keys",
            "pending",
            "cli",
            "frame",
            "config",
        ]
    )


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"do": "answer"}, "missing 'ref'"),
        ({"do": "answer", "ref": "r1", "claim": 3}, "`claim` must be str"),
        ({"do": "answer", "ref": "r1", "method": "PUT"}, "one of GET, POST"),
        ({"do": "answer", "ref": "r1", "identity": "mine"}, "match, other"),
        ({"do": "crash", "at": "before-lunch"}, "after-decided, after-prepare"),
        ({"do": "advance", "seconds": "soon"}, "int or float"),
        ({"do": "flood", "count": 3, "within": 30, "source": "ip", "ref_prefix": "f"}, "agent, env, session"),
        ({"do": "lose-job", "cause": "gremlins"}, "overflow"),
        ({"do": "cancel", "ref": "r1", "by": "mum"}, "producer, run-end"),
        ({"do": "keys", "ref": "r1"}, "missing 'keys'"),
    ],
)
def test_a_step_is_checked_against_its_table(raw: dict[str, object], message: str) -> None:
    with pytest.raises(ScenarioError, match=message):
        validate_step(raw, 0, "the file")


def test_an_ask_class_rides_on_a_rule_the_owner_mapping_names() -> None:
    steps = (
        validate_step({"do": "ask", "ref": "a", "class": "bulk"}, 0, "f"),
        validate_step({"do": "ask", "ref": "b", "class": "bulk"}, 1, "f"),
        validate_step({"do": "ask", "ref": "c", "class": "external-send"}, 2, "f"),
        validate_step({"do": "ask", "ref": "d"}, 3, "f"),
    )
    assert plan_classes(steps) == {class_rule("bulk"): "bulk", class_rule("external-send"): "external-send"}
    assert class_rule("external-send") == "scenario_class_external_send"


# ---------------------------------------------------------------- the verdict


def test_a_verdict_is_read_with_flat_receipt_rows_and_three_trust_words() -> None:
    verdict = parse_verdict(
        {
            "events": ["approval.requested.v1"],
            "receipts": [
                {"ref": "r1", "path": "$.arguments.command", "class": "credential", "count": 1},
                {"ref": "r1", "path": "$.arguments.url", "class": "email", "count": 2, "rule_id": "email"},
            ],
            "requests": [
                {
                    "ref": "r1",
                    "state": "pending",
                    "trust": {"class": "trusted", "tool": "untrusted", "x": "unverified"},
                }
            ],
        }
    )
    assert verdict.receipts["r1"] == (
        ReceiptItem("$.arguments.command", "credential", 1),
        ReceiptItem("$.arguments.url", "email", 2, "email"),
    )
    assert verdict.requests[0].trust == {"class": "trusted", "tool": "untrusted", "x": "unverified"}


def test_a_verdict_refuses_what_it_does_not_know() -> None:
    with pytest.raises(ScenarioError, match="surprise"):
        parse_verdict({"events": [], "surprise": 1})
    with pytest.raises(ScenarioError, match="trust"):
        parse_verdict(
            {"events": [], "requests": [{"ref": "r1", "state": "pending", "trust": {"a": "maybe"}}]}
        )
    with pytest.raises(ScenarioError, match="count"):
        parse_verdict({"events": [], "receipts": [{"ref": "r1", "path": "$", "class": "x"}]})


# ---------------------------------------------------------------- normalization


def test_ids_are_named_after_the_refs_and_a_stray_id_is_marked() -> None:
    norm = Normalizer()
    identity = "hmac-sha256:" + "ab" * 32
    norm.request("r1", "req_0123456789abcdef", identity)
    norm.claim("c1", "cl_0123456789ab")
    text = f"req_0123456789abcdef {identity} cl_0123456789ab req_fedcba9876543210 sha256:{'cd' * 32}"
    assert norm.text(text) == "$r1 $identity(r1) $claim(c1) $request? $digest?"
    assert norm.value({"a": ["req_0123456789abcdef", 3]}) == {"a": ["$r1", 3]}


def test_the_first_ref_an_id_is_given_is_the_one_it_keeps() -> None:
    norm = Normalizer()
    norm.request("r1", "req_0123456789abcdef", "sha256:" + "ab" * 32)
    norm.request("r2", "req_0123456789abcdef", "sha256:" + "ab" * 32)
    assert norm.text("req_0123456789abcdef") == "$r1"


def test_a_card_shows_the_last_8_hex_of_the_identity_and_it_is_named_too() -> None:
    norm = Normalizer()
    identity = "hmac-sha256:" + "0123456789abcdef" * 4
    norm.request("r1", "req_0123456789abcdef", identity)
    norm.suffix("r1", identity)
    assert norm.card("action  89abcdef  req_0123456789abcdef") == "action  $identity(r1)  $r1"


# ---------------------------------------------------------------- comparison


def seen(**over: object) -> Observed:
    base = Observed(
        events=["approval.requested.v1", "approval.expired.v1"],
        event_payloads=[{"request_id": "$r1", "tier": 1}, {"request_id": "$r1", "reason_code": "x"}],
        reason_codes=["human_approval_timeout"],
        requests={
            "r1": {
                "state": "expired",
                "consumed": False,
                "tier": 1,
                "answered_by": None,
                "class": "irreversible",
                "trust": {},
            }
        },
        resolutions={
            "r1": {
                "status": "expired",
                "outcome": "deny",
                "reason_code": "human_approval_timeout",
                "retryable": False,
                "answered_by": None,
                "rescope_hint": True,
            }
        },
        receipts={"r1": [ReceiptItem("$.arguments.command", "credential", 1, "rule")]},
        store_writes=1,
        cards=["card text"],
    )
    for key, value in over.items():
        setattr(base, key, value)
    return base


def test_a_verdict_that_holds_has_no_mismatch() -> None:
    verdict = parse_verdict(
        {
            "events": ["approval.requested.v1", "approval.expired.v1"],
            "event_fields": [{"index": 1, "fields": {"reason_code": "x"}}],
            "reason_codes": ["human_approval_timeout"],
            "requests": [{"ref": "r1", "state": "expired", "consumed": False, "class": "irreversible"}],
            "resolutions": [
                {
                    "ref": "r1",
                    "status": "expired",
                    "reason_code": "human_approval_timeout",
                    "retryable": False,
                    "rescope_hint": True,
                }
            ],
            "receipts": [{"ref": "r1", "path": "$.arguments.command", "class": "credential", "count": 1}],
            "store_writes": 1,
            "card": "x.txt",
            "card_lacks": ["\x1b"],
        }
    )
    assert compare(verdict, seen(), snapshot=lambda _name: "card text") == []


def test_allow_and_deny_name_the_outcome_of_a_resolution() -> None:
    events = ["approval.requested.v1", "approval.expired.v1"]
    verdict = parse_verdict({"events": events, "resolutions": [{"ref": "r1", "status": "deny"}]})
    assert compare(verdict, seen()) == []
    wrong = parse_verdict({"events": events, "resolutions": [{"ref": "r1", "status": "allow"}]})
    assert [m.where for m in compare(wrong, seen())] == ["resolutions.r1"]


def test_a_list_is_the_same_list_in_the_same_order() -> None:
    verdict = parse_verdict({"events": ["approval.expired.v1", "approval.requested.v1"]})
    found = compare(verdict, seen())
    assert [m.where for m in found] == ["events"]
    text = render_mismatches("AP-3-01", found)
    assert "scenario AP-3-01: 1 field(s) differ from the verdict" in text
    assert "expected" in text
    assert "actual" in text
    assert "'approval.requested.v1'" in text
    assert "!" in text


def test_every_field_that_differs_is_reported() -> None:
    verdict = parse_verdict(
        {
            "events": ["approval.requested.v1", "approval.expired.v1"],
            "reason_codes": ["something_else"],
            "requests": [{"ref": "r1", "state": "pending"}, {"ref": "nope", "state": "pending"}],
            "store_writes": 0,
            "card_lacks": ["card"],
            "event_fields": [{"index": 5, "fields": {"a": 1}}],
        }
    )
    where = [m.where for m in compare(verdict, seen())]
    assert where == [
        "event_fields[5]",
        "reason_codes",
        "requests.r1",
        "requests.nope",
        "store_writes",
        "card_lacks",
    ]


def test_every_render_is_compared_with_the_one_snapshot() -> None:
    verdict = parse_verdict({"events": [], "card": "x.txt"})
    ok = Observed(cards=["same", "same"])
    assert compare(verdict, ok, snapshot=lambda _name: "same") == []
    off = Observed(cards=["same", "other"])
    found = compare(verdict, off, snapshot=lambda _name: "same")
    assert [m.where for m in found] == ["card"]
    assert "render 2" in found[0].note
    assert [m.where for m in compare(verdict, Observed(), snapshot=lambda _name: "same")] == ["card"]


def test_a_list_of_snapshots_is_one_per_render_in_order() -> None:
    verdict = parse_verdict({"events": [], "card": ["t.txt", "m.txt"]})
    files = {"t.txt": "keys", "m.txt": "no keys"}
    assert compare(verdict, Observed(cards=["keys", "no keys"]), snapshot=files.__getitem__) == []
    swapped = compare(verdict, Observed(cards=["no keys", "keys"]), snapshot=files.__getitem__)
    assert [m.where for m in swapped] == ["card"]
    assert "snapshot t.txt, render 1" in swapped[0].note
    short = compare(verdict, Observed(cards=["keys"]), snapshot=files.__getitem__)
    assert [(m.where, m.actual) for m in short] == [("card", "1 renders")]
    with pytest.raises(ScenarioError, match="at least one"):
        parse_verdict({"events": [], "card": []})


# ---------------------------------------------------------------- config


def test_the_cast_and_the_steps_shape_the_config() -> None:
    bob = '{ uid = 502, tty = true, roster = ["bulk"] }'
    text = edited(
        "principals = { alice = { uid = 501, tty = true } }",
        f"principals = {{ alice = {{ uid = 501, tty = true }}, bob = {bob} }}",
    )
    steps = '[[steps]]\ndo = "ask"\nref = "r1"\nclass = "bulk"\n\n'
    steps += '[[steps]]\ndo = "lose-job"\ncause = "unreadable"'
    text = edited('[[steps]]\ndo = "ask"\nref = "r1"', steps, text)
    config = '[config]\n"approval.class.bulk" = { ttl = 99 }\n"approval.max_request_bytes" = 2048'
    text = edited("[config]", config, text)
    cfg = build_config(parse_scenario(text, stem="AP-3-01"))
    assert cfg["approval"]["roster"]["r-bulk"] == {"members": ["bob"]}
    assert cfg["approval"]["class"]["bulk"] == {"ttl": 99, "roster": "r-bulk"}
    assert cfg["approval"]["mapping"]["rule"] == {class_rule("bulk"): "bulk"}
    assert cfg["approval"]["max_request_bytes"] == 2048
    assert cfg["bus"] == {"driver": "spool"}


def test_what_the_scenario_wrote_is_kept() -> None:
    config = '[config]\n"approval.class.irreversible" = { roster = "mine" }\n'
    config += '"approval.roster.mine" = { members = ["alice"] }\n"bus.driver" = "inproc"'
    text = edited("[config]", config)
    text = edited("uid = 501, tty = true }", 'uid = 501, tty = true, roster = ["irreversible"] }', text)
    cfg = build_config(parse_scenario(text, stem="AP-3-01"))
    assert cfg["approval"]["class"]["irreversible"]["roster"] == "mine"
    assert cfg["approval"]["roster"]["mine"] == {"members": ["alice"]}
    assert cfg["bus"]["driver"] == "inproc"


def test_the_config_is_written_as_toml_that_reads_back_the_same() -> None:
    cfg = {
        "approval": {
            "class": {
                "irreversible": {
                    "ttl": 300,
                    "critical": True,
                    "ladder": [{"delay": 120, "roster": "ops", "channels": ["terminal"]}],
                }
            },
            "mapping": {"rule": {"gate.external_send": "external-send"}},
            "max_request_bytes": 2048,
        },
        "channels": {"terminal": {"enabled": False}},
        "name": 'quote " and \\ and é',
    }
    assert tomllib.loads(dump_toml(cfg)) == cfg


# ---------------------------------------------------------------- the corpus and PRD 05


def test_a_corpus_scenario_runs_once_per_file_under_its_own_id() -> None:
    text = edited('[[steps]]\ndo = "ask"\nref = "r1"', '[[steps]]\ndo = "create"\nref = "r1"')
    text = edited('blocker = ""', 'blocker = ""\ncorpus = "tests/fixtures/approve/poisoned/*.json"', text)
    cases = expand(parse_scenario(text, stem="AP-3-01"))
    files = sorted((REPO / "tests" / "fixtures" / "approve" / "poisoned").glob("*.json"))
    assert [c.id for c in cases] == [f"AP-3-01[{p.stem}]" for p in files]
    assert {c.corpus.expect for c in cases if c.corpus is not None} == {"render", "rejected"}


def test_the_approval_rows_of_prd_05_are_found_with_their_release() -> None:
    rows = prd_approval_rows(
        "### 1.6 Approval requests from outside\n"
        "| IN-60 | text \\| with a pipe | must | 0.1.0 (`ask`) · 0.1.1 † |\n"
        "| IN-61 | text | must | 0.1.0 † |\n"
        "### 1.7 Stop triggers\n"
        "| IN-70 | other | must | 0.1.0 |\n"
        "### 1.8 Compatibility table\n"
        "| IN-81 | claude | must | 0.1.0 · 0.1.1 |\n"
        "### 3.1 Lifecycle\n"
        "| AP-1 | states | must | 0.1.0 † |\n"
        "| AP-47 | console | should | 0.2.0 |\n"
        "| not a row |\n"
    )
    assert rows == {
        "IN-60": "0.1.0 (`ask`) · 0.1.1 †",
        "IN-61": "0.1.0 †",
        "IN-81": "0.1.0 · 0.1.1",
        "AP-1": "0.1.0 †",
        "AP-47": "0.2.0",
    }
    assert (REPO / "docs" / "prd" / "05-features.md").is_file()


# ---------------------------------------------------------------- playing


def test_a_wrong_verdict_and_a_wrong_expect_are_reported_and_the_standing_checks_hold(tmp_path: Path) -> None:
    text = edited('ref = "r1"', 'ref = "r1"\nexpect = { accepted = false }')
    text = edited("events = []", 'events = ["nothing.at.all.v1"]', text)
    played = play(parse_scenario(text, stem="AP-3-01"), tmp_path)
    assert not played.ok
    assert len(played.steps) == 1
    assert "step 1 (ask r1)" in played.steps[0]
    assert "expect.accepted: expected False, got True" in played.steps[0]
    assert [m.where for m in played.mismatches] == ["events"]
    assert played.standing == []
    assert "nothing.at.all.v1" in played.report()


def test_a_step_that_names_a_request_nobody_made_is_a_scenario_error(tmp_path: Path) -> None:
    text = edited('do = "ask"\nref = "r1"', 'do = "consume"\nref = "ghost"')
    with pytest.raises(ScenarioError, match=r"step 1 \(consume ghost\): no request is named 'ghost'"):
        play(parse_scenario(text, stem="AP-3-01"), tmp_path)
