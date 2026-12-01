"""Base class for every shared record model (design/base.md §4).

Records are pydantic v2 and frozen. Extra-field handling has two modes, chosen by *how* a
model is built, not by a second class:

* Normal construction (``Model(...)``, ``Action.build(...)``) is strict: an unknown field is a
  ``ValidationError``, also inside nested models.
* Reading a stored record (``model_validate``, ``model_validate_json``) uses
  ``extra="allow"``: fields written by a later version are kept and re-emitted, never dropped
  (PRD 16 §2).

Serialization uses aliases by default so a field named ``class`` round-trips as ``class``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, ValidationInfo, model_validator

_READING: ContextVar[bool] = ContextVar("agentgovern_reading", default=False)


@contextmanager
def _reading() -> Iterator[None]:
    token = _READING.set(True)
    try:
        yield
    finally:
        _READING.reset(token)


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow", populate_by_name=True)

    #: JSON Schema id of a top-level record; ``None`` for nested helper models.
    SCHEMA_ID: ClassVar[str | None] = None

    def __init__(self, /, **data: Any) -> None:  # noqa: ANN401
        # pydantic calls __init__ for reads too (custom init), so reads flag themselves below.
        context = {"strict_fields": not _READING.get()}
        self.__pydantic_validator__.validate_python(data, self_instance=self, context=context)

    @model_validator(mode="before")
    @classmethod
    def _reject_unknown_when_strict(cls, data: Any, info: ValidationInfo) -> Any:  # noqa: ANN401
        if info.context and info.context.get("strict_fields") and isinstance(data, dict):
            known = set(cls.model_fields) | {f.alias for f in cls.model_fields.values() if f.alias}
            extra = sorted(set(data) - known)
            if extra:
                raise ValueError(f"unknown field(s): {', '.join(map(str, extra))}")
        return data

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        with _reading():
            return super().model_validate(obj, **kwargs)

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Any:  # noqa: ANN401
        with _reading():
            return super().model_validate_json(json_data, **kwargs)

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:  # noqa: ANN401
        kwargs.setdefault("by_alias", True)
        return super().model_dump(**kwargs)

    def model_dump_json(self, **kwargs: Any) -> str:  # noqa: ANN401
        kwargs.setdefault("by_alias", True)
        return super().model_dump_json(**kwargs)
