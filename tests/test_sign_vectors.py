"""1.14 Signature conformance vectors (RE-22, design ledger §14; PRD 20 §4: every result has a fixture)."""

from __future__ import annotations

import json
import re

import pytest

from agentgovern.record.ledger import chain
from agentgovern.record.sign.checkpoints import DISPLAY
from agentgovern.record.sign.keys import b64u_decode
from agentgovern.record.sign.rotation import EVENT_TYPE, verify_rotation_chain
from tests import signature_vectors as vec

pytestmark = pytest.mark.req("RE-22")

PRD = vec.ROOT / "docs" / "prd" / "20-keys-and-trust.md"


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_the_committed_vector_is_reproducible(name: str) -> None:
    for relative, data in vec.vector_files(name).items():
        assert (vec.VECTOR_DIR / name / relative).read_bytes() == data, (
            f"stale vector {name}/{relative}: run `uv run python -m tests.signature_vectors`"
        )


def test_there_are_no_stray_vector_directories_or_files() -> None:
    assert sorted(p.name for p in vec.VECTOR_DIR.iterdir() if p.is_dir()) == sorted(vec.SPECS)
    for name in vec.SPECS:
        found = {
            p.relative_to(vec.VECTOR_DIR / name).as_posix()
            for p in (vec.VECTOR_DIR / name).rglob("*")
            if p.is_file()
        }
        assert found == set(vec.vector_files(name)), name


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_the_verifier_reaches_the_stated_verdict(name: str) -> None:
    expected = json.loads((vec.VECTOR_DIR / name / "expected.json").read_text())
    got = vec.evaluate(vec.VECTOR_DIR / name)
    assert got.headline.display == expected["signature_result"]
    assert got.headline.label == expected["label"]
    assert vec.EXIT[got.headline.label] == expected["exit"]
    assert {k: v.label for k, v in got.checkpoints.items()} == {
        k: v["label"] for k, v in expected["checkpoints"].items()
    }
    assert {str(k): v.label for k, v in got.rotations.items()} == {
        k: v["label"] for k, v in expected.get("rotations", {}).items()
    }


@pytest.mark.parametrize("name", sorted(vec.SPECS))
def test_every_vector_ledger_is_an_intact_chain(name: str) -> None:
    """The signatures are over a real chain: the checkpoints name its hashes and the chain verifies."""
    lines = (vec.VECTOR_DIR / name / "ledger.jsonl").read_bytes().splitlines()
    assert chain.verify_chain(lines).intact
    records = [json.loads(line) for line in lines]
    for path in (vec.VECTOR_DIR / name / "checkpoints").glob("cp-*.json"):
        point = json.loads(path.read_text())
        assert records[point["seq"]]["hash"] == point["head_hash"]
        assert point["count"] == point["seq"] + 1 or name == "bad-signature"


def test_no_vector_holds_private_key_material() -> None:
    for path in vec.VECTOR_DIR.rglob("*"):
        if path.is_file():
            text = path.read_text()
            assert "PRIVATE" not in text
            assert not path.name.endswith(".pem")


def _prd_results() -> list[str]:
    """The result names in the PRD 20 §4 table, read from the PRD itself."""
    section = PRD.read_text().split("## 4. What verification reports")[1].split("## 5.")[0]
    return re.findall(r"^\| `([^`]+)` \|", section, flags=re.M)


def test_the_prd_table_was_read() -> None:
    assert _prd_results() == [
        "verified (keyed)",
        "integrity only (self-attested)",
        "untrusted key",
        "key unavailable",
        "invalid",
    ]


@pytest.mark.parametrize("result", _prd_results())
def test_every_prd_20_result_is_produced_by_a_vector(result: str) -> None:
    producing = [name for name in vec.SPECS if vec.evaluate(vec.VECTOR_DIR / name).headline.display == result]
    assert producing, f"no vector produces {result!r}"
    assert result in DISPLAY.values()


def test_the_unsigned_extension_has_a_vector_too() -> None:
    assert vec.evaluate(vec.VECTOR_DIR / "unsigned").headline.display == "unsigned"


def test_the_rotation_vector_chains_back_to_its_first_key() -> None:
    """A verifier given only the first key and the ledger can reach the key that signed later checkpoints."""
    directory = vec.VECTOR_DIR / "rotation"
    payloads = [
        json.loads(line)["payload"]
        for line in (directory / "ledger.jsonl").read_bytes().splitlines()
        if json.loads(line)["type"] == EVENT_TYPE
    ]
    first = vec.make_signer("root")
    walked = verify_rotation_chain(payloads, first.key_id, first.record.public_raw())
    assert walked.ok
    assert walked.current_key_id == vec.make_signer("root-2").key_id
    assert walked.keys[walked.current_key_id] == b64u_decode(payloads[0]["new_public_key"])
