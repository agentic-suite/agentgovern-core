"""The sample golden set and the planted edits the golden tests make to copies of its policy.

``tests/fixtures/golden_sample/``: ``policy/`` is a small owner policy and ``golden/sample.json`` the
decisions it must keep. The product golden sets per preset (``tests/fixtures/golden/<preset>/``) are
WBS 3.10; these files only exercise the runner.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.load import Snapshot, load
from agentgovern.decide.policy.root import PolicyRoot

SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "golden_sample"
SAMPLE_POLICY = SAMPLE / "policy"
SAMPLE_GOLDEN = SAMPLE / "golden"
SAMPLE_FILE = SAMPLE_GOLDEN / "sample.json"

#: The planted flip (G17): a golden deny becomes an allow, decided by the same rule.
FLIPPED_RULE = "sample.deny_secret_reads"
FLIPPED_CASE = "secret reads are denied"
FLIP = (
    'forbid (principal, action == Agentgovern::Action::"secrets.read", resource);',
    'permit (principal, action == Agentgovern::Action::"secrets.read", resource);',
)
#: A tightening: the read rule becomes a forbid, so two golden allows become denies.
_READS = 'action in [Agentgovern::Action::"fs.read", Agentgovern::Action::"fs.list"], resource);'
TIGHTEN = (f"permit (principal, {_READS}", f"forbid (principal, {_READS}")
#: The same outcomes, decided by a rule with another id.
RENAME = ('@id("sample.allow_reads")', '@id("sample.reads")')


def copy_policy(dest: Path, *edits: tuple[str, str]) -> Path:
    """The sample policy copied to ``dest`` with each ``(old, new)`` edit made to ``sample.cedar``."""
    shutil.copytree(SAMPLE_POLICY, dest)
    rules = dest / "sample.cedar"
    text = rules.read_text(encoding="utf-8")
    for old, new in edits:
        assert old in text, old
        text = text.replace(old, new)
    rules.write_text(text, encoding="utf-8")
    return dest


def snapshot(root: Path) -> Snapshot:
    """``root`` loaded as an explicit policy root, as ``check --policy`` and the helpers load it."""
    loaded = load(PolicyRoot(root, "env"), Settings())
    assert isinstance(loaded, Snapshot), getattr(loaded, "errors", loaded)
    return loaded
