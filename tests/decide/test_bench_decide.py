"""The decide benchmark harness, gate G4 (WBS 3.19, #273; design/decide.md §18; DE-8, X-6).

The benchmark itself never runs in the test suite at full size: these tests check its maths, its
results file and its G4 check, and run it end to end with a tiny iteration count.
"""

from __future__ import annotations

import getpass
import importlib.util
import platform
import shutil
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

from agentgovern.results import Baseline, Metric, Results, to_text

pytestmark = pytest.mark.req("DE-8", "X-6")

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_decide", ROOT / "scripts" / "bench_decide.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_decide"] = mod
    spec.loader.exec_module(mod)
    return mod


bench = _load()


# ---- percentiles ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("q", "want"), [(50, 50), (95, 95), (99, 99), (100, 100), (1, 1)])
def test_percentile_is_the_nearest_rank(q: int, want: int) -> None:
    assert bench.percentile(list(range(1, 101)), q) == want


def test_percentile_sorts_its_input_and_leaves_it_alone() -> None:
    samples = [30, 10, 20]
    assert bench.percentile(samples, 50) == 20
    assert samples == [30, 10, 20]


def test_percentile_of_few_samples_rounds_the_rank_up() -> None:
    ten = [5, 1, 9, 3, 7, 2, 8, 4, 6, 10]
    assert bench.percentile(ten, 99) == 10  # rank ceil(9.9) = 10: the slowest sample
    assert bench.percentile(ten, 95) == 10
    assert bench.percentile(ten, 50) == 5
    assert bench.percentile([42], 99) == 42


@pytest.mark.parametrize("q", [0, 101, -1])
def test_percentile_refuses_a_rank_outside_1_to_100(q: int) -> None:
    with pytest.raises(ValueError, match="percentile"):
        bench.percentile([1, 2, 3], q)


def test_percentile_of_no_samples_is_an_error() -> None:
    with pytest.raises(ValueError, match="no samples"):
        bench.percentile([], 50)


# ---- milliseconds and metrics -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ns", "ms"),
    [
        (1_234_500, "1.2345"),
        (1_234_501, "1.2346"),  # rounded up: a published latency never understates the measurement
        (1, "0.0001"),
        (0, "0.0000"),
        (100_000_000, "100.0000"),
    ],
)
def test_ms_rounds_up_to_a_tenth_of_a_microsecond(ns: int, ms: str) -> None:
    value = bench.to_ms(ns)
    assert isinstance(value, Decimal)
    assert format(value, "f") == ms


def test_summary_has_p50_p95_p99_in_ms_with_the_sample_count() -> None:
    samples = [i * 1000 for i in range(1, 201)]  # 1 µs .. 200 µs
    metrics = bench.summarize("cedar", samples)
    assert [(m.name, format(m.value, "f"), m.unit, m.n) for m in metrics] == [
        ("cedar_p50", "0.1000", "ms", 200),
        ("cedar_p95", "0.1900", "ms", 200),
        ("cedar_p99", "0.1980", "ms", 200),
    ]


# ---- the budget and gate G4 -------------------------------------------------------------------------


def _results(total_p99: str, **parts: str) -> Results:
    metrics = [Metric(name="total_p99", value=Decimal(total_p99), unit="ms", n=10)]
    metrics += [Metric(name=f"{part}_p99", value=Decimal(v), unit="ms", n=10) for part, v in parts.items()]
    return Results(
        experiment=bench.EXPERIMENT,
        version="0",
        generated_at="2026-12-04T00:00:00Z",
        code_rev="0",
        n=10,
        metrics=metrics,
        baselines=[bench.budget_baseline()],
        does_not_prove=["latency on other hardware"],
    )


