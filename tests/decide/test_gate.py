"""3.9: the human-gate class (design/decide.md §11; DE-14, D-31, D-84; Q6, Q7, Q8, Q27; #263).

The gate set ships in ``data/policy/gate.cedar`` and is evaluated after the owner policy on every
request (phase B). Each §11.1 row is checked on its own (which gate rules a call matches), then through
the engine: an owner ``permit`` cannot lower the gate, an owner ``forbid`` can make it stricter, and a
waiver in ``policy.toml`` fails ``check`` with exit 2 and denies every call at runtime (Q8).
Acceptance (WBS 3.9): changing the gate default without the amendment fails ``check``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.action import load_vocabulary
from agentgovern.decide import gate
from agentgovern.decide.engine import Engine, Settings
from agentgovern.decide.policy.check import render, run_check
from agentgovern.decide.policy.load import PolicyLoader, Snapshot
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decision import Outcome
from agentgovern.errors import ExitCode
from tests.decide import matrix
from tests.decide.posture_support import (
    IN_PROJECT,
    IN_STORE,
    OUTSIDE,
    call,
    decide,
    gate_matches,
    loaded,
    write_policy,
)
from tests.decide.test_engine import make_action, make_ctx

pytestmark = pytest.mark.req("DE-14", "D-31", "D-84")

ALLOW_ALL = '@id("owner.allow_all") @reason_code("policy_match")\npermit (principal, action, resource);\n'

#: The §11.1 table: rule -> reason code. ``gate.self_protect`` is the one forbid.
TABLE = {
    "gate.destructive_shell": "irreversible_action",
    "gate.prod_infra": "human_gate_required",
    "gate.external_send": "human_gate_required",
    "gate.secrets_write": "human_gate_required",
    "gate.iam": "human_gate_required",
    "gate.money": "human_gate_required",
    "gate.irreversible": "irreversible_action",
    "gate.declared": "human_gate_required",
    "gate.self_protect": "policy_match",
}


@pytest.fixture(scope="module")
def open_policy(tmp_path_factory: pytest.TempPathFactory) -> Snapshot:
    """An owner policy that permits everything, so phase A never asks or denies by itself."""
    return loaded(write_policy(tmp_path_factory.mktemp("gate") / "policy", ALLOW_ALL))


# ---- the gate set ---------------------------------------------------------------------------------


def test_the_shipped_gate_set_is_the_section_11_1_table() -> None:
    rules = gate.rules()
    assert {r.id: r.reason_code for r in rules.values()} == TABLE
    assert {r.id for r in rules.values() if r.effect == "forbid"} == {"gate.self_protect"}
    assert all(r.criticality is not None for r in rules.values())  # the gate never borrows a pair's risk


def test_the_gate_text_is_the_packaged_file() -> None:
    assert gate.gate_bytes().decode("utf-8") == gate.gate_text()
    assert gate.LABEL == "agentgovern:gate.cedar"
    for rule_id in TABLE:  # each rule carries a comment saying what it does
        assert f'@id("{rule_id}")' in gate.gate_text()


# ---- each row (§11.1) ----------------------------------------------------------------------------

IRREVERSIBLE = "gate.irreversible"
SELF_PROTECT = {"gate.self_protect": "deny"}


@pytest.mark.parametrize(
    ("name", "case", "matched"),
    [
        ("destructive shell", call("shell.exec_destructive"), {"gate.destructive_shell", IRREVERSIBLE}),
        ("prod infra in prod", call("cloud.deploy", env="prod"), {"gate.prod_infra"}),
        ("prod infra, unknown env is prod", call("db.schema_change", env="unknown"), {"gate.prod_infra"}),
        ("prod infra in staging", call("cloud.update", env="staging"), set()),
        ("prod infra: scale", call("cloud.scale", env="prod"), {"gate.prod_infra"}),
        ("prod infra: truncate", call("db.truncate", env="prod"), {"gate.prod_infra", "gate.irreversible"}),
        ("external send: email", call("email.send"), {"gate.external_send"}),
        ("external send: internal email", call("email.send_internal"), set()),
        ("external send: every notify", call("notify.chat"), {"gate.external_send"}),
        ("external send: webhook", call("notify.webhook"), {"gate.external_send"}),
        ("external send: declared tool", call("tool.external_send", kind="declared"), {"gate.external_send"}),
        ("external send: declared class on a webhook pair",
         call("http.post", kind="declared", action_class="external_send"), {"gate.external_send"}),
        ("external send: mcp class on a webhook pair",
         call("http.post", kind="mcp", action_class="external_send"), {"gate.external_send"}),
        ("secrets write", call("secrets.write"), {"gate.secrets_write"}),
        ("secrets rotate", call("secrets.rotate"), {"gate.secrets_write"}),
        ("secrets delete", call("secrets.delete"), {"gate.secrets_write", "gate.irreversible"}),
        ("secrets list", call("secrets.list"), set()),
        ("iam grant", call("iam.grant"), {"gate.iam", "gate.irreversible"}),
        ("iam issue token", call("iam.issue_token"), {"gate.iam"}),
        ("iam revoke", call("iam.revoke"), set()),
        ("money: charge", call("payment.charge"), {"gate.money"}),
        ("money: refund", call("payment.refund"), {"gate.money", "gate.irreversible"}),
        ("money: subscribe", call("payment.subscribe"), {"gate.money"}),
        ("money: tool.money", call("tool.money"), {"gate.money", "gate.irreversible"}),
        ("money: declared class on a write pair", call("tool.write", kind="declared", action_class="money"),
         {"gate.money"}),
        ("money: payment read", call("payment.read"), set()),
        ("irreversible: tool.irreversible", call("tool.irreversible"), {"gate.irreversible"}),
        ("irreversible: declared class", call("fs.write", kind="declared", action_class="irreversible"),
         {"gate.irreversible"}),
        ("irreversible: critical pair", call("approval.grant"), {"gate.irreversible"}),
        ("irreversible: critical pair in dev", call("db.drop", env="dev"), {"gate.irreversible"}),
        ("declared human gate on a read", call("fs.read", kind="declared", human_gate="required"),
         {"gate.declared"}),
        ("self protect: write into the store", call("fs.write", target=IN_STORE), SELF_PROTECT),
        ("self protect: chmod in the store", call("fs.chmod", target=IN_STORE), SELF_PROTECT),
        ("self protect: delete in the store", call("fs.delete", target=IN_STORE), SELF_PROTECT),
        ("self protect: copy into the store", call("fs.copy", target=IN_STORE), SELF_PROTECT),
        ("self protect: move into the store", call("fs.move", target=IN_STORE), SELF_PROTECT),
        ("self protect: append in the store", call("fs.append", target=IN_STORE), SELF_PROTECT),
        ("self protect: read in the store", call("fs.read", target=IN_STORE), set()),
        ("self protect: write in the project", call("fs.write", target=IN_PROJECT), set()),
        ("self protect: write outside", call("fs.write", target=OUTSIDE), set()),
        ("nothing: a read", call("fs.read"), set()),
        ("nothing: an arbitrary command", call("shell.exec"), set()),
    ],
)  # fmt: skip
def test_each_gate_row_matches_what_the_table_says(
    open_policy: Snapshot, name: str, case: matrix.Case, matched: set[str] | dict[str, str]
) -> None:
    want = matched if isinstance(matched, dict) else dict.fromkeys(matched, "ask")
    assert gate_matches(open_policy, case) == want, name


#: The fs verbs that only look: every other fs verb writes, creates, links or changes metadata at its
#: target, so it must not reach the store or the policy root (Q27).
FS_LOOKS_ONLY = frozenset({"read", "list", "stat"})


def test_self_protect_covers_every_fs_verb_that_changes_its_target(open_policy: Snapshot) -> None:
    """Read from the vocabulary, so an fs verb added later is protected or named here on purpose."""
    verbs = sorted(verb for domain, verb in load_vocabulary().pairs() if domain == "fs")
    assert set(verbs) > FS_LOOKS_ONLY
    for verb in verbs:
        want = {} if verb in FS_LOOKS_ONLY else SELF_PROTECT
        assert gate_matches(open_policy, call(f"fs.{verb}", target=IN_STORE)) == want, verb


def test_the_gate_matches_what_the_oracle_says_on_every_matrix_case(open_policy: Snapshot) -> None:
    """The rows above, on every case of the G3 matrix: phase B alone against the §11.1 oracle."""
    wrong = []
    for case in matrix.cases():
        want = dict.fromkeys(matrix.gate_asks(case), "ask")
        if matrix.gate_denies(case):  # Cedar reports only the forbid when one matches
            want = dict.fromkeys(matrix.gate_denies(case), "deny")
        got = gate_matches(open_policy, case)
        if got != want:
            wrong.append(f"{case.label}: expected {sorted(want)}, got {sorted(got)}")
    assert not wrong, f"{len(wrong)} cases differ:\n" + "\n".join(wrong[:40])


# ---- owner rules cannot lower it; they can make it stricter ---------------------------------------


@pytest.mark.parametrize(
    ("case", "rule", "reason"),
    [
        (call("payment.charge"), "gate.money", "human_gate_required"),
        (call("email.send"), "gate.external_send", "human_gate_required"),
        (call("shell.exec_destructive"), "gate.destructive_shell", "irreversible_action"),
        (call("cloud.deploy", env="prod"), "gate.prod_infra", "human_gate_required"),
        (call("iam.issue_token"), "gate.iam", "human_gate_required"),
        (call("secrets.write"), "gate.secrets_write", "human_gate_required"),
        (call("db.drop", env="dev"), "gate.irreversible", "irreversible_action"),
        (call("tool.read", kind="declared", human_gate="required"), "gate.declared", "human_gate_required"),
    ],
)
def test_an_owner_permit_cannot_lower_the_gate(
    open_policy: Snapshot, case: matrix.Case, rule: str, reason: str
) -> None:
    d = decide(open_policy, case)
    assert (d.outcome, d.matched_rule, d.reason_code) == (Outcome.ASK, rule, reason)


def test_without_a_gate_match_the_owner_permit_allows(open_policy: Snapshot) -> None:
    d = decide(open_policy, call("fs.read"))
    assert (d.outcome, d.matched_rule) == (Outcome.ALLOW, "owner.allow_all")


def test_self_protect_denies_even_what_the_owner_permits(open_policy: Snapshot) -> None:
    d = decide(open_policy, call("fs.write", target=IN_STORE))
    assert (d.outcome, d.matched_rule, d.reason_code) == (Outcome.DENY, "gate.self_protect", "policy_match")


def test_self_protect_covers_the_policy_root_outside_the_store(tmp_path: Path) -> None:
    """``AGENTGOVERN_POLICY_PATH`` may name a root outside the store; it is protected the same (Q27)."""
    root = write_policy(tmp_path / "elsewhere" / "policy", ALLOW_ALL)
    snap = loaded(root)
    d = decide(snap, call("fs.append", target=str(root / "rules.cedar")))
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "gate.self_protect")


def test_an_owner_forbid_makes_the_gate_stricter(tmp_path: Path) -> None:
    rules = ALLOW_ALL + (
        '@id("owner.no_email") @reason_code("policy_match")\n'
        'forbid (principal, action == Agentgovern::Action::"email.send", resource);\n'
    )
    snap = loaded(write_policy(tmp_path / "policy", rules))
    d = decide(snap, call("email.send"))
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "owner.no_email")


def test_an_owner_rule_cannot_take_a_gate_id(tmp_path: Path) -> None:
    rules = '@id("gate.money") @reason_code("policy_match")\npermit (principal, action, resource);\n'
    root = write_policy(tmp_path / "policy", rules)
    report = run_check(PolicyRoot(root, "env"), Settings(), cwd=tmp_path)
    assert report.exit_code is ExitCode.USAGE
    assert "reserved" in render(report, cwd=tmp_path)


# ---- changing the default needs the amendment (§11.2, Q8) ------------------------------------------

WAIVER = 'version = "1"\ndefault = "ask"\n\n[gate]\nwaive = ["gate.money"]\n'


def test_a_gate_waiver_fails_check_with_exit_2(tmp_path: Path) -> None:
    root = write_policy(tmp_path / "policy", ALLOW_ALL, manifest=WAIVER)
    report = run_check(PolicyRoot(root, "env"), Settings(), cwd=tmp_path)
    assert report.exit_code is ExitCode.USAGE
    lines = render(report, cwd=tmp_path).splitlines()
    assert lines[0] == (
        "policy/policy.toml:5:1: error policy_invalid: "
        "gate.money cannot be waived without a signed policy (0.1.0-M4)"
    )


def test_a_gate_waiver_denies_every_call_at_runtime(tmp_path: Path) -> None:
    root = write_policy(tmp_path / "policy", ALLOW_ALL, manifest=WAIVER)
    source = PolicyLoader(PolicyRoot(root, "env"), Settings())
    engine = Engine(tmp_path / "store", settings=Settings(), source=source)
    for pair in (("payment", "charge"), ("fs", "read")):
        d = engine.decide(make_action(*pair), make_ctx())
        assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")


def test_an_empty_waiver_list_changes_nothing(tmp_path: Path) -> None:
    manifest = 'version = "1"\ndefault = "ask"\n\n[gate]\nwaive = []\n'
    root = write_policy(tmp_path / "policy", ALLOW_ALL, manifest=manifest)
    assert run_check(PolicyRoot(root, "env"), Settings(), cwd=tmp_path).exit_code is ExitCode.OK
    d = decide(loaded(root), call("payment.charge"))
    assert (d.outcome, d.matched_rule) == (Outcome.ASK, "gate.money")
