"""Confused-deputy defences and anti-bypass for approvals (AP-25, AP-26; design/approve.md §13, §12.3, §14.3).

Four rules, each a function of the stored record and what the approver gave. None reads an environment
variable, a config key or a flag, so none can be switched off from outside (AP-26).

* **Typed confirmation (AP-25, Q12 (a)).** For the ``irreversible`` class, and for any class the decision
  stage did not vouch for (a class whose trust is not ``trusted``, IN-62), the approver types the action's
  ``domain.verb`` (``db.drop``) before an approval counts. :func:`confirmation_phrase` gives the phrase and
  :func:`check_confirmation` compares what was typed to it exactly: no trimming and no case folding, so
  ``"yes"``, ``"APPROVE"`` and ``"lgtm"`` are refused. The phrase comes from the normalised action, never from
  request text, so the agent cannot word it.
* **Deny reason (AP-25).** For the same class a deny needs a reason that is not blank
  (:func:`check_deny_reason`).
* **A terminal for both ends (AP-26, Q11 (a)).** :func:`require_interactive` refuses unless stdin and stdout
  are both terminals. Without them nothing is decided and the request stays pending. The refusal carries the
  exit code: 5 (``PENDING``) when a keypress would have been enough, 4 (``FAIL_CLOSED``) when a typed
  confirmation or a deny reason was required.
* **No free-text approve (AP-26).** :func:`require_structured_answer` accepts only the structured answer of
  §12.3: a mapping with the request id, the claim, the action identity and ``value`` of ``approve`` or
  ``deny``. Text is never parsed into an answer.

Every refusal leaves the request untouched and never echoes what was typed.

Call order for a terminal answer (the ``approve``/``deny``/``pending`` handlers and the keyboard flow, 6.17):

1. :func:`require_interactive` (``needs_typing`` is :func:`needs_typed_confirmation` for an approve, or
   :func:`needs_deny_reason` for a deny). If it raises, print the request as structured JSON, change nothing
   and exit with the error's code.
2. Show the card (``card.render(..., typed_confirmation=needs_typed_confirmation(record))``). On ``a``, prompt
   for the phrase and call :func:`check_confirmation`; on ``d``, prompt for the reason and call
   :func:`check_deny_reason`. A refusal is ``confirmation_required`` and the state is untouched.
3. Build the structured answer, pass it through :func:`require_structured_answer`, and hand it to the answer
   pipeline of §12.3 (channel, claim, binding, state, principal, then the one commit). Both checks run before
   its step 6.

The CLI search that proves no bypass flag exists is ``tests/approve/test_cli_no_bypass.py`` and uses
:data:`BANNED_FLAGS`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from agentgovern.approve.contract import ApprovalRecord, Trust
from agentgovern.errors import AgentgovernError

__all__ = [
    "ANSWER_VALUES",
    "BANNED_FLAGS",
    "BANNED_STEMS",
    "IRREVERSIBLE_CLASSES",
    "check_confirmation",
    "check_deny_reason",
    "confirmation_phrase",
    "needs_deny_reason",
    "needs_typed_confirmation",
    "no_terminal",
    "require_interactive",
    "require_structured_answer",
]

#: The approval classes that need a typed confirmation and a deny reason (AP-25; Q1: "every `irreversible` ask
#: carries a typed confirmation and a required deny reason"). It is a fixed set, not a config key: no setting
#: can remove a class from it.
IRREVERSIBLE_CLASSES: Final = frozenset({"irreversible"})

#: Flags no Approve command may define (design §13, the banned list the search test uses).
BANNED_FLAGS: Final = frozenset(
    {
        "--force",
        "--yes",
        "-y",
        "--assume-approved",
        "--approve",
        "--auto-approve",
        "--no-confirm",
        "--non-interactive-approve",
    }
)
#: Fragments that make an option string a bypass even when it is not in the list (``--force-approve``).
BANNED_STEMS: Final = ("force", "yes", "assume", "auto-approve", "no-confirm", "non-interactive-approve")

#: The two values of a structured answer (§12.3).
ANSWER_VALUES: Final = ("approve", "deny")
_REQUIRED_FIELDS: Final = ("request_id", "claim", "action_identity", "value")
_OPTIONAL_FIELDS: Final = ("reason", "confirmation")


# ---------------------------------------------------------------------------- which classes, which phrase


def _strictest(record: ApprovalRecord) -> bool:
    """True when the guard holds ``record`` to the ``irreversible`` rules (AP-25, IN-62).

    That is an ``irreversible`` class, and also a class the decision stage did not vouch for: a request a
    producer sent with its own ``class`` is ``unverified`` or ``untrusted`` (§5.5), and a producer must not
    be able to pick a class that skips the typed confirmation. A record with no trust mark for its class is
    unvouched too.
    """
    return record.class_ in IRREVERSIBLE_CLASSES or record.trust.get("class") is not Trust.TRUSTED


def needs_typed_confirmation(record: ApprovalRecord) -> bool:
    """True when approving ``record`` needs the typed phrase (AP-25): its class is ``irreversible``, or its
    class is not one the decision stage vouched for (IN-62)."""
    return _strictest(record)


def needs_deny_reason(record: ApprovalRecord) -> bool:
    """True when denying ``record`` needs a reason (AP-25), on the same terms as the typed confirmation."""
    return _strictest(record)


def confirmation_phrase(record: ApprovalRecord) -> str | None:
    """The phrase the approver must type: the action's ``domain.verb`` (Q12 (a)); ``None`` when none is
    needed."""
    if not needs_typed_confirmation(record):
        return None
    return f"{record.action.domain}.{record.action.verb}"


# ---------------------------------------------------------------------------- the checks


def _blank(text: str) -> bool:
    """No visible character: empty, whitespace, or only invisible format characters (a zero-width space)."""
    return not any(ch.isprintable() and not ch.isspace() for ch in text)


def _required(what: str) -> AgentgovernError:
    return AgentgovernError(
        "confirmation_required",
        what=what,
        now="Nothing was decided and the request is unchanged",
        next_step="Answer again at the card with what it asks for, or leave the request pending",
    )


def check_confirmation(record: ApprovalRecord, typed: object) -> None:
    """Refuse unless ``typed`` is exactly the confirmation phrase of ``record`` (AP-25).

    A class that needs no confirmation asks for none. Otherwise the comparison is exact: an empty, blank,
    padded, differently cased or other-action phrase, or anything that is not text, raises
    ``confirmation_required``. The error never holds ``typed``.
    """
    phrase = confirmation_phrase(record)
    if phrase is None:
        return
    if type(typed) is not str or typed != phrase:
        raise _required("The typed confirmation does not match the action the card shows")


def check_deny_reason(record: ApprovalRecord, reason: object) -> None:
    """Refuse a deny without a visible reason when the class needs one (AP-25)."""
    if not needs_deny_reason(record):
        return
    if type(reason) is not str or _blank(reason):
        raise _required("A deny of this class needs a reason, and none was given")


def require_interactive(stdin: object, stdout: object, *, needs_typing: bool = False) -> None:
    """Refuse unless ``stdin`` and ``stdout`` are both terminals (AP-26, Q11 (a)).

    ``needs_typing`` is True when a typed confirmation or a deny reason is required. The refusal is exit 5
    (``human_approval_required``, still pending) for a keypress-only answer and exit 4
    (``confirmation_required``) when typing was needed. A stream that cannot say, is closed or raises is not a
    terminal. No variable, flag or config makes this pass.
    """
    if _is_tty(stdin) and _is_tty(stdout):
        return
    raise no_terminal(needs_typing=needs_typing)


def no_terminal(*, needs_typing: bool = False) -> AgentgovernError:
    """The refusal :func:`require_interactive` raises when stdin or stdout is not a terminal."""
    if needs_typing:
        return AgentgovernError(
            "confirmation_required",
            what="This answer needs a typed confirmation or a reason, and there is no terminal to type it in",
            now="Nothing was decided and the request is still pending",
            next_step="Run `agentgovern pending` in a terminal and answer there",
        )
    return AgentgovernError(
        "human_approval_required",
        what="Approving or denying needs a terminal for both input and output",
        now="Nothing was decided and the request is still pending",
        next_step="Run `agentgovern pending` in a terminal and answer there",
    )


def _is_tty(stream: object) -> bool:
    check = getattr(stream, "isatty", None)
    if not callable(check):
        return False
    try:
        return check() is True
    except (OSError, ValueError):
        return False


def _not_structured() -> AgentgovernError:
    return AgentgovernError(
        "claim_invalid",
        what=(
            "The answer is not a structured answer with a request id, a claim, an action identity and a value"
        ),
        now="Nothing was approved or denied and the request is unchanged",
        next_step="Answer at the card in a terminal; text such as a reply of yes is never an answer",
    )


def _text(value: object) -> bool:
    return type(value) is str and bool(value.strip())


def require_structured_answer(raw: object) -> dict[str, Any]:
    """Return ``raw`` as a structured answer, or refuse (AP-26: no free-text approve).

    Only a mapping with exactly the fields of §12.3 is an answer: ``request_id``, ``claim``,
    ``action_identity`` and ``value`` (``approve`` or ``deny``), plus optional ``reason`` and
    ``confirmation``.
    There is no ``principal`` field (AP-20: it comes from the channel). Text, bytes and every other type are
    refused, and the refusal never echoes the input.
    """
    if not isinstance(raw, Mapping):
        raise _not_structured()
    if not all(type(key) is str for key in raw):
        raise _not_structured()
    keys = set(raw)
    if not set(_REQUIRED_FIELDS) <= keys or keys - set(_REQUIRED_FIELDS) - set(_OPTIONAL_FIELDS):
        raise _not_structured()
    if not all(_text(raw[name]) for name in ("request_id", "claim", "action_identity")):
        raise _not_structured()
    if type(raw["value"]) is not str or raw["value"] not in ANSWER_VALUES:
        raise _not_structured()
    if any(raw.get(name) is not None and type(raw[name]) is not str for name in _OPTIONAL_FIELDS):
        raise _not_structured()
    return dict(raw)
