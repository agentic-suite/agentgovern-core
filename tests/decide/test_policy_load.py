"""Policy loading, snapshots, reload and the policy events (design/decide.md §9.1, §9.5, §10; 3.6, 3.7).

Acceptance: a malformed fixture denies everything and the load error names file, line and column
(3.6); the hash changes on any edit (3.7). The loader reads each file once, hashes and parses the same
bytes, and gives the engine either a snapshot or ``Unavailable`` (never an exception).
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import time
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from agentgovern._version import __version__
from agentgovern.canonical import bytes_digest
from agentgovern.decide import cedar, schema
from agentgovern.decide.engine import Engine, Settings, Unavailable
from agentgovern.decide.policy import load as load_mod
from agentgovern.decide.policy.digest import gate_pack, pins, policy_hash, preset_pack
from agentgovern.decide.policy.load import (
    Failed,
    PolicyLoader,
    Snapshot,
    load,
    open_source,
    pending_events,
)
from agentgovern.decide.policy.manifest import PRESET_DEFAULTS
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot
from agentgovern.decide.policy.split import Statement, split
from agentgovern.decision import Outcome
from agentgovern.record.events.definitions_decide import (
    FileDigest,
    PolicyChanged,
    PolicyLoaded,
    PolicyLoadFailed,
    RootKind,
)
from agentgovern.record.events.registry import EventPayload, default_registry
from tests.canary import CANARIES
from tests.decide.signing_support import content_only  # noqa: F401 - a fixture used by name
from tests.decide.test_engine import make_action, make_ctx

pytestmark = pytest.mark.req("DE-11", "DE-12", "DE-63")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "decide" / "policy"
GOOD = FIXTURES / "good"
MALFORMED = FIXTURES / "malformed"
SETTINGS = Settings()


def _shipped(*parts: str) -> bytes:
    return resources.files("agentgovern").joinpath("data", "policy", *parts).read_bytes()


GATE_SHA = bytes_digest(_shipped("gate.cedar"))
SCHEMA_SHA = bytes_digest(schema.base_text().encode())


def _copy(src: Path, tmp_path: Path, name: str = "policy") -> Path:
    dest = tmp_path / name
    shutil.copytree(src, dest)
    return dest


def _files(root: Path, *names: str) -> list[FileDigest]:
    return [FileDigest(path=n, sha256=bytes_digest((root / n).read_bytes())) for n in names]


def _ok(result: Snapshot | Failed | None) -> Snapshot:
    assert isinstance(result, Snapshot), getattr(result, "errors", result)
    return result


def _failed(result: Snapshot | Failed | None) -> Failed:
    assert isinstance(result, Failed), result
    return result


def _env_root(path: Path) -> PolicyRoot:
    return PolicyRoot(path, "env")


def _store_root(path: Path) -> PolicyRoot:
    return PolicyRoot(path, "store")


# ---- a good root ---------------------------------------------------------------------------------


def test_a_good_root_loads_into_a_snapshot() -> None:
    snap = _ok(load(_env_root(GOOD), SETTINGS))
    files = _files(GOOD, "policy.toml", "rules.cedar", "tools.cedar")
    assert snap.source == "files"
    assert snap.files == tuple(files)
    assert snap.policy.version == "2026.12.1"
    assert snap.policy.posture == "balanced"
    assert snap.policy.hash == policy_hash(files, gate=GATE_SHA, schema=SCHEMA_SHA)
    assert snap.policy.packs == [gate_pack(GATE_SHA)]
    assert snap.default is Outcome.ASK
    assert snap.declared == frozenset()
    assert snap.schema_digest == SCHEMA_SHA
    assert snap.pins == pins(SETTINGS)
    assert isinstance(snap.handles, cedar.Handles)
    assert sorted(snap.handles.owner.rules) == [
        "allow.reads",
        "ask.refunds",
        "deny.prod_db_drop",
        "tools.lookup",
    ]


def test_every_rule_keeps_its_file_position_text_and_annotations() -> None:
    snap = _ok(load(_env_root(GOOD), SETTINGS))
    where = {r.id: (r.file, r.line, r.column) for r in snap.rules.values()}
    assert where == {
        "allow.reads": ("rules.cedar", 3, 1),
        "deny.prod_db_drop": ("rules.cedar", 8, 1),
        "ask.refunds": ("rules.cedar", 12, 1),
        "tools.lookup": ("tools.cedar", 2, 1),
    }
    refunds = snap.rules["ask.refunds"]
    assert refunds.meta.human_gate
    assert refunds.meta.tags == (("owner", "payments"),)
    assert refunds.text.startswith('@id("ask.refunds")')
    assert refunds.text.endswith('"payment.refund", resource);')
    assert refunds.parsed["effect"] == "permit"


def test_posture_falls_back_to_the_config_when_the_manifest_has_none(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    (root / "policy.toml").write_text('version = "1"\n', encoding="utf-8")
    snap = _ok(load(_env_root(root), Settings(posture="strict")))
    assert (snap.policy.posture, snap.default) == ("strict", Outcome.DENY)


def test_only_top_level_files_are_read_and_others_are_listed(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    (root / "nested").mkdir()
    (root / "nested" / "broken.cedar").write_text("not cedar", encoding="utf-8")
    (root / "README.md").write_text("notes\n", encoding="utf-8")
    (root / ".DS_Store").write_bytes(b"\0")
    snap = _ok(load(_env_root(root), SETTINGS))
    assert [f.path for f in snap.files] == ["policy.toml", "rules.cedar", "tools.cedar"]
    assert snap.extras == ("README.md", "nested/")


def test_tools_toml_is_hashed_and_passed_to_the_schema_composer(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    (root / "tools.toml").write_text('[tools.refund]\naction_class = "money"\n', encoding="utf-8")
    seen: list[bytes | None] = []

    def compose(tools: bytes | None) -> tuple[str, frozenset[str]]:
        seen.append(tools)
        return schema.base_text(), frozenset({"refund"})

    snap = _ok(load(_env_root(root), SETTINGS, compose=compose))
    assert seen == [(root / "tools.toml").read_bytes()]
    assert snap.declared == frozenset({"refund"})
    assert [f.path for f in snap.files] == ["policy.toml", "rules.cedar", "tools.cedar", "tools.toml"]


# ---- no policy written: the preset (Q3) ----------------------------------------------------------


@pytest.mark.parametrize("posture", ["strict", "balanced", "permissive"])
def test_a_missing_store_root_applies_the_posture_preset(tmp_path: Path, posture: str) -> None:
    snap = _ok(load(_store_root(tmp_path / "store" / "policy"), Settings(posture=posture)))
    preset_sha = bytes_digest(_shipped("presets", f"{posture}.cedar"))
    label = f"agentgovern:presets/{posture}.cedar"
    assert snap.source == "preset"
    assert snap.files == (FileDigest(path=label, sha256=preset_sha),)
    assert snap.policy.version == f"agentgovern-{__version__}"
    assert snap.policy.posture == posture
    assert snap.policy.packs == [gate_pack(GATE_SHA), preset_pack(posture, preset_sha)]
    assert snap.policy.hash == policy_hash(snap.files, gate=GATE_SHA, schema=SCHEMA_SHA)
    assert snap.default is Outcome(PRESET_DEFAULTS[posture])
    # The preset's rules are owner rules named after it, read from the shipped file (their content: 3.10).
    assert all(r.startswith(f"{posture}.") for r in snap.rules)
    assert {r.file for r in snap.rules.values()} <= {label}


def test_an_empty_store_root_or_one_with_only_other_files_applies_the_preset(tmp_path: Path) -> None:
    root = tmp_path / "policy"
    root.mkdir()
    assert _ok(load(_store_root(root), SETTINGS)).source == "preset"
    (root / "README.md").write_text("later\n", encoding="utf-8")
    snap = _ok(load(_store_root(root), SETTINGS))
    assert (snap.source, snap.extras) == ("preset", ("README.md",))


def test_rule_files_without_a_manifest_are_refused_not_replaced_by_the_preset(tmp_path: Path) -> None:
    root = _copy(MALFORMED / "manifest_missing", tmp_path)
    failed = _failed(load(_store_root(root), SETTINGS))
    assert failed.code == "policy_unavailable"
    ((err),) = failed.errors
    assert (err.code, err.file, err.line) == ("policy_unavailable", "policy.toml", None)


# ---- a root or a policy file that is there but cannot be used (§8.4) ------------------------------


def _unusable_root(kind: str, tmp_path: Path) -> Path:
    """``<store>/policy`` present but unusable: a dangling link, a link loop, a regular file, or a
    directory whose policy files are all dangling links."""
    root = tmp_path / "store" / "policy"
    root.parent.mkdir(parents=True)
    if kind == "dangling link":
        root.symlink_to(tmp_path / "unmounted")
    elif kind == "link loop":
        root.symlink_to(root)
    elif kind == "regular file":
        root.write_text("not a directory\n", encoding="utf-8")
    else:
        root.mkdir()
        for name in ("policy.toml", "rules.cedar"):
            (root / name).symlink_to(tmp_path / "gone" / name)
    return root


@pytest.mark.parametrize("kind", ["dangling link", "link loop", "regular file", "dangling policy files"])
@pytest.mark.parametrize("posture", ["balanced", "permissive"])
def test_a_store_root_that_is_there_but_unusable_denies_instead_of_the_preset(
    tmp_path: Path, kind: str, posture: str
) -> None:
    """Only a root that does not exist means "no policy written" (Q3); anything else that cannot be
    read is the owner's policy, unreachable, so every call is denied (§8.4)."""
    root = _unusable_root(kind, tmp_path)
    failed = _failed(load(_store_root(root), Settings(posture=posture)))
    assert failed.code == "policy_unavailable"
    assert {e.code for e in failed.errors} == {"policy_unavailable"}
    assert all(str(tmp_path) not in e.message for e in failed.errors)
    d = _decide_with(root, tmp_path, "fs", "read", kind="store")
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")


