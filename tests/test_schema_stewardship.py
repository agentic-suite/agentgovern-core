"""Schema stewardship check (1.17, RE-35): a planted unversioned schema change fails CI."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.req("RE-35")

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_schema_changes", ROOT / "scripts" / "check_schema_changes.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_schema_changes"] = mod
    spec.loader.exec_module(mod)
    return mod


check = _load()

ENTRY = "# {id} changelog\n\n## v{n} - 0.1.0\n- {text}\n"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def _schema(repo: Path, schema_id: str, extra: str = "") -> None:
    (repo / "schemas").mkdir(exist_ok=True)
    doc = {"$id": schema_id, "type": "object", "title": extra or "t"}
    (repo / "schemas" / f"{schema_id}.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def _log(repo: Path, schema_id: str, n: int, text: str = "Initial publication.") -> None:
    (repo / "schemas" / f"CHANGELOG.{schema_id}.md").write_text(
        ENTRY.format(id=schema_id, n=n, text=text), encoding="utf-8"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo whose base commit ships ``agentgovern.thing.v1`` with its changelog."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _schema(tmp_path, "agentgovern.thing.v1")
    _log(tmp_path, "agentgovern.thing.v1", 1)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def test_unchanged_tree_passes(repo: Path) -> None:
    assert check.check(repo, "main") == []


def test_planted_edit_of_a_shipped_schema_fails(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v1", extra="planted")
    problems = check.check(repo, "main")
    assert any("agentgovern.thing.v1" in p and "shipped" in p and "v2" in p for p in problems)


def test_edit_with_changelog_but_no_bump_still_fails(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v1", extra="planted")
    _log(repo, "agentgovern.thing.v1", 1, "Quietly changed.")
    assert check.check(repo, "main")


def test_bump_with_changelog_passes(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v2", extra="new shape")
    _log(repo, "agentgovern.thing.v2", 2, "Added a field.")
    assert check.check(repo, "main") == []


def test_bump_without_changelog_fails(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v2")
    problems = check.check(repo, "main")
    assert any("agentgovern.thing.v2" in p and "changelog" in p for p in problems)


def test_new_schema_without_changelog_fails_and_with_one_passes(repo: Path) -> None:
    _schema(repo, "agentgovern.other.v1")
    assert any("changelog" in p for p in check.check(repo, "main"))
    _log(repo, "agentgovern.other.v1", 1)
    assert check.check(repo, "main") == []


def test_removing_a_shipped_schema_fails(repo: Path) -> None:
    (repo / "schemas" / "agentgovern.thing.v1.json").unlink()
    assert any("removed" in p for p in check.check(repo, "main"))


def test_version_gap_fails(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v3")
    _log(repo, "agentgovern.thing.v3", 3)
    assert any("v2" in p and "gap" in p for p in check.check(repo, "main"))


@pytest.mark.parametrize(
    "body",
    [
        "# x\n",  # no entry
        "# x\n\n## v1 - 0.1.0\n",  # heading, no bullet
        "# x\n\n## v2 - 0.1.0\n- wrong version\n",  # entry for another version
        "# x\n\n## v1\n- no release\n",  # heading without release
    ],
)
def test_malformed_changelog_fails(repo: Path, body: str) -> None:
    (repo / "schemas" / "CHANGELOG.agentgovern.thing.v1.md").write_text(body, encoding="utf-8")
    assert any("changelog" in p for p in check.check(repo, "main"))


def test_orphan_changelog_fails(repo: Path) -> None:
    _log(repo, "agentgovern.ghost.v1", 1)
    assert any("ghost" in p for p in check.check(repo, "main"))


def test_non_schema_files_are_ignored(repo: Path) -> None:
    (repo / "schemas" / "vectors").mkdir()
    (repo / "schemas" / "vectors" / "x.json").write_text("{}", encoding="utf-8")
    (repo / "schemas" / "README.md").write_text("hi\n", encoding="utf-8")
    assert check.check(repo, "main") == []


def test_base_is_the_merge_base_not_the_tip(repo: Path) -> None:
    """A base branch that moved on (new schema there) is not read as 'removed' on a feature."""
    _git(repo, "switch", "-q", "-c", "feature")
    _git(repo, "switch", "-q", "main")
    _schema(repo, "agentgovern.later.v1")
    _log(repo, "agentgovern.later.v1", 1)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main moves")
    _git(repo, "switch", "-q", "feature")
    assert check.check(repo, "main") == []


def test_unknown_base_is_a_usage_error(repo: Path) -> None:
    with pytest.raises(check.BaseRefError):
        check.check(repo, "no-such-ref")


def test_main_exit_codes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check.main(["--root", str(repo), "--base", "main"]) == 0
    _schema(repo, "agentgovern.thing.v1", extra="planted")
    assert check.main(["--root", str(repo), "--base", "main"]) == 1
    assert "agentgovern.thing.v1" in capsys.readouterr().out
    assert check.main(["--root", str(repo), "--base", "nope"]) == 2


def test_default_base_prefers_the_integration_branch(repo: Path) -> None:
    assert check.default_base(repo) == "main"
    _git(repo, "branch", "feat-v0.1.0")
    assert check.default_base(repo) == "feat-v0.1.0"


def test_default_base_without_any_branch_is_a_usage_error(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "elsewhere")
    with pytest.raises(check.BaseRefError):
        check.default_base(tmp_path)


def test_every_published_schema_has_a_changelog() -> None:
    """The real tree: base = HEAD, so only the changelog rules can fire."""
    assert check.check(ROOT, "HEAD") == []


# --- M1-CR-EVT-22: what a byte-for-byte rule must also catch ------------------------------------


def _ship(repo: Path, message: str = "more") -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def test_line_ending_only_edit_of_a_shipped_schema_fails(repo: Path) -> None:
    path = repo / "schemas" / "agentgovern.thing.v1.json"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert any("shipped schema edited" in p for p in check.check(repo, "main"))


def test_id_that_differs_from_the_file_name_fails(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v2", extra="new shape")
    path = repo / "schemas" / "agentgovern.thing.v2.json"
    path.write_text(path.read_text(encoding="utf-8").replace("thing.v2", "thing.v1"), encoding="utf-8")
    _log(repo, "agentgovern.thing.v2", 2)
    assert any("$id" in p and "agentgovern.thing.v2" in p for p in check.check(repo, "main"))


@pytest.mark.parametrize("text", ["not json", "[]\n"])
def test_unreadable_schema_fails(repo: Path, text: str) -> None:
    (repo / "schemas" / "agentgovern.other.v1.json").write_text(text, encoding="utf-8")
    _log(repo, "agentgovern.other.v1", 1)
    assert any("agentgovern.other.v1" in p and "$id" in p for p in check.check(repo, "main"))


def test_new_version_equal_to_the_previous_one_fails(repo: Path) -> None:
    _schema(repo, "agentgovern.thing.v2")  # same content as v1 apart from $id
    _log(repo, "agentgovern.thing.v2", 2)
    assert any("same as" in p and "agentgovern.thing.v1" in p for p in check.check(repo, "main"))


def test_editing_or_removing_a_shipped_vector_fails_and_a_new_one_passes(repo: Path) -> None:
    vectors = repo / "schemas" / "vectors" / "x"
    vectors.mkdir(parents=True)
    (vectors / "a.json").write_bytes(b"{}\n")
    (vectors / "b.jsonl").write_bytes(b"{}\n")
    _ship(repo)
    (vectors / "c.json").write_bytes(b"{}\n")
    assert check.check(repo, "main") == []
    (vectors / "a.json").write_bytes(b"{}\r\n")
    (vectors / "b.jsonl").unlink()
    problems = check.check(repo, "main")
    assert any("vectors/x/a.json" in p and "edited" in p for p in problems)
    assert any("vectors/x/b.jsonl" in p and "removed" in p for p in problems)


# --- M1-CR-EVT-04: no push may go unchecked ------------------------------------------------------


def test_ci_never_cancels_or_replaces_a_push_run() -> None:
    """A push is checked against ``github.event.before``, so each push needs its own run.

    ``cancel-in-progress: false`` is not enough: GitHub still drops a *pending* run when a newer one
    joins the same concurrency group. A group keyed by the commit SHA has nothing to drop.
    """
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    group = next(line for line in text.splitlines() if line.strip().startswith("group:"))
    assert "github.event_name == 'pull_request' && github.ref || github.sha" in group
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in text
