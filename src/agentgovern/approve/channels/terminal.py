"""The terminal channel, ``pending`` and the keyboard flow (6.17; design/approve.md §14.3, §13, AP-40).

The one channel that answers in 0.1.0. A request reaches a terminal by **pull** (Q9 (a)): the approver runs
``agentgovern pending`` and nothing is ever written to a tty. The terminal client asks the daemon to
``open`` a request (Q10 (a)); the daemon issues a claim for ``channel = terminal`` over the socket and the
client keeps the secret in memory (:class:`Opened` hides it from ``repr``). The secret is never printed,
never put in the
environment and never on a command line, and it goes back to the daemon only inside the ``answer`` frame.

Three parts:

* :class:`TerminalChannel`: the server side of the contract (§14.1). It authenticates before parsing: the peer
  uid is the daemon's own, and the client attests a TTY it owns. The TTY is *attested*, not verified (§14.2).
* :func:`summarize`, :func:`format_list`, :class:`AskClient`: the list row, how it prints, and the socket
  client of the ``ask`` phase (§14.4).
* :func:`review` and :func:`run_pending`: the keys. ``a`` approve, ``d`` deny, ``?`` detail, ``q`` leave the
  request pending. Nothing else answers, and there is no "approve all" and no multi-select (6.17). A class
  that needs it asks for the typed confirmation before ``a`` counts, and for a reason before ``d`` (§13).
  Every answer goes to the daemon as the structured answer of §12.3, never as text.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from pydantic import ValidationError

from agentgovern.approve.card import (
    ASSURANCE_VALUE,
    FINGERPRINT_HEX,
    KEY_LEGEND,
    TextOptions,
    format_text,
    render,
)
from agentgovern.approve.channels.base import ASSURANCE_BY_CHANNEL, Authenticated, Delivery, PeerInfo
from agentgovern.approve.contract import ApprovalRecord, Resolution, State
from agentgovern.approve.guard import (
    check_confirmation,
    check_deny_reason,
    confirmation_phrase,
    needs_deny_reason,
    needs_typed_confirmation,
    require_structured_answer,
)
from agentgovern.approve.untrusted import escape_untrusted
from agentgovern.clock import SystemClock
from agentgovern.errors import REASON_CODES, AgentgovernError
from agentgovern.service.socket import PROTOCOL_VERSION, ServiceError, request, socket_path

if TYPE_CHECKING:
    from typing import TextIO

    from agentgovern.approve.card import Card
    from agentgovern.approve.store import Claim

__all__ = [
    "KEY_PROMPT",
    "LIST_PROMPT",
    "PENDING_SCHEMA",
    "TERMINAL",
    "TOOL_CAP",
    "AskClient",
    "Opened",
    "ReviewResult",
    "Terminal",
    "TerminalChannel",
    "TtyTerminal",
    "View",
    "attest_tty",
    "detail_text",
    "format_duration",
    "format_list",
    "principal_name",
    "review",
    "run_pending",
    "summarize",
]

TERMINAL: Final = "terminal"
#: The schema name of the JSON the non-interactive ``pending``, ``approve`` and ``deny`` print.
PENDING_SCHEMA: Final = "approval-pending/1.0"
#: The prompt of the list and the prompt of the card. Fixed chrome.
LIST_PROMPT: Final = "number to open, r to refresh, q to quit > "
KEY_PROMPT: Final = "key > "
#: The list row shows the tool name capped to this many characters of the original (it is request text).
TOOL_CAP: Final = 60
_TOOL_LABEL: Final = "tool (untrusted):"
_SAFE: Final = re.compile(r"[A-Za-z0-9_.:+/\-]{1,128}")
_MAX_LINE: Final = 4096
#: How long to wait for the rest of an escape sequence before the first byte is judged alone.
_ESCAPE_WAIT: Final = 0.02
#: An answer waits no longer than the daemon takes to commit it.
_ANSWER_TIMEOUT: Final = 15.0


# ---------------------------------------------------------------------------- the channel (§14.1, §14.2)


def principal_name(uid: int) -> str:
    """The OS user name of ``uid``, the principal of a terminal answer (§14.2); ``uid:<n>`` if it has none."""
    try:
        import pwd  # noqa: PLC0415 - POSIX only

        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError, OverflowError):
        return f"uid:{uid}"


@dataclass
class TerminalChannel:
    """The terminal as a channel. It can answer; its principal is the OS user of the peer.

    ``authenticate`` runs before anything is parsed. It needs the peer uid to be the daemon's own (the
    transport already refused any other, so this is a second check) and a TTY the client attests it owns. The
    daemon records the TTY and cannot verify it, which is why the assurance line states the limit (§14.2).
    """

    name: str = TERMINAL
    can_answer: bool = True
    assurance: str = ASSURANCE_VALUE
    daemon_uid: int = field(default_factory=os.getuid)
    names: Callable[[int], str] = principal_name

    async def deliver(self, card: Card, claim: Claim | None) -> Delivery:
        """Pull, not push (Q9 (a)): the request is listed by ``pending``; nothing is written to a tty."""
        return Delivery(self.name, True, True, "listed for `agentgovern pending`; nothing is pushed")

    def authenticate(self, raw: bytes, peer: PeerInfo) -> Authenticated | None:
        if peer.uid != self.daemon_uid:
            return None
        tty = peer.tty
        if tty is None or not tty.owned or not tty.path:
            return None
        row = ASSURANCE_BY_CHANNEL[TERMINAL]
        return Authenticated(self.names(peer.uid), self.name, self.assurance, row.tier, tty.path)


def attest_tty(stdin: TextIO, stdout: TextIO) -> dict[str, Any]:
    """What the client says about its own TTY: ``{path, owned}`` after ``isatty`` on both ends (§14.2)."""
    none: dict[str, Any] = {"path": "", "owned": False}
    try:
        fd_in, fd_out = stdin.fileno(), stdout.fileno()
        if not (os.isatty(fd_in) and os.isatty(fd_out)):
            return none
        return {"path": os.ttyname(fd_in), "owned": os.fstat(fd_in).st_uid == os.getuid()}
    except (OSError, ValueError, AttributeError):
        return none


# ---------------------------------------------------------------------------- the list row


def format_duration(seconds: int) -> str:
    """``1h 05m``, ``3m 02s`` or ``45s``."""
    seconds = max(0, seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def _typed(text: str, cap: int = 64) -> str:
    """A value from a typed field stays chrome; anything that is not of that shape is escaped as text."""
    return text if _SAFE.fullmatch(text) else escape_untrusted(text, cap=cap)


def summarize(record: ApprovalRecord, now: datetime, *, exact_time_left: bool = False) -> dict[str, Any]:
    """One row of ``pending``: the typed facts, and the tool name as escaped, capped request text.

    The row is built from typed fields only; the one request string (the tool name) is under the key
    ``tool_untrusted``, already escaped (§11.4), so a client may print it inside quotes under a label.
    ``exact_time_left`` is True when the request is at its last ladder tier (AP-42): the row then prints the
    time left in whole seconds.
    """
    created = datetime.fromisoformat(record.created_at)
    expires = datetime.fromisoformat(record.expires_at)
    pending = record.state is State.PENDING
    return {
        "request_id": record.request_id,
        "class": _typed(record.class_),
        "state": record.state.value,
        "tier": record.tier,
        "created_at": record.created_at,
        "expires_at": record.expires_at,
        "age_s": max(0, int((now - created).total_seconds())),
        "time_left_s": max(0, int((expires - now).total_seconds())) if pending else 0,
        "exact_time_left": exact_time_left,
        "action": _typed(f"{record.action.domain}.{record.action.verb}"),
        "tool_untrusted": escape_untrusted(record.tool, cap=TOOL_CAP),
        "identity_suffix": record.action_identity[-FINGERPRINT_HEX:],
    }


def format_list(rows: Sequence[Mapping[str, Any]], *, plain: bool = False) -> str:
    """The list of ``pending`` as text: one row per request, or one fact per line with ``plain``.

    A row holds the request id, class, age, time left, the one-line action summary and the identity suffix
    (6.17). The tool name is request text, so it is quoted under a fixed label. Rows are numbered from 1; the
    number only selects a row to open. There is no key that answers a row or several rows.
    """
    out: list[str] = []
    if not plain:
        out.append(f"{len(rows)} pending approval request(s). Open one to see its card and answer it.")
    for number, row in enumerate(rows, start=1):
        age, left = format_duration(int(row["age_s"])), format_duration(int(row["time_left_s"]))
        if row.get("exact_time_left") is True:  # the last ladder tier sees the exact time left (AP-42)
            left = f"{max(0, int(row['time_left_s']))} s"
        if plain:
            out += [
                f"request.{number}.id: {row['request_id']}",
                f"request.{number}.class: {row['class']}",
                f"request.{number}.age: {age}",
                f"request.{number}.time left: {left}",
                f"request.{number}.action: {row['action']}",
                f'request.{number}.{_TOOL_LABEL} "{row["tool_untrusted"]}"',
                f"request.{number}.action identity: ...{row['identity_suffix']}",
            ]
        else:
            out.append(
                f"{number:>3}  {row['request_id']}  {row['class']}  age {age}  left {left}  "
                f'{row["action"]}  {_TOOL_LABEL} "{row["tool_untrusted"]}"  id ...{row["identity_suffix"]}'
            )
    return "\n".join(out) + "\n"


def detail_text(record: ApprovalRecord, opts: TextOptions, card: Card) -> str:
    """The ``?`` view: facts the card abbreviates, then the card as one fact per line (§14.3).

    It adds the full request id and action identity (the card shows the last 8 hex characters), the instants,
    the ladder tier, the quorum, the answers so far and the trust of each field. The untrusted values appear
    in full within their caps, escaped and quoted. It holds no claim and nothing of one.
    """
    quorum = f"{record.quorum.required} of {record.quorum.of}" if record.quorum else "any one approver"
    trust = ", ".join(f"{name}={value.value}" for name, value in sorted(record.trust.items())) or "none"
    lines = [
        "detail",
        f"  request id: {record.request_id}",
        f"  action identity (full): {record.action_identity}",
        f"  created: {record.created_at}",
        f"  expires: {record.expires_at}",
        f"  ladder tier: {record.tier}",
        f"  quorum: {quorum}",
        f"  answers so far: {len(record.answers)}",
        f"  trust of each field: {trust}",
        "  keys: a approve (some classes first ask you to type the action), d deny, q leave pending",
        "",
    ]
    return "\n".join(lines) + "\n" + format_text(card, replace(opts, plain=True, color=False))


# ---------------------------------------------------------------------------- the socket client (§14.4)


@dataclass(frozen=True)
class View:
    """What ``get`` and ``wait`` return: the record (``None`` when the daemon has none), its resolution and
    the daemon's now."""

    record: ApprovalRecord | None
    resolution: Resolution
    now: datetime


