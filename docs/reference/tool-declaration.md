# Tool declarations

How a builder says what a tool is: its action class, data class, credential reference and human gate. Source: `src/agentgovern/tool.py`, and `builders.py` (`action_from_tool_call`) where a declaration becomes part of an Action. Design: [design/intake.md](../design/intake.md) §14. Requirements: BX-1, D-84.

A declaration is the builder's statement of risk. It decides which canonical action a tool call becomes, and it shows on every decision record.

## Declare one tool

```python
import agentgovern

@agentgovern.tool(action_class="irreversible", data_class="customer",
                  action="payment.refund", credential="ref:stripe", human_gate="required")
def refund(order_id: str, amount: str) -> str: ...
```

`tool(*, action_class, data_class=None, action=None, credential=None, human_gate=None)` works on a plain function and leaves the function unchanged. It stores the declaration on the function. Put it under the framework's own decorator, or pass the function on, so the framework tool wraps the declared function. A LangChain tool is resolved from the function it wraps (`func`, or `coroutine`).

Bad values raise `ValueError` when the decorator runs. The checks are:

- `action_class`, `data_class` and `human_gate` must be one of the values below;
- `credential` must be a non-empty string;
- `action` must be a canonical `domain.verb` from the vocabulary;

## Declare a list of tools

```python
tools = agentgovern.govern_tools(tools, overrides={"search_docs": {"action_class": "read"}})
```

`govern_tools(tools, *, overrides=None)` returns a new list of copies that carry their resolved declaration. It edits no source and none of the inputs. It works on LangChain tools by duck typing (`name`, `metadata`, `model_copy`) and does not import LangChain. A tool that is not a pydantic model is copied and given the declaration as an attribute. The copy keeps the name, schema and description. Governing a governed tool again keeps its declaration.

`overrides` maps a tool name to declaration fields (`action_class`, `data_class`, `human_gate`, `credential`, `action`), checked like the decorator's; an unknown field is a `ValueError`. A name that matches no tool is a `ValueError`, because a typo would silently leave the tool at its default. Functions are named by `__name__`.

`declaration_of(tool)` returns the resolved `ToolDeclaration` of a tool, governed or not. The LangGraph guard uses it, so a decorated function is read even if `govern_tools` was never called.

## Vocabulary

| Field | Values |
|---|---|
| `action_class` | `read`, `write`, `external_send`, `irreversible`, `money` |
| `data_class` | `public`, `internal`, `customer`, `secret` |
| `human_gate` | `required`, `default` |
| `credential` | a reference string, kept as given. It is not resolved before 0.1.1 |
| `action` | an optional canonical `domain.verb`, for example `payment.refund` |

The enums `ActionClass`, `DataClass` and `HumanGate` are in `agentgovern.tool` and are accepted wherever a string is.

## What a tool becomes

The Action's `domain.verb` is chosen in this order:

| Declaration | Action |
|---|---|
| none, and no MCP annotation | `unknown.unknown` |
| `action` given | that `domain.verb` |
| `action` absent | `tool.<action_class>` |

The `tool` domain is in the vocabulary, with one verb per action class: `tool.read` (low risk), `tool.write` (med), `tool.external_send` (high), `tool.irreversible` (critical), `tool.money` (critical).

An undeclared tool has `action_class: unknown` and `data_class: unknown`. Its Action is `unknown.unknown`, which is never allowed. This holds whatever the tool server says about itself.

The Action carries the declaration in two places: `resource.data_class` is the declared data class, and `resource.attributes.declaration` is:

```json
{"action_class": "irreversible", "human_gate": "required", "credential": "ref:stripe",
 "source": "builder", "digest": "<digest of the declared classes>"}
```

`source` is `builder`, `mcp_annotation` or `default`. When a declaration was refused (below), a `refused` list is added. Every decision record therefore shows the classes and where they came from.

## Human gate

`human_gate: required` marks a tool that must go to a human whatever the policy says. The declaration is recorded and cannot be lowered without a signed policy change. The policy engine's shipped human-gate set makes such a tool ask, and irreversible actions too ([design/decide.md](../design/decide.md) §11, `gate.declared` and `gate.irreversible`). Until approvals exist (0.1.0-M6), an action that would ask is denied with `human_approval_required`.

## MCP annotations

A tool that has MCP annotations, in an `annotations` attribute or in `metadata` (directly or under `metadata["annotations"]`), gets a default from the hints:

| Hint | Default `action_class` |
|---|---|
| `destructiveHint: true` | `irreversible` |
| `openWorldHint: true` | `external_send` |
| any other hint set, including `readOnlyHint` alone | `write` |

The hints are untrusted. They can raise a default but never put it below `write`: `readOnlyHint: true` does not make a tool `read`. The recognised keys are `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`. A tool with none of them is undeclared.

Only a declaration made by this module is trusted. It is held under a private marker object that cannot arrive over the wire, so a tool server cannot declare itself `read` through its metadata.

## Lowering

A builder declaration is applied on top of the tool's default (the annotation default, or the decorator's declaration when `govern_tools` overrides it). A declaration that lowers risk below that default is refused.

| Move | Counts as lowering |
|---|---|
| to a lower rank | yes |
| between the two rank-3 classes, `irreversible` to `money` or back | yes |
| `human_gate` from `required` to `default` | yes |
| `data_class` to a lower rank, `secret` to `public` | yes |
| to a higher rank, or the same class | no |
| anything, from an undeclared tool with no annotation | no |

Rank: `read` 0, `write` 1, `external_send` 2, `irreversible` 3, `money` 3. Data class rank: `public` 0, `internal` 1, `customer` 2, `secret` 3. `unknown` has no rank.

Signed policy changes are built in 0.1.0-M4. Until then **every lowering is refused** (D-84). A refused declaration:

- leaves the tool at its default;
- raises a `DeclarationRefused` warning (a `UserWarning`) naming the tool and the reason `declaration_unsigned`;
- is kept on the declaration as `refused: [{"reason": "declaration_unsigned", "requested": "<class>"}]`, with `requested_human_gate` when the gate was lowered, `requested_data_class` when the data class was lowered, and shows in the decision record.

Declaring a tool `read` when it has no default is not lowering, so it loads. A tool that carries `destructiveHint: true` and is declared `read` is refused and stays `irreversible`.

## Related

- [reason-codes.md](reason-codes.md#intake): `declaration_unsigned`, `unknown_action`.
- [LangGraph guide](../guides/langgraph.md): how a governed tool is called.