def test_the_budget_baseline_holds_the_design_budget_per_part() -> None:
    """design/decide.md §18.1: p99 budgets in ms; G4 is the whole decision under 100 ms."""
    budget = bench.budget_baseline()
    assert isinstance(budget, Baseline)
    got = {m.name: format(m.value, "f") for m in budget.metrics}
    assert got == {
        "snapshot_check_p99": "0.5",
        "session_read_p99": "2",
        "context_build_p99": "0.5",
        "cedar_p99": "0.5",
        "combine_shape_explain_p99": "0.5",
        "decide_p99": "5",
        "decide_84_pairs_p99": "50",
        "total_p99": "100",
    }
    assert all(m.unit == "ms" for m in budget.metrics)


@pytest.mark.parametrize(
    ("p99", "passed"), [("99.9999", True), ("0.2000", True), ("100", False), ("250", False)]
)
def test_g4_passes_only_below_100_ms(p99: str, passed: bool) -> None:
    ok, line = bench.g4(_results(p99))
    assert ok is passed
    assert p99 in line
    assert "G4" in line


def test_g4_fails_when_the_results_have_no_total() -> None:
    results = _results("1").model_copy(update={"metrics": []})
    ok, line = bench.g4(results)
    assert not ok
    assert "total_p99" in line


def test_parts_over_budget_are_named() -> None:
    results = _results("3", session_read="2.5", cedar="0.1")
    assert bench.over_budget(results) == ["session_read_p99 2.5 ms >= 2 ms"]


# ---- where the file goes, and what it says about the machine ----------------------------------------


@pytest.mark.parametrize(
    ("system", "machine", "version", "tag"),
    [
        ("Darwin", "arm64", (3, 12), "darwin-arm64-py3.12"),
        ("Linux", "x86_64", (3, 11), "linux-x86_64-py3.11"),
        ("Linux", "AArch 64", (3, 13), "linux-aarch_64-py3.13"),
    ],
)
def test_platform_tag(system: str, machine: str, version: tuple[int, int], tag: str) -> None:
    assert bench.platform_tag(system, machine, version) == tag


def test_results_path_is_under_tests_results_bench(tmp_path: Path) -> None:
    path = bench.results_path(tmp_path, "linux-x86_64-py3.12")
    assert path == tmp_path / "tests" / "results" / "bench" / "decide-linux-x86_64-py3.12.json"


def test_code_rev_prefers_the_ci_commit() -> None:
    assert bench.code_rev({"GITHUB_SHA": "a" * 40}) == "a" * 40


# ---- a tiny run, end to end -------------------------------------------------------------------------

TINY = ["--warmup", "2", "--iterations", "40", "--worst-warmup", "1", "--worst-iterations", "3"]
TINY += ["--cold-runs", "2", "--import-runs", "1"]
PARTS = (
    "total",
    "normalize",
    "decide",
    "snapshot_check",
    "session_read",
    "context_build",
    "cedar",
    "combine_shape_explain",
    "decide_84_pairs",
    "cold_load",
    "import_decide",
)


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[int, Path, str]:
    out = tmp_path_factory.mktemp("bench") / "decide.json"
    code = bench.main([*TINY, "--out", str(out)])
    return code, out, out.read_text(encoding="utf-8")


def test_a_tiny_run_passes_g4_and_writes_the_results_file(tiny: tuple[int, Path, str]) -> None:
    code, _, text = tiny
    assert code == 0
    results = Results.model_validate_json(text)
    assert results.experiment == bench.EXPERIMENT
    assert results.n == 40
    assert results.seeds == [7]
    assert results.baselines == [bench.budget_baseline()]
    assert bench.g4(results)[0]


def test_every_part_of_the_budget_is_measured(tiny: tuple[int, Path, str]) -> None:
    metrics = {m.name: m for m in Results.model_validate_json(tiny[2]).metrics}
    for part in PARTS:
        for q in bench.PERCENTILES:
            assert f"{part}_p{q}" in metrics, part
    for part in ("total", "normalize", "decide", "snapshot_check", "session_read", "combine_shape_explain"):
        assert metrics[f"{part}_p99"].n == 40, part  # one sample per measured decision
    assert metrics["context_build_p99"].n >= 40  # one per pair: a matrix call has one pair
    assert metrics["cedar_p99"].n == metrics["context_build_p99"].n
    assert metrics["decide_84_pairs_p99"].n == 3
    assert metrics["cold_load_p99"].n == 2
    assert metrics["import_decide_p99"].n == 1
    assert metrics["total_p99"].value >= metrics["decide_p99"].value > 0


