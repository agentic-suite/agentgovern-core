"""On-disk store layout and file modes (0.12, PRD 14 §10a and §11, RE-6).

Rules:

- Which store: ``--home`` flag, then ``AGENTGOVERN_HOME``, then the nearest ``.agentgovern/``
  directory at or above the working directory, then ``~/.agentgovern/``. Resolution is a pure
  function; the caller passes the environment.
- Directories are created ``0700`` with ``os.mkdir`` and files ``0600`` with ``os.open``
  (``O_CREAT | O_EXCL``), under a restrictive umask, and the mode is verified with ``stat``.
  M0 creates ``logs/``, ``registry/`` and ``install/`` eagerly; every other directory is
  created lazily by the milestone that uses it.
- One store belongs to one OS user: the user that owns its directory. A store owned by another uid
  is refused with ``store_not_owned`` before anything in it is read or written (AP-79, 0.1.0).
  Nothing is changed to make it work: no chown, no chmod, no fallback to another store.
- Existing modes are never changed. ``check_modes`` reports loose or foreign-owned entries with
  the exact ``chmod`` line, and the caller decides (``doctor`` warns, RE-6).
- A path component derived from an identifier must match ``^[a-zA-Z0-9_-]+$`` first.
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import tempfile
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from agentgovern.errors import AgentgovernError

DIR_MODE = 0o700
FILE_MODE = 0o600
_UMASK = 0o077

#: The process umask is one value shared by every thread. Two threads that each save it, set it and put it
#: back can interleave and leave it changed for good (the second "restore" writes the first one's mask).
#: Every umask change in agentgovern goes through :func:`hold_umask` and :func:`release_umask`, which hold
#: this lock for the whole change, so changes never interleave. Re-entrant: a holder may nest.
_UMASK_LOCK = threading.RLock()


def hold_umask(mask: int) -> int:
    """Take the umask lock and set ``mask``; return the old mask for :func:`release_umask` (in a finally)."""
    _UMASK_LOCK.acquire()
    try:
        return os.umask(mask)
    except BaseException:
        _UMASK_LOCK.release()
        raise


def release_umask(old: int) -> None:
    """Put back the mask :func:`hold_umask` returned, and release the lock."""
    try:
        os.umask(old)
    finally:
        _UMASK_LOCK.release()


_IDENT = re.compile(r"[a-zA-Z0-9_-]+", re.ASCII)

# PRD 14 §10a top-level directories, plus logs/ (X-1), install/ (design base §8.3, Q11) and keys/
# (published public keys, design ledger Q14b).
STORE_DIRS: tuple[str, ...] = (
    "ledger",
    "index",
    "rejects",
    "spool",
    "registry",
    "policy",
    "approvals",
    "credentials",
    "secrets",
    "keys",
    "stops",
    "receipts",
    "evidence",
    "lineage",
    "journal",
    "rehearsals",
    "attack",
    "manifests",
    "snapshots",
    "canaries",
    "exports",
    "logs",
    "install",
)
M0_DIRS: tuple[str, ...] = ("logs", "registry", "install")

StoreSource = Literal["flag", "env", "project", "user"]


@dataclass(frozen=True)
class StoreResolution:
    path: Path
    source: StoreSource


@dataclass(frozen=True)
class ModeFinding:
    path: Path
    mode: int
    expected: int
    fix: str


def resolve_store(*, flag: Path | None, env: Mapping[str, str], cwd: Path, home: Path) -> StoreResolution:
    """Pick the store: flag > AGENTGOVERN_HOME > nearest project .agentgovern/ > ~/.agentgovern/."""
    if flag is not None:
        return StoreResolution(flag, "flag")
    env_home = env.get("AGENTGOVERN_HOME", "")
    if env_home:
        return StoreResolution(Path(env_home), "env")
    for directory in (cwd, *cwd.parents):
        candidate = directory / ".agentgovern"
        if candidate.is_dir():
            return StoreResolution(candidate, "project")
    return StoreResolution(home / ".agentgovern", "user")


def is_safe_identifier(value: str) -> bool:
    """True when ``value`` matches ``[a-zA-Z0-9_-]+`` (the one identifier rule, PRD 14 §11)."""
    return _IDENT.fullmatch(value) is not None


def safe_identifier(value: str) -> str:
    if not is_safe_identifier(value):
        raise AgentgovernError(
            "identifier_invalid",
            what="An identifier used in a store path is not valid",
            now="Only letters, digits, underscore and hyphen are allowed, so nothing was touched",
            next_step="Use an identifier that matches [a-zA-Z0-9_-]+",
        )
    return value


def store_subpath(store: Path, *parts: str) -> Path:
    return store.joinpath(*(safe_identifier(p) for p in parts))


def _unwritable(path: Path, why: str) -> AgentgovernError:
    return AgentgovernError(
        "store_unwritable",
        what=f"The store path {path} cannot be written ({why})",
        now="Nothing was changed",
        next_step="Pick a writable directory with --home or AGENTGOVERN_HOME",
    )


#: What to do about ``store_not_owned``: the one store every user can make for themselves (AP-79).
OWN_STORE_FIX = "Use your own store with `export AGENTGOVERN_HOME=~/.agentgovern`"


def _owner_label(uid: int) -> str:
    """``uid 501 (alice)``, or ``uid 501`` when the uid has no name."""
    try:
        import pwd  # noqa: PLC0415 - POSIX only

        return f"uid {uid} ({pwd.getpwuid(uid).pw_name})"
    except (ImportError, KeyError, OverflowError):
        return f"uid {uid}"


def store_owner_error(store: Path, uid: int | None = None) -> AgentgovernError | None:
    """``store_not_owned`` when the store directory exists and another uid owns it, else ``None``.

    ``uid`` is the caller's uid; it defaults to the process uid, and tests pass one. A store that is not
    there, or not a directory, is not this check's to report. root is one more uid: it may run its own
    store and is refused another user's (AP-79). Nothing is read or changed.
    """
    caller = _current_uid() if uid is None else uid
    try:
        info = store.stat()
    except OSError:
        return None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid == caller:
        return None
    return AgentgovernError(
        "store_not_owned",
        what=f"The store {store} belongs to {_owner_label(info.st_uid)}, not to you (uid {caller})",
        now="Nothing was read or written",
        next_step=OWN_STORE_FIX,
    )


def check_store_owner(store: Path, uid: int | None = None) -> None:
    """Raise ``store_not_owned`` (exit 4) when another uid owns the store directory (AP-79).

    Every path that opens or creates a store runs this first: :func:`ensure_store`, :func:`ensure_dir`,
    ``verify``, ``doctor``, the approve commands and the library.
    """
    error = store_owner_error(store, uid)
    if error is not None:
        raise error


def _expected_ok(path: Path, want: int) -> bool:
    return stat.S_IMODE(path.lstat().st_mode) == want


def _verify(path: Path, want: int) -> None:
    if not _expected_ok(path, want):
        raise AgentgovernError(
            "store_mode_loose",
            what=f"{path} was created with a mode other than {want:o}",
            now="The entry was left as created and nothing else was written",
            next_step=f"Run chmod {want:o} {shlex.quote(str(path))} and try again",
        )


def make_private_dir(path: Path) -> None:
    """Create one 0700 directory (never recursive); the only private-directory creator."""
    old = hold_umask(_UMASK)
    try:
        os.mkdir(path, DIR_MODE)
        _verify(path, DIR_MODE)
    except OSError as exc:
        raise _unwritable(path, exc.strerror or "mkdir failed") from exc
    finally:
        release_umask(old)


def _refuse_link(path: Path) -> os.stat_result | None:
    """``lstat`` the path: ``None`` if missing, refuse a symlink or anything that is not a plain entry."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _unwritable(path, exc.strerror or "lstat failed") from exc
    if stat.S_ISLNK(info.st_mode):
        raise _unwritable(path, "it is a symbolic link, which agentgovern does not follow")
    return info