def test_a_store_root_that_links_to_a_good_directory_loads_it(tmp_path: Path) -> None:
    store = tmp_path / "store"
    store.mkdir()
    (store / "policy").symlink_to(_copy(GOOD, tmp_path, "checkout"))
    snap = _ok(load(_store_root(store / "policy"), SETTINGS))
    assert snap.source == "files"


def _policy_file(kind: str, path: Path, tmp_path: Path) -> None:
    if kind == "dangling link":
        path.symlink_to(tmp_path / "share" / path.name)
    elif kind == "link to a file outside the root":
        target = tmp_path / "share" / path.name
        target.parent.mkdir(exist_ok=True)
        target.write_text(
            '@id("deny.delete") @reason_code("policy_match")\n'
            'forbid (principal, action == Agentgovern::Action::"fs.delete", resource);\n',
            encoding="utf-8",
        )
        path.symlink_to(target)
    elif kind == "directory":
        path.mkdir()
    else:
        os.mkfifo(path)


@pytest.mark.parametrize("kind", ["dangling link", "link to a file outside the root", "directory", "fifo"])
def test_a_policy_file_that_is_not_a_regular_file_refuses_the_load(tmp_path: Path, kind: str) -> None:
    """A rule file that cannot be read is never dropped as an extra, which would load the rest of the
    policy as a partial one; a link may lead outside the protected root, so it is refused too."""
    root = _rules_root(
        tmp_path, '@id("allow.all") @reason_code("policy_match")\npermit (principal, action, resource);\n'
    )
    _policy_file(kind, root / "deny.cedar", tmp_path)
    failed = _failed(load(_env_root(root), SETTINGS))
    assert failed.code == "policy_unavailable"
    ((err),) = failed.errors
    assert (err.code, err.file) == ("policy_unavailable", "deny.cedar")
    assert "deny.cedar/" not in failed.extras
    d = _decide_with(root, tmp_path, "fs", "delete")
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")