@dataclass(frozen=True)
class Opened:
    """A request opened for answering. ``claim`` is the secret in its wire form (``<claim_id>.<32 hex>``).

    It lives in memory only (Q10 (a)): it has no ``repr``, it is never printed, and the only place it goes is
    the ``answer`` frame.
    """

    record: ApprovalRecord
    claim: str = field(repr=False)
    now: datetime
    assurance: str
    #: The request is at its last ladder tier, so the card shows the exact seconds left (AP-42).
    exact_time_left: bool = False


Send = Callable[[Path, dict[str, Any], float], dict[str, Any]]


def _unreachable(why: str) -> AgentgovernError:
    return AgentgovernError(
        "daemon_unreachable",
        what=f"No daemon answered the approval socket ({why})",
        now="Nothing was decided and every request is unchanged",
        next_step="Start the daemon, then run the command again",
    )


def _refused(reply: Mapping[str, Any]) -> AgentgovernError:
    error = reply.get("error")
    error = error if isinstance(error, Mapping) else {}
    code, message = error.get("reason"), error.get("message")
    known = REASON_CODES.get(code) if isinstance(code, str) else None
    reason = code if isinstance(code, str) and known is not None and known.exit is not None else None
    said = message if isinstance(message, str) and message.strip() else "no reason given"
    return AgentgovernError(
        reason or "approval_store_unavailable",
        what=f"The daemon refused the request: {said}",
        now="Nothing was decided unless the message says otherwise",
        next_step="Run `agentgovern pending` to see what is still waiting for you",
    )


