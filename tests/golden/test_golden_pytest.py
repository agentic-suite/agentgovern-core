"""The opt-in pytest plugin and the planted flip, gate G17 (design/decide.md §17.2, §17.3; WBS 3.21, 3.24).

``pytest_plugins = ["agentgovern.testing.golden"]`` gives the ``golden_decisions`` fixture; nothing is
loaded automatically (Q23). The planted flip runs a builder's test suite three times in fresh pytest
processes, each with another hash seed: every run fails, with the same lines naming the rule, the case
and the golden file.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from agentgovern.testing.golden import GoldenDecisions, GoldenMismatch
from tests.golden.support import (
    FLIP,
    FLIPPED_CASE,
    FLIPPED_RULE,
    SAMPLE_FILE,
    SAMPLE_GOLDEN,
    SAMPLE_POLICY,
    copy_policy,
    snapshot,
)

pytestmark = pytest.mark.req("BX-15")

pytest_plugins = ["agentgovern.testing.golden"]

_SUITE = """\
from pathlib import Path


def test_the_golden_decisions_hold(golden_decisions):
    golden_decisions.check(Path({golden!r}), policy=Path({policy!r}))
"""


def test_the_fixture_gives_the_helpers(golden_decisions: GoldenDecisions) -> None:
    assert isinstance(golden_decisions, GoldenDecisions)
    assert len(golden_decisions.check(SAMPLE_GOLDEN, policy=SAMPLE_POLICY)) == 11
    results = golden_decisions.replay(SAMPLE_FILE, policy=snapshot(SAMPLE_POLICY))
    assert [r for r in results if r.changed] == []


def test_the_fixture_fails_a_flip_and_records(golden_decisions: GoldenDecisions, tmp_path: Path) -> None:
    policy = copy_policy(tmp_path / "policy", FLIP)
    with pytest.raises(GoldenMismatch, match=FLIPPED_RULE):
        golden_decisions.check(SAMPLE_FILE, policy=policy)
    changed = [r for r in golden_decisions.replay(SAMPLE_FILE, policy=policy) if r.changed]
    assert [r.case for r in changed] == [FLIPPED_CASE]  # replay reports, it does not raise
    copy = tmp_path / "golden.json"
    copy.write_bytes(SAMPLE_FILE.read_bytes())
    assert golden_decisions.record(copy, policy=policy) == [copy]
    golden_decisions.check(copy, policy=policy)  # the recorded file holds the new decision


def _suite(tmp_path: Path, policy: Path) -> Path:
    """A builder's test folder: a conftest that opts in, and one test that checks the golden file."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text('pytest_plugins = ["agentgovern.testing.golden"]\n', encoding="utf-8")
    test = _SUITE.format(golden=str(SAMPLE_FILE), policy=str(policy))
    (suite / "test_golden_decisions.py").write_text(test, encoding="utf-8")
    return suite


def _pytest(suite: Path, seed: int) -> tuple[int, list[str]]:
    """Run the suite in a fresh pytest process; its exit code and the lines naming a golden change."""
    env = {**os.environ, "PYTHONHASHSEED": str(seed)}
    argv = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(suite),
        str(suite),
    ]
    done = subprocess.run(argv, cwd=suite, env=env, capture_output=True, text=True, timeout=120, check=False)
    lines = [line for line in done.stdout.splitlines() if "golden flip:" in line or "golden change:" in line]
    return done.returncode, lines


def test_a_planted_flip_fails_the_build_three_times_the_same_way(tmp_path: Path) -> None:
    """G17: a policy change that turns a golden deny into allow fails the suite, deterministically."""
    policy = copy_policy(tmp_path / "policy", FLIP)
    suite = _suite(tmp_path, policy)
    runs = [_pytest(suite, seed) for seed in (0, 1, 2)]
    codes = [code for code, _ in runs]
    assert codes == [pytest.ExitCode.TESTS_FAILED] * 3, runs
    first = runs[0][1]
    assert first, runs
    assert all(lines == first for _, lines in runs)
    expected = (
        f'golden flip: case "{FLIPPED_CASE}" ({SAMPLE_FILE}): expected deny by {FLIPPED_RULE}, '
        f"got allow by {FLIPPED_RULE} (policy {snapshot(policy).policy.hash})"
    )
    assert all(expected in line for line in first), first


def test_the_same_suite_passes_on_the_unchanged_policy(tmp_path: Path) -> None:
    code, lines = _pytest(_suite(tmp_path, SAMPLE_POLICY), 0)
    assert (code, lines) == (pytest.ExitCode.OK, [])


def test_nothing_is_loaded_until_a_suite_opts_in() -> None:
    """``import agentgovern`` does not load the runner; the runner loads neither pytest nor the binding."""
    probe = (
        "import sys, agentgovern\n"
        "assert 'agentgovern.testing.golden' not in sys.modules\n"
        "import agentgovern.testing.golden\n"
        "names = ('pytest', 'cedarpy', 'agentgovern.testing._golden_fixture')\n"
        "print(sorted(n for n in names if n in sys.modules))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=60, check=False
    )
    assert (done.returncode, done.stdout.strip()) == (0, "[]"), done.stderr
