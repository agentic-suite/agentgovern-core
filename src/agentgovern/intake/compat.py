"""Compatibility table generator (IN-80, IN-81, design/intake.md §20).

Rows are adapters (harness or framework, with the version range they are tested against); columns
are the stages guard, record, approve, credential and stop. Every cell carries exactly one evidence
label, derived from facts only:

* ``live-verified``: a run record in ``tests/results/live/`` names the adapter and the stage;
* ``fixture-verified``: a passing conformance result exists for the adapter and lists the stage in its
  ``stages`` (the stages for which a case ran and passed). A result file with no ``stages`` covers no
  stage, so a stage no case exercised is never labelled by another stage's evidence (design/approve.md §18);
* ``documented``: the capability is in the manifest and nothing more;
* ``not supported``: the manifest has no capability for the stage and lists a known gap for it.

A stage with no capability and no known gap has no label, and that fails the build. Claude Code is
not run live in 0.1.0, so a live run record for it is rejected rather than trusted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentgovern.canonical import sorted_json
from agentgovern.context import HarnessName
from agentgovern.errors import AgentgovernError
from agentgovern.intake.contract import STAGES, AdapterManifest
from agentgovern.intake.registry import load_adapters

__all__ = [
    "LABELS",
    "STAGE_ORDER",
    "Cell",
    "Row",
    "build_table",
    "generate",
    "load_conformance",
    "load_manifests",
    "load_run_records",
    "render_json",
    "render_markdown",
    "require_labelled",
]

LABELS: tuple[str, ...] = ("live-verified", "fixture-verified", "documented", "not supported")
STAGE_ORDER: tuple[str, ...] = ("guard", "record", "approve", "credential", "stop")
LIVE_DIR = Path("tests") / "results" / "live"
CONFORMANCE_DIR = Path("tests") / "results" / "conformance"

#: Harnesses that must not carry live evidence in 0.1.0 (owner decision, design Q24).
NO_LIVE: frozenset[str] = frozenset({HarnessName.CLAUDE_CODE.value})

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ManifestSource = Callable[[], Iterable[AdapterManifest]]
#: Adapter name -> the stages its passing conformance result covers.
Conformance = Mapping[str, Collection[str]]


@dataclass(frozen=True)
class Cell:
    stage: str
    label: str | None
    evidence: str = ""


@dataclass(frozen=True)
class Row:
    name: str
    harness: str
    kind: str
    adapter_version: str
    tested_versions: str
    cells: tuple[Cell, ...]


def _bad(what: str) -> AgentgovernError:
    return AgentgovernError(
        "config_invalid",
        what=what,
        now="No compatibility table was written",
        next_step="Fix or remove the named file or manifest and run the generator again",
    )


def load_manifests() -> list[AdapterManifest]:
    """Manifests of every registered adapter (entry-point group ``agentgovern.adapters``)."""
    registry = load_adapters()
    return [registry.get(n).manifest for n in registry.names()]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _bad(f"{path} is not readable JSON") from exc
    if not isinstance(data, dict):
        raise _bad(f"{path} must hold a JSON object")
    return data


def load_run_records(root: Path) -> list[dict[str, Any]]:
    """Run records in ``tests/results/live/``: ``adapter``, ``harness_version``, ``ci_run_id``,
    ``date`` (``YYYY-MM-DD``) and ``stages`` (the stage names the run exercised).

    Oldest first: by ``date``, then by file name. :func:`build_table` lets a later record replace an
    earlier one for the same adapter and stage, so the cell shows the newest run, and on a tie the
    record whose file name sorts last."""
    found: list[tuple[str, str, dict[str, Any]]] = []
    for path in (root / LIVE_DIR).glob("*.json"):
        rec = _read_json(path)
        keys = ("adapter", "harness_version", "ci_run_id", "date", "stages")
        stages = rec.get("stages")
        ok = all(rec.get(k) for k in keys) and isinstance(stages, list) and set(stages) <= STAGES
        if not ok or not (isinstance(rec["date"], str) and _DATE.match(rec["date"])):
            raise _bad(f"{path} is not a valid run record")
        found.append((rec["date"], path.name, rec))
    return [rec for _, _, rec in sorted(found, key=lambda f: f[:2])]


def load_conformance(root: Path) -> dict[str, frozenset[str]]:
    """Conformance results in ``tests/results/conformance/<adapter>.json``: ``{"passed", "stages"}``.

    Returns, per adapter, the stages the result covers: ``stages`` when the run passed, else none. A file
    with no ``stages`` covers no stage (design/approve.md §18.1): it is a result from before stages were
    recorded, and its cells fall back to ``documented`` until it is regenerated."""
    out: dict[str, frozenset[str]] = {}
    for path in sorted((root / CONFORMANCE_DIR).glob("*.json")):
        doc = _read_json(path)
        passed, stages = doc.get("passed"), doc.get("stages", [])
        if not isinstance(passed, bool):
            raise _bad(f"{path} must have a boolean 'passed'")
        if not isinstance(stages, list) or not set(stages) <= STAGES:
            raise _bad(f"{path} 'stages' must be a list of {', '.join(STAGE_ORDER)}")
        out[path.stem] = frozenset(stages) if passed else frozenset()
    return out


def _cell(
    stage: str,
    manifest: AdapterManifest,
    conformance: Conformance,
    live: Mapping[tuple[str, str], dict[str, Any]],
) -> Cell:
    if any(c.startswith(f"{stage}:") for c in manifest.capabilities):
        record = live.get((manifest.name, stage))
        if record is not None:
            run = f"run {record['ci_run_id']}, {record['harness_version']}, {record['date']}"
            return Cell(stage, "live-verified", run)
        if stage in conformance.get(manifest.name, ()):
            return Cell(stage, "fixture-verified", "conformance passed on the corpus")
        return Cell(stage, "documented", "in the manifest only")
    gaps = sorted(g for g in manifest.known_gaps if g.startswith(f"{stage}:"))
    if gaps:
        return Cell(stage, "not supported", ", ".join(gaps))
    return Cell(stage, None)


def build_table(
    manifests: Iterable[AdapterManifest],
    conformance: Conformance,
    run_records: Iterable[dict[str, Any]],
) -> list[Row]:
    """The rows, sorted by adapter name. A cell with no evidence source has ``label=None``.

    ``run_records`` are taken in the order given (oldest first, as :func:`load_run_records` returns
    them): a later record replaces an earlier one for the same adapter and stage."""
    by_name = {m.name: m for m in manifests}
    live: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in run_records:
        manifest = by_name.get(rec["adapter"])
        if manifest is None:
            raise _bad(f"A run record names adapter {rec['adapter']!r}, which has no manifest")
        if manifest.harness.value in NO_LIVE:
            raise _bad(f"A run record claims live evidence for {manifest.harness.value}")
        for stage in rec["stages"]:
            live[(manifest.name, stage)] = rec
    return [
        Row(
            m.name,
            m.harness.value,
            m.kind,
            m.version,
            m.tested_versions,
            tuple(_cell(s, m, conformance, live) for s in STAGE_ORDER),
        )
        for m in sorted(by_name.values(), key=lambda m: m.name)
    ]


def require_labelled(rows: Iterable[Row]) -> None:
    """An unlabelled cell fails the build (IN-81)."""
    missing = [f"{r.name}.{c.stage}" for r in rows for c in r.cells if c.label is None]
    if missing:
        raise _bad(f"These compatibility cells have no evidence label: {', '.join(missing)}")


def render_json(rows: list[Row]) -> str:
    doc = {
        "labels": list(LABELS),
        "rows": [
            {
                "adapter": r.name,
                "harness": r.harness,
                "kind": r.kind,
                "adapter_version": r.adapter_version,
                "tested_versions": r.tested_versions,
                "stages": {c.stage: {"label": c.label, "evidence": c.evidence} for c in r.cells},
            }
            for r in rows
        ],
    }
    return sorted_json(doc, indent=2) + "\n"


def render_markdown(rows: list[Row]) -> str:
    lines = [
        "# Compatibility",
        "",
        "Generated by `scripts/gen_compat.py` from adapter manifests, conformance results and run",
        "records. Do not edit it by hand.",
        "",
        "Labels: " + ", ".join(f"`{x}`" for x in LABELS) + ".",
        "",
    ]
    if not rows:
        return "\n".join([*lines, "No adapters are registered yet, so there are no rows.", ""])
    head = ["Adapter", "Harness", "Tested versions", *STAGE_ORDER]
    lines.append("| " + " | ".join(head) + " |")
    lines.append("|" + "|".join("---" for _ in head) + "|")
    for r in rows:
        cells = [f"`{c.label}`" if c.label else "**unlabelled**" for c in r.cells]
        lines.append("| " + " | ".join([r.name, r.harness, f"`{r.tested_versions}`", *cells]) + " |")
    lines.append("")
    return "\n".join(lines)


def generate(root: Path, manifests: ManifestSource | None = None, *, check: bool = False) -> list[Path]:
    """Write (or with ``check``, only compare) the two outputs under ``root``.

    With ``check`` it returns the outputs that are missing or differ and writes nothing; otherwise it
    writes them and returns an empty list. An unlabelled cell raises before anything is written.
    """
    source = manifests or load_manifests
    rows = build_table(source(), load_conformance(root), load_run_records(root))
    require_labelled(rows)
    outputs = {
        root / "docs" / "reference" / "compatibility.md": render_markdown(rows),
        root / "docs" / "reference" / "compatibility.json": render_json(rows),
    }
    if check:
        return [p for p, t in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    for p, text in outputs.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return []
