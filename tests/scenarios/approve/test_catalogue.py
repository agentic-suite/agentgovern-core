"""7.13 The approval scenario catalogue (AP-81; design/approve-ops.md §4, §5).

One pytest case per scenario file, with the file stem as its id (a corpus scenario runs once per corpus file,
as ``<scenario id>[<file stem>]``), and the meta tests of §4.7: the catalogue covers every requirement of
§4.1 and every release blocker, and every file is well formed.

A scenario that does not load is a failing case under its file stem, so one bad file never hides the others.
Run one with ``pytest tests/scenarios/approve/test_catalogue.py -k AP-3-01``.
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

import pytest

from tests.scenarios.approve.runner import (
    BLOCKERS,
    GROUPS,
    REPO,
    REQUIREMENT_IDS,
    SCENARIO_DIR,
    Case,
    discover,
    expand,
    load_scenario,
    play,
    prd_approval_rows,
    scenario_files,
)
from tests.scenarios.approve.verdict import ScenarioError

pytestmark = pytest.mark.req("AP-81")

PRD_05 = REPO / "docs" / "prd" / "05-features.md"
#: AP-81 is the catalogue itself: the meta tests below prove it, so it has no scenario of its own.
CATALOGUE_ROW = "AP-81"

FOUND = discover()


# ---------------------------------------------------------------- one case per scenario


@pytest.mark.parametrize("found", [item for _id, item in FOUND], ids=[ident for ident, _item in FOUND])
def test_scenario(found: Case | ScenarioError, tmp_path: Path) -> None:
    if isinstance(found, ScenarioError):
        pytest.fail(str(found), pytrace=False)
    cast = found.scenario.cast
    owner_uid = cast.people[cast.owner].uid
    taken = [name for name, p in cast.people.items() if p.uid == os.getuid() and p.uid != owner_uid]
    if taken:  # the suite runs as that uid (root under `unshare -r`), so the store is theirs, not the owner's
        pytest.skip(f"the suite runs as uid {os.getuid()}, which the cast gives to {taken[0]}")
    played = play(found.scenario, tmp_path, found.corpus, case_id=found.id)
    assert played.ok, played.report()


# ---------------------------------------------------------------- the meta tests (§4.7)


def loaded() -> list[tuple[Path, list[Case]]]:
    """Every scenario file that loads, with its cases. A file that does not load fails another test."""
    out: list[tuple[Path, list[Case]]] = []
    for path in scenario_files():
        try:
            out.append((path, expand(load_scenario(path))))
        except ScenarioError:
            continue
    return out


def test_the_requirement_list_is_the_34_ids_of_the_design() -> None:
    assert len(REQUIREMENT_IDS) == 34
    assert len(set(REQUIREMENT_IDS)) == 34
    spot_checks = {"AP-1", "AP-8", "AP-10", "AP-14", "AP-20", "AP-27", "AP-40", "AP-95", "IN-60", "IN-81"}
    assert spot_checks <= set(REQUIREMENT_IDS)
    assert CATALOGUE_ROW not in REQUIREMENT_IDS


def test_every_requirement_has_a_scenario() -> None:
    covered = {rid for _path, cases in loaded() for case in cases[:1] for rid in case.scenario.requirements}
    assert sorted(set(REQUIREMENT_IDS) - covered) == [], "requirements with no scenario"


def test_prd_05_has_no_approval_row_marked_0_1_0_that_the_list_leaves_out() -> None:
    rows = prd_approval_rows(PRD_05.read_text(encoding="utf-8"))
    assert rows, "the approval rows of PRD 05 were not found: has its table changed shape?"
    marked = {rid for rid, release in rows.items() if release.startswith("0.1.0")}
    left_out = sorted(marked - set(REQUIREMENT_IDS) - {CATALOGUE_ROW})
    assert left_out == [], "rows marked 0.1.0 in PRD 05 that design/approve-ops.md §4.1 leaves out"


def test_each_blocker_has_a_scenario() -> None:
    covered = {case.scenario.blocker for _path, cases in loaded() for case in cases[:1]}
    assert sorted(set(BLOCKERS) - covered) == [], "release blockers with no scenario"


def test_corpus_scenarios_cover_every_file_of_their_corpus() -> None:
    for path, cases in loaded():
        corpus = cases[0].scenario.corpus
        if corpus is None:
            continue
        files = sorted(p.stem for p in REPO.glob(corpus))
        assert files, f"{path.name}: the corpus {corpus!r} matches no file"
        assert sorted(c.corpus.stem for c in cases if c.corpus is not None) == files, path.name
        assert [c.id for c in cases] == [f"{cases[0].scenario.id}[{stem}]" for stem in files], path.name


def test_the_poisoned_corpus_scenario_plays_all_of_its_files() -> None:
    poisoned = sorted(p.stem for p in (REPO / "tests" / "fixtures" / "approve" / "poisoned").glob("*.json"))
    played = sorted(
        c.corpus.stem
        for _path, cases in loaded()
        for c in cases
        if c.scenario.blocker == "poisoned-corpus" and c.corpus is not None
    )
    assert played == poisoned


def test_every_file_parses_with_only_known_keys_and_steps() -> None:
    broken = []
    for path in scenario_files():
        try:
            expand(load_scenario(path))
        except ScenarioError as exc:
            broken.append(str(exc))
    assert broken == []


def test_every_scenario_id_is_its_file_stem_and_is_unique() -> None:
    stems = [path.stem for path in scenario_files()]
    assert len(stems) == len(set(stems)), "two scenario files share a name"
    for path in scenario_files():
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        assert raw.get("id") == path.stem, path.name


def test_every_verdict_lists_events() -> None:
    for path in scenario_files():
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        verdict = raw.get("verdict")
        assert isinstance(verdict, dict), f"{path.name}: the file has no [verdict] table"
        assert "events" in verdict, f"{path.name}: the verdict has no `events`"


def test_no_scenario_file_hides_outside_the_groups() -> None:
    stray = [
        p.relative_to(SCENARIO_DIR).as_posix()
        for p in SCENARIO_DIR.rglob("*.toml")
        if p.parent.name not in GROUPS or p.parent.parent != SCENARIO_DIR
    ]
    assert stray == [], "scenario files outside approve/<group>/ are never run"


def test_every_card_snapshot_a_verdict_names_exists() -> None:
    for path, cases in loaded():
        for name in cases[0].scenario.verdict.card:
            assert (SCENARIO_DIR / "snapshots" / name).is_file(), f"{path.name}: snapshots/{name} is missing"


def test_every_corpus_file_is_json_the_runner_can_read() -> None:
    for path in sorted((REPO / "tests" / "fixtures" / "approve" / "poisoned").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["expect"] in ("render", "rejected"), path.name
