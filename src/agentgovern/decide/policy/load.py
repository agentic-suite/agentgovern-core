"""Policy loading: read once, hash, parse, validate, snapshot, reload on change (design/decide.md §9.5).

:func:`open_source` is the seam the engine opens once per store. It gives a :class:`PolicyLoader`,
whose :meth:`~PolicyLoader.current` the engine asks once per decision:

* **Read once.** The root is listed, every policy file's bytes are read once, those bytes are hashed
  and the same bytes are parsed, so the hash always matches what was parsed (§9.5).
* **Snapshot.** A good load gives an immutable :class:`Snapshot`: Cedar handles, rules by ``@id`` with
  file, line, column, text and annotations, the manifest, the ``PolicyRef`` and the pins. The loader
  swaps it in one assignment.
* **Reload (Q13).** Each call compares a stat fingerprint (name, size, mtime_ns, inode of the root
  and every entry in it); only a change reads again. A same-size rewrite in the same timestamp tick
  keeps that fingerprint, so a policy file whose mtime was within :data:`RACY_NS` of the load is
  "racy": its bytes are compared with the loaded digest on each call until its tick is past. Files
  older than that cost a stat only. :meth:`~PolicyLoader.reload` forces a read (``agentgovern
  reload``, SIGHUP).
* **Malformed (DE-11).** A failed load gives :class:`Failed`; the engine sees ``Unavailable`` and
  denies every call ``policy_unavailable`` (``engine_unavailable`` when the fault is ours: the binding,
  the schema or a shipped file). A later good load replaces it. Every error carries file, line and
  column when something names a place (§9.4), and its message passes the redactor.
* **A rule that would never match a declared tool (§6.3).** No request's resource is a
  ``DeclaredTool``: a declared tool's call is its ``Tool``, a member of its ``DeclaredTool``. Cedar
  refuses ``resource == DeclaredTool::"x"`` in the scope with an error that does not say why, and
  accepts it in a condition, where it never matches. The loader refuses both, and ``!=`` and
  ``is DeclaredTool`` too, as ``policy_invalid``, naming the rule to write instead
  (``resource in DeclaredTool::"x"``).
* **No policy written (Q3).** A store root that does not exist, or holds no ``policy.toml``, no
  ``.cedar`` and no ``tools.toml``, applies the ``[policy] posture`` preset, labelled ``source: preset``.
  An explicit root (``AGENTGOVERN_POLICY_PATH``) never falls back: missing means denied. A root that
  is there but cannot be used, and a policy file that is not a regular file (a link, a directory, a
  fifo), deny ``policy_unavailable``: an unreachable policy is never replaced by the preset or loaded
  in part.
* **Signed policy (0.1.0-M4, 4.11, G40).** A loader opened with a :class:`SignatureGate` (``open_source``
  always opens one) hands the bytes it has read to the gate before it parses any of them. Policy files
  without enough valid signatures from trusted reviewers are *refused*: the snapshot already held stays in
  force, and with none held every call is denied ``policy_unavailable``. A signed but malformed policy is
  not a refusal: it fails and denies everything, as before. The shipped preset, which has no files of the
  owner's, needs no signature in a store that never held signed policy; a store that did (this process's
  memory, or a ``policy-verified`` record in its ledger) and now holds no policy files is a refused
  change. The last good snapshot lives in memory only (decision C13). ``load`` without a gate (``check``,
  ``posture diff``, golden replay, ``policy init``) judges content only and never refuses.
* **Events (Q15).** ``policy-loaded`` when a good load has a new hash (or follows a failure),
  ``policy-verified`` beside it for a signed load, ``policy-changed`` (``reviewed: true`` with the label
  when signed, ``false`` otherwise, DE-12) when it differs from the last good hash, ``policy-refused`` once
  per distinct refused attempt and ``policy-load-failed`` once per distinct failing hash. The last lists
  the first :data:`EVENT_ERRORS` errors and counts the rest (:func:`listed_errors`), so its size does not
  grow with the number of bad rules. The loader does no ledger I/O: the events wait in its outbox until
  the holder of the ledger drains them (:func:`pending_events`).

Error codes in ``LoadError.code``: ``policy_unavailable`` for the root and file reads,
``policy_invalid`` for what the owner wrote, ``engine_unavailable`` for agentgovern's own parts.
"""

from __future__ import annotations

import os
import re
import stat
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

from agentgovern._version import __version__
from agentgovern.canonical import bytes_digest
from agentgovern.decide import cedar, failure
from agentgovern.decide import schema as base_schema
from agentgovern.decide.engine import Unavailable
from agentgovern.decide.policy.annotations import AnnotationError, RuleMeta, read_rule
from agentgovern.decide.policy.digest import gate_pack, pins, policy_hash, preset_pack
from agentgovern.decide.policy.manifest import (
    MANIFEST,
    Manifest,
    ManifestError,
    parse_manifest,
    preset_manifest,
)
from agentgovern.decide.policy.root import POLICY_PATH_ENV, PolicyRoot, resolve_root
from agentgovern.decide.policy.split import Statement, find, locate, position, split
from agentgovern.decide.policy.tools import TOOLS, ToolsError, declared_sources
from agentgovern.decide.policy.tools import compose as compose_tools
from agentgovern.decide.signing import format as sigfmt
from agentgovern.decide.signing.format import SIGNATURE_FILE, SignatureError
from agentgovern.decide.signing.verify import DEFAULT_REQUIRED, SignatureGate, Verified, signing_gate
from agentgovern.decision import Outcome, PolicyRef
from agentgovern.record.events.definitions_decide import (
    FileDigest,
    LoadError,
    Pins,
    PolicyChanged,
    PolicyLoaded,
    PolicyLoadFailed,
    PolicyRefused,
    PolicyVerified,
    PolicyVersion,
    Signer,
)
from agentgovern.redact import redact_text

