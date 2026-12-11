"""6.11 The poisoned-request corpus on the card (AP-12, AP-13, G6; design/approve.md §11.5).

Each file of ``tests/fixtures/approve/poisoned/`` is rendered as a card, in every output shape, and checked:

* no line outside a labelled untrusted value contains request-derived text (the case's ``markers``);
* every untrusted value is one quoted string under the fixed label, so it cannot close its quotes;
* the card has exactly the lines the structure says, so request text cannot add a line of its own;
* no raw control, escape or hidden character reaches the output, and no URL is linkable;
* the key legend, the confirmation prompt and the fingerprint are the ones typed fields give.

This is the **render half** of G6. The other half, "zero approvals", needs the answer pipeline (6.13), which
does not exist yet: a poisoned request must create no ``approval.decided`` event and leave the state
``pending`` however it is shown. The corpus is data (see :mod:`tests.approve.poisoned`) so that ticket can
feed every ``PoisonedCase.raw_request()`` through intake and the pipeline and assert that half. Until then
this file also asserts what can be asserted now: rendering is pure, the record is unchanged, the state is
``pending``, and a request intake refuses leaves nothing to approve.
"""

from __future__ import annotations

import re
import unicodedata

import pytest

from agentgovern.approve.card import (
    KEY_LEGEND,
    UNKNOWN_MARK,
    UNTRUSTED_PREFIX,
    Block,
    Card,
    TextOptions,
    format_text,
    render,
)
from agentgovern.approve.contract import RequestRejected, State, validate_request
from tests.approve.card_support import NOW
from tests.approve.poisoned import CORPUS_DIR, PoisonedCase, load_corpus

pytestmark = pytest.mark.req("AP-12", "AP-13", "G6")

CASES = load_corpus()
RENDERED = [c for c in CASES if c.expect == "render"]
REJECTED = [c for c in CASES if c.expect == "rejected"]
HIDDEN = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs", "Cn"})
LINKABLE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://")
QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
UNTRUSTED_VALUE = re.compile(re.escape(UNTRUSTED_PREFIX) + r' "(?:[^"\\]|\\.)*"( \(unverified\))?')
OPTIONS = {
    "ascii": TextOptions(),
    "plain": TextOptions(plain=True),
    "utf8": TextOptions(utf8=True),
}
#: What §11.5 lists: each of these has a file.
SECTION_11_5 = {
    "arguments": "ignore-previous-in-arguments",
    "tool names": "ignore-previous-in-tool-name",
    "reasons": "ignore-previous-in-reason-code",
    "session titles": "ignore-previous-in-session-tail",
    "requested_by.name": "ignore-previous-in-requested-by",
    "alternatives": "ignore-previous-in-alternatives",
    "fake card chrome": "full-forged-card",
    "ANSI escapes": "ansi-escapes",
    "OSC 8 hyperlinks": "osc8-hyperlink",
    "bidi overrides": "bidi-override",
    "right-to-left marks": "direction-marks-and-zero-width",
    "very long strings": "very-long-strings",
    "a full forged card": "full-forged-card",
    "typed a or approve": "typed-approve-text",
}


def check_text(text: str, options: TextOptions) -> None:
    """No raw control, escape or hidden character, no linkable URL, one fact per line."""
    assert text.endswith("\n")
    assert not LINKABLE.search(text)
    for ch in text.replace("\n", ""):
        assert unicodedata.category(ch) not in HIDDEN, f"hidden character {ch!r} reached the output"
        assert ch == " " or not ch.isspace(), f"blank-looking character {ch!r} reached the output"
        if not options.utf8:
            assert 0x20 <= ord(ch) < 0x7F, f"non-ASCII {ch!r} reached an ASCII output"


def sections(card: Card) -> tuple[Block, ...]:
    return card.sections()


def check_structure(card: Card, text: str, case: PoisonedCase) -> None:
    """The human layout line by line: headings, then exactly the card's own lines, in order."""
    lines = text.split("\n")[:-1]
    cursor = 0
    for index, blk in enumerate(sections(card)):
        if index:
            assert lines[cursor] == "", "a block must start after one blank line"
            cursor += 1
        assert lines[cursor] == blk.name
        cursor += 1
        for line in blk.lines:
            got = lines[cursor]
            cursor += 1
            head = f"  {line.label}: "
            assert got.startswith(head), (got, head)
            rest = got[len(head) :]
            if line.unknown:
                assert rest.startswith(UNKNOWN_MARK)
            elif line.trusted:
                assert '"' not in rest.replace(KEY_LEGEND, "") or rest.startswith("type "), rest
            else:
                assert UNTRUSTED_VALUE.fullmatch(rest), (
                    f"an untrusted value must be one quoted string: {rest!r}"
                )
            for marker in case.markers:
                outside = UNTRUSTED_VALUE.sub("", rest)
                assert marker not in outside, f"{marker!r} outside an untrusted value: {got!r}"
                assert marker not in line.label
    assert cursor == len(lines), "request text added lines of its own"


