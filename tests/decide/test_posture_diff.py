"""3.11: ``agentgovern posture diff`` (design/decide.md §13; DE-16; #265).

Owner rules are compared with a shipped preset by ``@id``: kept (the same rule once parsed, so comments
and spacing do not count), overridden (another rule under the same id), missing (a preset id the owner
files do not have) and added (an owner id the preset does not have). Acceptance (WBS 3.11): the fixture
in ``tests/fixtures/decide/posture_diff/`` gives the output in its ``expected.txt``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agentgovern.cli import main
from agentgovern.decide import posture
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.root import PolicyRoot
from agentgovern.errors import AgentgovernError

pytestmark = pytest.mark.req("DE-16")

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "posture_diff"
PRESETS = ("strict", "balanced", "permissive")


def _project(tmp_path: Path, src: Path | None = None) -> Path:
    """``src`` (the fixture by default) copied to ``<tmp_path>/.agentgovern/policy``."""
    root = tmp_path / ".agentgovern" / "policy"
    shutil.copytree(src or FIXTURE, root, ignore=shutil.ignore_patterns("expected.txt"))
    return root


def _scaffolded(tmp_path: Path, name: str) -> Path:
    root = tmp_path / "policy"
    root.mkdir()
    for file, data in posture.scaffold(name).items():
        (root / file).write_bytes(data)
    return root


def _statuses(diff: posture.Diff) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for row in diff.rows:
        out.setdefault(row.status, []).append(row.id)
    return out


# ---- the acceptance fixture ---------------------------------------------------------------------------


def test_the_fixture_gives_the_expected_output(tmp_path: Path) -> None:
    root = _project(tmp_path)
    diff = posture.run_diff(PolicyRoot(root, "store"), Settings())
    assert posture.render_diff(diff, cwd=tmp_path) == (FIXTURE / "expected.txt").read_text(encoding="utf-8")


def test_the_fixture_through_the_cli_exits_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTGOVERN_HOME", str(tmp_path / ".agentgovern"))
    monkeypatch.delenv("AGENTGOVERN_POLICY_PATH", raising=False)
    assert main(["posture", "diff"]) == 0  # the diff is information, not a failure
    assert capsys.readouterr().out == (FIXTURE / "expected.txt").read_text(encoding="utf-8")


def test_the_fixture_as_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["posture", "diff", "--policy", str(root), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "agentgovern.posture-diff.v1"
    assert (doc["posture"], doc["source"], doc["preset"]) == (
        "balanced",
        "files",
        "agentgovern:presets/balanced.cedar",
    )
    assert doc["counts"] == {"kept": 2, "overridden": 2, "missing": 4, "added": 1}
    reads = next(r for r in doc["rules"] if r["id"] == "balanced.reads")
    assert reads == {
        "id": "balanced.reads",
        "status": "kept",
        "file": "posture.cedar",
        "path": ".agentgovern/policy/posture.cedar",
        "line": 2,
        "column": 1,
    }
    missing = next(r for r in doc["rules"] if r["status"] == "missing")
    assert (missing["file"], missing["path"], missing["line"]) == (None, None, None)


# ---- what counts as the same rule ---------------------------------------------------------------------


def test_comments_and_spacing_do_not_count_but_annotations_do(tmp_path: Path) -> None:
    root = _scaffolded(tmp_path, "permissive")
    text = (root / "posture.cedar").read_text(encoding="utf-8")
    text = text.replace("// Every action is allowed", "// changed comment\n// Every action is allowed")
    text = text.replace(
        "permit (principal, action, resource);", "permit (\n  principal,\n  action,\n  resource\n);"
    )
    text = text.replace(
        '@id("permissive.deny_secret_read")\n@reason_code("policy_match")',
        '@id("permissive.deny_secret_read")\n@reason_code("policy_match")\n@criticality("high")',
    )
    (root / "posture.cedar").write_text(text, encoding="utf-8")
    got = _statuses(posture.run_diff(PolicyRoot(root, "env"), Settings()))
    assert got["overridden"] == ["permissive.deny_secret_read"]
    assert "permissive.allow_all" in got["kept"]


@pytest.mark.parametrize("name", PRESETS)
def test_a_fresh_scaffold_keeps_every_preset_rule(tmp_path: Path, name: str) -> None:
    diff = posture.run_diff(PolicyRoot(_scaffolded(tmp_path, name), "env"), Settings())
    assert diff.posture == name
    assert set(_statuses(diff)) == {"kept"}
    assert diff.counts() == {"kept": len(diff.rows), "overridden": 0, "missing": 0, "added": 0}


def test_another_posture_is_compared_when_asked(tmp_path: Path) -> None:
    root = _scaffolded(tmp_path, "balanced")
    diff = posture.run_diff(PolicyRoot(root, "env"), Settings(), posture="strict")
    got = _statuses(diff)
    assert diff.posture == "strict"
    assert set(got) == {"missing", "added"}
    assert all(r.startswith("strict.") for r in got["missing"])
    assert all(r.startswith("balanced.") for r in got["added"])


def test_with_no_policy_files_the_preset_applies_and_is_kept(tmp_path: Path) -> None:
    root = PolicyRoot(tmp_path / ".agentgovern" / "policy", "store")
    diff = posture.run_diff(root, Settings(posture="strict"))
    assert (diff.source, diff.posture) == ("preset", "strict")
    assert set(_statuses(diff)) == {"kept"}
    shown = posture.render_diff(diff, cwd=tmp_path)
    assert shown.splitlines()[0] == ".agentgovern/policy: note: no policy files: the strict preset applies"


def test_a_manifest_with_no_posture_is_compared_with_the_config_posture(tmp_path: Path) -> None:
    root = _scaffolded(tmp_path, "permissive")
    manifest = (root / "policy.toml").read_text(encoding="utf-8").replace('posture = "permissive"\n', "")
    (root / "policy.toml").write_text(manifest, encoding="utf-8")
    diff = posture.run_diff(PolicyRoot(root, "env"), Settings(posture="permissive"))
    assert diff.posture == "permissive"
    assert set(_statuses(diff)) == {"kept"}


# ---- refusals -----------------------------------------------------------------------------------------


def test_a_policy_that_does_not_load_is_not_compared(tmp_path: Path) -> None:
    root = _scaffolded(tmp_path, "balanced")
    (root / "posture.cedar").write_text("permit (principal, action, resource)", encoding="utf-8")
    with pytest.raises(AgentgovernError) as err:
        posture.run_diff(PolicyRoot(root, "env"), Settings())
    assert err.value.reason == "policy_invalid"
    assert "agentgovern check" in str(err.value)


def test_an_unknown_posture_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _scaffolded(tmp_path, "balanced")
    assert main(["posture", "diff", "--policy", str(root), "--posture", "wild", "--json"]) == 2
    assert json.loads(capsys.readouterr().err)["error"]["reason"] == "config_invalid"