class AskClient:
    """The client of the ``ask`` phase (§14.4): one method per op, each one frame."""

    def __init__(self, path: Path | None = None, *, send: Send = request, timeout: float = 5.0) -> None:
        self._path = path
        self._send = send
        self._timeout = timeout

    def call(self, op: str, *, timeout: float | None = None, **fields: Any) -> dict[str, Any]:  # noqa: ANN401
        try:
            path = self._path or socket_path("daemon")
        except ServiceError as exc:
            raise _unreachable(str(exc)) from exc
        frame = {
            "v": PROTOCOL_VERSION,
            "id": secrets.token_hex(10),
            "phase": "ask",
            "payload": {"op": op, **fields},
        }
        try:
            reply = self._send(path, frame, self._timeout if timeout is None else timeout)
        except (OSError, ServiceError, ValueError) as exc:
            raise _unreachable(type(exc).__name__) from exc
        payload = reply.get("payload")
        if reply.get("ok") is True and isinstance(payload, dict):
            return payload
        raise _refused(reply)

    # -- reads ----------------------------------------------------------------------------------

    def pending(self) -> list[dict[str, Any]]:
        rows = self.call("pending").get("requests")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise _refused({"error": {"message": "the pending list is not a list"}})
        return rows

    def get(self, request_id: str) -> View:
        return self._view(self.call("get", request_id=request_id))

    def wait(self, request_id: str, timeout_s: float = 25.0) -> View:
        payload = self.call("wait", timeout=timeout_s + 5.0, request_id=request_id, timeout_s=timeout_s)
        return self._view(payload)

    # -- writes ---------------------------------------------------------------------------------

    def create(self, request_body: Mapping[str, Any]) -> dict[str, Any]:
        return self.call("create", request=dict(request_body))

    def cancel(self, request_id: str, run_id: str) -> dict[str, Any]:
        return self.call("cancel", request_id=request_id, run_id=run_id)

    def open(self, request_id: str) -> Opened:
        """Ask for the card and a terminal claim (Q10 (a)). The secret comes back here and stays here."""
        payload = self.call("open", request_id=request_id)
        claim = payload.get("claim")
        if not isinstance(claim, str) or not claim:
            raise _refused({"error": {"message": "the daemon did not issue a claim"}})
        return Opened(
            self._record(payload),
            claim,
            self._now(payload),
            str(payload.get("assurance", ASSURANCE_VALUE)),
            payload.get("exact_time_left") is True,
        )

    def answer(self, answer: Mapping[str, Any], tty: Mapping[str, Any]) -> Resolution:
        payload = self.call("answer", timeout=_ANSWER_TIMEOUT, answer=dict(answer), tty=dict(tty))
        try:
            resolution: Resolution = Resolution.model_validate(payload.get("resolution"))
        except ValidationError as exc:
            raise _refused({"error": {"message": "the resolution is not valid"}}) from exc
        return resolution

    # -- decoding -------------------------------------------------------------------------------

    @staticmethod
    def _record(payload: Mapping[str, Any]) -> ApprovalRecord:
        try:
            record: ApprovalRecord = ApprovalRecord.model_validate(payload.get("record"))
        except ValidationError as exc:
            raise _refused({"error": {"message": "the record is not valid"}}) from exc
        return record

    @staticmethod
    def _now(payload: Mapping[str, Any]) -> datetime:
        try:
            moment = datetime.fromisoformat(str(payload.get("now")))
        except ValueError:
            return SystemClock().now()  # the daemon sent no instant: read it the one sanctioned way
        return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)

    def _view(self, payload: Mapping[str, Any]) -> View:
        try:
            resolution = Resolution.model_validate(payload.get("resolution"))
        except ValidationError as exc:
            raise _refused({"error": {"message": "the resolution is not valid"}}) from exc
        record = self._record(payload) if payload.get("found") is True else None
        return View(record, resolution, self._now(payload))


