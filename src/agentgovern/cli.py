"""The ``agentgovern`` command.

0.1 provides the entry point and ``--version``; the command registry arrives in 0.2.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from agentgovern._version import OTEL_GENAI_SEMCONV, __version__


def version_string() -> str:
    """The text printed by ``agentgovern --version``."""
    return f"agentgovern {__version__} (otel-genai-semconv {OTEL_GENAI_SEMCONV})"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentgovern", description="Govern AI agents locally.")
    parser.add_argument("--version", action="version", version=version_string())
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``argv`` and run; returns the exit code."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0


def run() -> None:
    """Console-script entry point."""
    sys.exit(main())