# ---- AGENTGOVERN_POLICY_PATH (Q2) -----------------------------------------------------------------


def test_an_env_root_that_does_not_exist_denies_with_no_hash(tmp_path: Path) -> None:
    failed = _failed(load(_env_root(tmp_path / "typo"), SETTINGS))
    assert failed.code == "policy_unavailable"
    assert failed.policy.model_dump() == {
        "version": "unavailable",
        "hash": "none",
        "posture": "balanced",
        "packs": [],
    }
    ((err),) = failed.errors
    assert (err.code, err.file) == ("policy_unavailable", None)
    assert POLICY_PATH_ENV in err.message
    assert str(tmp_path) not in err.message  # no local path in a message that reaches the ledger


def test_an_env_root_with_no_manifest_denies_even_when_empty(tmp_path: Path) -> None:
    failed = _failed(load(_env_root(tmp_path), SETTINGS))
    assert failed.errors[0].file == "policy.toml"


# ---- malformed fixtures (3.6 acceptance) ----------------------------------------------------------

#: case -> (file, line, column, text in the message). Line and column are None when nothing names a place.
EXPECTED: dict[str, tuple[str | None, int | None, int | None, str]] = {
    "parse_error": ("rules.cedar", 6, 37, "unexpected token `resource`"),
    "unknown_attribute": ("rules.cedar", 3, 16, "enviroment"),
    "missing_reason_code": ("rules.cedar", 4, 1, "rule allow.lists has no @reason_code"),
    "bad_reason_code": ("rules.cedar", 1, 20, "'reads_ok' is not one of policy_match"),
    "duplicate_id": ("b.cedar", 2, 1, "already used at a.cedar:1:1"),
    "reserved_id": ("rules.cedar", 1, 1, "reserved"),
    "template": ("rules.cedar", 1, 1, "templates"),
    "unterminated": ("rules.cedar", 5, 37, "unexpected end of input"),
    "manifest_missing": ("policy.toml", None, None, "policy.toml"),
    "manifest_bad_toml": ("policy.toml", 2, 20, "Illegal character"),
    "manifest_no_version": ("policy.toml", None, None, "no version"),
    "manifest_unknown_key": ("policy.toml", 2, 1, "unknown key defualt"),
    "manifest_default_allow": ("policy.toml", 2, 1, 'default = "allow" is refused'),
    "gate_waive": ("policy.toml", 4, 1, "gate.money cannot be waived"),
    "unsupported_schema": ("policy.toml", 2, 1, "breaking change"),
}


