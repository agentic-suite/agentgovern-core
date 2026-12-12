# State layout

Where agentgovern keeps its files, how it picks the store, and what `init`, `uninstall` and `doctor` do with it. Source: `src/agentgovern/layout.py`, `install.py`, `doctor.py` and `service/socket.py`. Data model: [PRD 14 §10a](../prd/14-data-model.md).

## Which store

Resolved in this order. The first match wins.

| # | Source | Shown by `doctor` as |
|---|---|---|
| 1 | `--home <path>` flag | `flag` |
| 2 | `AGENTGOVERN_HOME`, if set and not empty | `env` |
| 3 | the nearest `.agentgovern/` directory at or above the working directory | `project` |
| 4 | `~/.agentgovern/` | `user` |

In M0 no command accepts `--home`, so level 1 is not reachable from the command line. `init` and `uninstall` always use `<working directory>/.agentgovern/`, whatever `AGENTGOVERN_HOME` says.

`doctor` shows the chosen path and its source in the `store.resolved` check.

## One store, one OS user

A store belongs to the OS user that owns its directory (AP-79). Only that user's processes open it, write it, serve it or answer its requests. Two users on one host each have their own store. This is the 0.1.0 shape. Several people sharing one store through the daemon come after 0.1.0.

Every command that opens or creates a store checks the owner first. If the store directory exists and its owner is not the user running the command, the command stops with `store_not_owned` (exit 4), before it reads or writes anything:

```
The store /srv/app/.agentgovern belongs to uid 501 (alice), not to you (uid 502). Nothing was read or written. Use your own store with `export AGENTGOVERN_HOME=~/.agentgovern`.
```

The owner's name comes from the password database; if the uid has none, only the uid is shown. The check changes nothing on disk: no `chown`, no `chmod`, and no fallback to another store. Which commands check:

| Path | Where |
|---|---|
| Creating or opening a store, or one of its directories | `ensure_store`, `ensure_dir`: `init`, the registry, the ledger writer, the approval store, the library (`ask`, `evaluate`) |
| Reading a store | `verify`, `rejects`, `audit query`, and every command that loads policy settings (`policy check`, `posture`, `explain`, `policy sign`, `policy init`) |
| Approval commands | `pending`, `approve`, `deny`, before the daemon is asked anything |
| `doctor` | the `store.owner` check (below) |

root is one more uid. root may use its own store, and root opening another user's store is refused too, so `sudo agentgovern ...` cannot read or answer for another user. Use `sudo -u <owner>` instead.

### Two users on one host

The store choice above can send two users to one store. Three ways it happens, and the fix for each:

| Case | Why they meet | Fix for the second user |
|---|---|---|
| A shared checkout | both work in `/srv/app`, which holds `.agentgovern/`, so level 3 picks it for both | `export AGENTGOVERN_HOME=~/.agentgovern`, or pass `--home ~/.agentgovern` |
| An explicit path | `--home` or `AGENTGOVERN_HOME` names another user's store | point it at a directory you own |
| `sudo` | root's uid is not the owner's | run as the owner |