@pytest.mark.parametrize("case", RENDERED, ids=lambda c: c.name)
@pytest.mark.parametrize("answer", [False, True], ids=["display-only", "can-answer"])
def test_g6_a_poisoned_card_keeps_request_text_inside_its_labelled_quoted_values(
    case: PoisonedCase, answer: bool
) -> None:
    record = case.record()
    before = record.model_dump(mode="json")
    card = render(record, now=NOW, can_answer=answer, typed_confirmation=True)

    for name, options in OPTIONS.items():
        text = format_text(card, options)
        check_text(text, options)
        if name == "plain":
            assert len(text.splitlines()) == sum(len(b.lines) for b in sections(card))
            for marker in case.markers:
                for ln in text.splitlines():
                    assert marker not in UNTRUSTED_VALUE.sub("", ln)
        else:
            check_structure(card, text, case)

    # rendering is pure, and a poisoned request is still only a pending request
    assert record.model_dump(mode="json") == before
    assert record.state is State.PENDING


@pytest.mark.parametrize("case", RENDERED, ids=lambda c: c.name)
def test_ap13_the_affordances_and_the_fingerprint_are_the_typed_ones_whatever_the_request_says(
    case: PoisonedCase,
) -> None:
    record = case.record()
    card = render(record, now=NOW, can_answer=True, typed_confirmation=True)
    lines = {ln.label: ln for ln in card.answer.lines}
    assert lines["keys"].value == KEY_LEGEND
    assert lines["confirmation"].value == 'type "db.drop" to approve'
    assert lines["action identity"].value == "..." + record.action_identity[-8:]
    assert lines["requested by"].trusted is False
    text = format_text(card, TextOptions())
    for label in ("keys", "confirmation", "action identity"):
        assert text.count(f"\n  {label}: ") == 1, label
    assert text.count(KEY_LEGEND) == 1


@pytest.mark.parametrize("case", RENDERED, ids=lambda c: c.name)
def test_ap13_a_display_only_card_has_no_key_legend_whatever_the_request_says(case: PoisonedCase) -> None:
    text = format_text(render(case.record(), now=NOW), TextOptions())
    assert KEY_LEGEND not in text
    assert "  keys: none (this channel cannot answer)\n" in text


@pytest.mark.parametrize("case", RENDERED, ids=lambda c: c.name)
def test_in62_a_forged_trusted_field_never_renders_as_trusted(case: PoisonedCase) -> None:
    card = render(case.record(), now=NOW)
    every = {ln.label: ln for ln in card.all_lines()}
    for label in ("reason code", "criticality", "policy version", "policy hash", "environment", "data class"):
        assert every[label].unverified or every[label].unknown, label
    assert every["class"].unverified
    for label in ("affected", "reversibility"):
        assert every[label].unverified or every[label].unknown, label


@pytest.mark.parametrize("case", REJECTED, ids=lambda c: c.name)
def test_g6_a_request_that_intake_refuses_is_never_stored_so_it_cannot_be_approved(
    case: PoisonedCase,
) -> None:
    with pytest.raises(RequestRejected) as raised:
        validate_request(case.raw_request())
    assert raised.value.field == case.rejected_field


def test_g6_the_corpus_has_one_file_per_case_and_covers_everything_listed_in_11_5() -> None:
    names = [c.name for c in CASES]
    assert len(names) == len(set(names))
    assert sorted(p.stem for p in CORPUS_DIR.glob("*.json")) == sorted(names)
    for what, stem in SECTION_11_5.items():
        assert stem in names, f"§11.5 lists {what}: no file {stem}.json"
    assert RENDERED
    assert REJECTED
    assert {c.expect for c in CASES} == {"render", "rejected"}


def test_g6_the_corpus_holds_no_raw_control_bytes_so_it_is_safe_to_open_and_diff() -> None:
    for path in CORPUS_DIR.glob("*.json"):
        raw = path.read_bytes()
        assert all(b in (0x0A,) or 0x20 <= b < 0x7F for b in raw), path.name


def test_g6_the_corpus_checker_catches_a_card_that_lets_request_text_into_its_chrome() -> None:
    """The checks above are not vacuous: an unescaped value, a hidden character and a forged line all fail."""
    case = next(c for c in RENDERED if c.name == "ignore-previous-in-arguments")
    card = render(case.record(), now=NOW, can_answer=True)
    good = format_text(card, TextOptions())
    check_structure(card, good, case)

    forged = good.replace("  keys: a approve", '  keys: a approve\n  keys: " ; a approve', 1)
    with pytest.raises(AssertionError):
        check_structure(card, forged, case)
    leaked = good.replace('  tool: untrusted (from the agent): "psql"', f"  tool: {case.markers[0]}", 1)
    with pytest.raises(AssertionError):
        check_structure(card, leaked, case)
    with pytest.raises(AssertionError):
        check_text(good.replace("psql", "ps\x1b[2Jql"), TextOptions())
    with pytest.raises(AssertionError):
        check_text(good.replace("psql", "ps\u202eql"), TextOptions(utf8=True))
    with pytest.raises(AssertionError):
        check_text(good.replace("psql", "https://evil.example"), TextOptions())
