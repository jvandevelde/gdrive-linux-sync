# gdrive-linux-sync — Design

A Dropbox-style Google Drive sync client for Ubuntu/GNOME and Pop!_OS/COSMIC, with Nautilus
integration. Personal-use tool.

## Scope (v1)

| In scope | Out of scope (for now) |
|---|---|
| **My Drive** only | Shared Drives, "Shared with me" |
| **Full mirror** of My Drive (minus excluded folders) | On-demand / placeholder files (would need FUSE) |
| Two-way sync with conflict copies | Real-time collaboration, Office conversion |
| Nautilus status icons + context menu | Flatpak/Snap packaging |
| Tray icon + small settings window | Public distribution / Google app verification |
| All Python | |

Because this is personal use, each install uses **the user's own OAuth client ID**
(created in Google Cloud Console as a "Desktop app"). That avoids Google's
restricted-scope verification for the full `drive` scope.

## Architecture

```mermaid
flowchart TB
    subgraph desktop["Desktop integration (milestones 3–4, planned)"]
        naut["Nautilus extension<br/><i>nautilus-python</i>"]
        tray["Tray + settings<br/><i>GTK4 / libadwaita</i>"]
    end

    cli["gdrivesync CLI<br/><i>pair · sync · pull · log · doctor</i>"]

    subgraph svc["gdrivesync daemon (systemd --user)"]
        watch["File watcher<br/><i>watchdog / inotify</i>"]
        poll["Change-feed poller<br/><i>one call per feed position</i>"]
        subgraph pairs["One per folder pair"]
            eng["SyncEngine<br/><i>remote_pass · local_pass · full_check</i>"]
            db[("State DB<br/><i>SQLite, pair-*.db</i>")]
        end
    end

    oplog[/"Operation log<br/><i>operations.log + journal</i>"/]
    drive[("Google Drive API v3")]
    disk[("Local sync folders")]

    naut -.->|D-Bus| svc
    tray -.->|D-Bus| svc
    disk -->|events| watch
    watch --> eng
    poll --> eng
    eng <--> db
    eng --> oplog
    eng <-->|read / write| disk
    eng <-->|DriveClient| drive
    poll -->|changes.list| drive
    cli -->|"same engine, per-pair lock"| eng
```

The CLI and the daemon use the same `SyncEngine`; a per-pair lock keeps them from
working on one folder at the same time. Dashed lines are planned.

### Python environments

- **Daemon + CLI** (`src/gdrivesync`): installed in its own venv (e.g. `pipx`),
  free to use PyPI deps (`google-api-python-client`, `google-auth-oauthlib`,
  `watchdog`, ...).
- **Nautilus extension** (`nautilus/`): runs *inside Nautilus' process* with the
  system Python. It must only use `gi` (PyGObject) from Ubuntu's packages —
  no PyPI deps. It talks to the daemon purely over D-Bus.
- **Tray/settings UI**: system Python + PyGObject (GTK4, libadwaita,
  AyatanaAppIndicator3). Also D-Bus only.

### Daemon components

1. **Auth** (`auth.py`) — `InstalledAppFlow` loopback flow. Client secret at
   `~/.config/gdrivesync/client_secret.json`; token at
   `~/.local/share/gdrivesync/token.json` (mode 0600). Could move to libsecret
   later.
2. **Drive client** (`drive.py`) — thin wrapper over Drive v3: listing,
   `changes.list` paging, downloads, resumable uploads, retry with exponential
   backoff on 403 `rateLimitExceeded`/`userRateLimitExceeded`, 429, 5xx.
3. **State DB** (`state.py`) — SQLite at `~/.local/share/gdrivesync/state.db`.
   One row per synced item recording the *last agreed state* ("base") of both
   sides. This is what makes three-way reconciliation possible.
4. **Remote poller** — every 30–60 s calls `changes.list(pageToken)`; persists
   the new `startPageToken` only after changes are applied.
5. **Local watcher** — `watchdog` (inotify) for live events, debounced; plus a
   periodic full rescan (inotify can overflow / hit `max_user_watches`).