def test_the_decisions_measured_are_real_policy_decisions(tiny: tuple[int, Path, str]) -> None:
    """A run that only measured a fail-closed path would be meaningless: outcomes are counted."""
    metrics = {m.name: m for m in Results.model_validate_json(tiny[2]).metrics}
    counts = {o: int(metrics[f"decisions_{o}"].value) for o in ("allow", "ask", "deny")}
    assert sum(counts.values()) == 40
    assert counts["allow"] > 0
    assert counts["ask"] > 0
    assert metrics["evaluation_timeouts"].unit == "decisions"


def test_the_results_file_says_what_it_does_not_prove(tiny: tuple[int, Path, str]) -> None:
    text = "\n".join(Results.model_validate_json(tiny[2]).does_not_prove)
    assert "latency on other hardware" in text
    assert "under concurrent load" in text
    assert "hook process start-up" in text
    assert "end-to-end harness latency" in text
    assert "sha256:" in text


def test_the_default_run_measures_the_shipped_balanced_preset(tiny: tuple[int, Path, str]) -> None:
    """design/decide.md §18.2: G4 is measured on the balanced preset, and the file says so truly."""
    (line,) = [s for s in Results.model_validate_json(tiny[2]).does_not_prove if "policy measured" in s]
    assert line.startswith(
        "latency with any other policy: the policy measured is the shipped balanced preset and gate set "
    )
    assert "default ask" in line
    assert "not written yet" not in line
    assert "tests/fixtures/bench" not in line


def test_the_results_file_holds_no_personal_data(tiny: tuple[int, Path, str]) -> None:
    _, out, text = tiny
    assert str(Path.home()) not in text
    assert str(out.parent) not in text
    user = getpass.getuser()
    if len(user) >= 4:
        assert user not in text
    host = platform.node().split(".")[0]
    if len(host) >= 4:
        assert host not in text
    assert platform.python_version() in text  # what it does record: OS, arch, Python, dependencies
    assert "cedarpy " in text


def test_the_file_is_written_in_the_one_results_text_form(tiny: tuple[int, Path, str]) -> None:
    assert to_text(Results.model_validate_json(tiny[2])) == tiny[2]


def test_g4_failing_exits_1_and_still_writes_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(bench.BUDGET_MS, "total", Decimal("0.0001"))
    out = tmp_path / "decide.json"
    assert bench.main([*TINY, "--out", str(out)]) == 1
    assert Results.model_validate_json(out.read_text(encoding="utf-8")).n == 40


@pytest.mark.parametrize(
    ("policy", "error"),
    [
        (ROOT / "tests" / "fixtures" / "decide" / "policy" / "malformed" / "parse_error", "did not load"),
        # An unsigned policy no longer loads (0.1.0-M4, G40), so any policy of the repo stops the run first.
        (ROOT / "tests" / "fixtures" / "golden_sample" / "policy", "did not load"),
    ],
)
def test_a_policy_other_than_the_preset_stops_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    policy: Path,
    error: str,
) -> None:
    """The results file says the balanced preset was measured, so nothing else may be."""
    prepare = bench.prepare_store

    def with_policy(store: Path, ctx: object) -> None:
        prepare(store, ctx)
        shutil.copytree(policy, store / "policy")

    monkeypatch.setattr(bench, "prepare_store", with_policy)
    out = tmp_path / "decide.json"
    assert bench.main([*TINY, "--out", str(out)]) == 2
    assert error in capsys.readouterr().err
    assert not out.exists()
