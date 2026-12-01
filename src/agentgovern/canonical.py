"""Canonical JSON encoding and digests (design/base.md §4.1, PRD 12 §4, PRD 14 §8).

RFC 8785 (JCS) rules, restricted further: integers only (floats are rejected, money is a
``Decimal`` serialized as a string), strings encoded as given with no Unicode normalization,
object keys sorted by UTF-16 code units, no insignificant whitespace, UTF-8 output.

These two functions are the only place hashed data is serialized.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any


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
        raise TypeError(f"floats are not allowed in canonical data (got {obj!r}); use int or Decimal")
    if isinstance(obj, Decimal):
        if not obj.is_finite():
            raise ValueError(f"Decimal must be finite, got {obj!r}")
        return json.dumps(str(obj), ensure_ascii=False)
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


def canonical_bytes(obj: Any) -> bytes:  # noqa: ANN401 - any JSON-like value
    """Encode ``obj`` as canonical JSON bytes."""
    try:
        return _encode(obj).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("string is not valid UTF-8 (lone surrogate)") from exc


def digest(obj: Any) -> str:  # noqa: ANN401 - any JSON-like value
    """``"sha256:" + hex`` of the canonical bytes."""
    return "sha256:" + hashlib.sha256(canonical_bytes(obj)).hexdigest()


def sorted_json(obj: Any, *, indent: int | None = None) -> str:  # noqa: ANN401 - any JSON-like value
    """Sorted-key JSON text for output that is never hashed: CLI documents, generated files,
    socket transport. Unlike :func:`canonical_bytes` it accepts floats. The one place in the
    package that calls ``json.dumps(sort_keys=...)`` (one-of-each, design base 13.2)."""
    separators = (",", ": ") if indent is not None else (",", ":")
    return json.dumps(obj, sort_keys=True, indent=indent, separators=separators, ensure_ascii=False)
