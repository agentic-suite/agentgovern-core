"""Library weight caps (WBS 2.25, BX-11, D-78, GB6; design/intake.md §13.3).

Usage: python scripts/check_library_caps.py [--runs N]

Checks, in a fresh interpreter each time:

* ``import agentgovern`` takes under 200 ms (median of N runs, default 20, of the cumulative time
  ``python -X importtime`` reports for ``agentgovern``);
* ``import agentgovern`` loads none of the heavy modules: the CLI, the local service, ``doctor``, the
  Claude Code and LangGraph adapters, ``langgraph``, ``langchain_core`` and the Cedar binding ``cedarpy``;
* ``pip install agentgovern-core`` pulls in fewer than 15 distributions, counted transitively and
  excluding itself (Q25). Counted from the installed metadata with no extra selected, so the dev tools of
  the test environment do not count; run it in a ``--no-dev`` environment for the real install.

Prints one line per check and exits 1 if any cap is missed.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
from importlib import metadata

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

DIST = "agentgovern-core"
IMPORT_CAP_MS = 200.0
DEPENDENCY_CAP = 15  # fewer than this
FORBIDDEN = (
    "agentgovern.cli",
    "agentgovern.service",
    "agentgovern.doctor",
    "agentgovern.intake",
    "agentgovern.langgraph",
    "langgraph",
    "langchain_core",
    "cedarpy",  # imported lazily by decide/cedar.py, on the first decision (design/decide.md §5.5)
)
_IMPORT_LINE = re.compile(r"import time:\s+\d+ \|\s+(\d+) \| agentgovern$")


def import_ms() -> float:
    """The cumulative import time of ``agentgovern`` in one fresh interpreter, in milliseconds."""
    done = subprocess.run(
        [sys.executable, "-X", "importtime", "-c", "import agentgovern"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    for line in done.stderr.splitlines():
        found = _IMPORT_LINE.match(line.strip())
        if found:
            return int(found.group(1)) / 1000
    raise SystemExit("cannot read the import time of agentgovern from -X importtime")


def loaded_forbidden() -> list[str]:
    """Heavy modules a bare ``import agentgovern`` loaded."""
    code = "import sys, json, agentgovern; print(json.dumps(sorted(sys.modules)))"
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    loaded: list[str] = json.loads(done.stdout)
    return sorted(m for m in loaded if any(m == f or m.startswith(f + ".") for f in FORBIDDEN))


def base_dependencies() -> set[str]:
    """Distributions ``pip install agentgovern-core`` installs, transitively, excluding itself."""
    seen: set[str] = set()
    todo = [DIST]
    while todo:
        name = canonicalize_name(todo.pop())
        try:
            requires = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue  # a marker-skipped or missing distribution has nothing to add
        for text in requires:
            req = Requirement(text)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            dep = canonicalize_name(req.name)
            if dep != canonicalize_name(DIST) and dep not in seen:
                seen.add(dep)
                todo.append(dep)
    return seen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=20)
    runs = parser.parse_args(argv).runs
    times = [import_ms() for _ in range(runs)]
    median, best = statistics.median(times), min(times)
    deps = base_dependencies()
    heavy = loaded_forbidden()
    checks = [
        (
            median < IMPORT_CAP_MS,
            f"import time: median {median:.1f} ms, best {best:.1f} ms of {runs} (cap {IMPORT_CAP_MS:.0f} ms)",
        ),
        (
            len(deps) < DEPENDENCY_CAP,
            f"base dependencies: {len(deps)} (cap fewer than {DEPENDENCY_CAP}): {', '.join(sorted(deps))}",
        ),
        (not heavy, f"heavy modules loaded by import: {', '.join(heavy) or 'none'}"),
    ]
    for ok, text in checks:
        print(("ok   " if ok else "FAIL ") + text)
    return 0 if all(ok for ok, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