if TYPE_CHECKING:
    from agentgovern.decide.engine import Settings
    from agentgovern.record.events.registry import EventPayload

RULES_SUFFIX = ".cedar"
#: Labels of the shipped files, so that an error in one is never taken for an owner file.
GATE_LABEL = "agentgovern:gate.cedar"
PRESET_LABEL = "agentgovern:presets/{}.cedar"

#: ``compose(tools.toml bytes or None) -> (schema text, declared tool names)``. The default reads the
#: inventory in ``tools.toml`` and composes the ``DeclaredTool`` enum into the base schema (§6.3, Q12).
SchemaComposer = Callable[[bytes | None], tuple[str, frozenset[str]]]
Code = Literal["policy_unavailable", "policy_invalid", "engine_unavailable"]
Fingerprint = tuple[tuple[str, int, int, int], ...]

#: How long after a file's mtime a rewrite may still leave the same mtime: above the coarsest timestamp
#: granularity a policy root may sit on (FAT 2 s; HFS+ and some network filesystems 1 s; ext4 stamps
#: from a kernel clock that moves every few milliseconds).
RACY_NS = 2_000_000_000
#: The wall clock the racy check reads (file times are wall-clock times); a seam for tests.
_wall_ns = time.time_ns

_FOR_ACTION = re.compile(r' for Agentgovern::Action::"[^"]*"')
_FOR_POLICY = re.compile(r"^for policy `[^`]*`, ")


def _gate_bytes() -> bytes:
    return resources.files("agentgovern").joinpath("data", "policy", "gate.cedar").read_bytes()


def _preset_bytes(posture: str) -> bytes:
    return (
        resources.files("agentgovern").joinpath("data", "policy", "presets", f"{posture}.cedar").read_bytes()
    )


# ---- results --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """One rule as loaded: annotations, where it is, its source text and Cedar's JSON form."""

    meta: RuleMeta
    file: str
    line: int
    column: int
    text: str
    parsed: Mapping[str, Any]

    @property
    def id(self) -> str:
        return self.meta.id


@dataclass(frozen=True)
class Snapshot:
    """A good load. ``policy``, ``handles``, ``default`` and ``declared`` are what the engine reads."""

    policy: PolicyRef
    handles: cedar.Handles
    default: Outcome
    declared: frozenset[str]
    source: Literal["files", "preset"]
    root: PolicyRoot
    manifest: Manifest
    files: tuple[FileDigest, ...]
    #: Owner rules (phase A) and shipped gate rules (phase B), by ``@id``.
    rules: Mapping[str, Rule]
    gate: Mapping[str, Rule]
    schema_digest: str
    pins: Pins
    #: Root entries that are not policy files (``check`` findings); directories end in ``/``.
    extras: tuple[str, ...] = ()
    #: Each declared tool's declaration source in ``tools.toml``; the request builder puts a call in its
    #: ``DeclaredTool`` only when its declaration has that source (M3-CR-CTX-2).
    declared_sources: Mapping[str, str] = field(default_factory=dict)
    #: The signature check this snapshot passed (label, content digest, reviewers); ``None`` when it was
    #: loaded without a gate or is the shipped preset (4.11).
    signature: Verified | None = None

    @property
    def shadow(self) -> bool:
        """The manifest sets ``shadow = true`` (DE-52): decisions are recorded but not enforced."""
        return self.manifest.shadow

    @property
    def policy_root(self) -> Path:
        """The resolved policy root, also when a preset applies. The request builder protects it like
        the store (Q27), so the loader and the builder never disagree on where the policy is."""
        return self.root.path


@dataclass(frozen=True)
class Failed:
    """A failed load: every call is denied with ``code`` until a good load replaces it."""

    unavailable: Unavailable
    root: PolicyRoot
    errors: tuple[LoadError, ...]
    files: tuple[FileDigest, ...]
    manifest: Manifest | None = None
    extras: tuple[str, ...] = ()
    #: The files passed the signature check and then failed to load: the store was signed (4.11).
    signed: bool = False

    @property
    def policy(self) -> PolicyRef:
        return self.unavailable.policy

    @property
    def code(self) -> str:
        return self.unavailable.code


@dataclass(frozen=True)
class Refused(Failed):
    """A load refused for its signatures (4.11). It is a :class:`Failed`: with no snapshot held every call is
    denied. ``attempted`` names what was refused: the content digest, as nothing is parsed before the check
    and so no version is known. ``reason`` is the code that stopped it."""

    reason: str = "policy_unsigned"
    attempted: PolicyVersion = field(default_factory=lambda: PolicyVersion(version="unverified", hash="none"))
    required_signers: int = DEFAULT_REQUIRED


Loaded = Snapshot | Failed


# ---- one load -------------------------------------------------------------------------------------


@dataclass
class _Unit:
    """One rule file being loaded: label, text and the error code for its problems."""

    label: str
    text: str
    code: Code
    gate: bool
    statements: list[Statement] = field(default_factory=list)


@dataclass
class _Parsed:
    """One parsed statement, in the order the set's text joins them."""

    unit: _Unit
    stmt: Statement
    policy: Mapping[str, Any]
    meta: RuleMeta | None


def _reparse(text: str) -> str | None:
    """Cedar's parse error for ``text``, or None (used by the splitter to place an error)."""
    try:
        cedar.parse_json(text)
    except cedar.CedarLoadError as exc:
        return exc.problems[0].message if exc.problems else str(exc)
    return None


def _clean(message: str) -> str:
    """A validation message once: without the per-action clause Cedar repeats it with."""
    return _FOR_POLICY.sub("", _FOR_ACTION.sub("", message))


def _declared_tool_id(node: object) -> str | None:
    """The id when ``node`` is a ``DeclaredTool`` in Cedar's JSON form of a rule: a scope's entity
    (``{"type": ..., "id": ...}``) or a literal (``{"Value": {"__entity": {...}}}``)."""
    if isinstance(node, Mapping) and isinstance(node.get("Value"), Mapping):
        node = node["Value"].get("__entity")
    if isinstance(node, Mapping) and node.get("type") == base_schema.DECLARED_TOOL:
        found = node.get("id")
        return found if isinstance(found, str) else None
    return None