def test_every_malformed_fixture_has_an_expectation() -> None:
    assert sorted(p.name for p in MALFORMED.iterdir()) == sorted(EXPECTED)


@pytest.mark.parametrize("case", sorted(EXPECTED))
def test_a_malformed_fixture_refuses_the_load_and_names_the_place(case: str) -> None:
    failed = _failed(load(_env_root(MALFORMED / case), SETTINGS))
    file, line, column, text = EXPECTED[case]
    assert failed.code == "policy_unavailable"
    first = failed.errors[0]
    assert (first.file, first.line, first.column) == (file, line, column), first
    assert text in first.message
    assert first.code in ("policy_invalid", "policy_unavailable")
    assert failed.policy.version == "unavailable"
    read = list(failed.files)  # the hash of the bytes read, or "none" when none were (Q14)
    expected = policy_hash(read, gate=GATE_SHA, schema=SCHEMA_SHA) if read else "none"
    assert failed.policy.hash == expected


@pytest.mark.parametrize("case", sorted(EXPECTED))
def test_a_malformed_fixture_denies_every_call(case: str, tmp_path: Path) -> None:
    engine = Engine(
        tmp_path / "store",
        settings=SETTINGS,
        source=open_source(
            tmp_path / "store", SETTINGS, {POLICY_PATH_ENV: str(MALFORMED / case)}, signed=False
        ),
    )
    for domain, verb in (("fs", "read"), ("fs", "write"), ("db", "drop"), ("payment", "refund")):
        d = engine.decide(make_action(domain, verb), make_ctx())
        assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")
        assert d.policy is not None
        assert d.policy.version == "unavailable"


