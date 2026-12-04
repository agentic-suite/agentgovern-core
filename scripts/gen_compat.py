"""Generate docs/reference/compatibility.md and compatibility.json (2.19, IN-80, IN-81).

Usage: python scripts/gen_compat.py [--check] [root]

Without ``--check`` the files are rewritten. With it nothing is written and the exit code is 1 if a
committed copy differs. An unlabelled cell fails either way.
"""

from __future__ import annotations

import sys
from pathlib import Path

from agentgovern.errors import AgentgovernError
from agentgovern.intake.compat import generate


def main(argv: list[str]) -> int:
    check = "--check" in argv
    rest = [a for a in argv if a != "--check"]
    root = Path(rest[0]) if rest else Path()
    try:
        stale = generate(root, check=check)
    except AgentgovernError as exc:
        print(f"gen_compat: {exc}", file=sys.stderr)
        return 1
    for path in stale:
        print(f"gen_compat: {path} is out of date; run make generate", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
