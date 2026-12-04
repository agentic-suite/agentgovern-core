"""2.15 Adapter contract and registry (IN-36, design/intake.md §17)."""

from __future__ import annotations

from importlib.metadata import EntryPoint

import pytest
from pydantic import ValidationError

from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.intake.contract import AdapterManifest
from agentgovern.intake.registry import GROUP, AdapterRegistry, load_adapters
from tests.intake.sample_adapters import make_manifest

pytestmark = pytest.mark.req("IN-36")

MOD = "tests.intake.sample_adapters"


def ep(name: str, attr: str) -> EntryPoint:
    return EntryPoint(name=name, value=f"{MOD}:{attr}", group=GROUP)


def test_group_name() -> None:
    assert GROUP == "agentgovern.adapters"


def test_manifest_valid_and_can_guard() -> None:
    m = make_manifest()
    assert m.can_guard("PreToolUse")
    assert not m.can_guard("SessionEnd")


@pytest.mark.parametrize("spec", ["", "not a spec", ">=1.0 <2"])
def test_manifest_rejects_bad_tested_versions(spec: str) -> None:
    with pytest.raises(ValidationError):
        make_manifest(tested_versions=spec)


def test_manifest_rejects_unknown_stage_and_bad_gap() -> None:
    with pytest.raises(ValidationError):
        make_manifest(capabilities=frozenset({"launch:PreToolUse"}))
    with pytest.raises(ValidationError):
        make_manifest(known_gaps=frozenset({"nokind"}))


def test_manifest_rejects_bad_name_and_contract() -> None:
    with pytest.raises(ValidationError):
        make_manifest(name="Bad Name")
    with pytest.raises(ValidationError):
        make_manifest(contract=2)


def test_load_registers_hook_and_framework() -> None:
    reg = load_adapters([ep("sample_hook", "SampleHook"), ep("sample_framework", "SampleFramework")])
    assert reg.names() == ("sample_framework", "sample_hook")
    assert "sample_hook" in reg
    assert "nope" not in reg
    assert isinstance(reg.get("sample_hook").manifest, AdapterManifest)
    assert reg.get("sample_framework").manifest.kind == "framework"


def test_factory_entry_point_is_called() -> None:
    reg = load_adapters([ep("sample_framework", "factory")])
    assert reg.get("sample_framework").manifest.name == "sample_framework"


def test_default_discovery_returns_registry() -> None:
    assert isinstance(load_adapters(), AdapterRegistry)


def test_empty_registry() -> None:
    assert AdapterRegistry({}).names() == ()


def test_unknown_adapter_is_config_error() -> None:
    reg = load_adapters([ep("sample_hook", "SampleHook")])
    with pytest.raises(AgentgovernError) as info:
        reg.get("missing")
    assert info.value.reason == "adapter_unknown"
    assert info.value.code == ExitCode.USAGE
    assert "sample_hook" in info.value.message


@pytest.mark.parametrize(
    ("name", "attr"),
    [
        ("no_answer", "HookMissingAnswer"),
        ("x", "NoManifest"),
        ("x", "WrongManifestType"),
        ("constructed_bad", "ConstructedBad"),
        ("sample_framework", "broken_factory"),
        ("x", "missing_attribute"),
        ("sample_hook", "SampleFramework"),
        ("sample_framework", "Renamed"),
    ],
)
def test_invalid_adapter_fails_load(name: str, attr: str) -> None:
    with pytest.raises(AgentgovernError) as info:
        load_adapters([ep(name, attr)])
    assert info.value.reason == "adapter_invalid"
    assert info.value.code == ExitCode.USAGE


def test_missing_module_is_invalid() -> None:
    bad = EntryPoint(name="x", value="no_such_module_xyz:Thing", group=GROUP)
    with pytest.raises(AgentgovernError) as info:
        load_adapters([bad])
    assert info.value.reason == "adapter_invalid"


def test_duplicate_name_is_invalid() -> None:
    with pytest.raises(AgentgovernError) as info:
        load_adapters([ep("sample_hook", "SampleHook"), ep("sample_hook", "SampleHook")])
    assert info.value.reason == "adapter_invalid"
