"""Write and install LangGraph version-range run records (2.20, IN-81, design/intake.md §16.4, §20).

Usage:
    python scripts/live_record.py emit --run-id ID --out FILE [--stages guard,record] [--date D]
    python scripts/live_record.py install FILE [--root DIR]

``emit`` runs in a green CI leg, inside the environment that was tested. It reads the installed
``langgraph`` and ``langgraph-prebuilt`` versions and writes one run record. ``install`` takes that
file (the downloaded CI artifact) and copies it to ``tests/results/live/`` under the name the
compatibility generator reads. Nothing here invents a record: ``emit`` needs a real CI run id, and
``install`` checks the record before it writes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

ADAPTER = "langgraph"
DISTS = ("langgraph", "langgraph-prebuilt")
STAGES = ("guard", "record", "approve", "credential", "stop")
#: Stages the LangGraph tests exercise in 0.1.0 (the manifest's capabilities).
DEFAULT_STAGES = ("guard", "record")
LIVE_DIR = Path("tests") / "results" / "live"
_RUN_ID = re.compile(r"^[0-9]+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class RecordError(Exception):
    """A record is not valid or cannot be written."""


def harness_version() -> str:
    """``langgraph 1.2.24, langgraph-prebuilt 1.1.3`` from the installed distributions."""
    parts: list[str] = []
    for dist in DISTS:
        try:
            parts.append(f"{dist} {metadata.version(dist)}")
        except metadata.PackageNotFoundError as exc:
            raise RecordError(f"{dist} is not installed, so there is nothing to record") from exc
    return ", ".join(parts)


def make_record(run_id: str, stages: tuple[str, ...], date: str, version: str) -> dict[str, Any]:
    record: dict[str, Any] = {
        "adapter": ADAPTER,
        "harness_version": version,
        "ci_run_id": run_id,
        "date": date,
        "stages": list(stages),
    }
    validate(record)
    return record


def validate(record: object) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise RecordError("the record must be a JSON object")
    if set(record) != {"adapter", "harness_version", "ci_run_id", "date", "stages"}:
        raise RecordError("the record must have exactly adapter, harness_version, ci_run_id, date, stages")
    if record["adapter"] != ADAPTER:
        raise RecordError(f"only the {ADAPTER!r} adapter has run records in 0.1.0")
    version = record["harness_version"]
    if not isinstance(version, str) or not all(f"{d} " in version for d in DISTS):
        raise RecordError("harness_version must name langgraph and langgraph-prebuilt with versions")
    if not isinstance(record["ci_run_id"], str) or not _RUN_ID.match(record["ci_run_id"]):
        raise RecordError("ci_run_id must be the numeric CI run id, as a string")
    if not isinstance(record["date"], str) or not _DATE.match(record["date"]):
        raise RecordError("date must be YYYY-MM-DD")
    stages = record["stages"]
    if not isinstance(stages, list) or not stages or not set(stages) <= set(STAGES):
        raise RecordError(f"stages must be a non-empty list of {', '.join(STAGES)}")
    return record


def target_name(record: dict[str, Any]) -> str:
    """``langgraph-<versions>-<run id>.json``: the version keeps legs of one run apart."""
    versions = "-".join(re.findall(r"\d+(?:\.\d+)*[A-Za-z0-9.]*", record["harness_version"]))
    return _SAFE.sub("_", f"{ADAPTER}-{versions}-{record['ci_run_id']}") + ".json"


def install(artifact: Path, root: Path) -> Path:
    try:
        data = json.loads(artifact.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordError(f"{artifact} is not readable JSON") from exc
    record = validate(data)
    dest = root / LIVE_DIR / target_name(record)
    if dest.exists():
        raise RecordError(f"{dest} already exists; a run record is never overwritten")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return dest


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    sub = parser.add_subparsers(dest="cmd", required=True)
    emit = sub.add_parser("emit", help="write a run record from the installed versions (CI)")
    emit.add_argument("--run-id", required=True)
    emit.add_argument("--out", type=Path, required=True)
    emit.add_argument("--stages", default=",".join(DEFAULT_STAGES))
    emit.add_argument("--date", default=None)
    inst = sub.add_parser("install", help="copy a downloaded CI artifact into tests/results/live/")
    inst.add_argument("file", type=Path)
    inst.add_argument("--root", type=Path, default=Path())
    args = parser.parse_args(argv)
    try:
        if args.cmd == "emit":
            date = args.date or datetime.now(UTC).strftime("%Y-%m-%d")
            stages = tuple(s for s in args.stages.split(",") if s)
            record = make_record(args.run_id, stages, date, harness_version())
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(f"live_record: wrote {args.out}")
        else:
            print(f"live_record: wrote {install(args.file, args.root)}")
    except RecordError as exc:
        print(f"live_record: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
