"""Canonical vocabulary and confusable tables (0.17; IN-2, IN-4; design/base.md §11)."""

# The fixtures below contain deliberate lookalike characters.
# ruff: noqa: RUF001, RUF003

from __future__ import annotations

from importlib import resources

import pytest
from pydantic import ValidationError

from agentgovern.action import (
    ActionName,
    Vocabulary,
    check_vocabulary,
    confusables_map,
    load_vocabulary,
    skeleton,
)
from agentgovern.decision import Criticality

pytestmark = pytest.mark.req("IN-2", "IN-4")

DOMAINS = {
    "fs", "shell", "http", "db", "git", "email", "cloud",
    "secrets", "iam", "payment", "approval", "search", "notify", "tool",
}  # fmt: skip


def test_exactly_the_fourteen_domains() -> None:
    assert set(load_vocabulary().domains()) == DOMAINS
    assert len(DOMAINS) == 14


def test_at_least_sixty_verbs_and_every_domain_has_some() -> None:
    v = load_vocabulary()
    assert len(v.pairs()) >= 60
    for d in DOMAINS:
        assert v.verbs(d), d
        assert v.description(d)


def test_every_verb_has_a_valid_risk() -> None:
    v = load_vocabulary()
    valid = {c.value for c in Criticality}
    for d, verb in v.pairs():
        assert v.risk(d, verb).value in valid
        assert v.verb_description(d, verb)


@pytest.mark.parametrize(
    "pair",
    [
        ("db", "drop"), ("fs", "delete"), ("git", "force_push"), ("payment", "refund"),
        ("payment", "transfer"), ("cloud", "delete"), ("iam", "grant"), ("email", "send"),
        ("shell", "exec_destructive"),
    ],
)  # fmt: skip
def test_destructive_examples_are_high_or_critical(pair: tuple[str, str]) -> None:
    assert load_vocabulary().risk(*pair) in {Criticality.HIGH, Criticality.CRITICAL}


@pytest.mark.parametrize(
    "pair", [("fs", "read"), ("fs", "list"), ("db", "query"), ("git", "read"), ("search", "code")]
)
def test_reads_are_low_or_none(pair: tuple[str, str]) -> None:
    assert load_vocabulary().risk(*pair) in {Criticality.NONE, Criticality.LOW}


def test_overrides_change_risk_and_baseline_is_untouched() -> None:
    v = load_vocabulary()
    assert v.risk("fs", "read", {"fs.read": "critical"}) is Criticality.CRITICAL
    assert v.risk("fs", "read", {"fs.read": Criticality.HIGH}) is Criticality.HIGH
    assert v.risk("fs", "read") is Criticality.LOW
    assert v.risk("fs", "read", {"db.drop": "critical"}) is Criticality.LOW


def test_override_for_unknown_pair_or_bad_level_is_rejected() -> None:
    v = load_vocabulary()
    with pytest.raises(ValueError, match="override"):
        v.risk("fs", "read", {"fs.read": "extreme"})
    with pytest.raises(ValueError, match="override"):
        v.risk("fs", "read", {"fs.nope": "low"})


def test_unknown_pair_has_no_risk() -> None:
    with pytest.raises(KeyError):
        load_vocabulary().risk("fs", "explode")


def test_disabled_domains_make_verbs_unknown() -> None:
    v = load_vocabulary()
    assert v.is_known("db", "drop")
    assert not v.is_known("db", "drop", disabled_domains={"db"})
    assert v.is_known("fs", "read", disabled_domains={"db"})
    with pytest.raises(KeyError):
        v.risk("db", "drop", disabled_domains={"db"})
    with pytest.raises(ValueError, match="domain"):
        v.is_known("db", "drop", disabled_domains={"nope"})


def test_unknown_unknown_is_never_in_vocabulary_but_always_allowed() -> None:
    v = load_vocabulary()
    assert not v.is_known("unknown", "unknown")
    check_vocabulary("unknown", "unknown")
    assert ActionName(domain="unknown", verb="unknown").verb == "unknown"


