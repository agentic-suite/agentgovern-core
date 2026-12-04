"""Payload shape drift between the hooks-reference corpus and the owner's capture (2.17, IN-83, §19, Q24).

Usage: python scripts/check_harness_drift.py [--harness claude_code] [--root tests/fixtures/harness]
                                             [--baseline DIR --candidate DIR]

Compares keys and types only, never values. The baseline is the corpus built from the hooks reference
(``meta.json`` source ``synthetic-from-hooks-reference``). The candidate is the newest corpus the owner
captured locally (source ``captured``). Claude Code is not run live in CI (Q24).

Shapes are grouped per event and per tool (``PreToolUse:Bash``). A group present on both sides is
compared: a key on one side only, or a different set of value types, is a difference. A group present on
one side only is listed as not covered and is not a difference.

Exit 0: no difference (or no capture yet). Exit 1: differences, printed as a Markdown report for the
issue body. Exit 2: the corpus cannot be read.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

Shapes = dict[str, dict[str, set[str]]]


def type_name(value: Any) -> str:  # noqa: ANN401 - any JSON value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def _walk(path: str, value: Any, into: dict[str, set[str]]) -> None:  # noqa: ANN401
    into.setdefault(path, set()).add(type_name(value))
    if isinstance(value, dict):
        for key, child in value.items():
            _walk(f"{path}.{key}" if path else key, child, into)
    elif isinstance(value, list):
        for child in value:
            _walk(f"{path}[]", child, into)


def shape_of(payload: dict[str, Any]) -> dict[str, set[str]]:
    """``path -> {types}`` of one payload (dict keys joined by ``.``, list items by ``[]``)."""
    paths: dict[str, set[str]] = {}
    for key, value in payload.items():
        _walk(key, value, paths)
    return paths


def group_of(payload: dict[str, Any]) -> str:
    event = payload.get("hook_event_name")
    tool = payload.get("tool_name")
    base = event if isinstance(event, str) else "?"
    return f"{base}:{tool}" if isinstance(tool, str) and not tool.startswith("mcp__") else base


def shapes(corpus: Path) -> Shapes:
    out: Shapes = {}
    paths = sorted(corpus.glob("*/*.input.json"))
    if not paths:
        raise ValueError(f"no corpus cases in {corpus}")
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"{path} is not a JSON object")
        merged = out.setdefault(group_of(payload), {})
        for key, types in shape_of(payload).items():
            merged.setdefault(key, set()).update(types)
    return out


def compare(baseline: Shapes, candidate: Shapes) -> tuple[list[str], list[str]]:
    """``(differences, not_covered)`` over the groups both sides have."""
    diffs: list[str] = []
    for group in sorted(baseline.keys() & candidate.keys()):
        base, cand = baseline[group], candidate[group]
        diffs += [f"{group}: key `{k}` is only in the capture" for k in sorted(cand.keys() - base.keys())]
        diffs += [f"{group}: key `{k}` is only in the reference" for k in sorted(base.keys() - cand.keys())]
        diffs += [
            f"{group}: `{k}` is {'/'.join(sorted(cand[k]))} in the capture, "
            f"{'/'.join(sorted(base[k]))} in the reference"
            for k in sorted(base.keys() & cand.keys())
            if base[k] != cand[k]
        ]
    gaps = [f"{g}: only in the reference" for g in sorted(baseline.keys() - candidate.keys())]
    gaps += [f"{g}: only in the capture" for g in sorted(candidate.keys() - baseline.keys())]
    return diffs, gaps


def meta(corpus: Path) -> dict[str, Any]:
    loaded = json.loads((corpus / "meta.json").read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def find(harness_root: Path) -> tuple[Path | None, Path | None]:
    """``(baseline, candidate)``: the reference corpus and the newest captured corpus."""
    baseline: Path | None = None
    captured: list[tuple[str, Path]] = []
    for directory in sorted(p for p in harness_root.iterdir() if (p / "meta.json").is_file()):
        info = meta(directory)
        if info.get("source") == "captured":
            captured.append((str(info.get("captured_at", "")), directory))
        elif info.get("source") == "synthetic-from-hooks-reference":
            baseline = directory
    return baseline, (max(captured)[1] if captured else None)


def report(baseline: Path, candidate: Path, diffs: list[str], gaps: list[str]) -> str:
    lines = [
        f"Payload shapes (keys and types) differ between `{baseline.name}` (hooks reference) and "
        f"`{candidate.name}` (owner capture).",
        "",
        *(f"- {d}" for d in diffs),
    ]
    if gaps:
        lines += ["", "Not covered on both sides (not a difference):", *(f"- {g}" for g in gaps)]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="check_harness_drift")
    parser.add_argument("--harness", default="claude_code")
    parser.add_argument("--root", type=Path, default=Path("tests") / "fixtures" / "harness")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    args = parser.parse_args(argv)
    try:
        baseline, candidate = args.baseline, args.candidate
        if baseline is None or candidate is None:
            found = find(args.root / args.harness)
            baseline, candidate = baseline or found[0], candidate or found[1]
        if baseline is None:
            print("check_harness_drift: no reference corpus", file=sys.stderr)
            return 2
        if candidate is None:
            print("check_harness_drift: no local capture in the corpus yet; nothing to compare")
            return 0
        diffs, gaps = compare(shapes(baseline), shapes(candidate))
    except (OSError, ValueError) as exc:
        print(f"check_harness_drift: {exc}", file=sys.stderr)
        return 2
    if not diffs:
        print(f"no shape drift between {baseline.name} and {candidate.name}")
        return 0
    print(report(baseline, candidate, diffs, gaps))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
