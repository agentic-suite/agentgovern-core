"""The ``policy.toml`` manifest (design/decide.md §9.2; Q4, Q8, Q14, Q28, Q30; 3.6 and 3.7).

``version`` is required; ``default`` is ``deny`` or ``ask`` (never ``allow``); a gate waiver is refused
until signed policy; an unknown key or an unsupported schema refuses the load. Every problem carries
the line (and, for TOML syntax, the column) that ``check`` prints.
"""

from __future__ import annotations

import pytest

from agentgovern.decide.policy.manifest import (
    PRESET_DEFAULTS,
    SUPPORTED_SCHEMAS,
    Manifest,
    ManifestError,
    parse_manifest,
    preset_manifest,
)
from agentgovern.decide.schema import SCHEMA_NAME

pytestmark = pytest.mark.req("DE-11", "DE-12", "DE-63")


def _problems(text: str) -> list[tuple[int | None, int | None, str]]:
    with pytest.raises(ManifestError) as caught:
        parse_manifest(text)
    return [(p.line, p.column, p.message) for p in caught.value.problems]


def test_a_full_manifest_is_read() -> None:
    text = (
        'version = "2026.12.1"\nposture = "strict"\nschema = "agentgovern.cedar-schema.v1"\n'
        'default = "ask"\nshadow = true\ngolden = "tests/golden"\n\n[gate]\nwaive = []\n'
    )
    assert parse_manifest(text) == Manifest(
        version="2026.12.1",
        posture="strict",
        schema=SCHEMA_NAME,
        default="ask",
        shadow=True,
        golden="tests/golden",
    )


def test_only_version_is_required() -> None:
    manifest = parse_manifest('version = "1"\n')
    assert manifest == Manifest(version="1")
    assert (manifest.posture, manifest.schema, manifest.default, manifest.shadow) == (
        None,
        SCHEMA_NAME,
        "deny",
        False,
    )


def test_a_missing_version_is_refused() -> None:
    assert _problems('posture = "balanced"\n') == [
        (None, None, "policy.toml has no version (it is required)")
    ]


@pytest.mark.parametrize("value", ['""', '"' + "v" * 65 + '"', '"a\\tb"', '"line\\nbreak"', "1", "true"])
def test_version_is_one_to_64_printable_characters(value: str) -> None:
    ((line, _, message),) = _problems(f"version = {value}\n")
    assert line == 1
    assert "version" in message


def test_version_of_64_characters_and_spaces_is_kept() -> None:
    assert parse_manifest('version = "' + "v" * 64 + '"\n').version == "v" * 64
    assert parse_manifest('version = "release 3"\n').version == "release 3"


def test_default_allow_is_refused_and_names_the_line() -> None:
    ((line, column, message),) = _problems('version = "1"\n\ndefault = "allow"\n')
    assert (line, column) == (3, 1)
    assert "allow" in message
    assert "catch-all permit" in message


def test_an_unknown_default_is_refused() -> None:
    ((line, _, message),) = _problems('version = "1"\ndefault = "maybe"\n')
    assert line == 2
    assert '"deny" or "ask"' in message


def test_every_unknown_key_is_reported_with_its_line() -> None:
    text = (
        'version = "1"\nposture_name = "x"\n\n[gate]\nwaive = []\nlower = ["gate.money"]\n\n[extra]\nk = 1\n'
    )
    assert [(line, message) for line, _, message in _problems(text)] == [
        (2, "unknown key posture_name in policy.toml"),
        (6, "unknown key gate.lower in policy.toml"),
        (8, "unknown key extra in policy.toml"),
    ]


@pytest.mark.parametrize(
    ("line", "text"),
    [
        (2, 'version = "1"\nposture = "lax"\n'),
        (2, 'version = "1"\nposture = 3\n'),
        (2, 'version = "1"\nschema = 1\n'),
        (2, 'version = "1"\nshadow = "yes"\n'),
        (2, 'version = "1"\ngolden = ""\n'),
        (2, 'version = "1"\ngate = "none"\n'),
        (3, 'version = "1"\n[gate]\nwaive = "gate.money"\n'),
        (3, 'version = "1"\n[gate]\nwaive = [1]\n'),
    ],
)
def test_a_wrong_type_or_value_is_refused_at_its_line(line: int, text: str) -> None:
    ((found, _, _),) = _problems(text)
    assert found == line


def test_a_gate_waiver_is_refused_until_signed_policy() -> None:
    problems = _problems('version = "1"\n\n[gate]\nwaive = ["gate.money", "gate.iam"]\n')
    assert problems == [
        (4, 1, "gate.money cannot be waived without a signed policy (0.1.0-M4)"),
        (4, 1, "gate.iam cannot be waived without a signed policy (0.1.0-M4)"),
    ]


def test_a_dotted_gate_key_is_located_too() -> None:
    ((line, _, _),) = _problems('version = "1"\ngate.waive = ["gate.money"]\n')
    assert line == 2


def test_an_unsupported_schema_is_a_breaking_change() -> None:
    ((line, _, message),) = _problems('version = "1"\nschema = "agentgovern.cedar-schema.v2"\n')
    assert line == 2
    assert message.startswith("breaking change:")
    assert SCHEMA_NAME in message
    assert SUPPORTED_SCHEMAS == (SCHEMA_NAME,)


def test_toml_syntax_errors_carry_line_and_column() -> None:
    ((line, column, message),) = _problems('version = "1"\nposture = "balanced\n')
    assert (line, column) == (2, 20)
    assert "(at line" not in message


def test_preset_manifests_follow_the_posture_table() -> None:
    assert PRESET_DEFAULTS == {"strict": "deny", "balanced": "ask", "permissive": "ask"}
    for posture, default in PRESET_DEFAULTS.items():
        manifest = preset_manifest(posture, version="agentgovern-0.1.0")
        assert manifest == Manifest(version="agentgovern-0.1.0", posture=posture, default=default)


def test_the_manifest_keeps_the_line_of_each_key() -> None:
    manifest = parse_manifest('# head\nversion = "1"\n\nshadow = true\n[gate]\nwaive = []\n')
    assert (manifest.line_of("version"), manifest.line_of("shadow"), manifest.line_of("gate.waive")) == (
        2,
        4,
        6,
    )
    assert manifest.line_of("golden") is None
    assert manifest == Manifest(version="1", shadow=True)  # lines are not part of equality
