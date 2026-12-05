"""Policy hash, packs and pins (design/decide.md §10.1, §10.2; DE-4, DE-12, Q14; 3.7).

``policy_hash`` covers every policy file's bytes by path, the shipped gate set and the composed
schema, so any byte edit, an added or removed file, a new gate set or a new declared tool changes it.
Pins are what a re-run must match to give the same decisions.
"""

from __future__ import annotations

import re
from importlib import metadata

import pytest

from agentgovern._version import __version__
from agentgovern.canonical import bytes_digest, digest
from agentgovern.config import Config, Policy, VocabularySection
from agentgovern.decide.engine import Settings
from agentgovern.decide.policy.digest import (
    cedar_versions,
    config_digest,
    gate_pack,
    pins,
    policy_hash,
    preset_pack,
    vocabulary_digest,
)
from agentgovern.record.events.definitions_decide import FileDigest

pytestmark = pytest.mark.req("DE-4", "DE-12")

_SHA = re.compile(r"sha256:[0-9a-f]{64}")
GATE = bytes_digest(b"gate rules")
SCHEMA = bytes_digest(b"schema text")


def _files(**contents: bytes) -> list[FileDigest]:
    return [
        FileDigest(path=name.replace("_", "."), sha256=bytes_digest(data)) for name, data in contents.items()
    ]


def test_the_hash_is_the_canonical_digest_of_files_gate_and_schema() -> None:
    files = _files(policy_toml=b'version = "1"\n', rules_cedar=b"permit (principal, action, resource);")
    expected = digest(
        {
            "files": [[f.path, f.sha256] for f in sorted(files, key=lambda f: f.path)],
            "gate": GATE,
            "schema": SCHEMA,
        }
    )
    assert policy_hash(files, gate=GATE, schema=SCHEMA) == expected
    assert _SHA.fullmatch(expected)


def test_the_hash_does_not_depend_on_the_order_files_were_listed() -> None:
    files = _files(a_cedar=b"a", b_cedar=b"b", policy_toml=b"v")
    assert policy_hash(files, gate=GATE, schema=SCHEMA) == policy_hash(files[::-1], gate=GATE, schema=SCHEMA)


def test_any_change_changes_the_hash() -> None:
    base = _files(policy_toml=b'version = "1"\n', rules_cedar=b"permit (principal, action, resource);")
    h = policy_hash(base, gate=GATE, schema=SCHEMA)
    one_byte = _files(policy_toml=b'version = "1"\n', rules_cedar=b"permit (principal, action, resource) ;")
    added = [*base, *_files(more_cedar=b"")]
    renamed = [FileDigest(path="other.cedar", sha256=base[1].sha256), base[0]]
    variants = {
        "byte edit": policy_hash(one_byte, gate=GATE, schema=SCHEMA),
        "file added": policy_hash(added, gate=GATE, schema=SCHEMA),
        "file removed": policy_hash(base[:1], gate=GATE, schema=SCHEMA),
        "file renamed": policy_hash(renamed, gate=GATE, schema=SCHEMA),
        "gate changed": policy_hash(base, gate=bytes_digest(b"new gate"), schema=SCHEMA),
        "schema changed": policy_hash(base, gate=GATE, schema=bytes_digest(b"declared tool added")),
    }
    assert h not in variants.values()
    assert len(set(variants.values())) == len(variants)


def test_packs_name_the_gate_and_the_preset_by_digest() -> None:
    assert gate_pack(GATE) == f"agentgovern.gate@{GATE}"
    assert preset_pack("balanced", SCHEMA) == f"agentgovern.preset.balanced@{SCHEMA}"


def test_cedar_versions_come_from_the_installed_wheel_without_importing_it() -> None:
    assert cedar_versions() == (metadata.version("cedarpy"), "4.12.0")


def test_cedar_versions_are_unavailable_when_the_binding_is_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(name: str) -> metadata.Distribution:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)
    assert cedar_versions() == ("unavailable", "unavailable")


def test_the_vocabulary_digest_is_of_the_packaged_file() -> None:
    from importlib import resources  # noqa: PLC0415

    data = (resources.files("agentgovern") / "data" / "vocabulary.toml").read_bytes()
    assert vocabulary_digest() == bytes_digest(data)


def _settings(config: Config) -> Settings:
    return Settings.from_config(config)


def test_the_config_digest_covers_only_the_policy_and_vocabulary_sections() -> None:
    base = config_digest(_settings(Config()))
    assert _SHA.fullmatch(base)
    assert config_digest(_settings(Config(policy=Policy(environment="prod")))) != base
    assert config_digest(_settings(Config(policy=Policy(on_error="ask")))) != base
    assert config_digest(_settings(Config(vocabulary=VocabularySection(disabled_domains=["fs"])))) != base
    raised = Config.model_validate({"vocabulary": {"risk": {"fs.read": "high"}}})
    assert config_digest(_settings(raised)) != base
    assert config_digest(_settings(Config.model_validate({"log": {"level": "DEBUG"}}))) == base


def test_the_config_digest_does_not_depend_on_set_order() -> None:
    one = Settings(disabled_domains=frozenset({"fs", "git"}))
    two = Settings(disabled_domains=frozenset({"git", "fs"}))
    assert config_digest(one) == config_digest(two)


def test_pins_hold_every_input_a_rerun_must_match() -> None:
    found = pins(Settings())
    assert found.agentgovern == __version__
    assert (found.cedarpy, found.cedar) == cedar_versions()
    assert found.vocabulary == vocabulary_digest()
    assert found.config == config_digest(Settings())
