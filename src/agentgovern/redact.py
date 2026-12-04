"""The one redactor (RE-40, PRD 06 §3, design/base.md §10).

Everything that writes, renders, logs, exports or emits passes through :data:`DEFAULT`.
Secrets and personal data become typed placeholders (``secret:aws-access-key[redacted]``,
``pii:email[redacted x2]``) and every redaction leaves a receipt that never holds the value.

Matching runs on the original text: every rule's matches are collected, overlaps are resolved
(secrets before personal data, then earliest start, longest, rule order), and only then is
the text rewritten, so one rule never re-reads another rule's placeholder. Existing
placeholders are protected, which makes redaction idempotent.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

T = TypeVar("T")

_PLACEHOLDER = re.compile(r"(?:secret|pii):[a-z0-9-]+\[redacted(?: x\d+)?\]")

#: Credential words. Matched at the END of a key, so ``dbPassword``, ``X-Api-Key`` and
#: ``client_secret`` count and ``max_tokens`` or ``tokenizer`` do not.
_CRED_WORDS = (
    r"(?:password|passwd|pwd|secret|secret[_-]?key|token|api[_-]?key|access[_-]?key|private[_-]?key)"
)
_KEY_WORDS = rf"(?:{_CRED_WORDS}|authorization|cookie|credentials?)"

#: Mapping keys whose values are masked whole, whatever they contain.
_SECRET_KEY = re.compile(rf"(?i){_KEY_WORDS}$")


@dataclass(frozen=True)
class Rule:
    """One redaction rule. If ``pattern`` has a group, only group 1 is replaced."""

    id: str
    cls: str
    pattern: str
    kind: str = "secret"
    validator: Callable[[str], bool] | None = None
    regex: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.kind not in ("secret", "pii"):
            raise ValueError(f"rule {self.id}: kind must be 'secret' or 'pii', not {self.kind!r}")
        object.__setattr__(self, "regex", re.compile(self.pattern))


@dataclass(frozen=True)
class Receipt:
    """What was redacted where. Never the value, never a hash of it."""

    field_path: str
    cls: str
    count: int
    rule_id: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "field_path": self.field_path,
            "class": self.cls,
            "count": self.count,
            "rule_id": self.rule_id,
        }


@dataclass(frozen=True)
class Redacted(Generic[T]):
    value: T
    receipts: tuple[Receipt, ...]


def _luhn(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    total = 0
    for i, digit in enumerate(reversed(digits)):
        doubled = digit * 2 if i % 2 else digit
        total += doubled - 9 if doubled > 9 else doubled
    return total % 10 == 0


def _iban(text: str) -> bool:
    s = text.replace(" ", "")
    moved = s[4:] + s[:4]
    number = "".join(str(int(c, 36)) for c in moved)
    return int(number) % 97 == 1


def _phone(text: str) -> bool:
    return 10 <= sum(c.isdigit() for c in text) <= 15


_B64 = r"[A-Za-z0-9/+=]"


def _credential_rules(rule_id: str, prefix: str) -> tuple[Rule, ...]:
    """A credential value after ``prefix``: double-quoted, single-quoted or bare (group 1)."""
    return (
        Rule(rule_id, "credential", prefix + r'"((?:[^"\\]|\\.)+)"'),
        Rule(f"{rule_id}-sq", "credential", prefix + r"'((?:[^'\\]|\\.)+)'"),
        Rule(f"{rule_id}-bare", "credential", prefix + r"""(?!['"])([^\s'"&;,]+)"""),
    )