def test_a_file_that_is_not_utf8_names_the_line_and_column(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    (root / "rules.cedar").write_bytes(b'// ok\n@id("x") \xff\xfe permit (principal, action, resource);\n')
    failed = _failed(load(_env_root(root), SETTINGS))
    (err,) = failed.errors
    assert (err.file, err.line, err.column, err.code) == ("rules.cedar", 2, 10, "policy_invalid")
    assert "UTF-8" in err.message


def test_every_problem_is_reported_not_only_the_first(tmp_path: Path) -> None:
    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text('version = "1"\ndefault = "allow"\n', encoding="utf-8")
    (root / "a.cedar").write_text("permit (principal, action, resource resource);\n", encoding="utf-8")
    (root / "b.cedar").write_text(
        '@id("B") @reason_code("x")\npermit (principal, action, resource);\n', "utf-8"
    )
    failed = _failed(load(_env_root(root), SETTINGS))
    assert [(e.file, e.line) for e in failed.errors] == [
        ("policy.toml", 2),
        ("a.cedar", 1),
        ("b.cedar", 1),
        ("b.cedar", 1),
    ]


def test_validation_errors_are_reported_once_per_rule_and_message(tmp_path: Path) -> None:
    root = _copy(MALFORMED / "unknown_attribute", tmp_path)
    failed = _failed(load(_env_root(root), SETTINGS))
    assert len(failed.errors) == 1  # Cedar repeats it for every action the rule applies to
    assert failed.errors[0].message.startswith("rule allow.prod: ")
    assert "Agentgovern::Action::" not in failed.errors[0].message


def test_a_validation_error_is_placed_without_reparsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Placing a validation error never reparses prefixes: one misspelt attribute read many times
    once took seconds under the loader's lock. 50 terms stay under the depth the binding rebuilds
    (cedar._MAX_JSON_DEPTH), so the error is the misspelling, not the nesting."""
    cond = " || ".join(f'context.enviroment == "v{i}"' for i in range(50))
    rules = f'@id("a") @reason_code("policy_match") permit (principal, action, resource) when {{ {cond} }};\n'
    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text('version = "1"\n', encoding="utf-8")
    (root / "rules.cedar").write_text(rules, encoding="utf-8")
    calls: list[str] = []
    real = load_mod._reparse

    def counting(text: str) -> str | None:
        calls.append(text)
        return real(text)

    monkeypatch.setattr(load_mod, "_reparse", counting)
    failed = _failed(load(_env_root(root), SETTINGS))
    ((err),) = failed.errors
    assert (err.line, err.column) == (1, rules.index("enviroment") + 1)
    assert calls == []


def test_error_messages_are_redacted(tmp_path: Path) -> None:
    canary = next(c for c in CANARIES if c.cls == "github-token")
    secret = canary.text.split()[-1]
    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text('version = "1"\n', encoding="utf-8")
    (root / "rules.cedar").write_text(f"{secret} (principal, action, resource);\n", "utf-8")
    failed = _failed(load(_env_root(root), SETTINGS))
    assert failed.errors[0].line == 1
    assert canary.marker not in failed.errors[0].message


# ---- the rules evaluated are the rules Cedar reads in the file (§9.4) -----------------------------

#: A permit, then a forbid of everything after a comment that a lone CR ends (Cedar ends ``//`` at CR).
#: The string in the permit holds a newline and a ``;``, so a splitter that ends comments only at LF
#: still finds two statements, but not the forbid.
HIDDEN_FORBID = (
    '@id("a") @reason_code("policy_match") permit (principal, action, resource) '
    'when { context.target != "" // \r|| "\n;\n\\"" == "" };\n'
    '// \r@id("f") @reason_code("policy_match") forbid (principal, action, resource);\n'
)
HIDDEN_GATE = (
    '// note\r@human_gate("required")\n'
    '@id("w") @reason_code("policy_match") permit (principal, action, resource);\n'
)


def _rules_root(tmp_path: Path, rules: str) -> Path:
    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text('version = "1"\ndefault = "deny"\n', encoding="utf-8")
    (root / "rules.cedar").write_bytes(rules.encode())
    return root


def _decide_with(root: Path, tmp_path: Path, domain: str, verb: str, *, kind: RootKind = "env") -> Any:
    source = PolicyLoader(PolicyRoot(root, kind), SETTINGS)
    engine = Engine(tmp_path / "store", settings=SETTINGS, source=source)
    return engine.decide(make_action(domain, verb), make_ctx())


def test_a_rule_after_a_comment_ended_by_a_carriage_return_is_evaluated(tmp_path: Path) -> None:
    root = _rules_root(tmp_path, HIDDEN_FORBID)
    snap = _ok(load(_env_root(root), SETTINGS))
    assert sorted(snap.handles.owner.rules) == sorted(snap.rules) == ["a", "f"]
    d = _decide_with(root, tmp_path, "fs", "delete")
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "f")


def test_an_annotation_after_a_comment_ended_by_a_carriage_return_is_evaluated(tmp_path: Path) -> None:
    root = _rules_root(tmp_path, HIDDEN_GATE)
    snap = _ok(load(_env_root(root), SETTINGS))
    assert snap.rules["w"].meta.human_gate
    assert snap.handles.owner.rules["w"].human_gate
    d = _decide_with(root, tmp_path, "fs", "read")
    assert (d.outcome, d.matched_rule) == (Outcome.ASK, "w")


def _swap_second(monkeypatch: pytest.MonkeyPatch, text: str | None) -> None:
    """Make the splitter disagree with Cedar: drop the second statement, or give it other text."""

    def wrong(source: str) -> list[Statement]:
        stmts = split(source)
        if source.startswith("// The human-gate set"):  # the shipped gate is split as usual
            return stmts
        if text is None:
            return stmts[:1]
        return [stmts[0], dataclasses.replace(stmts[1], text=text)]

    monkeypatch.setattr(load_mod, "split", wrong)


@pytest.mark.parametrize(
    "text",
    [None, '@id("b") @reason_code("policy_match") permit (principal, action, resource);'],
    ids=["count", "content"],
)
def test_a_file_the_splitter_reads_differently_from_cedar_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None
) -> None:
    """Fail closed: the handles are built from the split statements, so they must be the rules Cedar
    reads in the whole file. A disagreement is the owner's file to rewrite, not a retry."""
    root = _rules_root(
        tmp_path,
        '@id("a") @reason_code("policy_match") permit (principal, action, resource);\n'
        '@id("f") @reason_code("policy_match") forbid (principal, action, resource);\n',
    )
    _swap_second(monkeypatch, text)
    failed = _failed(load(_env_root(root), SETTINGS))
    assert failed.code == "policy_unavailable"
    assert [(e.code, e.file) for e in failed.errors] == [("policy_invalid", "rules.cedar")]


# ---- engine faults are engine_unavailable (§8.4) --------------------------------------------------


def test_a_missing_binding_is_engine_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> Any:
        raise cedar.BindingUnavailableError("the Cedar binding cannot be imported (ImportError)")

    monkeypatch.setattr(cedar, "_binding", missing)
    failed = _failed(load(_env_root(GOOD), SETTINGS))
    assert failed.code == "engine_unavailable"
    assert failed.errors[0].code == "engine_unavailable"


def test_a_schema_that_does_not_compile_is_engine_unavailable() -> None:
    def compose(_: bytes | None) -> tuple[str, frozenset[str]]:
        return "namespace Agentgovern { entity A }", frozenset()

    failed = _failed(load(_env_root(GOOD), SETTINGS, compose=compose))
    assert failed.code == "engine_unavailable"
    assert failed.errors[0].file is None


def test_a_broken_shipped_gate_is_engine_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        load_mod,
        "_gate_bytes",
        lambda: b'@id("money") @reason_code("policy_match")\nforbid (principal, action, resource);\n',
    )
    failed = _failed(load(_env_root(GOOD), SETTINGS))
    assert failed.code == "engine_unavailable"
    (err,) = failed.errors
    assert (err.file, err.line, err.column) == ("agentgovern:gate.cedar", 1, 1)