def _never_a_resource(policy: Mapping[str, Any]) -> tuple[str, str | None] | None:
    """The first place a rule compares with a ``DeclaredTool`` (``==``, ``!=``) or tests for its type
    (``is``), as ``(operator, id)``; read from Cedar's JSON form, scope then conditions (§6.3).

    Nothing in a request is a ``DeclaredTool``, so such a test is false (``!=`` true) for every call.
    """
    stack: list[object] = [policy[key] for key in reversed(list(policy)) if key != "annotations"]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(reversed(node))
            continue
        if not isinstance(node, Mapping):
            continue
        if node.get("op") == "==" and (named := _declared_tool_id(node.get("entity"))) is not None:
            return "==", named  # the scope
        if node.get("op") == "is" and node.get("entity_type") == base_schema.DECLARED_TOOL:
            return "is", None  # the scope
        for op in ("==", "!="):
            sides = node.get(op)
            if isinstance(sides, Mapping):
                for side in (sides.get("left"), sides.get("right")):
                    if (named := _declared_tool_id(side)) is not None:
                        return op, named
        test = node.get("is")
        if isinstance(test, Mapping) and test.get("entity_type") == base_schema.DECLARED_TOOL:
            return "is", None
        stack.extend(node[key] for key in reversed(list(node)))
    return None


def _never_a_resource_message(rule: str, op: str, named: str | None) -> tuple[str, str]:
    """The X-9 error for :func:`_never_a_resource`, and the text to point at."""
    kind = base_schema.DECLARED_TOOL
    why = (
        f"which no request's resource is: a call to a declared tool is its {base_schema.TOOL}, a member "
        f"of its {kind}. The rule would never match, so the policy does not load."
    )
    if named is None:
        fix = f'resource in {kind}::"<name>" for each declared tool it means'
        return f"{rule} tests for {kind}, {why} Write {fix} instead.", kind
    entity = f"{kind}::{base_schema.quote(named)}"
    fix = f"resource in {entity}" if op == "==" else f"!(resource in {entity})"
    return f"{rule} compares with {entity}, {why} Write {fix} instead.", entity


