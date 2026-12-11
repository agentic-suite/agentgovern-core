"""``agentgovern check`` replays the manifest's golden decisions (design/decide.md §9.6, §10.3, Q24).

The policy root names its golden folder with ``golden = "..."`` in ``policy.toml``, read relative to the
working folder. ``check`` replays it through :func:`agentgovern.testing.golden.replay`: a case that
loosened (deny to allow, here the planted flip) is an error and exits 2; a case that tightened is a
finding and exits 14. Each item is reported at the rule that now decides.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agentgovern.cli import main
from agentgovern.decide.policy.root import POLICY_PATH_ENV
from agentgovern.errors import ExitCode
from tests.golden.support import FLIP, FLIPPED_CASE, FLIPPED_RULE, SAMPLE_FILE, TIGHTEN, copy_policy

pytestmark = pytest.mark.req("BX-15", "DE-63")

ROOT = ".agentgovern/policy"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty project folder as the working folder, with its own store."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / "store"))
    monkeypatch.delenv(POLICY_PATH_ENV, raising=False)
    return tmp_path


def _policy(project: Path, *edits: tuple[str, str]) -> None:
    """The sample policy under ``.agentgovern/policy`` with ``golden = "golden"``, and the golden set."""
    root = copy_policy(project / ROOT, *edits)
    manifest = root / "policy.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + 'golden = "golden"\n', encoding="utf-8")
    (project / "golden").mkdir()
    shutil.copy(SAMPLE_FILE, project / "golden" / "sample.json")


def _check(capsys: pytest.CaptureFixture[str], *flags: str) -> tuple[int, list[str]]:
    code = main(["check", "--policy", ROOT, *flags])
    lines = capsys.readouterr().out.splitlines()
    # the sample policy is unsigned: its signature note (4.11) is not what these tests are about
    return code, [line for line in lines if ": note: signature: " not in line]


def test_the_golden_set_replays_clean(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _policy(project)
    code, lines = _check(capsys)
    assert code == ExitCode.OK
    assert len(lines) == 1  # the summary only: no note that the golden set was not replayed
    assert lines[0].endswith("8 rules; 0 errors, 0 findings")


def test_a_planted_flip_exits_2_at_the_flipped_rule(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """G17 through ``check``: the golden deny that became allow is an error, named at its rule."""
    _policy(project, FLIP)
    code, lines = _check(capsys)
    assert code == ExitCode.USAGE
    assert lines[0] == (
        f"{ROOT}/sample.cedar:9:1: error policy_invalid: "
        f'golden case "{FLIPPED_CASE}": deny -> allow (rule {FLIPPED_RULE}); it loosened'
    )
    assert lines[1].endswith("1 error, 0 findings")


def test_a_planted_flip_in_json(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _policy(project, FLIP)
    code = main(["check", "--policy", ROOT, "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert (code, doc["exit"]) == (ExitCode.USAGE, 2)
    (item,) = [i for i in doc["items"] if not i["message"].startswith("signature:")]  # not the 4.11 note
    assert (item["level"], item["code"], item["file"], item["line"]) == (
        "error",
        "policy_invalid",
        "sample.cedar",
        9,
    )
    assert FLIPPED_RULE in item["message"]
    assert FLIPPED_CASE in item["message"]


def test_a_tightening_is_a_finding(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _policy(project, TIGHTEN)
    code, lines = _check(capsys)
    assert code == ExitCode.LINT_FINDINGS
    assert lines[:2] == [
        f'{ROOT}/sample.cedar:5:1: finding policy_findings: golden case "{case}": allow -> deny '
        "(rule sample.allow_reads)"
        for case in ("reading a project file is allowed", "listing files is allowed")
    ]


def test_a_malformed_golden_file_exits_2_naming_it(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _policy(project)
    (project / "golden" / "sample.json").write_text('{"format": "agentgovern.golden.v1"}\n', encoding="utf-8")
    code = main(["check", "--policy", ROOT])
    captured = capsys.readouterr()
    assert code == ExitCode.USAGE
    assert "sample.json is not a valid agentgovern.golden.v1 file: cases" in captured.err


def test_a_golden_file_nested_too_deeply_exits_2_naming_it(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A RecursionError from the JSON parser is the file's problem (exit 2), not a crash (exit 1)."""
    _policy(project)
    (project / "golden" / "sample.json").write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
    code = main(["check", "--policy", ROOT])
    captured = capsys.readouterr()
    assert code == ExitCode.USAGE
    assert "sample.json is not JSON (it is nested too deeply)" in captured.err


@pytest.mark.parametrize("where", ["empty", "one folder down"])
def test_a_golden_folder_that_replays_nothing_is_a_finding(
    project: Path, capsys: pytest.CaptureFixture[str], where: str
) -> None:
    """Only the ``*.json`` files directly in the folder are replayed. A folder with none, here with the
    planted flip one folder down, must not pass clean: no golden decision was checked."""
    _policy(project, FLIP)
    sample = project / "golden" / "sample.json"
    if where == "empty":
        sample.unlink()
    else:
        (project / "golden" / "support").mkdir()
        sample.rename(project / "golden" / "support" / "sample.json")
    code, lines = _check(capsys)
    assert code == ExitCode.LINT_FINDINGS
    assert lines[0] == (
        f"{ROOT}/policy.toml:6:1: finding policy_findings: golden = 'golden' has no golden file (*.json) "
        "directly in it, so none was replayed"
    )
    assert lines[-1].endswith("0 errors, " + ("1 finding" if where == "empty" else "2 findings"))


def test_golden_files_in_a_subfolder_are_a_finding(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A subfolder's golden files are not replayed, even when the folder itself holds one."""
    _policy(project)
    (project / "golden" / "support").mkdir()
    shutil.copy(SAMPLE_FILE, project / "golden" / "support" / "more.json")
    code, lines = _check(capsys)
    assert code == ExitCode.LINT_FINDINGS
    assert lines[0] == (
        f"{ROOT}/policy.toml:6:1: finding policy_findings: golden/support/ is not replayed: only the "
        "*.json files directly in golden are"
    )
    assert lines[1].endswith("0 errors, 1 finding")
