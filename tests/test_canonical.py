"""Canonical encoding goldens (design/base.md §4.1)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from agentgovern.canonical import FloatNotAllowedError, bytes_digest, canonical_bytes, digest

pytestmark = pytest.mark.req("IN-1")


def test_golden_bytes_and_digest() -> None:
    obj = {"b": [1, True, None, "é€"], "a": {"z": 0, "y": -5}, "dec": Decimal("1.50")}
    raw = canonical_bytes(obj)
    assert raw == '{"a":{"y":-5,"z":0},"b":[1,true,null,"é€"],"dec":"1.5"}'.encode()
    assert digest(obj) == "sha256:87fe3d4c2bdec938e568568a464e97e7d389a4e744c594e14142c904c6205a46"


def test_digest_golden_fixed() -> None:
    assert digest({}) == "sha256:44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    assert digest({"a": 1}) == "sha256:015abd7f5cc57a2dd94b7590f04ad8084273905ee33ec5cebeae62276a97f862"


def test_key_order_irrelevant_and_no_whitespace() -> None:
    assert canonical_bytes({"b": 1, "a": 2}) == canonical_bytes({"a": 2, "b": 1}) == b'{"a":2,"b":1}'


def test_keys_sorted_by_utf16_units() -> None:
    # U+FF5E (BMP) sorts after U+1F600 (surrogate pair D83D...) in UTF-16 order.
    assert canonical_bytes({"\uff5e": 1, "\U0001f600": 2}) == '{"😀":2,"\uff5e":1}'.encode()


def test_no_unicode_normalization() -> None:
    assert canonical_bytes("é") != canonical_bytes("é")


def test_control_chars_escaped_and_tuple_as_list() -> None:
    assert canonical_bytes(('a\n\x01"\\',)) == b'["a\\n\\u0001\\"\\\\"]'


@pytest.mark.parametrize("bad", [1.5, float("nan"), {"a": [0.1]}])
def test_floats_rejected(bad: object) -> None:
    with pytest.raises(FloatNotAllowedError, match="float"):
        canonical_bytes(bad)


def test_other_types_and_keys_rejected() -> None:
    with pytest.raises(TypeError, match="bytes"):
        canonical_bytes(b"x")
    with pytest.raises(TypeError, match="key"):
        canonical_bytes({1: "a"})
    with pytest.raises(ValueError, match="Decimal"):
        canonical_bytes(Decimal("NaN"))
    with pytest.raises(ValueError, match="UTF-8"):
        canonical_bytes("\ud800")


def test_bool_and_int_literals() -> None:
    assert canonical_bytes([True, False, 0, 10**20]) == b"[true,false,0,100000000000000000000]"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("1.50", "1.5"),
        ("1.5", "1.5"),
        ("-0", "0"),
        ("-0.0", "0"),
        ("0.00", "0"),
        ("1E+3", "1000"),
        ("1000", "1000"),
        ("100E-2", "1"),
        ("-12.340", "-12.34"),
        ("1E-7", "0.0000001"),
    ],
)
def test_decimal_has_one_encoding(value: str, text: str) -> None:
    assert canonical_bytes(Decimal(value)) == f'"{text}"'.encode()


def test_equal_decimals_have_equal_digests() -> None:
    assert digest({"a": Decimal("1.50")}) == digest({"a": Decimal("1.5")}) == digest({"a": Decimal("15E-1")})


def test_float_error_is_a_value_error_with_guidance() -> None:
    with pytest.raises(ValueError, match="Decimal"):
        canonical_bytes(0.5)


def test_decimal_with_absurd_exponent_is_rejected() -> None:
    with pytest.raises(ValueError, match="exponent"):
        canonical_bytes(Decimal("1E+100000"))


def test_bytes_digest_is_sha256_of_the_raw_bytes() -> None:
    # sha256 of b"abc" (FIPS 180-2 test vector); bytes that are not UTF-8 are hashed as they are.
    assert bytes_digest(b"abc") == "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert bytes_digest(b"\xff\xfe") != bytes_digest(b"\xfe\xff")
    assert bytes_digest(b"") == "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
