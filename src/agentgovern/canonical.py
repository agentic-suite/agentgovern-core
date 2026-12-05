"""Canonical JSON encoding and digests (design/base.md §4.1, PRD 12 §4, PRD 14 §8).

RFC 8785 (JCS) rules, restricted further: integers only (floats are rejected, money is a
``Decimal`` serialized as a string), strings encoded as given with no Unicode normalization,
object keys sorted by UTF-16 code units, no insignificant whitespace, UTF-8 output.

Number policy (M0-CR-21):

- ``int`` is written exactly, whatever its size (RFC 8785 peers that use IEEE doubles would round
  above 2**53, so a value that must be portable should be a ``Decimal`` string).
- ``float`` is rejected with :class:`FloatNotAllowedError`, a ``ValueError``. There is no registered
  reason code for it yet, so intake (M2) must catch it and map it to its own reason; until then a
  CLI path that meets it reports ``internal_error``.
- ``Decimal`` has ONE encoding: the plain positional form of the normalized value, as a JSON
  string, with no exponent, no trailing zeros and no negative zero. ``1.50``, ``1.5``, ``15E-1``
  all give ``"1.5"``; ``-0``, ``0.00`` give ``"0"``; ``1E+3`` gives ``"1000"``. Equal amounts
  therefore have equal digests. An exponent beyond +-1000 is rejected.

These two functions are the only place hashed data is serialized.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any


class FloatNotAllowedError(ValueError):
    """A float reached canonical encoding. Use ``int`` or a ``Decimal`` (money) instead."""


_MAX_EXPONENT = 1000


def _decimal_text(d: Decimal) -> str:
    if not d.is_finite():
        raise ValueError(f"Decimal must be finite, got {d!r}")
    norm = d.normalize()
    exponent = norm.as_tuple().exponent
    if isinstance(exponent, int) and abs(exponent) > _MAX_EXPONENT:
        raise ValueError(f"Decimal exponent out of range (+-{_MAX_EXPONENT}), got {d!r}")
    text = format(norm, "f")
    return "0" if norm == 0 else text


def _encode(obj: Any) -> str:  # noqa: ANN401, PLR0911 - any JSON-like value
    if obj is None:
        return "null"
    if obj is True:
        return "true"
    if obj is False:
        return "false"
    if isinstance(obj, int):
        return str(int(obj))
    if isinstance(obj, float):
        raise FloatNotAllowedError(
            f"floats are not allowed in canonical data (got {obj!r}); use int or Decimal"
        )
    if isinstance(obj, Decimal):
        return json.dumps(_decimal_text(obj), ensure_ascii=False)
    if isinstance(obj, str):
        return json.dumps(obj, ensure_ascii=False)
    if isinstance(obj, Mapping):
        for key in obj:
            if not isinstance(key, str):
                raise TypeError(f"canonical object key must be str, got {type(key).__name__}")
        items = sorted(obj.items(), key=lambda kv: kv[0].encode("utf-16-be", "surrogatepass"))
        return "{" + ",".join(f"{_encode(k)}:{_encode(v)}" for k, v in items) + "}"
    if isinstance(obj, list | tuple):
        return "[" + ",".join(_encode(v) for v in obj) + "]"
    raise TypeError(f"type {type(obj).__name__} is not allowed in canonical data")


def decimalize(obj: Any) -> Any:  # noqa: ANN401 - any JSON-like value
    """Copy of ``obj`` with every float replaced by ``Decimal(repr(f))`` (Q29).

    The same value always gives the same digest, and the record keeps the exact text. Dicts and
    lists are rebuilt; any other value is returned as is. A non-finite float becomes a non-finite
    ``Decimal``, which the encoder refuses with ``ValueError``.
    """
    if isinstance(obj, float):
        return Decimal(repr(obj))
    if isinstance(obj, Mapping):
        return {k: decimalize(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [decimalize(v) for v in obj]
    return obj


def canonical_bytes(obj: Any) -> bytes:  # noqa: ANN401 - any JSON-like value
    """Encode ``obj`` as canonical JSON bytes."""
    try:
        return _encode(obj).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("string is not valid UTF-8 (lone surrogate)") from exc


def digest(obj: Any) -> str:  # noqa: ANN401 - any JSON-like value
    """``"sha256:" + hex`` of the canonical bytes."""
    return "sha256:" + hashlib.sha256(canonical_bytes(obj)).hexdigest()


def bytes_digest(data: bytes) -> str:
    """``"sha256:" + hex`` of ``data`` itself, for content read as bytes (policy files,
    design/decide.md §10.1). Not a digest of canonical data: the bytes are hashed as they are."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def text_sha256(text: str) -> str:
    """Hex SHA-256 of the UTF-8 bytes of ``text`` itself (no JSON quoting), for ids defined as
    ``sha256(text)`` such as the trace id (design/intake.md 10). Not a digest of canonical data."""
    try:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeEncodeError as exc:
        raise ValueError("string is not valid UTF-8 (lone surrogate)") from exc


def sorted_json(obj: Any, *, indent: int | None = None) -> str:  # noqa: ANN401 - any JSON-like value
    """Sorted-key JSON text for output that is never hashed: CLI documents, generated files,
    socket transport. Unlike :func:`canonical_bytes` it accepts floats. The one place in the
    package that calls ``json.dumps(sort_keys=...)`` (one-of-each, design base 13.2)."""
    separators = (",", ": ") if indent is not None else (",", ":")
    return json.dumps(obj, sort_keys=True, indent=indent, separators=separators, ensure_ascii=False)
