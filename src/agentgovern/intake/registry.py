"""Adapter registration and load-time validation (IN-36, design/intake.md §17).

Adapters register under the entry-point group :data:`GROUP`. Loading validates every manifest
against the contract, checks the adapter has the methods its ``kind`` needs, and refuses duplicate
names. A config that names an adapter that is not registered is a config error
(``adapter_unknown``, exit 2); a manifest or adapter that fails validation is ``adapter_invalid``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from agentgovern.errors import AgentgovernError
from agentgovern.intake.contract import AdapterManifest, FrameworkAdapter, HookAdapter

__all__ = ["GROUP", "Adapter", "AdapterRegistry", "load_adapters", "validate_adapter"]

#: The entry-point group adapters register under.
GROUP = "agentgovern.adapters"

Adapter = HookAdapter | FrameworkAdapter

_METHODS: dict[str, tuple[str, ...]] = {
    "hook": ("classify", "to_action", "answer"),
    "framework": ("to_action",),
}


def _invalid(ep_name: str, what: str) -> AgentgovernError:
    return AgentgovernError(
        "adapter_invalid",
        what=f"Adapter {ep_name!r} failed validation: {what}",
        now="It was not loaded",
        next_step="Fix the adapter's manifest or reinstall the package that provides it",
    )


def validate_adapter(ep_name: str, obj: Any) -> Adapter:  # noqa: ANN401 - the loaded object is untyped
    """Check one loaded adapter (or a factory for it) against the contract; the conformance runner
    uses it as check 1. Raises ``adapter_invalid``."""
    if not hasattr(obj, "manifest") and callable(obj):
        try:
            obj = obj()
        except Exception as exc:  # any failure building an adapter is a load failure
            raise _invalid(ep_name, f"constructing it raised {type(exc).__name__}") from exc
    manifest = getattr(obj, "manifest", None)
    if not isinstance(manifest, AdapterManifest):
        raise _invalid(ep_name, "it has no AdapterManifest")
    try:  # re-validate: a manifest built without validation must not pass
        AdapterManifest.model_validate(manifest.model_dump(mode="json"))
    except ValueError as exc:
        raise _invalid(ep_name, str(exc).splitlines()[0]) from exc
    if manifest.name != ep_name:
        raise _invalid(ep_name, f"the manifest name is {manifest.name!r}")
    missing = [m for m in _METHODS[manifest.kind] if not callable(getattr(obj, m, None))]
    if missing:
        raise _invalid(ep_name, f"a {manifest.kind} adapter needs {', '.join(missing)}")
    return obj  # type: ignore[no-any-return]


class AdapterRegistry:
    """The validated adapters, by name."""

    def __init__(self, adapters: Mapping[str, Adapter]) -> None:
        self._adapters = dict(adapters)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def __contains__(self, name: object) -> bool:
        return name in self._adapters

    def get(self, name: str) -> Adapter:
        """The adapter called ``name``; an unknown name is a config error."""
        try:
            return self._adapters[name]
        except KeyError:
            known = ", ".join(self.names()) or "none"
            raise AgentgovernError(
                "adapter_unknown",
                what=f"The config names adapter {name!r}, which is not registered",
                now="Nothing was started",
                next_step=f"Use one of the registered adapters ({known}) or install the missing one",
            ) from None


def load_adapters(eps: Iterable[EntryPoint] | None = None) -> AdapterRegistry:
    """Load and validate every adapter registered under :data:`GROUP`.

    ``eps`` replaces discovery (used by tests). Any invalid adapter fails the whole load.
    """
    found = entry_points(group=GROUP) if eps is None else eps
    loaded: dict[str, Adapter] = {}
    for ep in found:
        if ep.name in loaded:
            raise _invalid(ep.name, "its name is registered twice")
        try:
            obj = ep.load()
        except Exception as exc:  # import errors, missing attributes, plugin bugs
            raise _invalid(ep.name, f"loading it raised {type(exc).__name__}") from exc
        loaded[ep.name] = validate_adapter(ep.name, obj)
    return AdapterRegistry(loaded)