def test_a_file_removed_between_list_and_read_is_policy_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy(GOOD, tmp_path)
    real = Path.read_bytes

    def vanish(self: Path) -> bytes:
        if self.name == "tools.cedar":
            raise FileNotFoundError(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", vanish)
    failed = _failed(load(_env_root(root), SETTINGS))
    assert failed.code == "policy_unavailable"
    assert (failed.errors[0].file, failed.errors[0].code) == ("tools.cedar", "policy_unavailable")
    read = _files(root, "policy.toml", "rules.cedar")  # the files that were read
    assert failed.policy.hash == policy_hash(read, gate=GATE_SHA, schema=SCHEMA_SHA)


# ---- the hash (3.7 acceptance) --------------------------------------------------------------------


def test_the_hash_changes_on_any_edit_add_or_remove(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    seen = {_ok(load(_env_root(root), SETTINGS)).policy.hash}

    def again() -> str:
        found = _ok(load(_env_root(root), SETTINGS)).policy.hash
        assert found not in seen
        seen.add(found)
        return found

    rules = root / "rules.cedar"
    rules.write_bytes(rules.read_bytes() + b"\n")  # one byte, a newline
    again()
    rules.write_bytes(rules.read_bytes().replace(b"risk <= 1", b"risk <= 2"))
    again()
    (root / "more.cedar").write_text("// only a comment\n", encoding="utf-8")
    again()
    (root / "more.cedar").unlink()
    (root / "tools.cedar").unlink()
    again()
    manifest = root / "policy.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace("2026.12.1", "2026.12.2"), "utf-8")
    again()


def test_the_hash_is_the_same_for_the_same_bytes(tmp_path: Path) -> None:
    a = _ok(load(_env_root(GOOD), SETTINGS)).policy.hash
    b = _ok(load(_env_root(_copy(GOOD, tmp_path)), SETTINGS)).policy.hash
    assert a == b  # the root path and the file times are not part of it


# ---- the loader: reload on change and events ------------------------------------------------------


def _touch_edit(path: Path, old: bytes, new: bytes) -> None:
    data = path.read_bytes().replace(old, new)
    path.write_bytes(data)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))


def _types(events: list[EventPayload]) -> list[str]:
    return [type(e).__name__ for e in events]


def _validate(events: list[EventPayload]) -> None:
    for event in events:
        assert event.SCHEMA_ID is not None
        default_registry().validate_payload(event.SCHEMA_ID, event.model_dump(mode="json"))


