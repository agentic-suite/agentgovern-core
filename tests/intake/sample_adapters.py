"""Sample adapters used to test the registry; they are not shipped."""

from __future__ import annotations

from agentgovern.action import Action
from agentgovern.context import HarnessName, RunContext
from agentgovern.decision import Decision
from agentgovern.intake.contract import (
    AdapterManifest,
    HookAnswer,
    Inbound,
    Unknown,
)


def make_manifest(**over: object) -> AdapterManifest:
    fields: dict[str, object] = {
        "name": "sample_hook",
        "harness": next(iter(HarnessName)),
        "kind": "hook",
        "version": "0.1.0",
        "tested_versions": ">=1.0,<2",
        "capabilities": frozenset({"guard:PreToolUse", "record:SessionEnd"}),
        "known_gaps": frozenset({"event:PostToolBatch"}),
    }
    fields.update(over)
    return AdapterManifest(**fields)


class SampleHook:
    manifest = make_manifest()

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
        return Unknown(reason="sample")

    def to_action(self, raw: bytes, ctx: RunContext) -> Action:
        raise NotImplementedError

    def answer(self, decision: Decision, surface: str) -> HookAnswer:
        return HookAnswer(stdout="")


class SampleFramework:
    manifest = make_manifest(
        name="sample_framework", kind="framework", capabilities=frozenset({"guard:tool_call"})
    )

    def to_action(self, call: object, ctx: RunContext) -> Action:
        raise NotImplementedError


class HookMissingAnswer:
    manifest = make_manifest(name="no_answer")

    def classify(self, raw: bytes, ctx: RunContext) -> Inbound:
        return Unknown(reason="x")

    def to_action(self, raw: bytes, ctx: RunContext) -> Action:
        raise NotImplementedError


class NoManifest:
    def to_action(self, call: object, ctx: RunContext) -> Action:
        raise NotImplementedError


class WrongManifestType:
    manifest = "not a manifest"


class ConstructedBad:
    """A manifest built with model_construct, skipping validation."""

    manifest = AdapterManifest.model_construct(
        contract=1,
        name="constructed_bad",
        harness=next(iter(HarnessName)),
        kind="framework",
        version="1",
        tested_versions="not a spec",
        capabilities=frozenset({"guard:x"}),
        known_gaps=frozenset(),
    )

    def to_action(self, call: object, ctx: RunContext) -> Action:
        raise NotImplementedError


def factory() -> SampleFramework:
    return SampleFramework()


def broken_factory() -> SampleFramework:
    raise RuntimeError("boom")


class Renamed:
    manifest = make_manifest(name="other_name", kind="framework", capabilities=frozenset({"guard:x"}))

    def to_action(self, call: object, ctx: RunContext) -> Action:
        raise NotImplementedError
