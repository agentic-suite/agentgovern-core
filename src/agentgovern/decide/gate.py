"""The shipped human-gate set (design/decide.md §11; DE-14, D-31, D-84; Q6, Q7, Q8, Q27).

The gate is a Cedar policy set in ``data/policy/gate.cedar``, evaluated after the owner policy on every
request (phase B, §5.4). A gate ``permit`` that matches makes the call ``ask``; ``gate.self_protect`` is
the one ``forbid``. Owner rules cannot lower the gate, because ``ask`` beats ``allow`` (DE-2); they can
make it stricter, because ``deny`` beats ``ask``.

* ``gate.destructive_shell`` (irreversible_action): ``shell.exec_destructive``.
* ``gate.prod_infra`` (human_gate_required): cloud create, update, deploy, delete, scale and db
  schema_change, drop, truncate, in ``prod`` or ``unknown`` (Q9).
* ``gate.external_send`` (human_gate_required): ``email.send``, every ``notify.*``,
  ``tool.external_send``, and a declared ``external_send`` class on any pair (§14, D-31).
* ``gate.secrets_write`` (human_gate_required): ``secrets.write``, ``rotate``, ``delete``.
* ``gate.iam`` (human_gate_required): ``iam.grant``, ``iam.issue_token``.
* ``gate.money`` (human_gate_required): every payment write, ``tool.money``, a declared ``money`` class.
* ``gate.irreversible`` (irreversible_action): ``tool.irreversible``, a declared ``irreversible``
  class, and every pair whose effective risk is ``critical``.
* ``gate.declared`` (human_gate_required): a declaration with ``human_gate = "required"``.
* ``gate.self_protect`` (policy_match, the forbid): file-tool writes, appends, copies, moves, deletes
  and permission changes in the store or the policy root (every fs verb but read, list and stat).

Every money action asks, whatever the amount: no threshold is a policy input in 0.1.0 (Q6). Shell
writes into the store are not caught by ``gate.self_protect``: the shell target is the command word
(Q27). Lowering the gate (``[gate] waive`` in ``policy.toml``) needs a signed policy change (D-84), so
every waiver is refused until 0.1.0-M4: ``check`` exits 2 and every call is denied
``policy_unavailable`` (Q8; the manifest reader refuses it).

Each gate rule sets ``@criticality``, so the tie-break between two asks (§4.2) never depends on the
pair: ``critical`` for destructive shell, money and irreversible actions and for self-protection,
``high`` for the rest.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from importlib import resources

from agentgovern.decide.policy.annotations import RuleMeta, read_rule

#: Where the gate set is shipped, relative to the ``agentgovern`` package.
PATH = ("data", "policy", "gate.cedar")
#: How messages and ``check`` name the shipped file, so it is never taken for an owner file.
LABEL = "agentgovern:gate.cedar"


def gate_bytes() -> bytes:
    """The shipped gate set, as packaged."""
    return resources.files("agentgovern").joinpath(*PATH).read_bytes()


def gate_text() -> str:
    return gate_bytes().decode("utf-8")


@cache
def rules() -> Mapping[str, RuleMeta]:
    """The gate rules by ``@id``, read from the shipped file (parsing it loads the Cedar binding)."""
    from agentgovern.decide import cedar  # noqa: PLC0415 - lazy: only cedar.py imports cedarpy

    doc = cedar.parse_json(gate_text())
    found = (read_rule(policy, gate=True) for policy in doc.get("staticPolicies", {}).values())
    return {meta.id: meta for meta in sorted(found, key=lambda m: m.id)}