6. **Reconciler** — for each item compare *local*, *remote* and *base*:

   | Local vs base | Remote vs base | Action |
   |---|---|---|
   | same | same | nothing |
   | changed | same | upload |
   | same | changed | download |
   | changed | changed | if contents equal (md5) → just update base; else **conflict** |
   | deleted | same | trash remotely |
   | same | deleted/trashed | delete locally (move to local trash) |
   | deleted | changed | re-download (edit wins over delete) |
   | changed | deleted | re-upload (edit wins over delete) |

   Conflict: keep remote as the canonical name, rename local to
   `name (conflicted copy YYYY-MM-DD HHMM).ext` and upload it.
7. **Transfer queue** — bounded worker pool (default 4, see *Parallel transfers*); downloads to a temp
   file in `<sync root>/.gdrivesync-tmp/` then atomic `rename`; uploads use
   resumable sessions for files > 5 MB.

### Change detection details

- Remote "changed" = `md5Checksum` (or `headRevisionId`) differs from base;
  rename/move = `name`/`parents` differ.
- Local "changed" = size or mtime differ from base → then hash to confirm
  (avoids spurious uploads after `touch`).
- Local renames: inotify `MOVED_FROM`/`MOVED_TO` pairs → Drive `files.update`
  with new name/parent (no re-upload). On rescan, unmatched delete+create with
  equal md5 is treated as a move.

### Drive quirks & how we handle them

| Quirk | Handling |
|---|---|
| Google Docs/Sheets/Slides/etc. have no binary content | Write a small `.gdoc`/`.gsheet`/`.gslides` JSON file with the URL; Nautilus "Open" goes to browser. Never uploaded back. |
| Duplicate names in the same folder | Second+ copies get `name (2).ext` locally; mapping is by `fileId`, not name. |
| `/` and other odd characters in names | `/` → `∕` (U+2215) locally, mapped back on upload. |
| Shortcuts (`application/vnd.google-apps.shortcut`) | Skipped in v1 (optionally `.desktop` link later). |
| Multiple parents | Legacy only; use first parent. |
| Files we can't download (abuse flag, no permission) | Mark as error, surface in UI, don't retry forever. |
| Trash | Remote deletes from us go to Drive trash; local deletes from remote go to the freedesktop trash (`gio trash`). |

### Ignore rules

Built-in: `.gdrivesync-tmp/`, `*.part`, `*.swp`, `~$*`, `.~lock.*#`,
`.goutputstream-*`. User patterns in `~/.config/gdrivesync/ignore` (gitignore
syntax). Excluded remote folders (selective sync) stored in config.

## D-Bus API (session bus)

Name `io.github.jvandevelde.GDriveSync`, object `/io/github/jvandevelde/GDriveSync`,
same interface name. Served by `dbus_service.py` (jeepney) on its own thread with
its own read-only DB connection per pair, so status lookups never wait for a
transfer; anything that changes state runs on the sync thread via
`Daemon.call_soon()`. Try it: `busctl --user introspect io.github.jvandevelde.GDriveSync
/io/github/jvandevelde/GDriveSync`.

| Member | Signature | Purpose |
|---|---|---|
| `GetRoots()` | `→ as` | local folders of all pairs |
| `GetFileStatus(path)` | `s → s` | `synced` / `syncing` / `error` / `conflict` / `ignored` / `""` (not ours / missing) |
| `GetFileStatuses(paths)` | `as → a{ss}` | batched |
| `GetDriveLink(path)` | `s → s` | drive.google.com URL (`""` if not on Drive yet) |
| `GetState()` | `→ s` | JSON: paused, connection (`online` / `offline` / `signed_out`), per-pair status/errors/active transfers, recent operations |
| `SyncNow()`, `Pause()`, `Resume()` | | |
| `Exclude(path)` / `Include(path)` | `s → s` | selective sync from the file manager; persisted to settings |
| signal `StatusChanged(paths)` | `as` | changed paths **and their ancestor folders** (batched every 0.3 s) |
| signal `StateChanged()` | | paused/resumed, connection changed |

