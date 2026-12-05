"""Capture and scrub Claude Code hook payloads for the golden corpus (2.17, IN-83, design/intake.md §19).

The owner runs this once, locally, by hand. It never runs in CI and needs no API key. This tool does
not start Claude Code and does not touch ``~/.claude``.

Usage::

    capture_harness.py install   <throwaway-project> --out <raw-dir>
    (open Claude Code in that project and work through ``capture_harness.py script``)
    capture_harness.py uninstall <throwaway-project>
    capture_harness.py scrub     <raw-dir> --project <throwaway-project> --harness-version <x.y.z>
    capture_harness.py script

``install`` writes only ``<project>/.claude/settings.local.json`` and refuses a project that already has
one, the home directory or any directory above it, a raw dir inside this repository, and a raw
dir that exists and is not empty. Raw payloads
are unscrubbed and stay in ``<raw-dir>``; delete it after ``scrub``. ``scrub`` writes into
``tests/fixtures/harness/claude_code/<harness-version>/`` only after the scrubbed output passes the
canary scan and, when it is installed, gitleaks. Nothing unscrubbed is written to the corpus.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CORPUS_ROOT = ROOT / "tests" / "fixtures" / "harness"
HARNESS = "claude_code"
TOOL_VERSION = "1"
FAKE_PROJECT = "/home/user/project"
FAKE_HOME = "/home/user"
FAKE_TEMP = "/tmp"  # noqa: S108 - a fake path written into scrubbed text, never opened
PLACEHOLDER = "<content>"

#: Free-text keys: the value becomes the fixed placeholder (§19: content -> placeholders).
CONTENT_KEYS = frozenset(
    {
        "prompt",
        "last_assistant_message",
        "compact_summary",
        "custom_instructions",
        "message",
        "content",
        "old_string",
        "new_string",
        "new_source",
        "stdout",
        "stderr",
        "error",
        "text",
        "description",
        "subject",
        "body",
        # AskUserQuestion (seen in the 2.1.337 capture, #244): every string under these is content
        "question",
        "questions",
        "header",
        "label",
        "answers",
    }
)
#: ``SessionEnd.reason`` is an enum the adapter reads; every other ``reason`` is free text.
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_OTHER_HOME = re.compile(r"/(?:Users|home)/(?!user(?:/|$))[^/\s\"']+")
_TRANSCRIPT = re.compile(r"[^\s\"']*/\.claude/projects/[^/\s\"']+/")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
#: A key that looks like a field name. Any other key is content: AskUserQuestion keys its answers by the
#: question text (#244).
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
#: A temp path at a path boundary. Its machine-specific parts (user id, session numbers) are faked.
_TEMP = re.compile(r"(?<![\w./-])(?:/private)?/(?:tmp|var/folders)((?:/[^/\s\"']+)+)")
#: What the scan refuses after the scrub: a temp root the scrub always rewrites.
_REAL_TEMP = re.compile(r"/private/(?:tmp|var)/|/var/folders/")
_ID_PREFIX = re.compile(r"^([A-Za-z]+_)(.+)$")


class ScrubError(Exception):
    """The output cannot be written safely; nothing was written to the corpus."""


def _fake_chars(rest: str, n: int) -> str:
    """Same shape as ``rest`` (digits, upper, lower, separators), content from a fixed stream."""
    stream = hashlib.sha256(f"agentgovern-fake-{n}".encode()).hexdigest()
    out: list[str] = []
    for i, ch in enumerate(rest):
        pick = stream[i % len(stream)]
        if ch.isdigit():
            out.append(str(int(pick, 16) % 10))
        elif ch.isalpha():
            letter = "abcdefghijklmnop"[int(pick, 16)]
            out.append(letter.upper() if ch.isupper() else letter)
        else:
            out.append(ch)
    return "".join(out)


class Scrubber:
    """Shape-preserving scrub of one hook payload. Same real value -> same fake, across payloads."""

    def __init__(self, project: Path | None = None, home: Path | None = None) -> None:
        self.roots: list[str] = []
        if project is not None:
            self.roots = sorted({str(project), str(project.resolve())}, key=len, reverse=True)
        self.homes = sorted({str(h) for h in (home, Path.home()) if h is not None}, key=len, reverse=True)
        self.ids: dict[str, str] = {}
        self.keys: dict[str, str] = {}

    def fake_key(self, key: str) -> str:
        """A content key becomes ``<content-N>``: same key -> same N, different keys stay different."""
        if key not in self.keys:
            self.keys[key] = f"<content-{len(self.keys) + 1}>"
        return self.keys[key]

    def _temp(self, match: re.Match[str]) -> str:
        """``/tmp`` plus the segments, each one holding a digit faked. Uuids are left to the uuid pass,
        so a uuid gets the same fake inside and outside a temp path."""
        parts = match.group(1).split("/")[1:]
        kept = (self.fake_id(p) if any(c.isdigit() for c in p) and not _UUID.search(p) else p for p in parts)
        return FAKE_TEMP + "/" + "/".join(kept)

    def fake_id(self, value: str) -> str:
        if value not in self.ids:
            n = len(self.ids) + 1
            if _UUID.fullmatch(value):
                self.ids[value] = f"00000000-0000-4000-8000-{n:012d}"
            elif m := _ID_PREFIX.match(value):
                self.ids[value] = m.group(1) + _fake_chars(m.group(2), n)
            else:
                self.ids[value] = _fake_chars(value, n)
        return self.ids[value]

    def text(self, value: str) -> str:
        """Paths, then embedded uuids, then the product redactor, for a string that is kept."""
        from agentgovern.redact import DEFAULT  # noqa: PLC0415 - only the scrubbing paths need it

        out = _TRANSCRIPT.sub(f"{FAKE_HOME}/.claude/projects/p/", value)
        for root in self.roots:
            out = out.replace(root, FAKE_PROJECT)
        for home in self.homes:
            if home not in ("/", ""):
                out = out.replace(home, FAKE_HOME)
        out = _OTHER_HOME.sub(FAKE_HOME, out)
        out = _TEMP.sub(self._temp, out)
        out = _UUID.sub(lambda m: self.fake_id(m.group(0)), out)
        return DEFAULT.text(out).value

    def scrub(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._mapping(payload, payload.get("hook_event_name"), in_response=False)

    def _mapping(self, value: Mapping[str, Any], event: object, *, in_response: bool) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in value.items():
            if not _FIELD.fullmatch(k):  # a key that is text, not a field name: key and value are content
                out[self.fake_key(k)] = self._walk(k, v, event, in_response=True)
                continue
            inner = in_response or k == "tool_response" or k in CONTENT_KEYS
            out[k] = self._walk(k, v, event, in_response=inner)
        return out

    def _walk(self, key: str, value: Any, event: object, *, in_response: bool) -> Any:  # noqa: ANN401
        if isinstance(value, Mapping):
            return self._mapping(value, event, in_response=in_response)
        if isinstance(value, list):
            return [self._walk(key, v, event, in_response=in_response) for v in value]
        if not isinstance(value, str):
            return value
        if key == "id" or key.endswith("_id"):
            return self.fake_id(value)
        if in_response or key in CONTENT_KEYS or (key == "reason" and event != "SessionEnd"):
            return PLACEHOLDER
        return self.text(value)


# ---- scans ----------------------------------------------------------------------------------------


def canary_markers() -> list[str]:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tests.canary import CANARIES  # noqa: PLC0415

    return [c.marker for c in CANARIES]


def scan(directory: Path, *, no_gitleaks: bool = False) -> list[str]:
    """Problems in a directory of scrubbed files: a canary marker, or a gitleaks finding.

    Fails closed: without ``gitleaks`` installed that is a problem too, unless ``no_gitleaks`` is set
    (``--no-gitleaks``), which runs the canary scan only and prints a warning (M2-CR-CONF-13, design §19).
    """
    problems: list[str] = []
    markers = canary_markers()
    for path in sorted(directory.rglob("*.json")):
        text = path.read_text(encoding="utf-8")
        problems += [f"{path.name}: canary marker {m}" for m in markers if m in text]
        # personal paths are not secrets, so gitleaks and the canaries pass them (#244)
        if _OTHER_HOME.search(text):
            problems.append(f"{path.name}: a real home path")
        if _REAL_TEMP.search(text):
            problems.append(f"{path.name}: a real temp path")
    exe = shutil.which("gitleaks")
    if exe is None:
        if no_gitleaks:
            print(
                "capture_harness: WARNING: gitleaks is not installed and --no-gitleaks was passed; "
                "only the canary scan ran. Run gitleaks yourself before committing the corpus.",
                file=sys.stderr,
            )
        else:
            problems.append(
                "gitleaks is not installed; install it, or pass --no-gitleaks to scan canaries only"
            )
    else:
        done = subprocess.run(
            [exe, "dir", str(directory), "--no-banner", "--redact"],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            problems.append(f"gitleaks exit {done.returncode}: {done.stdout.strip() or done.stderr.strip()}")
    return problems


# ---- scrub a raw capture into the corpus --------------------------------------------------------------


def _case_name(payload: Mapping[str, Any], seq: int) -> str:
    tool = payload.get("tool_name")
    base = re.sub(r"[^a-z0-9]+", "-", str(tool).lower()).strip("-") if isinstance(tool, str) else "case"
    return f"{base}-{seq:02d}"


def build_corpus(  # noqa: PLR0913 - keyword-only options
    raw_dir: Path,
    dest: Path,
    *,
    project: Path | None,
    home: Path | None = None,
    meta: dict[str, Any],
    no_gitleaks: bool = False,
) -> int:
    """Scrub ``raw_dir`` into ``dest`` (written whole, or not at all). Returns the case count."""
    from agentgovern.intake.claude_code.adapter import ADAPTER  # noqa: PLC0415
    from agentgovern.testing.conformance import expected_case  # noqa: PLC0415

    if dest.exists():
        raise ScrubError(f"{dest} already exists; remove it or pick another harness version")
    raws = sorted(raw_dir.glob("*.json"))
    if not raws:
        raise ScrubError(f"no raw payloads in {raw_dir}")
    scrubber = Scrubber(project, home)
    seen: dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix="agentgovern-corpus-") as tmp:
        stage = Path(tmp) / "stage"
        for path in raws:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise ScrubError(f"{path.name} is not JSON") from exc
            if not isinstance(payload, dict) or not isinstance(payload.get("hook_event_name"), str):
                raise ScrubError(f"{path.name} is not a hook payload")
            clean = scrubber.scrub(payload)
            event = clean["hook_event_name"]
            seen[event] = seen.get(event, 0) + 1
            name = _case_name(clean, seen[event])
            raw = json.dumps(clean, indent=2, sort_keys=True).encode() + b"\n"
            case_dir = stage / event
            case_dir.mkdir(parents=True, exist_ok=True)
            (case_dir / f"{name}.input.json").write_bytes(raw)
            expected = expected_case(ADAPTER, raw)
            (case_dir / f"{name}.expected.json").write_text(
                json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        (stage / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        problems = scan(stage, no_gitleaks=no_gitleaks)
        if problems:
            raise ScrubError("the scrubbed output was not written:\n  " + "\n  ".join(problems))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(stage), str(dest))
    return sum(seen.values())


# ---- install / uninstall / record -----------------------------------------------------------------------


def _settings(project: Path) -> Path:
    return project / ".claude" / "settings.local.json"


def _check_project(project: Path) -> Path:
    resolved = project.resolve()
    home = Path.home().resolve()
    if resolved == home or resolved in home.parents or resolved == Path(resolved.anchor):
        raise ScrubError(f"{project} is the home directory or above it; give a throwaway project")
    return resolved


def install(project: Path, out: Path) -> Path:
    """Write the capture hooks into a throwaway project. Refuses an existing settings file."""
    from agentgovern.intake.claude_code.events import EVENTS  # noqa: PLC0415

    project = _check_project(project)
    out = out.resolve()
    if out == ROOT or ROOT in out.parents:
        raise ScrubError("the raw dir holds unscrubbed payloads and must be outside this repository")
    target = _settings(project)
    if target.exists():
        raise ScrubError(f"{target} already exists; use a fresh throwaway project")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ScrubError(f"{out} exists and is not empty; give a new raw dir")
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o700)
    command = shlex.join([sys.executable, "-I", str(Path(__file__).resolve()), "record", "--out", str(out)])
    entry = {"hooks": [{"type": "command", "command": command}]}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"hooks": {name: [entry] for name in EVENTS}}, indent=2) + "\n")
    return target


def uninstall(project: Path) -> bool:
    """Remove the capture hooks. Deletes the settings file only if this tool wrote it."""
    target = _settings(_check_project(project))
    if not target.is_file() or "capture_harness.py record" not in target.read_text(encoding="utf-8"):
        return False
    target.unlink()
    with contextlib.suppress(OSError):  # Claude Code may have written other files there
        target.parent.rmdir()
    return True


def record(out: Path, stdin: bytes) -> Path:
    """The hook: keep the raw payload, write nothing to stdout. Always succeeds for the harness."""
    out.mkdir(parents=True, exist_ok=True)
    seq = len(list(out.glob("*.json"))) + 1
    while True:  # hooks for parallel tool calls run at once: take the next free name, never overwrite
        path = out / f"{seq:04d}.json"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            seq += 1
            continue
        with os.fdopen(fd, "wb") as handle:
            handle.write(stdin)
        return path


SESSION_SCRIPT = (
    "Start Claude Code in the throwaway project with `claude --permission-mode default` (not auto mode:",
    "it asks instead of prompting, so no permission events are sent). One session, in this order.",
    "Name the tool in every prompt; otherwise the model may use Bash for the same job (#244).",
    "1. Use the Bash tool to run `ls -la` and `git status`.",
    "2. Use the Write tool to create notes.txt, the Read tool to read it, the Edit tool to change one",
    "   line, then the Glob tool and the Grep tool to find it.",
    "3. Use the WebFetch tool on https://example.com and the WebSearch tool once.",
    "4. Use the Agent tool to start a subagent that lists the files; use the TodoWrite tool (or the",
    "   Task tools) to keep a todo list.",
    "5. Ask for a Bash command that needs permission; deny the prompt once, then allow one.",
    "6. Run /compact, then use the Read tool on a file that does not exist.",
    "7. Let it go idle for the notification, then /exit.",
    "8. Run `claude --continue --permission-mode default`, send one short prompt, then /exit (resume).",
    "Then: capture_harness.py uninstall <project>, and capture_harness.py scrub <raw-dir> ...",
)


def main(argv: list[str]) -> int:
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="capture_harness")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("install", "uninstall"):
        p = sub.add_parser(name)
        p.add_argument("project", type=Path)
        if name == "install":
            p.add_argument("--out", type=Path, required=True)
    sub.add_parser("script")
    rec = sub.add_parser("record")
    rec.add_argument("--out", type=Path, required=True)
    sc = sub.add_parser("scrub")
    sc.add_argument("raw_dir", type=Path)
    sc.add_argument("--project", type=Path, required=True)
    sc.add_argument("--harness-version", required=True)
    sc.add_argument(
        "--no-gitleaks",
        action="store_true",
        help="scan canaries only when gitleaks is not installed (prints a warning)",
    )
    sc.add_argument("--corpus-root", type=Path, default=CORPUS_ROOT)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "record":
            record(args.out, sys.stdin.buffer.read())
            return 0
        if args.cmd == "script":
            print("\n".join(SESSION_SCRIPT))
            return 0
        if args.cmd == "install":
            print(f"installed capture hooks in {install(args.project, args.out)}")
            return 0
        if args.cmd == "uninstall":
            print("removed" if uninstall(args.project) else "nothing to remove")
            return 0
        if not _VERSION.match(args.harness_version):
            raise ScrubError(f"harness version {args.harness_version!r} must be a plain name, e.g. 2.1.295")
        meta = {
            "captured_at": _now(),
            "harness_version": args.harness_version,
            "os": f"{platform.system().lower()}-{platform.machine()}",
            "capture_tool_version": TOOL_VERSION,
            "scrubbed": True,
            "source": "captured",
        }
        dest = args.corpus_root / HARNESS / args.harness_version
        count = build_corpus(
            args.raw_dir, dest, project=args.project, meta=meta, no_gitleaks=args.no_gitleaks
        )
        print(f"wrote {count} cases to {dest}; review the diff before committing")
        return 0
    except ScrubError as exc:
        print(f"capture_harness: {exc}", file=sys.stderr)
        return 1


def _now() -> str:
    from datetime import UTC, datetime  # noqa: PLC0415

    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