class _Load:
    """Collects what one load finds: files read, errors, rules. Never touches the snapshot in use."""

    def __init__(
        self,
        root: PolicyRoot,
        settings: Settings,
        compose: SchemaComposer,
        gate: SignatureGate | None = None,
    ) -> None:
        self.root = root
        self.settings = settings
        self.compose = compose
        self.gate = gate
        #: The signature file, when the root has a regular one; read only by the signature check.
        self.sig_path: Path | None = None
        self.verified: Verified | None = None
        self.errors: list[LoadError] = []
        self.files: list[FileDigest] = []
        self.extras: tuple[str, ...] = ()
        self.manifest: Manifest | None = None
        self.schema_text = base_schema.base_text()
        self.declared: frozenset[str] = frozenset()
        self.declared_sources: dict[str, str] = {}
        #: The shipped gate set, read first: every hash covers it, also a failed load's.
        self.gate_raw = _gate_bytes()
        self.gate_sha = bytes_digest(self.gate_raw)

    # ---- errors

    def error(
        self,
        code: Code,
        message: str,
        file: str | None = None,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        self.errors.append(
            LoadError(code=code, file=file, line=line, column=column, message=redact_text(message))
        )

    def at(self, unit: _Unit, stmt: Statement, offset: int, message: str) -> None:
        line, column = position(unit.text, stmt.start + offset)
        self.error(unit.code, message, unit.label, line, column)

    # ---- the whole load

    def run(self) -> Loaded:
        try:
            listing = self._list()
            if listing is None:
                return self._preset()
            return self._files(listing)
        except cedar.BindingUnavailableError as exc:
            self.error("engine_unavailable", str(exc))
            return self._failed()

    def _list(self) -> dict[str, Path] | None:
        """The policy files of the root by name, or None when the posture preset applies (Q3).

        The preset applies only when a store root does not exist, or holds no entry with a policy file
        name. A root that is there but cannot be used (a dangling link, a link loop, a file, no access)
        and a policy-named entry that is not a regular file (a link, a directory, a fifo) are the
        owner's policy, unreachable: ``policy_unavailable``, never the preset and never a partial load.
        """
        state = self._root_state()
        if state != "dir":
            return None if state == "absent" else {}
        try:
            entries = sorted(os.scandir(self.root.path), key=lambda e: e.name)
        except OSError as exc:
            self.error("policy_unavailable", f"the policy directory cannot be listed ({type(exc).__name__})")
            return {}
        found = self._entries(entries)
        if self.errors:
            return found
        if MANIFEST not in found:
            if found or self.root.explicit:
                self.error("policy_unavailable", f"{MANIFEST} is missing from the policy root", MANIFEST)
                return found
            return None
        return found

    def _root_state(self) -> Literal["dir", "absent", "failed"]:
        """``dir`` when the root is a usable directory (a link to one included), ``absent`` when nothing
        is at a store root's path (not even a link), ``failed`` (with the error noted) otherwise."""
        path = self.root.path
        where = f"the policy path set in {POLICY_PATH_ENV}" if self.root.explicit else "the policy root"
        try:
            is_dir = stat.S_ISDIR(os.stat(path).st_mode)
        except OSError as exc:
            if not self.root.explicit and _absent(path, exc):
                return "absent"
            why = "is not a directory" if self.root.explicit else f"cannot be used ({type(exc).__name__})"
            self.error("policy_unavailable", f"{where} {why}")
            return "failed"
        if not is_dir:
            self.error("policy_unavailable", f"{where} is not a directory")
            return "failed"
        return "dir"

    def _entries(self, entries: Sequence[os.DirEntry[str]]) -> dict[str, Path]:
        """Policy files by name; other names go to ``extras``. A policy name decides first: such an
        entry that is not a regular file is an error, never an extra."""
        found: dict[str, Path] = {}
        extras: list[str] = []
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            if name == SIGNATURE_FILE:  # neither a policy file nor an extra; a link or folder is no signature
                self.sig_path = Path(entry.path) if _regular(entry) else None
                continue
            if not policy_name(name):
                extras.append(name if entry.is_file() else f"{name}/")
            elif _regular(entry):
                found[name] = Path(entry.path)
            else:
                self.error(
                    "policy_unavailable",
                    f"{name} is not a regular file (a link, a directory or another kind), so it is not read",
                    name,
                )
        self.extras = tuple(extras)
        return found

    def _read(self, name: str, path: Path) -> bytes | None:
        try:
            data = path.read_bytes()
        except OSError as exc:  # removed between list and read, or unreadable
            self.error("policy_unavailable", f"{name} could not be read ({type(exc).__name__})", name)
            return None
        self.files.append(FileDigest(path=name, sha256=bytes_digest(data)))
        return data

    def _decode(self, label: str, data: bytes, code: Code) -> str | None:
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            before = data[: exc.start].decode("utf-8", errors="replace")
            line, column = position(before, len(before))
            self.error(code, "the file is not UTF-8 text", label, line, column)
            return None

    def _read_all(self, listing: Mapping[str, Path]) -> dict[str, bytes]:
        """Every policy file's bytes, once, in the order the loader parses them."""
        rule_names = sorted(n for n in listing if n.endswith(RULES_SUFFIX))
        data: dict[str, bytes] = {}
        for name in (MANIFEST, *rule_names, TOOLS):
            raw = self._read(name, listing[name]) if name in listing else None
            if raw is not None:
                data[name] = raw
        return data

    def _files(self, listing: Mapping[str, Path]) -> Loaded:
        if self.errors:
            return self._failed()
        rule_names = sorted(n for n in listing if n.endswith(RULES_SUFFIX))
        data = self._read_all(listing)
        if self.errors:
            return self._failed()
        if self.gate is not None:  # before anything is decoded or parsed (PRD 06 section 6a)
            refused = self._signature(data)
            if refused is not None:
                return refused
        manifest_text = self._decode(MANIFEST, data[MANIFEST], "policy_invalid")
        if manifest_text is not None:
            try:
                self.manifest = parse_manifest(manifest_text)
            except ManifestError as exc:
                for p in exc.problems:
                    self.error("policy_invalid", p.message, MANIFEST, p.line, p.column)
        self._schema(data.get(TOOLS))
        units = [u for u in (self._unit(n, data[n], "policy_invalid") for n in rule_names) if u is not None]
        return self._rules(units, source="files")

    def _signature_bytes(self) -> bytes | None:
        """The signature file's bytes, or ``None`` when there is none or it cannot be read."""
        if self.sig_path is None:
            return None
        try:
            return self.sig_path.read_bytes()
        except OSError:
            return None

    def _signature(self, data: Mapping[str, bytes]) -> Refused | None:
        """Check the bytes read against the gate: ``None`` when they pass (``self.verified`` is set)."""
        assert self.gate is not None  # noqa: S101 - only called with a gate
        try:
            self.verified = self.gate.check(sigfmt.KIND_POLICY, data, self._signature_bytes())
        except SignatureError as exc:
            return self._refused(exc)
        return None

    def _refused(self, exc: SignatureError) -> Refused:
        for code in exc.codes:
            self.errors.append(
                LoadError(code=code, file=exc.file, line=None, column=None, message=redact_text(exc.message))
            )
        failed = self._failed()
        content = sigfmt.content_digest(sigfmt.KIND_POLICY, {f.path: f.sha256 for f in self.files})
        return Refused(
            failed.unavailable,
            failed.root,
            failed.errors,
            failed.files,
            failed.manifest,
            failed.extras,
            reason=exc.code,
            attempted=PolicyVersion(version="unverified", hash=content),
            required_signers=exc.required_signers or DEFAULT_REQUIRED,
        )

    def _preset(self) -> Loaded:
        posture = self.settings.posture
        label = PRESET_LABEL.format(posture)
        raw = _preset_bytes(posture)
        self.files.append(FileDigest(path=label, sha256=bytes_digest(raw)))
        self.manifest = preset_manifest(posture, version=f"agentgovern-{__version__}")
        self._schema(None)
        unit = self._unit(label, raw, "engine_unavailable")
        return self._rules([unit] if unit is not None else [], source="preset")

    def _unit(self, label: str, data: bytes, code: Code) -> _Unit | None:
        text = self._decode(label, data, code)
        return None if text is None else _Unit(label, text, code, gate=False)

    def _schema(self, tools: bytes | None) -> None:
        try:
            self.schema_text, self.declared = self.compose(tools)
            self.declared_sources = {} if tools is None else declared_sources(tools)
        except ToolsError as exc:
            for p in exc.problems:
                self.error("policy_invalid", p.message, TOOLS, p.line, p.column)
            return
        except ValueError as exc:
            self.error("policy_invalid", f"{TOOLS}: {exc}", TOOLS)
            return
        try:
            cedar.load_schema(self.schema_text)
        except cedar.CedarLoadError as exc:
            self.error("engine_unavailable", f"the Cedar schema does not compile: {exc}")

    # ---- rules

    def _rules(self, units: list[_Unit], *, source: Literal["files", "preset"]) -> Loaded:
        gate_text = self._decode(GATE_LABEL, self.gate_raw, "engine_unavailable")
        gate_unit = _Unit(GATE_LABEL, gate_text or "", "engine_unavailable", gate=True)
        owner = self._parse_all(units)
        gate = self._parse_all([gate_unit])
        if not self.errors:  # validation needs a compiled schema and parsed rules
            self._validate(owner)
            self._validate(gate)
        if self.errors:
            return self._failed()
        return self._snapshot(owner, gate, source)

    def _parse_all(self, units: Sequence[_Unit]) -> list[_Parsed]:
        out: list[_Parsed] = []
        seen: dict[str, _Parsed] = {}
        for unit in units:
            for parsed in self._parse(unit):
                out.append(parsed)
                meta = parsed.meta
                if meta is None:
                    continue
                first = seen.setdefault(meta.id, parsed)
                if first is not parsed:
                    line, column = position(first.unit.text, first.stmt.start)
                    where = f"{first.unit.label}:{line}:{column}"
                    self.at(
                        unit,
                        parsed.stmt,
                        find(parsed.stmt.text, "@id"),
                        f"rule {meta.id}: @id is already used at {where}",
                    )
        return out

    def _parse(self, unit: _Unit) -> list[_Parsed]:
        unit.statements = split(unit.text)
        try:
            doc = cedar.parse_json(unit.text)
        except cedar.CedarLoadError as exc:
            self._place_parse_error(unit, exc.problems[0].message if exc.problems else str(exc))
            return []
        statics: Mapping[str, Any] = doc.get("staticPolicies", {})
        templates: Mapping[str, Any] = doc.get("templates", {})
        if len(statics) + len(templates) != len(unit.statements):
            self.error(
                unit.code,
                f"Cedar read {len(statics) + len(templates)} rules where agentgovern found "
                f"{len(unit.statements)} statements, so the file is not loaded; rewrite it with plain "
                "line endings",
                unit.label,
            )
            return []
        if not _same_rules(unit.statements, doc):
            self.error(
                unit.code,
                "Cedar reads the rules of this file differently from how agentgovern splits them, so "
                "the file is not loaded; rewrite it with plain line endings",
                unit.label,
            )
            return []
        for positional in templates:
            stmt = unit.statements[_index(positional)]
            self.at(unit, stmt, 0, "Cedar templates (?principal, ?resource) are not supported in 0.1.0")
        out: list[_Parsed] = []
        for positional, policy in statics.items():
            stmt = unit.statements[_index(positional)]
            meta: RuleMeta | None = None
            try:
                meta = read_rule(policy, gate=unit.gate)
            except AnnotationError as exc:
                for p in exc.problems:
                    offset = find(stmt.text, p.annotation) if p.annotation else 0
                    self.at(unit, stmt, offset, p.message)
            never = _never_a_resource(policy)
            if never is not None:
                rule = "the rule" if meta is None else f"rule {meta.id}"
                message, token = _never_a_resource_message(rule, *never)
                at = find(stmt.text, token) or find(stmt.text, base_schema.DECLARED_TOOL)
                self.at(unit, stmt, at, message)
            out.append(_Parsed(unit, stmt, policy, meta))
        return out

    def _place_parse_error(self, unit: _Unit, message: str) -> None:
        """The first statement that fails alone is the bad one (§9.4 step 2)."""
        for stmt in unit.statements:
            alone = _reparse(stmt.text)
            if alone is not None:
                self.at(unit, stmt, locate(stmt, alone, _reparse), alone)
                return
        first = unit.statements[0] if unit.statements else None
        line, column = position(unit.text, first.start) if first else (1, 1)
        self.error(unit.code, message, unit.label, line, column)

    def _validate(self, parsed: Sequence[_Parsed]) -> None:
        if not parsed:
            return
        text = "\n".join(p.stmt.text for p in parsed)
        try:
            problems = cedar.validate(text, cedar.load_schema(self.schema_text))
        except cedar.CedarLoadError as exc:
            problems = exc.problems
        reported: set[tuple[int, str]] = set()
        for problem in problems:
            index = problem.index
            if index is None or not 0 <= index < len(parsed):
                self.error("engine_unavailable", problem.message)
                continue
            p = parsed[index]
            message = _clean(problem.message)
            if (index, message) in reported:
                continue
            reported.add((index, message))
            name = p.meta.id if p.meta is not None else f"#{index}"
            self.at(p.unit, p.stmt, locate(p.stmt, message, None), f"rule {name}: {message}")
        self.errors.sort(key=_error_order)

    # ---- outcomes

    def _hash(self) -> str:
        return policy_hash(self.files, gate=self.gate_sha, schema=bytes_digest(self.schema_text.encode()))

    def _failed(self) -> Failed:
        engine_fault = any(e.code == "engine_unavailable" for e in self.errors)
        posture = (self.manifest.posture if self.manifest else None) or self.settings.posture
        digest = self._hash() if self.files else "none"
        unavailable = Unavailable(
            failure.unavailable_policy(posture, digest),
            "engine_unavailable" if engine_fault else "policy_unavailable",
        )
        return Failed(
            unavailable,
            self.root,
            tuple(self.errors),
            tuple(self.files),
            self.manifest,
            self.extras,
            signed=self.verified is not None,
        )

    def _snapshot(
        self, owner: Sequence[_Parsed], gate: Sequence[_Parsed], source: Literal["files", "preset"]
    ) -> Loaded:
        manifest = self.manifest
        if manifest is None:  # pragma: no cover - a manifest that was not read is an error already
            self.error("engine_unavailable", "the manifest was not read")
            return self._failed()
        try:
            handles = cedar.load_handles(
                schema_text=self.schema_text,
                owner_text="\n".join(p.stmt.text for p in owner),
                gate_text="\n".join(p.stmt.text for p in gate),
            )
        except cedar.CedarLoadError as exc:  # checked above already: this would be our bug
            self.error(
                "engine_unavailable", f"the checked policy was refused when its handles were built: {exc}"
            )
            return self._failed()
        packs = [gate_pack(self.gate_sha)]
        if source == "preset":
            packs.append(preset_pack(self.settings.posture, self.files[0].sha256))
        policy = PolicyRef(
            version=manifest.version,
            hash=self._hash(),
            posture=manifest.posture or self.settings.posture,
            packs=packs,
        )
        return Snapshot(
            policy=policy,
            handles=handles,
            default=Outcome(manifest.default),
            declared=self.declared,
            source=source,
            root=self.root,
            manifest=manifest,
            files=tuple(self.files),
            rules=_rules(owner),
            gate=_rules(gate),
            schema_digest=bytes_digest(self.schema_text.encode()),
            pins=pins(self.settings),
            extras=self.extras,
            declared_sources=MappingProxyType(dict(self.declared_sources)),
            signature=self.verified,
        )


def _index(positional: str) -> int:
    return int(positional.removeprefix("policy"))


def _absent(path: Path, exc: OSError) -> bool:
    """True when nothing is at ``path``: not even a link (``lstat``). A dangling link is there."""
    if not isinstance(exc, FileNotFoundError):
        return False
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _regular(entry: os.DirEntry[str]) -> bool:
    """A regular file itself, not through a link (``lstat``)."""
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False


def _same_rules(statements: Sequence[Statement], doc: Mapping[str, Any]) -> bool:
    """The split statements, joined as validation and the handles join them, are the rules Cedar read
    in the whole file. The engine evaluates the joined text, so any disagreement fails closed."""
    try:
        return cedar.parse_json("\n".join(s.text for s in statements)) == doc
    except cedar.CedarLoadError:
        return False


def _error_order(e: LoadError) -> tuple[int, str, int, int]:
    """Manifest first, then files in name order, then by position; nameless errors last."""
    rank = 0 if e.file == MANIFEST else 2 if e.file is None else 1
    return rank, e.file or "", e.line or 0, e.column or 0


def _rules(parsed: Sequence[_Parsed]) -> dict[str, Rule]:
    out: dict[str, Rule] = {}
    for p in parsed:
        if p.meta is not None:
            line, column = position(p.unit.text, p.stmt.start)
            out[p.meta.id] = Rule(p.meta, p.unit.label, line, column, p.stmt.text, p.policy)
    return out


def load(
    root: PolicyRoot,
    settings: Settings,
    *,
    compose: SchemaComposer | None = None,
    gate: SignatureGate | None = None,
) -> Loaded:
    """Load ``root`` once: a :class:`Snapshot`, or :class:`Failed` with every error found.

    With a ``gate`` the bytes are checked against the policy's signatures before they are parsed, and a
    policy that does not pass is a :class:`Refused`. Without one only the content is judged (4.11).
    """
    return _Load(root, settings, compose or compose_tools, gate).run()


@dataclass(frozen=True)
class RootBytes:
    """What a signature covers in a policy root: the policy files' bytes, by name, and the signature file's
    bytes. ``preset`` is true when the root holds no policy files, so the shipped preset applies."""

    files: Mapping[str, bytes]
    signature: bytes | None
    preset: bool
    errors: tuple[LoadError, ...] = ()


def read_root(root: PolicyRoot, settings: Settings) -> RootBytes:
    """Read the policy files of ``root`` once, as a load does, without parsing them (``policy sign`` and
    ``policy verify``). A root that cannot be used gives ``errors`` and no files."""
    reader = _Load(root, settings, compose_tools)
    listing = reader._list()
    if listing is None:
        return RootBytes({}, None, True)
    data = {} if reader.errors else reader._read_all(listing)
    if reader.errors:
        return RootBytes({}, None, False, tuple(reader.errors))
    return RootBytes(data, reader._signature_bytes(), False)


# ---- the source the engine holds ------------------------------------------------------------------


def fingerprint(path: Path) -> Fingerprint:
    """``(name, size, mtime_ns, inode)`` of the root (name ``""``) and every entry in it (Q13)."""
    try:
        st = os.stat(path)
    except OSError:
        return (("", -1, -1, -1),)
    out = [("", st.st_size, st.st_mtime_ns, st.st_ino)]
    try:
        with os.scandir(path) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            try:
                s = entry.stat()
            except OSError:
                out.append((entry.name, -1, -1, -1))
                continue
            out.append((entry.name, s.st_size, s.st_mtime_ns, s.st_ino))
    except OSError:
        out.append(("\0", -1, -1, -1))
    return tuple(out)


class PolicyLoader:
    """The policy source of one store: the current snapshot, reloaded when the files change.

    ``previous`` seeds the last good version (from the ledger, after a restart) so that the first load
    of a different policy also writes ``policy-changed``.
    """

    def __init__(
        self,
        root: PolicyRoot,
        settings: Settings,
        *,
        compose: SchemaComposer | None = None,
        previous: PolicyVersion | None = None,
        signing: SignatureGate | None = None,
    ) -> None:
        self._root = root
        self._settings = settings
        self._compose = compose
        #: Without a gate policy is judged on content only. ``open_source``, the way the engine opens a
        #: store, always passes one (4.11, G40).
        self._signing = signing
        self._lock = threading.Lock()
        self._fingerprint: Fingerprint | None = None
        self._result: Loaded | None = None
        #: Policy files loaded within RACY_NS of their mtime: name -> (loaded digest or None, mtime).
        self._racy: dict[str, tuple[str | None, int]] = {}
        self._last_good = previous
        self._last_failed: str | None = None
        self._last_refused: str | None = None
        self._refusal: Refused | None = None
        #: A signed policy loaded, or passed its check, in this process: the store was signed (4.11).
        self._signed_here = False
        self._outbox: list[EventPayload] = []

    @property
    def root(self) -> PolicyRoot:
        return self._root

    @property
    def result(self) -> Loaded | None:
        """The load in force, with everything ``check`` reports; None before the first. After a refused
        change it is the snapshot that stays in force (the refusal is :attr:`refusal`); when none is held
        it is the refusal itself, which denies every call."""
        return self._result

    @property
    def refusal(self) -> Refused | None:
        """The last load's refusal, or None when the last load was not refused (4.11)."""
        return self._refusal

    @property
    def settings(self) -> Settings:
        """The ``[policy]`` and ``[vocabulary]`` settings this loader was opened with; a reload keeps
        them (decide §9.5). The daemon's reload compares their digest with the config's."""
        return self._settings

    def current(self) -> Snapshot | Unavailable:
        """The snapshot to decide with, read again only when the fingerprint changed or a racy file's
        bytes differ from what was loaded."""
        with self._lock:
            since = _wall_ns()
            found = fingerprint(self._root.path)
            if self._result is None or found != self._fingerprint or self._racy_changed(since):
                self._load(found, since)
            return _for_engine(self._result)

    def reload(self) -> Snapshot | Unavailable:
        """Read the root again whatever the fingerprint says (``agentgovern reload``, SIGHUP)."""
        with self._lock:
            since = _wall_ns()
            self._load(fingerprint(self._root.path), since)
            return _for_engine(self._result)

    def drain_events(self) -> list[EventPayload]:
        """The policy events not yet written, oldest first; the outbox is then empty."""
        with self._lock:
            out, self._outbox = self._outbox, []
            return out

    def seed(self, previous: PolicyVersion | None) -> None:
        """``previous`` given once the holder of the ledger has read it (after a restart, Q15).

        Before any load it is the last good version the next good load is compared with. A loader that
        loaded before the ledger was read starts over: what it queued is dropped and the next
        :meth:`current` loads again, so the ledger gets ``policy-loaded`` (and ``policy-changed`` when
        it differs from ``previous``) for the policy the next recorded decision uses. So the holder
        seeds before a decision is made, never between a decision and its record: a decision already
        made may have used what is dropped.
        """
        with self._lock:
            self._last_good = previous
            if self._result is not None:
                self._result = self._fingerprint = self._last_failed = None
                self._last_refused = self._refusal = None
                self._racy = {}
                self._outbox = []

    def _load(self, found: Fingerprint, since: int) -> None:
        """Load, and keep the fingerprint taken before it (a change during the load shows next call).
        ``since`` is the wall time taken before that fingerprint, so before any byte was read."""
        try:
            result = load(self._root, self._settings, compose=self._compose, gate=self._signing)
        except Exception as exc:  # the loader never raises into the engine (§8)
            result = _broken(self._root, self._settings, exc)
        previous = self._result
        result = self._without_signed_policy(previous, result)
        # A refused change leaves the snapshot in force alone (§5.5); a refusal with none held denies all.
        held = previous if isinstance(result, Refused) and isinstance(previous, Snapshot) else None
        self._result, self._fingerprint = held or result, found
        self._racy = _racy(found, result.files, since)
        self._note(previous, result, held)

    def _without_signed_policy(self, previous: Loaded | None, result: Loaded) -> Loaded:
        """A store that has ever held signed policy and now holds no policy files is a refused change, never
        the preset (§5.5; owner decision 2026-12-10). It was signed if a signed policy loaded in this
        process or the ledger has a ``policy-verified`` record; a store with neither history keeps the
        preset. A ledger that cannot be read fails closed."""
        if self._signing is None:
            return result
        if (isinstance(result, Snapshot) and result.signature is not None) or (
            isinstance(result, Failed) and result.signed
        ):
            self._signed_here = True
        if not isinstance(result, Snapshot) or result.source != "preset":
            return result
        try:
            if not (
                self._signed_here or (self._signing.ever_signed is not None and self._signing.ever_signed())
            ):
                return result
            why = SignatureError(
                "policy_unsigned",
                "this store has held signed policy and now holds no policy files, so the "
                f"{result.policy.posture} preset is not applied in its place",
                file=None,
            )
        except Exception as exc:  # whether the store was signed cannot be told: no policy is loaded
            why = SignatureError(
                "policy_unavailable",
                f"whether this store ever held signed policy cannot be read from its ledger "
                f"({type(exc).__name__}), so no policy is loaded",
                file=None,
            )
        try:
            required = self._signing.required_signers()
        except Exception:  # an unreadable reviewer count does not hide the refusal
            required = DEFAULT_REQUIRED
        return Refused(
            Unavailable(failure.unavailable_policy(result.policy.posture, result.policy.hash)),
            result.root,
            (LoadError(code=why.code, file=None, message=redact_text(why.message)),),
            result.files,
            result.manifest,
            result.extras,
            reason=why.code,
            attempted=PolicyVersion(version=result.policy.version, hash=result.policy.hash),
            required_signers=required,
        )

    def _racy_changed(self, now: int) -> bool:
        """Whether a racy file's bytes differ from the bytes loaded (or cannot be compared).

        ``now`` was read before this check reads any file. A file whose mtime is more than
        :data:`RACY_NS` before ``now`` cannot have been rewritten since with the same mtime without
        this read seeing it, so once it compares equal it is dropped: from then on stat alone decides.
        """
        for name, (digest, mtime) in list(self._racy.items()):
            if digest is None:
                return True
            try:
                data = (self._root.path / name).read_bytes()
            except OSError:
                return True
            if bytes_digest(data) != digest:
                return True
            if mtime < now - RACY_NS:
                del self._racy[name]
        return False

    def _note(self, previous: Loaded | None, result: Loaded, held: Snapshot | None = None) -> None:
        if isinstance(result, Refused):
            self._refusal = result
            key = f"{result.attempted.hash}:{result.reason}"
            if key != self._last_refused:
                self._last_refused = key
                in_force = (
                    None
                    if held is None
                    else PolicyVersion(version=held.policy.version, hash=held.policy.hash)
                )
                self._outbox.append(
                    PolicyRefused(
                        root_kind=self._root.kind,
                        attempted=result.attempted,
                        in_force=in_force,
                        required_signers=result.required_signers,
                        errors=listed_errors(result.errors),
                    )
                )
            return
        self._refusal = self._last_refused = None
        if isinstance(result, Failed):
            if result.policy.hash != self._last_failed:
                self._last_failed = result.policy.hash
                self._outbox.append(
                    PolicyLoadFailed(
                        root_kind=self._root.kind,
                        hash=result.policy.hash,
                        files=list(result.files),
                        errors=listed_errors(result.errors),
                    )
                )
            return
        self._last_failed = None
        now = PolicyVersion(version=result.policy.version, hash=result.policy.hash)
        if not isinstance(previous, Snapshot) or previous.policy.hash != now.hash:
            self._outbox.append(
                PolicyLoaded(
                    policy=result.policy,
                    source=result.source,
                    root_kind=self._root.kind,
                    files=list(result.files),
                    schema_=result.manifest.schema,
                    schema_digest=result.schema_digest,
                    pins=result.pins,
                    shadow_requested=result.manifest.shadow,
                )
            )
            if result.signature is not None:
                self._outbox.append(_verified(now, result.signature))
        if self._last_good is not None and self._last_good.hash != now.hash:
            signed = result.signature
            self._outbox.append(
                PolicyChanged(
                    from_=self._last_good,
                    to=now,
                    reviewed=signed is not None,
                    review="unsigned" if signed is None else signed.label,
                )
            )
        self._last_good = now


def _verified(now: PolicyVersion, signature: Verified) -> PolicyVerified:
    """The ``policy-verified`` event of a signed load (§8.1): the label and who signed."""
    return PolicyVerified(
        policy=now,
        content=signature.content,
        label=signature.label,
        required_signers=signature.required_signers,
        signers=[Signer(signer=s.signer, key_id=s.key_id) for s in signature.signers],
    )


#: Load errors listed in a ``policy-load-failed`` event and a reload reply. The rest are counted, one
#: entry per code, so a policy with thousands of bad rules still gives an event the ledger takes.
EVENT_ERRORS = 50
#: Characters of one listed error message; a longer one is cut and marked.
EVENT_MESSAGE_CHARS = 1000
_CUT = " [truncated]"


def listed_errors(errors: Sequence[LoadError]) -> list[LoadError]:
    """``errors`` as an event or a reply lists them: the first :data:`EVENT_ERRORS`, each message cut to
    :data:`EVENT_MESSAGE_CHARS`, then one entry per code that counts the errors left out.

    The messages were redacted when the errors were made, so a cut never lets a secret through.
    ``agentgovern check`` still lists every error.
    """
    kept = [
        e
        if len(e.message) <= EVENT_MESSAGE_CHARS
        else e.model_copy(update={"message": e.message[: EVENT_MESSAGE_CHARS - len(_CUT)] + _CUT})
        for e in errors[:EVENT_ERRORS]
    ]
    left: dict[str, int] = {}
    for e in errors[EVENT_ERRORS:]:
        left[e.code] = left.get(e.code, 0) + 1
    for code, count in left.items():
        kept.append(
            LoadError(
                code=code,
                message=f"{count} more {code} errors are not listed ({len(errors)} errors in all); "
                "agentgovern check lists every one",
            )
        )
    return kept


def _racy(found: Fingerprint, files: Sequence[FileDigest], since: int) -> dict[str, tuple[str | None, int]]:
    """The policy files of ``found`` whose mtime is within :data:`RACY_NS` of ``since``, with the
    digest of the bytes loaded (None when the load did not read the file: it is then read again)."""
    loaded = {f.path: f.sha256 for f in files}
    return {
        name: (loaded.get(name), mtime)
        for name, _size, mtime, _inode in found[1:]
        if mtime >= since - RACY_NS and policy_name(name)
    }


def policy_name(name: str) -> bool:
    """Whether the loader reads an entry of this name in a policy root (``uninstall`` asks it too)."""
    return not name.startswith(".") and (name in (MANIFEST, TOOLS) or name.endswith(RULES_SUFFIX))


def _for_engine(result: Loaded | None) -> Snapshot | Unavailable:
    if isinstance(result, Failed):
        return result.unavailable
    if result is None:  # pragma: no cover - _load always sets a result
        raise RuntimeError("no policy load has run")
    return result


def _broken(root: PolicyRoot, settings: Settings, exc: Exception) -> Failed:
    error = LoadError(
        code="engine_unavailable",
        message=redact_text(f"the policy loader failed ({type(exc).__name__})"),
    )
    unavailable = Unavailable(failure.unavailable_policy(settings.posture), "engine_unavailable")
    return Failed(unavailable, root, (error,), ())


# ---- one loader per store -------------------------------------------------------------------------

_OPENED: dict[Path, PolicyLoader] = {}
_OPENED_LOCK = threading.Lock()


def open_source(
    store: Path, settings: Settings, env: Mapping[str, str], *, signed: bool = True
) -> PolicyLoader:
    """The policy source for ``store``. ``env`` carries ``AGENTGOVERN_POLICY_PATH`` (§9.1).

    Policy files load only with the signatures signed policy needs (G40), judged by reviewer keys of the
    user overlay under ``AGENTGOVERN_HOME`` (or ``~/.agentgovern``) with the reviewer count of the user
    config and the environment (decision C9). ``signed=False`` is a seam for tests of what the loader does
    with content; nothing in the product passes it.
    """
    gate = signing_gate(store, env) if signed else None
    loader = PolicyLoader(resolve_root(store=store, env=env), settings, signing=gate)
    with _OPENED_LOCK:
        _OPENED[store] = loader
    return loader


def pending_events(store: Path) -> list[EventPayload]:
    """Drain the policy events of the loader opened for ``store``; the ledger holder writes them."""
    with _OPENED_LOCK:
        loader = _OPENED.get(store)
    return loader.drain_events() if loader is not None else []


def reload_all() -> None:
    """Force a read of every opened policy root (``agentgovern reload``, SIGHUP)."""
    with _OPENED_LOCK:
        loaders = list(_OPENED.values())
    for loader in loaders:
        loader.reload()