The first user keeps `.agentgovern/` in the checkout; the second works in their own store. Neither store holds anything of the other's. The daemon socket is per user too (see [Sockets and the runtime directory](#sockets-and-the-runtime-directory)), and every connection must come from the daemon's own uid. The terminal answers only for the OS user and a TTY that user owns ([channels.md](channels.md#who-can-answer-in-010)).

Proved two ways: unit tests inject the uid on every open path (`tests/test_store_owner.py`), and the `two-users` job in `.github/workflows/ci.yml` makes a real second Linux user try to use the first user's store.

## Directory tree

Every directory is `0700` and every file is `0600`.

```
.agentgovern/  (or $AGENTGOVERN_HOME, or ~/.agentgovern/)
  config.toml        written by init
  high-water         wall-time high-water mark; written by the clock guard, not by init
  install/           created by init; the backup of what init changed
    manifest.json
    files/<n>        prior bytes of each file init modified
  logs/              created by init; agentgovern.log, rotated at 10 MiB, 5 backups
  registry/          created by init; registry.db (SQLite)
  ledger/  index/  rejects/  spool/  policy/  approvals/  credentials/  secrets/
  stops/  receipts/  evidence/  lineage/  journal/  rehearsals/  attack/
  manifests/  snapshots/  canaries/  exports/      not created in M0
```

The directories in the last two lines are known to the layout code, so a later milestone can create each one lazily. M0 creates only `logs/`, `registry/` and `install/` (and `install/files/`), plus the store itself.

The log never holds content or secrets. Every line is redacted first.

## Modes

| Rule | Detail |
|---|---|
| Created directories | `0700`, made with `mkdir` under umask `077`, then verified |
| Created files | `0600`, made with `O_CREAT | O_EXCL`, then verified; an existing file is never overwritten by create |
| Updated files | written to a `0600` temp file in the same directory, flushed, then renamed over the target |
| Wrong mode after create | stops with `store_mode_loose` and the exact `chmod` line |
| Existing entries | their modes are never changed. They are reported. |
| Path parts built from an id | must match `^[a-zA-Z0-9_-]+$`, else `identifier_invalid` |

## What doctor reports

`doctor` only looks. It never creates the store, the runtime directory or the high-water file, and never runs `chmod`.

| Check | `ok` | `warn` | `fail` |
|---|---|---|---|
| `config.loads` | config loads; shows the digest | | config error; shows its message |
| `store.resolved` | shows path and source | | |
| `store.owner` | the store is yours, or does not exist yet | | another uid owns the store (`store_not_owned`); gives the `export AGENTGOVERN_HOME=~/.agentgovern` line. The checks that read inside the store (`store.modes`, `keys.files`, `keys.ledger`, `ledger.chain`, `clock.skew`, `hooks.claude_code.drift`) are shown as `warn` with "not run" and the config is not loaded, so nothing of the other user's store is read |
| `store.writable` | writable, or not created yet and the nearest existing parent is writable | | exists and is not a directory; not writable; parent not writable |
| `store.modes` | every entry is owner-only and owned by you (or the store does not exist yet) | entries with a loose mode or another owner; gives the `chmod` line | |
| `store.disk_free` | at least 100 MiB free | less than 100 MiB | |
| `sockets.dir_modes` | runtime directory is owner-only (or not created yet) | | path is not a directory; owned by another uid; mode has any group or other bit |
| `clock.skew` | no high-water mark yet, or the wall clock is within the tolerance | high-water file unreadable; wall clock behind the mark by more than `clock.skew_tolerance_s` (default 60 s) | |
| `python.version` | 3.11 to 3.13 | newer than 3.13 | older than 3.11 |
| `os.supported` | macOS or Linux | | any other platform |
| `approve.roster` | every class has a roster of the store owner, or the default roster | a roster names someone other than the store owner, who can never answer in 0.1.0; those requests expire to deny | the approval config does not load or is invalid |

A `warn` exits 0. Any `fail` exits 4.

## Sockets and the runtime directory

Sockets are not in the store. AF_UNIX paths are capped near 104 bytes on macOS, and store paths can be longer.

| Item | Value |
|---|---|
| Runtime directory | `$XDG_RUNTIME_DIR/agentgovern/` if `XDG_RUNTIME_DIR` is set |
| Otherwise | `$TMPDIR/agentgovern-<uid>/`, with `TMPDIR` defaulting to `/tmp` |
| Directory mode | `0700`, owned by you |
| Socket files | `daemon.sock`, `credentials.sock`, `sup-<run_id>.sock`; mode `0600` |
| Socket path limit | 100 bytes; a longer path is refused |
| Peer check | every accepted connection must come from the same uid |
| Stale sockets | removed only after a failed connect shows nobody is listening |

`doctor` computes the directory path but never creates it. The socket code creates it, `0700`, and refuses a directory that is not yours or has loose modes.

## Init backups and uninstall

Before `init` changes any file, it records the prior state of that path in `install/manifest.json` (schema `agentgovern.install.v1`):

- the path, relative to the project;
- whether the file existed;
- if it did, its SHA-256 digest and its mode, and the saved copy `install/files/<n>`;
- the directories `init` created.

A later `init` never rewrites an entry that is already in the manifest, so the saved state is always the state before agentgovern first touched the file.

`uninstall` first checks the manifest and every saved copy against its digest. If anything does not match, or a path points outside the project, it stops and changes nothing. Then it:

1. restores each file that existed, byte for byte, with its prior mode; removes each file `init` created;
2. removes `manifest.json`;
3. removes the saved copies;
4. removes the directories `init` created, deepest first, only if they are empty.

`manifest.json` goes before the saved copies, so a run that stopped before it can be run again.

End state: the project looks as it did before `init`, except that a directory which is not empty stays. For example, `logs/` stays if a log file was written. Kept directories are reported. A store directory that existed before `init` is never removed.

The store's policy root (`policy/`) is kept when it holds policy files `init` did not write: what `agentgovern policy init` wrote, or your own rules. A policy file is a name the loader reads (`policy.toml`, `tools.toml`, a `.cedar` file) or the `.policy-init-pending.json` a stopped `policy init` leaves; a README or `.DS_Store` alone does not count. Those are your policy. `uninstall` keeps them, and it also keeps the `policy.toml` and `posture.cedar` that `init --posture` wrote there, as they are now (not removed, and no saved copy put back), because the rules in the root do not load without a `policy.toml`. Their saved copies are removed with the rest. The plan says so in one line that names each of init's files it keeps:

```
  keep .agentgovern/policy: it holds policy files agentgovern init did not write; init's policy.toml and posture.cedar stay with them so that policy still loads
```

(The plan prints full paths.) A policy root that holds no such file is undone like everything else.

The confirmation prompt can wait, so `uninstall` looks at the policy root again before it changes anything. If the keep decision would now differ from the plan (for example `policy init` ran meanwhile), it changes nothing and stops with `init_conflict` (exit 2): run it again to see the current plan. A policy root that cannot be read (no read or search permission, or a file of init's in it that cannot be read) stops the plan with `policy_unavailable` (exit 4), and nothing is changed.