# ---------------------------------------------------------------------------- the terminal I/O


class Terminal(Protocol):
    """What the flow needs from a terminal: text out, one key in, one line in."""

    def write(self, text: str) -> None: ...

    def read_key(self, prompt: str) -> str:
        """Show ``prompt`` and read one key. ``""`` at end of input; a key that is not printable ASCII is
        returned as ``"\\x00"`` so it matches no key."""
        ...

    def read_line(self, prompt: str) -> str | None:
        """Show ``prompt`` and read one line (echoed). ``None`` at end of input."""
        ...


class TtyTerminal:
    """The real terminal on a file descriptor: cbreak for one key, cooked for a line.

    It reads the descriptor itself (never a buffered stream), so no input is read ahead of the key being
    asked for. An escape sequence (an arrow key, ``Alt-a``) is read whole and returned as ``"\\x1b"``, so no
    part of one can be taken for ``a``.
    """

    def __init__(self, stdin: TextIO, stdout: TextIO) -> None:
        self._fd = stdin.fileno()
        self._out = stdout

    def write(self, text: str) -> None:
        self._out.write(text)
        self._out.flush()

    def read_key(self, prompt: str) -> str:
        import select  # noqa: PLC0415
        import termios  # noqa: PLC0415 - POSIX only
        import tty  # noqa: PLC0415

        saved = termios.tcgetattr(self._fd)
        try:
            tty.setcbreak(self._fd)  # before the prompt shows: the flush it does cannot eat the answer
            self.write(prompt)
            data = os.read(self._fd, 1)
            if data == b"\x1b":
                for _ in range(8):
                    if not select.select([self._fd], [], [], _ESCAPE_WAIT)[0]:
                        break
                    os.read(self._fd, 64)
        finally:
            termios.tcsetattr(self._fd, termios.TCSADRAIN, saved)
        if not data:
            return ""
        if data == b"\x1b" or not 0x20 <= data[0] < 0x7F:
            self.write("\n")
            return "\x00"
        key = data.decode("ascii")
        self.write(f"{key}\n")
        return key

    def read_line(self, prompt: str) -> str | None:
        self.write(prompt)
        buf = bytearray()
        while len(buf) < _MAX_LINE:
            byte = os.read(self._fd, 1)
            if not byte:
                if not buf:
                    return None
                break
            if byte == b"\n":
                break
            buf += byte
        return bytes(buf).rstrip(b"\r").decode("utf-8", "replace")


