"""Every committed frozen store still reads and verifies (design/ledger.md §3.7, §14; WBS 1.5, RE-5).

A release adds ``tests/frozen/<version>/{jsonl,sqlite}/`` and a builder in ``tests/frozen/generate.py``;
the tests below find the folder on their own. A build that cannot read a past release's store fails here.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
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


def _snapshot(root: Path) -> dict[Path, object]:
    """File bytes, except a SQLite database, which is compared by content.

    The SQLite file format leaves room for library-version differences (page layout, header
    fields), so two builds of the same rows can differ in bytes. JSON Lines must be byte-identical.
    """
    out: dict[Path, object] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.name.endswith(("-wal", "-shm")):
            continue
        if p.suffix == ".db":
            con = sqlite3.connect(f"file:{p}?mode=ro&immutable=1", uri=True)  # writes no -wal/-shm
            try:
                tables = [
                    r[0]
                    for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                ]
                out[p.relative_to(root)] = {
                    t: con.execute(f'SELECT * FROM "{t}" ORDER BY 1').fetchall()  # noqa: S608 - names from sqlite_master
                    for t in tables
                }
            finally:
                con.close()
        else:
            out[p.relative_to(root)] = p.read_bytes()
    return out


@pytest.mark.parametrize("version", VERSIONS)
def test_regenerating_a_frozen_store_is_byte_identical(version: str, tmp_path: Path) -> None:
    generate.write_store(version, tmp_path / version)
    fresh = _snapshot(tmp_path / version)
    assert fresh == _snapshot(generate.FROZEN_DIR / version)
    assert fresh  # something was compared


def test_the_generator_never_overwrites_a_frozen_store(capsys: pytest.CaptureFixture[str]) -> None:
    assert generate.main(["0.1.0"]) == 1
    assert "never overwritten" in capsys.readouterr().err
    assert generate.main(["9.9.9"]) == 2
    assert generate.main([]) == 2