Status is derived on demand (`status.py`): ignored by rules → `ignored`; in the
engine's error map → `error`; being transferred (engine `active` set) → `syncing`;
"conflicted copy" name → `conflict`; untracked or changed since the last sync →
`syncing`; else `synced`. Folders are `error` if anything inside failed. The
engine notifies listeners on every operation, transfer start/end, and error
set/clear; the daemon maps those to absolute paths for the signal.

## Nautilus extension

`src/gdrivesync/desktop/gdrivesync_nautilus.py`, installed by
`gdrivesync install-desktop` into `~/.local/share/nautilus-python/extensions/`
(needs `python3-nautilus`). System Python + PyGObject only; works with the
Nautilus 4 (GTK 4) and 3 extension APIs.

- **InfoProvider** (`update_file_info_full`, async) — emblem per item
  (`emblem-default`, `emblem-synchronizing`, `emblem-important`) plus a
  **ColumnProvider** "Sync status" column, in case the emblems aren't shown in
  the current view. **Emblem display still to be verified on a real Ubuntu desktop.**
- Tracks the service with `Gio.bus_watch_name`: emblems appear when it starts and
  clear when it stops. `StatusChanged` → `invalidate_extension_info()` on the
  files it has seen (bounded cache).
- **MenuProvider** — single selection inside a synced folder: Open in Google
  Drive, Copy Google Drive Link, and for sub-folders "Remove Local Copy (Keep on
  Drive)…" (confirmation dialog → `Exclude`). Folder background: "Sync with Google
  Drive Now".
- Never blocks: all D-Bus calls are async with a 3 s timeout; no status → no emblem.

`install-desktop` also registers MIME types for the link files
(`application/x-gdrivesync-gdoc`, …) with a hidden handler running
`gdrivesync open %f` (opens the URL in the browser), and adds a sidebar bookmark
per pair. `--uninstall` reverts it.

**COSMIC Files** has no extensions, so there are no emblems. `cosmic.py` instead adds
entries to two of its settings files (RON lists, reloaded live): `context_actions` runs
`gdrivesync file-action …`, and `favorites` is the sidebar. The files may hold the user's own
entries, so they're split and rejoined as text, never parsed into values and rewritten; one
that isn't a plain list is left alone with a warning. Folders are added as `Path("…")`, not
the newer `Named(…)`, which older versions can't read. `desktop/gdrivesync_action.py` (GTK 4)
does the actions over the same D-Bus API as the Nautilus extension. Wayland only accepts a
clipboard from a focused window after a click, hence its Copy button; the process then stays
until something else is copied, since the clipboard goes with it. **Still to be verified on a
real COSMIC desktop.**

**Testing:** `tests/test_nautilus_ext.py` runs the real extension on the system
Python (PyGObject) against the real service on a private session bus; only the
Nautilus module itself (interfaces, FileInfo, completion callback) is faked.

## Tray / settings