@pytest.mark.parametrize("pair", [("db", "explode"), ("foo", "bar"), ("unknown", "read"), ("fs", "unknown")])
def test_unknown_pairs_rejected_by_validation(pair: tuple[str, str]) -> None:
    with pytest.raises(ValidationError):
        ActionName(domain=pair[0], verb=pair[1])


def test_load_vocabulary_is_cached_and_typed() -> None:
    assert load_vocabulary() is load_vocabulary()
    assert isinstance(load_vocabulary(), Vocabulary)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("аеорс", "aeopc"),  # Cyrillic а е о р с
        ("gοt", "got"),  # Greek omicron
        ("ｇｉｔ", "git"),
        ("  Git   PUSH \t", "git push"),
        ("Саt", "cat"),  # Cyrillic capital Es, a
        ("DB.Drop", "db.drop"),
        ("ѕhеll", "shell"),  # Cyrillic ѕ, е
        ("‐", "-"),  # hyphen
        ("", ""),
    ],
)  # fmt: skip
def test_skeleton_fixtures(raw: str, want: str) -> None:
    assert skeleton(raw) == want


def test_skeleton_is_idempotent() -> None:
    for raw in ["раymеnt.сharge", "  ＧＩＴ "]:
        assert skeleton(skeleton(raw)) == skeleton(raw)


def test_confusables_map_is_ascii_single_char_and_non_ascii_keys() -> None:
    m = confusables_map()
    assert len(m) >= 100
    for k, val in m.items():
        assert len(k) == 1
        assert not k.isascii()
        assert len(val) == 1
        assert val.isascii()


def test_data_files_load_from_installed_package() -> None:
    root = resources.files("agentgovern") / "data"
    assert (root / "vocabulary.toml").is_file()
    text = (root / "confusables.txt").read_text(encoding="utf-8")
    assert "Unicode License v3" in text
    assert "unicode.org" in text
    assert "Version:" in text


def test_override_validation_is_order_independent() -> None:
    v = load_vocabulary()
    bad_first = {"bogus.x": "low", "fs.read": "critical"}
    bad_last = {"fs.read": "critical", "bogus.x": "low"}
    for overrides in (bad_first, bad_last):
        for pair in (("fs", "read"), ("fs", "delete")):
            with pytest.raises(ValueError, match="override"):
                v.risk(*pair, overrides)
    mixed = ({"fs.read": "high", "fs.delete": "extreme"}, {"fs.delete": "extreme", "fs.read": "high"})
    for overrides in mixed:
        with pytest.raises(ValueError, match="override"):
            v.risk("fs", "read", overrides)


def test_override_cannot_lower_risk_below_baseline() -> None:
    v = load_vocabulary()
    assert v.risk("shell", "exec_destructive") is not Criticality.NONE
    for level in ("none", "low"):
        with pytest.raises(ValueError, match="lower"):
            v.risk("shell", "exec_destructive", {"shell.exec_destructive": level})
    # an unrelated pair's bad override is refused whichever verb is asked about
    with pytest.raises(ValueError, match="lower"):
        v.risk("fs", "read", {"shell.exec_destructive": "none"})
    # same level and raising are fine
    assert v.risk("fs", "read", {"fs.read": "low"}) is Criticality.LOW
    assert v.risk("fs", "read", {"fs.read": "critical"}) is Criticality.CRITICAL


def test_reading_a_stored_record_keeps_a_pair_no_longer_in_the_vocabulary() -> None:
    stored = {"domain": "fs", "verb": "teleport"}
    assert ActionName.model_validate(stored).verb == "teleport"
    assert ActionName.model_validate_json('{"domain":"zz","verb":"later_release"}').domain == "zz"
    with pytest.raises(ValidationError):
        ActionName(domain="fs", verb="teleport")
