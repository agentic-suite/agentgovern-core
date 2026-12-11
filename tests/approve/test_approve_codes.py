"""Approve reason codes added for M6 (design/approve.md §20.1, Q19) and the widened `late`."""

from __future__ import annotations

import pytest

from agentgovern.errors import REASON_CODES, ExitCode, Stage, reason_code_doc

pytestmark = pytest.mark.req("IN-64", "AP-6", "AP-21", "AP-23")

NEW = {
    "request_invalid": ExitCode.USAGE,
    "channel_not_configured": ExitCode.USAGE,
    "request_cancelled": ExitCode.DENIED,
    "crash_recovered": ExitCode.DENIED,
    "claim_invalid": ExitCode.DENIED,
    "claim_scope_mismatch": ExitCode.DENIED,
    "approval_store_unavailable": ExitCode.FAIL_CLOSED,
}


@pytest.mark.parametrize(("code", "exit_code"), sorted(NEW.items()))
def test_the_proposed_codes_are_registered_with_the_exit_class_of_section_20_1(
    code: str, exit_code: ExitCode
) -> None:
    info = REASON_CODES[code]
    assert info.stage is Stage.APPROVE
    assert info.exit is exit_code
    assert info.summary
    assert f'<a id="{code}"></a>' in reason_code_doc()


def test_confirmation_required_is_already_registered_once_with_fail_closed() -> None:
    """§20.1 lists it as new, but the CLI stage registered it first (FAIL_CLOSED, the class §20.1 gives)."""
    assert REASON_CODES["confirmation_required"].exit is ExitCode.FAIL_CLOSED
    assert reason_code_doc().count('<a id="confirmation_required"></a>') == 1


def test_late_covers_a_lost_race_as_well_as_expiry() -> None:
    """Q19: the description widens, the code does not change."""
    info = REASON_CODES["late"]
    assert info.exit is ExitCode.DENIED
    assert info.summary == "The answer arrived after the request was resolved or expired"
