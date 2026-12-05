"""Each posture preset passes its own golden set (design/decide.md §12, §17.3; WBS 3.10, #264; G17).

``tests/fixtures/golden/<preset>/`` holds the same calls for every preset, one per §12 row and §11.1
gate row plus the §17.1 examples, with the decision each preset must keep. They replay against the
shipped preset (what a store with no policy files decides with) and against the ``init --posture``
scaffold of it, which must decide the same. The planted flip (G17) turns a preset deny into a permit in
a copy and checks that the set fails, the same way each time, naming the rule and the case.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentgovern.decide import posture
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.load import Snapshot, load
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.decision import Outcome
from agentgovern.testing.golden import GoldenCase, GoldenMismatch, check_golden, read_golden

pytestmark = pytest.mark.req("DE-15", "D-31", "BX-15")

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "golden"
PRESETS = ("strict", "balanced", "permissive")


def preset_snapshot(name: str, tmp_path: Path) -> Snapshot:
    """The shipped preset, as a store with no policy files loads it (Q3)."""
    loaded = load(PolicyRoot(tmp_path / "no-policy", "store"), Settings(posture=name))
    assert isinstance(loaded, Snapshot), getattr(loaded, "errors", loaded)
    assert loaded.source == "preset"
    return loaded


def scaffold(name: str, dest: Path, *edits: tuple[str, str]) -> Path:
    """The ``init --posture`` files of ``name`` in ``dest``, with each ``(old, new)`` edit made."""
    dest.mkdir()
    for file, data in posture.scaffold(name).items():
        text = data.decode("utf-8")
        for old, new in edits if file == posture.POSTURE_FILE else ():
            assert old in text, old
            text = text.replace(old, new, 1)
        (dest / file).write_text(text, encoding="utf-8")
    return dest


@pytest.mark.parametrize("name", PRESETS)
def test_each_preset_passes_its_own_golden_set(name: str, tmp_path: Path) -> None:
    results = check_golden(GOLDEN / name, policy=preset_snapshot(name, tmp_path))
    assert len(results) == len(read_golden(GOLDEN / name / f"{name}.json").cases) > 0


@pytest.mark.parametrize("name", PRESETS)
def test_the_scaffold_passes_the_same_golden_set(name: str, tmp_path: Path) -> None:
    check_golden(GOLDEN / name, policy=scaffold(name, tmp_path / "policy"))


def test_every_preset_set_has_the_same_calls() -> None:
    calls = {name: [c.model_dump() for c in _cases(name)] for name in PRESETS}
    for name in PRESETS:
        assert [{k: v for k, v in c.items() if k != "expect"} for c in calls[name]] == [
            {k: v for k, v in c.items() if k != "expect"} for c in calls["strict"]
        ]


def test_the_sets_show_how_the_presets_differ() -> None:
    """strict is never looser than balanced, and balanced never looser than permissive."""
    rank = {Outcome.ALLOW: 0, Outcome.ASK: 1, Outcome.DENY: 2}
    names = [c.name for c in _cases("strict")]
    strict, balanced, permissive = (_outcomes(n) for n in PRESETS)
    for name, s, b, p in zip(names, strict, balanced, permissive, strict=True):
        assert rank[s] >= rank[b] >= rank[p], name


def _cases(name: str) -> list[GoldenCase]:
    return list(read_golden(GOLDEN / name / f"{name}.json").cases)


def _outcomes(name: str) -> list[Outcome]:
    expects = [c.expect for c in _cases(name)]
    assert all(e is not None for e in expects), name
    return [e.outcome for e in expects if e is not None]


# ---- G17: a planted flip fails, the same way each time ---------------------------------------------

#: rule flipped -> {case: what it now decides}. Every changed case was a deny by that rule.
FLIPS = {
    # The §17.3 flip. Both pairs it covers are critical, so the gate still asks: deny becomes ask.
    "balanced.deny_prod_destructive": {
        "force push in prod is denied": Outcome.ASK,
        "dropping a table in prod": Outcome.ASK,
    },
    # A deny outside the gate: deny becomes allow.
    "balanced.deny_secret_read": {"reading a secret value": Outcome.ALLOW},
}


@pytest.mark.parametrize("rule", sorted(FLIPS))
def test_a_planted_flip_fails_three_times_alike_naming_the_rule_and_the_case(
    rule: str, tmp_path: Path
) -> None:
    flipped = scaffold("balanced", tmp_path / "policy", *_forbid_to_permit(f'@id("{rule}")'))
    messages = []
    for _ in range(3):
        with pytest.raises(GoldenMismatch) as err:
            check_golden(GOLDEN / "balanced", policy=flipped)
        messages.append(str(err.value))
        assert {r.case: r.actual for r in err.value.results} == FLIPS[rule]
        assert all(r.expected is Outcome.DENY and r.expected_rule == rule for r in err.value.results)
        assert all(r.loosened for r in err.value.results)
    assert messages[0] == messages[1] == messages[2]
    assert rule in messages[0]
    assert all(case in messages[0] for case in FLIPS[rule])


def _forbid_to_permit(head: str) -> list[tuple[str, str]]:
    """The edit that turns the rule starting with ``head`` from ``forbid`` into ``permit``."""
    text = posture.preset_bytes("balanced").decode("utf-8")
    start = text.index(head)
    end = text.index("forbid", start)
    return [(text[start : end + len("forbid")], text[start:end] + "permit")]