def _require_dir(path: Path) -> bool:
    """True if ``path`` is an existing real directory, False if missing; refuse links and non-directories."""
    info = _refuse_link(path)
    if info is None:
        return False
    if not stat.S_ISDIR(info.st_mode):
        raise _unwritable(path, "it exists and is not a directory")
    return True


def ensure_store(store: Path, *, uid: int | None = None) -> None:
    """Create the store and the M0 directories if missing; existing entries are left as they are.

    The store and every directory below it must be real directories: a symbolic link is refused. A store
    another uid owns is refused first with ``store_not_owned`` (AP-79); ``uid`` is the caller's, for tests.
    """
    check_store_owner(store, uid)
    if _require_dir(store):
        if not os.access(store, os.W_OK | os.X_OK):
            raise _unwritable(store, "it is not writable")
    else:
        old = hold_umask(_UMASK)
        try:
            store.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _unwritable(store, exc.strerror or "mkdir failed") from exc
        finally:
            release_umask(old)
        make_private_dir(store)
    for name in M0_DIRS:
        ensure_dir(store, name)


def ensure_dir(store: Path, name: str, *, uid: int | None = None) -> Path:
    """Create one known store directory lazily and return its path. A symbolic link is refused.

    A store another uid owns is refused with ``store_not_owned`` (AP-79).
    """
    if name not in STORE_DIRS:
        raise AgentgovernError(
            "identifier_invalid",
            what=f"{name!r} is not a store directory",
            now="Nothing was created",
            next_step="Use one of the directory names in PRD 14 §10a",
        )
    check_store_owner(store, uid)
    _require_dir(store)
    path = store / name
    if not _require_dir(path):
        make_private_dir(path)
    return path


