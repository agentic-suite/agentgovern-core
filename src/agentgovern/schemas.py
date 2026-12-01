"""Generated JSON Schemas for the shared records (design/base.md §4). Committed under ``schemas/``."""

from __future__ import annotations

from pathlib import Path

from agentgovern._model import Model
from agentgovern.action import Action
from agentgovern.canonical import sorted_json
from agentgovern.context import RunContext
from agentgovern.decision import Decision
from agentgovern.registry import AgentEntry

_MODELS: tuple[type[Model], ...] = (RunContext, Action, Decision, AgentEntry)


def generated_schemas() -> dict[str, str]:
    """Map ``schemas/<id>.json`` to its exact file text."""
    out: dict[str, str] = {}
    for model in _MODELS:
        schema_id = model.SCHEMA_ID
        assert schema_id is not None  # noqa: S101 - every model listed has an id
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": schema_id,
            **model.model_json_schema(),
        }
        out[f"schemas/{schema_id}.json"] = sorted_json(schema, indent=2) + "\n"
    return out


def write_schemas(root: str | Path) -> None:
    for rel, text in generated_schemas().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