Two separate processes on the system Python (PyGObject), because
libayatana-appindicator is GTK 3 and the settings window is GTK 4 / libadwaita —
one process can't load both. Launched via `gdrivesync tray` / `gdrivesync
settings`, which `exec` the system Python on `desktop/gdrivesync_*.py` with
`GDRIVESYNC_CLI` pointing back at the CLI. Neither imports the gdrivesync package.

- **Shared:** `ui_common.py` (pure Python: overall-status summary, notification
  rules, autostart entry) and `ui_gio.py` (async Gio D-Bus client following the
  service, non-blocking CLI/systemctl runner, desktop notifications via
  `org.freedesktop.Notifications`).
- **Tray** (`gdrivesync_tray.py`, single instance): icon reflects synced /
  syncing / paused / error / service-not-running. Menu: status line, open each
  folder, Sync now, Pause/Resume, Recent activity, Settings…, and "Start syncing"
  when the service is down. Refreshes on `StatusChanged`/`StateChanged` signals
  (debounced) and every 10 s. Notifies about new conflicts, new errors, and the
  service stopping; never about the state it found at startup.
- **Settings** (`gdrivesync_settings.py`, single instance): Status (overview,
  per-folder state, problems, recent activity), Folders (add/remove pairs,
  re-include excluded folders), Settings (poll interval, full-check interval,
  newer-wins on rebuild, sync at login via `systemctl --user enable`, tray at
  login via an XDG autostart entry, Files integration, log and ignore file),
  Log (live journal via `journalctl --user -u gdrivesync -o json --follow` and the
  operation log via `gdrivesync log --follow --json`, each streamed line by line
  with `Gio.DataInputStream`, newest first, capped at 2000 rows, with search and a
  problems filter), Account (whoami, sign in again). Reads: D-Bus `GetState` + `gdrivesync config
  --json`. Writes: the same CLI commands a user would run (so validation and
  per-pair locking are shared); removing a pair stops the service around
  `pair remove` because the service holds the pair's lock. Settings changes show
  a "Restart the sync service" banner.
- **Journal priorities:** under systemd (`JOURNAL_STREAM` set) the service logs
  `<N>`-prefixed lines without timestamps, so journald stores real priorities
  (`journalctl -p warning`, `gdrivesync journal --errors`, the viewer's filter).
- **Testing:** `tests/test_gui.py` runs both UIs under Xvfb against the real
  service on a private bus, with recording fakes for the CLI and systemctl and a
  fake notification server; the settings test also saves screenshots.

## Layout

```
src/gdrivesync/
  cli.py             `gdrivesync` command
  config.py          paths, settings, folder pairs
  auth.py            OAuth
  drive.py           Drive API wrapper
  state.py           SQLite state DB, integrity check, per-pair lock
  pull.py            initial download / rebuild
  engine.py          two-way sync engine (+ dry run)
  daemon.py          background service loop
  status.py          per-path sync status
  dbus_service.py    D-Bus API
  oplog.py           operation log
  pairs.py, doctor.py, localfs.py, names.py, desktop_install.py
  desktop/           Nautilus extension + MIME types (installed by install-desktop)
