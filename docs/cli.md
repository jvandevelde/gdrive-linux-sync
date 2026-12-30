# Command reference

Every `gdrivesync` command and its options. `gdrivesync --help` and
`gdrivesync <command> --help` print the same list in the terminal, and
`gdrivesync --version` prints the version.

| Command | What it does |
|---|---|
| [`login`](#login), [`logout`](#logout), [`whoami`](#whoami) | Your Google account |
| [`ls`](#ls) | Browse Drive |
| [`pair list`](#pair-list), [`pair add`](#pair-add), [`pair remove`](#pair-remove), [`pair rebuild`](#pair-rebuild) | Folders to sync |
| [`exclude`](#exclude) | Skip subfolders |
| [`pull`](#pull), [`sync`](#sync), [`daemon`](#daemon) | Sync |
| [`log`](#log), [`journal`](#journal), [`doctor`](#doctor) | See what happened, find problems |
| [`open`](#open), [`install-desktop`](#install-desktop), [`tray`](#tray), [`settings`](#settings) | Desktop |
| [`config`](#config) | Change settings |

A running service only picks up changes to pairs, exclusions and settings when it's
restarted: `systemctl --user restart gdrivesync`.

Commands exit with 0 on success and 1 on an error. `pull`, `sync` and `pair rebuild` exit
with 2 if some items failed; run them again to retry. Mistyped options also exit with 2.

## Account

### `login`

Sign in to Google Drive. Needs the OAuth client from
[Setting up the Google OAuth client](google-oauth.md). A running service picks up
the new sign-in by itself.

### `logout`

Forget the stored sign-in.

### `whoami`

Show who you're signed in as and how much storage is used.

## Folders

### `ls`

```sh
gdrivesync ls [FOLDER]
```

List a Drive folder: `d` marks folders, followed by each item's id and name.

| Argument | Meaning |
|---|---|
| `FOLDER` | A Drive path starting with `/`, or a folder id. Default: `/`, the top of My Drive |

### `pair list`

Show the synced folders, when each was last fully checked, and what's excluded.

### `pair add`

```sh
gdrivesync pair add LOCAL REMOTE [--name NAME] [--create]
gdrivesync pair add ~/Pictures/Phone /Photos/Phone --create
```

Sync a local folder with a Drive folder. Pairs can't overlap.

| Argument or option | Meaning |
|---|---|
| `LOCAL` | Local folder |
| `REMOTE` | Drive path, or `/` for all of My Drive |
| `--name NAME` | Label for this pair, used by `--pair`. Default: the Drive folder's name, or "My Drive" |
| `--create` | Create the Drive folder if it's missing |

### `pair remove`

```sh
gdrivesync pair remove NAME
```

Stop syncing a pair. The local files and the Drive folder are left in place. Stop the
service first.

| Argument | Meaning |
|---|---|
| `NAME` | The pair's name, as shown by `pair list` |

### `pair rebuild`

```sh
gdrivesync pair rebuild NAME [-n] [--prefer-newer | --keep-both]
```

Rebuild a pair's sync state by comparing the local folder with Drive. Stop the service
first. See [Lost or corrupted sync state](troubleshooting.md#lost-or-corrupted-sync-state).

| Argument or option | Meaning |
|---|---|
| `NAME` | The pair's name, as shown by `pair list` |
| `-n`, `--dry-run` | Show what would happen, without changing anything |
| `--prefer-newer` | Upload local files newer than Drive as new versions, instead of keeping conflicted copies |
| `--keep-both` | Always keep differing local files as conflicted copies |

Without either of the last two, the `config --prefer-newer-on-rebuild` setting decides.

### `exclude`

```sh
gdrivesync exclude add PATH
gdrivesync exclude remove PATH
gdrivesync exclude list
```

Stop or start syncing a subfolder (selective sync).

| Argument | Meaning |
|---|---|
| `add` | Remove the folder's local copy on the next sync; it stays on Drive |
| `remove` | Sync the folder again; it's downloaded on the next sync |
| `list` | Show the excluded folders |
| `PATH` | Local path of a folder inside a synced folder (not needed for `list`) |

## Syncing

### `pull`

```sh
gdrivesync pull [--pair NAME] [-n] [-q]
```

Download Drive into the local folders, without uploading anything. See
[The first download](how-sync-works.md#the-first-download-pull). Stop the service first,
unless it's a dry run.

| Option | Meaning |
|---|---|
| `--pair NAME` | Only this pair. Default: all pairs |
| `-n`, `--dry-run` | Show what would happen, without changing anything |
| `-q`, `--quiet` | Only print the summary |

### `sync`

```sh
gdrivesync sync [--pair NAME] [-v] [-n] [--full] [--allow-mass-delete]
```

Run one two-way sync pass and exit. Stop the service first, unless it's a dry run.

| Option | Meaning |
|---|---|
| `--pair NAME` | Only this pair. Default: all pairs |
| `-v`, `--verbose` | Log in more detail |
| `-n`, `--dry-run` | Show every change that would be made, without making any |
| `--full` | Compare everything with Drive instead of only recent changes |
| `--allow-mass-delete` | Go ahead with a deletion that was [held back](troubleshooting.md#many-files-deleted-at-once) for removing over half of the files |

### `daemon`

Run the sync service in the foreground. Normally systemd starts this for you:
`systemctl --user enable --now gdrivesync`.

| Option | Meaning |
|---|---|
| `-v`, `--verbose` | Log in more detail |

## Logs and checks

### `log`

```sh
gdrivesync log [-n N] [-f] [--pair NAME] [--json]
```

Show the changes that were made, from the [operation log](dry-run-and-logs.md#operation-log).

| Option | Meaning |
|---|---|
| `-n N` | How many recent entries; `0` for all. Default: 50 |
| `-f`, `--follow` | Keep printing new entries |
| `--pair NAME` | Only this pair |
| `--json` | Print raw JSON lines |

### `journal`

```sh
gdrivesync journal [-n N] [-f] [--errors]
```

Show the sync service's own log, from the systemd journal.

| Option | Meaning |
|---|---|
| `-n N` | How many recent lines. Default: 100 |
| `-f`, `--follow` | Keep printing new lines |
| `--errors` | Only warnings and errors |

### `doctor`

Find duplicate files and folders on Drive. Exits with 1 if it finds any and `--fix` wasn't
given.

| Option | Meaning |
|---|---|
| `--fix` | Move the duplicates to the trash, on Drive and locally. Stop the service first |

## Desktop

These are covered in [Desktop integration](desktop.md).

### `open`

```sh
gdrivesync open PATH [--print]
```

Open a Google Docs link file, or any synced item, in the browser.

| Argument or option | Meaning |
|---|---|
| `PATH` | A `.gdoc`-style link file, or a file or folder inside a synced folder |
| `--print` | Print the URL instead of opening it |

### `install-desktop`

Add gdrivesync to the desktop: the Nautilus extension or COSMIC Files right-click menu
(whichever file manager you have), file types, sidebar bookmarks, the app launcher entry
and the status icon at login.

| Option | Meaning |
|---|---|
| `--uninstall` | Remove all of it |
| `--no-bookmarks` | Don't add sidebar bookmarks |
| `--no-tray` | Don't start the status icon at login |

### `file-action`

```sh
gdrivesync file-action ACTION PATH
```

What the right-click menu in COSMIC Files runs. Shows its result, or what went wrong, in a
window. Needs the sync service running.

| Argument | Meaning |
|---|---|
| `open` | Open the item in Google Drive, in the browser |
| `copy-link` | Show the item's Google Drive link, with a button to copy it |
| `remove-local` | After asking, remove the folder's local copy and stop syncing it; it stays on Drive |
| `PATH` | A file or folder inside a synced folder |

### `tray`

Show the status icon in the top bar.

### `settings`

```sh
gdrivesync settings [--page PAGE] [--problems]
```

Open the settings window.

| Option | Meaning |
|---|---|
| `--page PAGE` | Open on this page: `status`, `folders`, `log`, `settings` or `account` |
| `--problems` | With `--page log`: show only warnings and errors |

## Settings

### `config`

```sh
gdrivesync config                       # show the current settings
gdrivesync config --poll-interval 30    # change one
```

| Option | Meaning |
|---|---|
| `--poll-interval SECONDS` | Time between Drive checks. Default: 45, minimum: 10 |
| `--max-transfers N` | Uploads and downloads at the same time. Default: 4 |
| `--full-check-hours HOURS` | How often the service compares everything with Drive; `0` for never. Default: 24 |
| `--prefer-newer-on-rebuild on\|off` | When rebuilding sync state, upload newer local files as new versions. Default: `off` |
| `--json` | Print all settings as JSON |

See [Configuration](configuration.md) for ignore patterns and where settings are stored.