#: Default rules. Order matters only to break ties between matches with the same span.
DEFAULT_RULES: tuple[Rule, ...] = (
    Rule(
        "private-key",
        "private-key",
        r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z]+ )*PRIVATE KEY-----",
    ),
    Rule("aws-access-key", "aws-access-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    Rule(
        "aws-secret-key",
        "aws-secret-key",
        rf"(?i)\baws_?secret_?access_?key\b\s*[:=]\s*['\"]?({_B64}{{40}})(?!{_B64})",
    ),
    Rule("github-token", "github-token", r"\bgh[pousr]_[A-Za-z0-9]{36,255}\b"),
    Rule("github-pat", "github-token", r"\bgithub_pat_[A-Za-z0-9_]{22,255}\b"),
    Rule("anthropic-key", "anthropic-key", r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    Rule("openai-key", "openai-key", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}"),
    Rule("slack-token", "slack-token", r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    Rule("stripe-key", "stripe-key", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),
    Rule("google-api-key", "google-api-key", r"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])"),
    Rule(
        "jwt",
        "jwt",
        r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}",
    ),
    Rule("bearer-token", "bearer-token", r"(?i)\bbearer\s+([A-Za-z0-9._~+/-]+=*)"),
    Rule(
        "connection-string",
        "connection-string",
        r"\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@]{1,256}:([^\s]{1,256})@",
    ),
    Rule("azure-storage-key", "azure-storage-key", rf"AccountKey=({_B64}{{40,}})"),
    *_credential_rules(
        "credential-assignment",
        rf"(?i){_CRED_WORDS}[\"']?\s*[:=]\s*",
    ),
    *_credential_rules(
        "credential-flag",
        rf"(?i)(?<![\w-])--(?:[a-z0-9]+-)*{_CRED_WORDS}(?:\s+|=)(?!-)",
    ),
    *_credential_rules(
        "credential-basic-user",
        r"(?<![\w-])(?:-u|--user)(?:\s+|=)[\"']?[^\s:'\"]{1,256}:",
    ),
    Rule(
        "basic-auth",
        "credential",
        rf"(?i)\bauthorization\s*[:=]\s*['\"]?basic\s+({_B64}+)",
    ),
    Rule(
        "email",
        "email",
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b",
        kind="pii",
    ),
    Rule(
        "phone-intl",
        "phone",
        r"\+\d{1,3}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d{2,4}){2,4}\b",
        kind="pii",
        validator=_phone,
    ),
    Rule("phone-nanp", "phone", r"\b\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b", kind="pii", validator=_phone),
    Rule("credit-card", "credit-card", r"\b[3-6](?:[ -]?\d){12,18}\b", kind="pii", validator=_luhn),
    Rule("iban", "iban", r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b", kind="pii", validator=_iban),
)


@dataclass(frozen=True)
class _Hit:
    start: int
    end: int
    order: int
    rule: Rule


class Redactor:
    """Applies a fixed rule set to text and to structured values."""

    def __init__(self, rules: Sequence[Rule]) -> None:
        self.rules = tuple(rules)

    def _hits(self, text: str) -> list[_Hit]:
        protected = [m.span() for m in _PLACEHOLDER.finditer(text)]  # disjoint, sorted
        protected_ends = [pe for _, pe in protected]
        hits: list[_Hit] = []
        for order, rule in enumerate(self.rules):
            for m in rule.regex.finditer(text):
                start, end = m.span(1) if rule.regex.groups else m.span()
                value = text[start:end]
                if rule.validator is not None and not rule.validator(value):
                    continue
                i = bisect_right(protected_ends, start)  # first placeholder ending after start
                if i < len(protected) and protected[i][0] < end:
                    continue
                hits.append(_Hit(start, end, order, rule))
        # Secrets are chosen before personal data, so an overlapping PII match never hides a secret.
        hits.sort(key=lambda h: (h.rule.kind != "secret", h.start, -(h.end - h.start), h.order))
        # Chosen hits are disjoint, so keeping them ordered by start leaves only two neighbours to check.
        chosen: list[_Hit] = []
        starts: list[int] = []
        for h in hits:
            i = bisect_right(starts, h.start)
            if i > 0 and chosen[i - 1].end > h.start:
                continue
            if i < len(chosen) and chosen[i].start < h.end:
                continue
            starts.insert(i, h.start)
            chosen.insert(i, h)
        return chosen

    def text(self, text: str, path: str = "$") -> Redacted[str]:
        """Redact one string field."""
        hits = self._hits(text)
        if not hits:
            return Redacted(text, ())
        per_class = Counter(h.rule.cls for h in hits)
        per_rule = Counter((h.rule.cls, h.rule.id) for h in hits)
        out: list[str] = []
        pos = 0
        for h in hits:
            n = per_class[h.rule.cls]
            suffix = f" x{n}" if n > 1 else ""
            out += [text[pos : h.start], f"{h.rule.kind}:{h.rule.cls}[redacted{suffix}]"]
            pos = h.end
        out.append(text[pos:])
        receipts = tuple(Receipt(path, cls, count, rid) for (cls, rid), count in sorted(per_rule.items()))
        return Redacted("".join(out), receipts)

    def value(self, obj: Any, path: str = "$") -> Redacted[Any]:  # noqa: ANN401 - any JSON-like value
        """Redact a JSON-like value: dicts, lists, tuples and string leaves."""
        receipts: list[Receipt] = []
        result = self._walk(obj, path, receipts, masked=False)
        return Redacted(result, tuple(receipts))

    def _walk(self, obj: Any, path: str, receipts: list[Receipt], *, masked: bool) -> Any:  # noqa: ANN401
        if isinstance(obj, Mapping):
            return {
                k: self._walk(
                    v,
                    f"{path}.{k}",
                    receipts,
                    masked=masked or (bool(_SECRET_KEY.search(str(k))) and not _is_authorization(path, k, v)),
                )
                for k, v in obj.items()
            }
        if isinstance(obj, list | tuple):
            return [self._walk(v, f"{path}[{i}]", receipts, masked=masked) for i, v in enumerate(obj)]
        if masked and obj is not None:
            receipts.append(Receipt(path, "credential", 1, "secret-key-name"))
            return "secret:credential[redacted]"
        if isinstance(obj, str):
            r = self.text(obj, path)
            receipts.extend(r.receipts)
            return r.value
        return obj


_AUTHORIZATION_KEYS = frozenset({"source", "taxonomy", "by", "request_id", "grant_id"})
_AUTHORIZATION_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def _is_authorization(parent: str, key: object, value: object) -> bool:
    """True for the record's own ``authorization: {source, taxonomy, ...}`` object (RE-33).

    ``authorization`` is a credential word, so a bare value under it is masked, and so is an object
    anywhere but at the top of the record (a tool argument or an HTTP header dict is not the record's
    taxonomy). At the top the object is kept only when every field has the taxonomy's own shape: a
    known ``source``, an integer ``taxonomy``, a ``by`` from the closed set and identifier-shaped ids.
    Its strings are still redacted.
    """
    if parent != "$" or key != "authorization" or not isinstance(value, Mapping):
        return False
    if not set(value) <= _AUTHORIZATION_KEYS:
        return False
    from agentgovern.record.events.authz import DENIED_BY, SOURCES  # noqa: PLC0415 - the one taxonomy

    taxonomy = value.get("taxonomy")
    ids = (value.get("request_id"), value.get("grant_id"))
    return (
        value.get("source") in SOURCES
        and (taxonomy is None or (type(taxonomy) is int))
        and (value.get("by") is None or value.get("by") in DENIED_BY)
        and all(i is None or (isinstance(i, str) and _AUTHORIZATION_ID.fullmatch(i) is not None) for i in ids)
    )


DEFAULT = Redactor(DEFAULT_RULES)


def placeholder_count(obj: Any) -> int:  # noqa: ANN401 - any JSON-like value
    """How many redaction placeholders ``obj`` already holds: a value redacted earlier shows no new hit."""
    if isinstance(obj, str):
        return len(_PLACEHOLDER.findall(obj))
    if isinstance(obj, Mapping):
        return sum(placeholder_count(v) for v in obj.values())
    if isinstance(obj, list | tuple):
        return sum(placeholder_count(v) for v in obj)
    return 0


def placeholder_spans(text: str) -> list[tuple[int, int]]:
    """The ``(start, end)`` character span of every redaction placeholder in ``text``, in order."""
    return [m.span() for m in _PLACEHOLDER.finditer(text)]


def redact_text(text: str) -> str:
    """Shortcut: the redacted form of ``text`` under the default rules."""
    return DEFAULT.text(text).value