# ---------------------------------------------------------------------------- the keys


@dataclass(frozen=True)
class ReviewResult:
    """How a review ended. ``answered`` carries the resolution, ``refused`` the error, ``left`` neither."""

    outcome: Literal["answered", "left", "refused"]
    resolution: Resolution | None = None
    error: AgentgovernError | None = None


def _say(term: Terminal, err: AgentgovernError) -> None:
    term.write(f"{err.message}\n")


def review(  # noqa: PLR0913 - the client, the terminal, the options and the streams of one review
    client: AskClient,
    term: Terminal,
    opts: TextOptions,
    request_id: str,
    *,
    stdin: TextIO,
    stdout: TextIO,
    reason: str | None = None,
) -> ReviewResult:
    """Open one request, show its card and read keys until it is answered or left (§14.3).

    ``a`` approves (after the typed phrase, where the class needs it), ``d`` denies (with a reason, where the
    class needs one; ``reason`` is a reason already given on the command line), ``?`` shows the detail and
    ``q`` leaves the request pending. Any other key does nothing. A wrong phrase or a missing reason is
    refused here and again by the daemon, and the request stays as it was.
    """
    opened = client.open(request_id)  # AgentgovernError: unknown, resolved, no channel
    record = opened.record
    typed = needs_typed_confirmation(record)
    card = render(
        record,
        now=opened.now,
        can_answer=True,
        typed_confirmation=typed,
        exact_time_left=opened.exact_time_left,
    )
    term.write(format_text(card, opts))
    while True:
        key = term.read_key(KEY_PROMPT)
        if key in ("q", ""):
            term.write("left pending; nothing was decided\n")
            return ReviewResult("left")
        if key == "?":
            term.write(detail_text(record, opts, card))
            continue
        if key not in ("a", "d"):
            term.write(f"no such key; the keys are: {KEY_LEGEND}\n")
            continue
        value = "approve" if key == "a" else "deny"
        confirmation: str | None = None
        text = reason if value == "deny" else None
        try:
            if value == "approve" and typed:
                confirmation = term.read_line(f'type "{confirmation_phrase(record)}" to approve > ')
                if confirmation is None:
                    return ReviewResult("left")
                check_confirmation(record, confirmation)
            if value == "deny":
                if text is None and needs_deny_reason(record):
                    text = term.read_line("reason (required) > ")
                    if text is None:
                        return ReviewResult("left")
                check_deny_reason(record, text)
            answer = require_structured_answer(
                {
                    "request_id": record.request_id,
                    "claim": opened.claim,
                    "action_identity": record.action_identity,
                    "value": value,
                    **({"reason": text} if text else {}),
                    **({"confirmation": confirmation} if confirmation is not None else {}),
                }
            )
            resolution = client.answer(answer, attest_tty(stdin, stdout))
        except AgentgovernError as err:
            if err.reason != "confirmation_required":
                return ReviewResult("refused", error=err)  # the caller says why, once
            _say(term, err)  # the request is unchanged; try again or leave
            continue
        who = f" by {resolution.answered_by}" if resolution.answered_by else ""
        term.write(f"{resolution.status}{who}: {resolution.explanation}\n")
        return ReviewResult("answered", resolution)


def run_pending(
    client: AskClient, term: Terminal, opts: TextOptions, *, stdin: TextIO, stdout: TextIO
) -> int:
    """``agentgovern pending`` on a terminal: list, open a row by its number, answer or leave, list again.

    Ends when nothing is pending or on ``q``. A request that cannot be opened (it was resolved since the list
    was drawn) is told and the list is drawn again.
    """
    while True:
        rows = client.pending()
        if not rows:
            term.write("nothing is pending\n")
            return 0
        term.write(format_list(rows, plain=opts.plain))
        line = term.read_line(LIST_PROMPT)
        if line is None or line.strip() == "q":
            return 0
        choice = line.strip()
        if choice in ("", "r"):
            continue
        if not choice.isascii() or not choice.isdigit() or not 1 <= int(choice) <= len(rows):
            term.write(f"there is no row {escape_untrusted(choice, cap=16)}; use a number from the list\n")
            continue
        try:
            result = review(
                client, term, opts, str(rows[int(choice) - 1]["request_id"]), stdin=stdin, stdout=stdout
            )
        except AgentgovernError as err:
            _say(term, err)
            continue
        if result.error is not None:
            _say(term, result.error)
