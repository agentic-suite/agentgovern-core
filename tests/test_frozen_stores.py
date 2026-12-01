"""Every committed frozen store still reads and verifies (design/ledger.md §3.7, §14; WBS 1.5, RE-5).

A release adds ``tests/frozen/<version>/{jsonl,sqlite}/`` and a builder in ``tests/frozen/generate.py``;
the tests below find the folder on their own. A build that cannot read a past release's store fails here.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from agentgovern import canonical, layout
from agentgovern.errors import ExitCode
from agentgovern.record import verify
from agentgovern.record.ledger.chain import parse_line, verify_chain
from agentgovern.record.ledger.envelope import SUPPORTED_FORMATS
from agentgovern.record.ledger.format import genesis_format
from tests.frozen import generate

pytestmark = pytest.mark.req("RE-5")

VERSIONS = sorted(p.name for p in generate.FROZEN_DIR.iterdir() if p.is_dir() and p.name[0].isdigit())
STORES = [(v, s) for v in VERSIONS for s in generate.SINKS]


def _private_copy(source: Path, target: Path) -> Path:
    """Copy a frozen store somewhere writable with the modes the sinks demand; the original is untouched."""
    shutil.copytree(source, target)
    os.chmod(target, layout.DIR_MODE)
    for path in target.rglob("*"):
        os.chmod(path, layout.DIR_MODE if path.is_dir() else layout.FILE_MODE)
    return target


def test_at_least_the_first_release_is_frozen() -> None:
    assert "0.1.0" in VERSIONS


@pytest.mark.parametrize("version", VERSIONS)
def test_every_frozen_version_has_a_builder_and_both_sinks(version: str) -> None:
    assert version in generate.BUILDERS
    assert {p.name for p in (generate.FROZEN_DIR / version).iterdir()} == set(generate.SINKS)


@pytest.mark.parametrize(("version", "sink_name"), STORES)
def test_a_frozen_store_reads_and_verifies_through_its_sink(
    version: str, sink_name: str, tmp_path: Path
) -> None:
    root = _private_copy(generate.FROZEN_DIR / version / sink_name, tmp_path / "store")
    sink = generate.SINKS[sink_name]()
    sink.open(root)
    try:
        lines = list(sink.read())
        assert genesis_format(parse_line(lines[0])) in SUPPORTED_FORMATS
        assert lines == [canonical.canonical_bytes(r) for r in generate.BUILDERS[version]()]
        report = verify.verify_sink(sink)
    finally:
        sink.close()
    assert report.chain.intact
    assert report.chain.records == len(lines)
    assert report.exit_code in {ExitCode.OK, ExitCode.INCOMPLETE}  # the fixture holds a recording gap
    assert report.chain.gaps
    assert report.chain.tombstones


@pytest.mark.parametrize("version", VERSIONS)
def test_a_frozen_jsonl_store_verifies_in_place_read_only(version: str) -> None:
    report = verify.verify_dir(generate.FROZEN_DIR / version / "jsonl")
    assert report.chain.intact
    assert report.format == 1


@pytest.mark.parametrize("version", VERSIONS)
def test_both_sinks_hold_the_same_records(version: str, tmp_path: Path) -> None:
    seen = []
    for name in generate.SINKS:
        sink = generate.SINKS[name]()
        sink.open(_private_copy(generate.FROZEN_DIR / version / name, tmp_path / name))
        seen.append(list(sink.read()))
        sink.close()
    assert seen[0] == seen[1]
    assert verify_chain(seen[0]).intact


@pytest.mark.parametrize("version", VERSIONS)
def test_regenerating_a_frozen_store_is_byte_identical(version: str, tmp_path: Path) -> None:
    generate.write_store(version, tmp_path / version)
    fresh = {
        p.relative_to(tmp_path / version): p.read_bytes()
        for p in (tmp_path / version).rglob("*")
        if p.is_file()
    }
    frozen_root = generate.FROZEN_DIR / version
    committed = {p.relative_to(frozen_root): p.read_bytes() for p in frozen_root.rglob("*") if p.is_file()}
    assert fresh == committed
    assert fresh  # something was compared


def test_the_generator_never_overwrites_a_frozen_store(capsys: pytest.CaptureFixture[str]) -> None:
    assert generate.main(["0.1.0"]) == 1
    assert "never overwritten" in capsys.readouterr().err
    assert generate.main(["9.9.9"]) == 2
    assert generate.main([]) == 2