def fsync_dir(path: Path) -> None:
    """Make the entries of one directory (a create, link or rename) durable."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_private_subdir(path: Path) -> Path:
    """A real 0700 directory at ``path``, made if missing; a link, a file or a loose mode is refused."""
    if not _require_dir(path):
        make_private_dir(path)
        fsync_dir(path.parent)
        return path
    mode = stat.S_IMODE(path.lstat().st_mode)
    if mode != DIR_MODE:
        raise AgentgovernError(
            "store_mode_loose",
            what=f"{path} has mode {mode:o}, not {DIR_MODE:o}",
            now="Nothing was written into it",
            next_step=f"Run chmod {DIR_MODE:o} {shlex.quote(str(path))} and try again",
        )
    return path


def create_file(path: Path, data: bytes) -> None:
    """Create a new 0600 file; never overwrites (O_EXCL) and never follows a link (O_NOFOLLOW)."""
    old = hold_umask(_UMASK)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, FILE_MODE)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _verify(path, FILE_MODE)
    except OSError as exc:
        raise _unwritable(path, exc.strerror or "create failed") from exc
    finally:
        release_umask(old)


def create_file_atomic(path: Path, data: bytes) -> None:
    """Publish a new 0600 file that is either absent or whole; never overwrites.

    The bytes go to a temp file in the same directory, are fsynced, and the temp file is hard-linked to
    ``path`` (a link fails when ``path`` exists, a rename would replace it); then the directory is
    fsynced. Raises ``FileExistsError`` when ``path`` exists and ``OSError`` (``errno`` kept, so the
    caller can tell a full disk) when the write fails. A kill can leave only a ``.<name>.*`` temp file.
    """
    old = hold_umask(_UMASK)
    tmp_name = ""
    try:
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(tmp_name, path)
        _verify(path, FILE_MODE)
    finally:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)
        release_umask(old)
    fsync_dir(path.parent)


def write_file_atomic(path: Path, data: bytes) -> None:
    """Write via a 0600 temp file in the same directory, then os.replace."""
    info = _refuse_link(path)
    if info is not None and not stat.S_ISREG(info.st_mode):
        raise _unwritable(path, "it exists and is not a regular file")
    old = hold_umask(_UMASK)
    tmp_name = ""
    try:
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        _verify(path, FILE_MODE)
        fsync_dir(path.parent)
    except OSError as exc:
        if tmp_name:
            Path(tmp_name).unlink(missing_ok=True)
        raise _unwritable(path, exc.strerror or "write failed") from exc
    finally:
        release_umask(old)


def _current_uid() -> int:
    return os.getuid()


def _walk(store: Path) -> Iterator[Path]:
    yield store
    for current, dirs, files in os.walk(store, followlinks=False):
        base = Path(current)
        for name in (*dirs, *files):
            yield base / name


def check_modes(store: Path) -> list[ModeFinding]:
    """Report entries that are not owner-only or not ours. Never changes anything."""
    if not store.is_dir():
        return []
    uid = _current_uid()
    findings: list[ModeFinding] = []
    for path in _walk(store):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            continue
        mode = stat.S_IMODE(info.st_mode)
        expected = DIR_MODE if stat.S_ISDIR(info.st_mode) else FILE_MODE
        if info.st_uid != uid:
            findings.append(
                ModeFinding(path, mode, expected, f"entry is owned by uid {info.st_uid}, not {uid}: {path}")
            )
        elif mode != expected:
            findings.append(ModeFinding(path, mode, expected, f"chmod {expected:o} {shlex.quote(str(path))}"))
    return findings
