"""Policy hash, packs and pins (design/decide.md §10.1, §10.2; DE-4, DE-12, Q14).

* ``policy_hash = digest({"files": [[relpath, sha256(bytes)], …] sorted by relpath, "gate":
  sha256(gate.cedar), "schema": sha256(composed schema text)})``. Any byte changed in any policy file
  changes it; so does a new, removed or renamed file, a new gate set or a new declared tool.
* ``packs`` name the shipped rule sets by digest: ``agentgovern.gate@sha256:…`` always, and
  ``agentgovern.preset.<name>@sha256:…`` when a preset applies.
* Pins are what a re-run must match to give the same decisions: the agentgovern version, the
  ``cedarpy`` and Cedar crate versions, the vocabulary digest and a digest of the ``[policy]`` and
  ``[vocabulary]`` config sections. They go in ``policy-loaded``, not on each Decision (Q14).

Nothing here imports ``cedarpy``: its versions are read from the installed wheel's metadata.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from importlib import metadata, resources
from typing import TYPE_CHECKING

from agentgovern._version import __version__
from agentgovern.canonical import bytes_digest, digest
from agentgovern.record.events.definitions_decide import FileDigest, Pins

if TYPE_CHECKING:
    from agentgovern.decide.engine import Settings

UNAVAILABLE = "unavailable"
_BINDING = "cedarpy"
_CRATE = "cedar-policy"
_SBOM = "sboms/cedarpy.cyclonedx.json"


def policy_hash(files: Iterable[FileDigest], *, gate: str, schema: str) -> str:
    """The policy hash over ``files`` (any order), the gate digest and the schema digest."""
    listed = sorted(([f.path, f.sha256] for f in files), key=lambda pair: pair[0])
    return digest({"files": listed, "gate": gate, "schema": schema})


def gate_pack(gate: str) -> str:
    return f"agentgovern.gate@{gate}"


def preset_pack(name: str, sha: str) -> str:
    return f"agentgovern.preset.{name}@{sha}"


def cedar_versions() -> tuple[str, str]:
    """``(cedarpy version, Cedar crate version)`` from the installed wheel and its SBOM, without
    importing the binding. ``unavailable`` for what cannot be read."""
    try:
        dist = metadata.distribution(_BINDING)
    except metadata.PackageNotFoundError:
        return UNAVAILABLE, UNAVAILABLE
    crate = UNAVAILABLE
    try:
        sbom = json.loads(dist.read_text(_SBOM) or "{}")
        crate = next(
            (str(c["version"]) for c in sbom.get("components", []) if c.get("name") == _CRATE), UNAVAILABLE
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        crate = UNAVAILABLE
    return dist.version, crate


def vocabulary_digest() -> str:
    """Digest of the packaged vocabulary file's bytes."""
    return bytes_digest((resources.files("agentgovern") / "data" / "vocabulary.toml").read_bytes())


def config_digest(settings: Settings) -> str:
    """Digest of the ``[policy]`` and ``[vocabulary]`` values the engine decides with (its Settings)."""
    return digest(
        {
            "policy": {
                "posture": settings.posture,
                "on_error": settings.on_error,
                "environment": settings.environment,
            },
            "vocabulary": {
                "disabled_domains": sorted(settings.disabled_domains),
                "risk": {pair: str(level) for pair, level in sorted(settings.risk.items())},
            },
        }
    )


def pins(settings: Settings) -> Pins:
    binding, crate = cedar_versions()
    return Pins(
        agentgovern=__version__,
        cedarpy=binding,
        cedar=crate,
        vocabulary=vocabulary_digest(),
        config=config_digest(settings),
    )