packaging/systemd/   user service unit
tests/
docs/
```

## Implementation notes (milestone 2)

- `engine.py` is **state-based**: `remote_pass()` applies the Drive change feed,
  `local_pass()` scans the tree and diffs against the DB. Both are idempotent, so
  our own writes echoing back (inotify events, Drive changes) are no-ops.
- `daemon.py` runs everything on one thread; the watchdog thread only enqueues.
  Local events are debounced (2 s quiet, max 15 s). Watcher rename events are
  applied directly so renaming a big folder is one API call; a full scan runs
  every 10 min as a safety net (every 60 s if inotify is unavailable); other passes
  only look at the folders that changed (see *Large trees*). Remote
  polling backs off exponentially on errors.
- Remote items that fail to apply are stored in `kv.remote_retry_ids` and
  re-fetched next pass, so the change-feed position can always advance.
- Offline renames are recovered by matching vanished files to new ones by
  size + MD5 (or by the id inside a `.gdoc` stub).

### Folder pairs

Settings hold a list of pairs `{name, local, remote_path, remote_id,
excluded_folder_ids, db}`; `remote_id = "root"` means all of My Drive. Each pair
gets its own `SyncEngine` and SQLite DB (`~/.local/share/gdrivesync/pair-<name>.db`;
a migrated legacy setup keeps `state.db`). Pairs may not overlap locally or on
Drive (checked by walking each Drive folder's parent chain).

The Drive change feed is account-wide. The daemon groups engines by their saved
feed position and makes one `changes.list` call per distinct position; every
engine in the group applies the same batch and ignores items outside its root
(their parent chain doesn't lead to a folder it tracks). After one poll all
pairs share a position, so it's one call per poll regardless of pair count.
A file moved on Drive from one pair to another is removed from the first and
downloaded into the second. If a pair's own Drive folder is trashed or deleted,
that pair stops with an error instead of mirroring the deletion locally.

### Selective sync (excluded folders)

`reconcile_exclusions()` runs at the start of every local pass:

- **Newly excluded, still synced locally:** if everything inside is on Drive
  (no untracked files, no unsynced edits), the local copy is deleted (not trashed —
  it's all on Drive) and its DB rows dropped. Files that aren't on Drive as they are
  here (ignored files, symlinks) go to the desktop trash instead. Until the rows are
  dropped, files missing from the folder never count as local deletions, so an
  interrupted removal can't trash them on Drive. If something isn't on Drive yet, it's all
  retried next pass, after the pending changes have been uploaded.
- The local path an excluded folder would occupy is remembered
  (`kv.excluded_paths`, updated when it's renamed/moved on Drive). The local scan
  skips that path, so a local folder of the same name is never uploaded as a
  duplicate.
- **Re-included:** the folder is fetched and downloaded with its contents.
- Remote changes inside excluded folders are ignored.

### Change-feed recovery and full checks

`SyncEngine.full_check()` takes a fresh start token, lists the pair's whole tree
(`files.list` for all of My Drive, or a folder-by-folder walk for a subfolder pair), and
feeds it to the same `_apply_remote()` used for the change feed — every listed
item as "current state", every tracked item not listed as "removed". Unchanged
items are metadata-only no-ops. One guard was needed for this: a tracked item
missing locally whose Drive copy hasn't changed is a *pending local deletion*, so
it isn't re-downloaded (the next local pass trashes it on Drive).

- `DriveClient.changes_since()` raises `InvalidPageToken` on HTTP 400/404/410.
  Google documents start tokens as non-expiring, but a token from a restored
  backup, another account, or a corrupted DB is rejected. `remote_pass()` and the
  daemon's shared poll catch it and call `recover_feed()` → `full_check()`. A
  second rejection within 10 min raises `SyncError` instead (no listing loops).
- The daemon runs `full_check()` per pair every `full_check_hours` (default 24)
  after a successful poll, logging a warning if it found differences (drift the
  feed missed). The first check after a pull only starts the clock.

### Sync-state loss, corruption and rebuild

- `StateDB.open_checked()` runs `PRAGMA quick_check` before use. A damaged DB
  (SQLITE_CORRUPT / SQLITE_NOTADB — not e.g. "locked") is renamed to
  `*.corrupt-<ts>` with its -wal/-shm, and a fresh DB is returned. No page token
  → the normal first-sync path runs, which doubles as the rebuild.
- At runtime the daemon checks exceptions with `is_corruption()`; for that pair it
  calls a `rebuild(engine)` callback (quarantine + rebuild + new engine) instead of
  failing every pass. Without a callback, or if the rebuild fails, only that pair is
  paused.
- `pull()` with no sync history (first sync or rebuild) reconciles the existing
  local tree (`_reconcile_existing`): orphaned Docs links are trashed locally;
  local-only files that match an item in Drive's trash by (parent, name, MD5) — and
  folders whose contents all matched — are moved to the local trash; the rest are
  reported as local-only (uploaded by the next local pass). With `prefer_newer`, a
  differing local file more than 2 s newer than Drive's `modifiedTime` is recorded
  with Drive's metadata but `local_mtime_ns = -1`, so the engine's normal
  "modified locally" path uploads it as a new revision of the same Drive file.
- `PairLock` (flock on `<db>.lock`) is held by the service for its lifetime and by
  every mutating CLI command, so `pair rebuild` can't swap a DB the service has open.

### Operation log and dry run

All mutations in `SyncEngine` go through a small set of `_fx_*` methods
(download, write_link, mkdir, move_local/conflict, trash_local, delete_local,
create_folder, upload, update, move_remote, trash_remote). Each records an entry
via `OpLog` *after* it succeeds: JSON lines in `$XDG_STATE_HOME/gdrivesync/
operations.log` plus the `gdrivesync.ops` logger. `pull` and `doctor --fix`
record the same way.

Dry run = the same engine with `dry_run=True` on `StateDB.snapshot()` (in-memory
copy). The `_fx_*` methods log "would …" and return synthetic results instead of
acting. To keep later decisions in the same run consistent, the engine keeps a
virtual overlay of simulated local changes (moves, removals, created files) that
`_abs()` and the local scan apply. A test runs a mixed two-way scenario both ways
and asserts the dry run predicted exactly the operations the real run performed.

### Idempotent creates (no duplicates after crashes/retries)

Drive's `files.create` isn't idempotent, so a crash or a retried request after
Drive committed — but before we recorded it — used to leave a duplicate. Now:

1. Get a file id up front from `files.generateIds` (pooled, 20 at a time).
2. Journal `(rel_path, file_id, parent_id)` in `pending_creates` **before** calling Drive.
3. Create with that id. If the call errors but `files.get(id)` finds the file,
   an earlier attempt succeeded — use it (`DriveClient._create_idempotent`).
4. Record the item, then delete the journal row.

At the start of every local pass, leftover journal rows are settled: if the item
was recorded, the row is dropped; if the local file is still there and new, the
pass resumes with the same id (Drive rejects a second file with that id, and if
the local content changed meanwhile we push an update); if the local file is gone
(deleted/renamed while we were down), any orphan on Drive is trashed.

`gdrivesync doctor [--fix]` finds pre-existing duplicates (same folder + name +
MD5, or same-named empty folders) and trashes the extras.

## Hardening (milestone 5)

### Offline and refused sign-ins

`drive.with_retry` sorts failures into three kinds: Drive errors (`HttpError`,
retried with backoff when transient, as before); **can't reach Google**
(connection/DNS/TLS errors, timeouts, `google.auth` `TransportError`, a retryable
`RefreshError`) → one quick retry, then `NetworkError`; and **sign-in refused**
(`RefreshError`, e.g. `invalid_grant` after 7 days in "Testing" mode) →
`AuthExpired`. Local errors such as a full disk are deliberately not "network".

Neither is the item's fault, so the engine's per-item handlers re-raise them
(`engine.UNREACHABLE`) instead of recording an error: the pass stops, the feed
position isn't advanced, and everything stays pending ("syncing" in Files).
The daemon then switches `connection` to `offline` / `signed_out`, logs one line,
stops all syncing, and probes Drive (`start_page_token`) every 15 s, backing off to
60 s; Sync Now retries immediately. While signed out it only probes once
`reload_auth()` reports a new `token.json` (written by `gdrivesync login`), and
swaps it in with `DriveClient.set_credentials()` — no restart needed. On
reconnecting it rescans every pair and polls Drive at once. The service loads the
sign-in without refreshing it (`load_credentials(refresh=False)`), so it also
starts without a network. The tray shows *Can't reach Google Drive* /
*Sign in to Google Drive again* (the latter clickable → Settings → Account, plus
one notification).

### Rate limits

Every `DriveClient` call goes through one shared `RateLimiter` (two token buckets:
≈10 requests/s with a burst of 20, and ≈3 writes/s with a burst of 10 for creates,
uploads, updates and trashes). A 429 or 403 `rateLimitExceeded` /
`userRateLimitExceeded` answer sets a shared pause (the backoff step, or Drive's
`Retry-After` if longer) that every thread waits out before its next request, so
parallel workers back off together; it's logged once per pause.

### Large trees

Measured on 100k files in 1,050 folders (`pytest -m slow tests/test_scale.py`):
a full local pass dropped from 1.8 s to 1.0 s, and the pass after a local change
now takes ~25 ms.

- **Scoped local passes.** The watcher reports the folder of every event (and the
  folder itself for folder events); the daemon collects them per pair and calls
  `local_pass(scope)`, which scans only those folders' entries — descending only
  into folders the DB doesn't know (new, so all their contents are new) — and
  compares them with `db.in_dir()` for each. A tracked folder that vanished or
  became a file pulls in all its DB descendants, so deletions and moves out of it
  are seen. A scoped folder that no longer exists is replaced by its nearest
  existing parent. Interrupted creates outside the scope are left for a full
  pass. Files still being written are reported in `engine.deferred_dirs` and
  rescanned once settled. Startup, Sync Now, reconnecting, conflicts the pass
  created, and the 10-minute safety net still do full passes.
- **State DB (schema 2).** An indexed virtual column `dir` (the folder part of
  `rel_path`, computed in SQL) backs `in_dir()`; `descendants()` is a range scan on
  the `rel_path` index; `PRAGMA synchronous=NORMAL` (safe with WAL). Schema-1 DBs
  are migrated in place on open.
- **Ignore rules** are compiled into one regex per kind, and the scan only checks
  each entry's own name (its parents were already checked).
- **Watcher health.** If the watchdog observer or one of its threads dies (e.g.
  inotify runs out of watches for new folders), the service logs it and falls back
  to a full scan every 60 s.

### Parallel transfers

Per-item handlers that transfer content (`_local_new_file`, `_local_modified`,
`_apply_remote_one` → `_remote_new` / `_remote_changed`, and the `_fx_download` /
`_fx_upload_new` / `_fx_update_content` effects) are **generators** run by
`tasks.Tasks`. They execute on the sync thread — decisions, DB writes, local
renames and the oplog stay single-threaded — and `yield` a callable for each slow
step (hashing, `find_children` / `get_file`, the transfer itself), which runs on a
pool of `max_transfers` workers (default 4, `gdrivesync config --max-transfers`).
The result is sent back into the generator on the sync thread. Downloads are
fetched and MD5-checked on the worker into `.gdrivesync-tmp/` and moved into place
on the sync thread.

- **Barrier.** Every structural effect (`_fx_move_local`, `_fx_trash_local`,
  `_fx_delete_local`, `_fx_move_remote`, `_fx_trash_remote`) first waits for all
  transfers in flight, so e.g. a folder renamed on Drive in the same batch as a
  new file inside it is only moved after that file has landed.
- **Name reservation.** Paths of downloads in flight count as taken when naming
  new items, so two same-named Drive files in one batch still get distinct names.
- Each pass waits for everything it started before returning (the feed position
  is saved only after that). `NetworkError` / `AuthExpired` from any item stops
  new work; the pass drains what's in flight, then raises.
- **Batches.** The service sets `batch_limit = 200`: a local pass starts at most
  200 uploads (or spends 60 s starting them), reports the rest as deferred and is
  called again right away, so Drive polling and Pause keep working during a huge
  first upload. The CLI's `sync` has no limit.
- Dry runs (and `max_transfers = 1`) run every step inline, in order. The test
  suite can be run with `--transfers 4` to exercise everything in parallel.

### Resuming interrupted transfers

- **Downloads** go to `.gdrivesync-tmp/<id>.<headRevisionId>.part`. If the
  connection drops (`NetworkError` / `AuthExpired`, or Ctrl+C during `pull`) the
  part is kept; the next attempt opens it for appending and starts the Range
  requests at its size (`MediaIoBaseDownload._progress`). The MD5 check at the
  end still guards the result; a part from another revision of the same file is
  deleted first.
- **Uploads** over 5 MB use resumable sessions. The session URL is saved in
  `.gdrivesync-tmp/{create|update}-<file id>.upload` together with the local
  file's size and mtime as soon as Drive hands it out (written by the worker
  thread, so it lives in a file rather than the DB). A later attempt for the same,
  unchanged file sets the request's `resumable_uri` and error state, so
  googleapiclient asks Drive how many bytes it has (`Content-Range: bytes */N`)
  and continues from there. A changed file, a non-network failure, or an
  expired session (404/410, it's restarted) discards it. Creates keep their
  pre-generated id, so a resumed create is still the same file.
- Leftovers older than a week (Drive forgets upload sessions after about that)
  are removed when an engine starts and when `pull` starts; `pull` now only
  wipes its temp folder after a run without errors.

### Packaging

`packaging/build-deb.sh` builds `dist/gdrivesync_<version>_all.deb` with plain
`dpkg-deb` (no debhelper): the package in `/usr/lib/gdrivesync`, a
`/usr/bin/gdrivesync` launcher on the system Python, the user unit in
`/usr/lib/systemd/user/` (`ExecStart=/usr/bin/gdrivesync daemon`) and the docs.

The Python libraries are bundled in `/usr/lib/gdrivesync/vendor` rather than
taken from Ubuntu: 24.04 ships `python3-googleapi` 1.7 and `python3-watchdog` 3,
older than we need (≥ 2.100, ≥ 4). The build reads the requirements from
`pyproject.toml` and `pip install --target`s pure-Python wheels for Python 3.10
(`--abi none`; `.so` files fail the build), so the package stays
`Architecture: all`. Only `/usr/bin/gdrivesync` puts `vendor` on `sys.path`
(ahead of dist-packages, and with `-s` so user site-packages can't interfere),
so nothing else on the system sees these copies. certifi's CA bundle is a
symlink to `/etc/ssl/certs/ca-certificates.crt`, as in Ubuntu's own package.
The cost: security fixes in the bundled libraries need a rebuild — the versions
are listed in `/usr/share/doc/gdrivesync/BUNDLED.txt`. Depends only on
`python3`, `ca-certificates` and the GTK/libadwaita introspection packages
(the desktop parts run on the system Python and need only PyGObject);
recommends `python3-nautilus | cosmic-files` (so Pop!_OS doesn't pull in Nautilus
parts) and AyatanaAppIndicator. `postinst` byte-compiles
with `compileall`, `prerm` removes the `__pycache__` directories.
Desktop integration stays per user (`gdrivesync install-desktop`).

The apt repository on GitHub Pages is rebuilt from the last three GitHub releases each time,
so it has no state of its own. It's a flat repository (`Suites: ./`): one
`Architecture: all` package that's the same for every Ubuntu release needs no suites or
components. Indexes are fetched by hash, because Pages' CDN can briefly serve files from
two different deployments. The signing key exists only as an Actions secret and in the
maintainer's backup; users trust it for this repository alone (`Signed-By`).

### Deletion safeguards

- **Local folder deletions.** Before trashing the folder on Drive, `_local_deleted()`
  lists it (`list_subtree`, 40 folders per query) and compares it with the DB. Items
  edited (md5; `modifiedTime` for Google Docs), added or moved in on Drive since we
  last synced, and excluded folders, are kept: `_delete_all_but()` recreates the
  folders holding them, trashes the rest piece by piece, and applies the kept
  items like any remote change. Shortcuts don't count. With nothing to keep, the
  folder is still trashed in one call, so it can be restored in one go. If the
  listing fails, nothing is trashed and the next pass retries.
- The Drive change may arrive first, while the folder is already gone here:
  `_parent_deleted_here()` leaves it on the retry list for the local pass to settle.
- **Mass deletions.** Both directions refuse to remove more than 100 files that are
  also more than half of the pair. On the Drive side the whole batch is checked before
  any of it is applied and the page token stays put, so every poll decides afresh:
  restoring the files clears it. Files already gone locally don't count.
  While it's held, the pair's local passes stop as well, since uploads could land
  in a trashed folder. If only the full check sees the deletion, only a full check
  can clear it (retried every 10 min). The reason is kept in `engine.errors`, so
  the status icon and Settings show it.

- **Only what's really gone.** The scan leaves out ignored, unreadable and symlinked
  paths, so absence from it proves nothing. `_really_missing()` counts a tracked item as
  deleted only if it isn't ignored and `lstat` says it doesn't exist, and never below a
  folder that was itself kept. Unreadable folders and symlinks are reported in
  `engine.errors`; Drive changes aren't written through a symlink but retried.
  Ignore rules apply to local changes only: matching Drive files are still downloaded.
- **Swapped sync folder.** `_check_root()` runs before every pass in both directions. It
  compares the folder's inode and mount-point status with those of the last sync
  (`kv.root_identity`); if they differ *and* tracked files are missing, the pair is held
  like a mass deletion. If nothing is missing (restored backup, new disk), the new
  identity is recorded. Blocking downloads matters too: files fetched into an empty
  mount point would look deleted once the disk is back.

### Known limitations / later hardening

- A disk mounted on a folder *inside* a sync folder isn't recognised when it's unmounted;
  only the mass-deletion limit applies there.

- Something added or edited on Drive between listing a locally deleted folder and
  trashing it goes along to Drive's trash (a window of seconds).
- A tiny race window remains between "local file unchanged?" and overwriting it.

## Milestones

1. ✅ **Pull-only PoC** — `gdrivesync login`, `gdrivesync pull`: full download of
   My Drive into the sync folder, populate state DB, `.gdoc` stubs.
2. ✅ **Two-way engine** — local watcher, changes poller, reconciler, conflicts,
   systemd user service. Test against a scratch Google account.
3. ✅ **D-Bus + Nautilus** — status emblems/column, context menu, link-file
   handler, sidebar bookmarks (needs a check on a real desktop).
4. ✅ **Tray + settings UI.**
5. ✅ **Hardening** — selective sync, large trees (100k+ files), offline/resume,
   rate limits, parallel transfers, `.deb` packaging.