def test_the_loader_keeps_its_snapshot_until_a_file_changes(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    first = loader.current()
    assert loader.current() is first
    _touch_edit(root / "rules.cedar", b"risk <= 1", b"risk <= 2")
    second = loader.current()
    assert isinstance(second, Snapshot)
    assert second is not first
    assert second.policy.hash != first.policy.hash
    assert loader.current() is second


def test_a_new_file_triggers_a_reload(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    first = loader.current()
    (root / "more.cedar").write_text("// a new, empty rule file\n", encoding="utf-8")
    assert loader.current().policy.hash != first.policy.hash


PERMIT_DELETE = (
    '@id("r") @reason_code("policy_match")\n'
    'permit (principal, action == Agentgovern::Action::"fs.delete", resource);\n'
)


def _same_tick_rewrite(path: Path, old: bytes, new: bytes) -> None:
    """Rewrite in place with the same size, and leave the timestamps as they were: what stat shows for
    a rewrite in the same tick of a coarse filesystem clock (ext4 stamps mtime from a clock that moves
    every few milliseconds)."""
    before = path.stat()
    data = path.read_bytes()
    assert len(old) == len(new)
    with path.open("r+b") as handle:
        handle.write(data.replace(old, new))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (
        before.st_size,
        before.st_mtime_ns,
        before.st_ino,
    )


def _age(root: Path, seconds: int = 3600) -> None:
    """Move every file's mtime back, as for a policy written long before the engine started."""
    old = time.time_ns() - seconds * 1_000_000_000
    for path in root.iterdir():
        os.utime(path, ns=(old, old))


def test_a_same_size_rewrite_in_the_tick_of_the_load_is_seen(tmp_path: Path) -> None:
    root = _rules_root(tmp_path, PERMIT_DELETE)  # written just now, as the owner saves and the agent acts
    loader = PolicyLoader(_env_root(root), SETTINGS)
    engine = Engine(tmp_path / "store", settings=SETTINGS, source=loader)
    assert engine.decide(make_action("fs", "delete"), make_ctx()).outcome is Outcome.ALLOW
    _same_tick_rewrite(root / "rules.cedar", b"permit", b"forbid")
    d = engine.decide(make_action("fs", "delete"), make_ctx())
    assert (d.outcome, d.matched_rule) == (Outcome.DENY, "r")


def test_a_racy_file_is_compared_until_its_tick_is_past_then_only_stat_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steady state stays a stat check: a file is read again only while a same-tick rewrite could
    still hide behind its mtime, and once the window is past it is never read on a check."""
    root = _rules_root(tmp_path, PERMIT_DELETE)
    now = [time.time_ns()]
    monkeypatch.setattr(load_mod, "_wall_ns", lambda: now[0])
    loader = PolicyLoader(_env_root(root), SETTINGS)
    first = loader.current()
    reads: list[str] = []
    real = Path.read_bytes

    def counting(self: Path) -> bytes:
        reads.append(self.name)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    assert loader.current() is first
    assert sorted(set(reads)) == ["policy.toml", "rules.cedar"]  # within the window: compared
    now[0] += load_mod.RACY_NS + 1_000_000_000
    assert loader.current() is first  # one last comparison past the window
    reads.clear()
    assert loader.current() is first
    assert reads == []


def test_files_older_than_the_window_are_not_read_on_a_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy(GOOD, tmp_path)
    _age(root)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    first = loader.current()
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail(f"{self.name} was read"))
    assert loader.current() is first


def test_reload_forces_a_read(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    first = loader.current()
    assert loader.reload() is not first
    assert loader.reload().policy.hash == first.policy.hash


def test_a_failed_load_gives_the_engine_unavailable_and_a_later_good_load_replaces_it(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    _touch_edit(root / "rules.cedar", b"forbid (principal", b"forbid (principle")
    broken = loader.current()
    assert isinstance(broken, Unavailable)
    assert broken.code == "policy_unavailable"
    assert broken.policy.version == "unavailable"
    assert isinstance(loader.result, Failed)
    _touch_edit(root / "rules.cedar", b"forbid (principle", b"forbid (principal")
    assert isinstance(loader.current(), Snapshot)


def test_events_are_written_once_per_hash(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    a = loader.current()
    events = loader.drain_events()
    _validate(events)
    assert _types(events) == ["PolicyLoaded"]
    loaded = events[0]
    assert isinstance(loaded, PolicyLoaded)
    assert (loaded.policy, loaded.source, loaded.root_kind) == (a.policy, "files", "env")
    assert loaded.files == list(_ok(loader.result).files)
    assert (loaded.schema_, loaded.schema_digest, loaded.shadow_requested) == (
        "agentgovern.cedar-schema.v1",
        SCHEMA_SHA,
        False,
    )
    assert loaded.pins == pins(SETTINGS)

    loader.reload()  # same bytes: nothing new
    assert loader.drain_events() == []

    _touch_edit(root / "rules.cedar", b"risk <= 1", b"risk <= 3")
    b = loader.current()
    events = loader.drain_events()
    _validate(events)
    assert _types(events) == ["PolicyLoaded", "PolicyChanged"]
    changed = events[1]
    assert isinstance(changed, PolicyChanged)
    assert (changed.from_.hash, changed.to.hash) == (a.policy.hash, b.policy.hash)
    assert (changed.from_.version, changed.to.version) == ("2026.12.1", "2026.12.1")
    assert (changed.reviewed, changed.review) == (False, "unsigned")  # DE-12: unreviewed until M4


def test_a_failing_hash_is_reported_once_and_a_fix_loads_again(tmp_path: Path) -> None:
    root = _copy(GOOD, tmp_path)
    loader = PolicyLoader(_env_root(root), SETTINGS)
    good = loader.current()
    loader.drain_events()

    _touch_edit(root / "rules.cedar", b"forbid (principal", b"forbid (principle")
    loader.current()
    events = loader.drain_events()
    _validate(events)
    assert _types(events) == ["PolicyLoadFailed"]
    failed = events[0]
    assert isinstance(failed, PolicyLoadFailed)
    assert failed.root_kind == "env"
    assert failed.hash == _failed(loader.result).policy.hash
    assert [(e.file, e.line, e.code) for e in failed.errors] == [("rules.cedar", 9, "policy_invalid")]

    loader.reload()  # the same failing bytes: not reported again
    assert loader.drain_events() == []

    _touch_edit(root / "rules.cedar", b"forbid (principle", b"forbid (principal")
    assert loader.current().policy.hash == good.policy.hash
    events = loader.drain_events()
    assert _types(events) == ["PolicyLoaded"]  # loaded again; the hash did not change, so no change event


def test_a_seeded_previous_version_makes_the_first_load_a_change(tmp_path: Path) -> None:
    from agentgovern.record.events.definitions_decide import PolicyVersion  # noqa: PLC0415

    loader = PolicyLoader(
        _env_root(GOOD), SETTINGS, previous=PolicyVersion(version="0", hash="sha256:" + "0" * 64)
    )
    loader.current()
    assert _types(loader.drain_events()) == ["PolicyLoaded", "PolicyChanged"]


def test_the_preset_load_event_says_preset(tmp_path: Path) -> None:
    loader = PolicyLoader(_store_root(tmp_path / "policy"), SETTINGS)
    loader.current()
    (event,) = loader.drain_events()
    assert isinstance(event, PolicyLoaded)
    assert (event.source, event.root_kind) == ("preset", "store")
    _validate([event])


def test_the_loader_never_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("bug")

    monkeypatch.setattr(load_mod, "load", boom)
    found = PolicyLoader(_env_root(GOOD), SETTINGS).current()
    assert isinstance(found, Unavailable)
    assert found.code == "engine_unavailable"


# ---- the engine seam ------------------------------------------------------------------------------


def test_open_source_resolves_the_root_and_pending_events_drains_it(tmp_path: Path) -> None:
    store = tmp_path / "store"
    source = open_source(store, SETTINGS, {})
    assert isinstance(source, PolicyLoader)
    assert source.root == PolicyRoot(store / "policy", "store")
    assert isinstance(source.current(), Snapshot)  # nothing written: the preset
    assert _types(pending_events(store)) == ["PolicyLoaded"]
    assert pending_events(store) == []
    assert pending_events(tmp_path / "other") == []

    env_source = open_source(store, SETTINGS, {POLICY_PATH_ENV: str(GOOD)})
    assert isinstance(env_source, PolicyLoader)
    assert env_source.root == PolicyRoot(GOOD, "env")


@pytest.mark.usefixtures("content_only")  # the malformed fixture is unsigned; this test is about its content
def test_the_default_engine_of_a_store_uses_the_loader(tmp_path: Path) -> None:
    store = tmp_path / "store"
    shutil.copytree(MALFORMED / "parse_error", store / "policy")
    d = Engine(store, settings=SETTINGS).decide(make_action("fs", "read"), make_ctx())
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "policy_unavailable")
    assert d.policy is not None
    assert d.policy.hash != "none"  # the failing files' hash (Q14)
