# Troubleshooting

Start with `gdrivesync journal --errors`, which shows the service's warnings and errors
([more on logs](dry-run-and-logs.md)).

## Offline or signed out

No network? The status icon says *Can't reach Google Drive*, changes wait, and syncing
resumes by itself when the connection is back.

If Google stops accepting your sign-in (e.g. after 7 days in
["Testing" mode](google-oauth.md#switching-an-existing-setup)), it says *Sign in to
Google Drive again*: run `gdrivesync login` (or Settings → Account) and the service carries
on, no restart needed.

## Emblems don't appear in Files

Check the service is running (`systemctl --user status gdrivesync`) and that Nautilus
loaded the extension (`nautilus -q`, then reopen it). Setup is in
[Desktop integration](desktop.md#nautilus-files-integration).

COSMIC Files can't show emblems; [what works on COSMIC](desktop.md#cosmic-files-integration).

## Many files deleted at once

If more than half (and over 100) of a pair's files vanish at once, on either side, the
deletion is held back and the status icon shows a warning. When they vanished on Drive, that
pair stops syncing until you decide. Put the files back (on Drive: restore them from its
trash) and syncing carries on by itself. If you did mean to delete them:

```sh
systemctl --user stop gdrivesync
gdrivesync sync --dry-run --allow-mass-delete    # what would be deleted
gdrivesync sync --allow-mass-delete
systemctl --user start gdrivesync
```

## Duplicate files on Drive

Interrupted uploads never leave duplicates. To check for and clean up any from other
causes: `gdrivesync doctor` (add `--fix` to trash them).

## Lost or corrupted sync state

The per-pair sync state lives in `~/.local/share/gdrivesync/pair-*.db`. If it's deleted
(or you reinstall and wiped that folder), the service rebuilds it on start; if it's
**corrupted**, that's detected when it's opened — or mid-run — and the damaged file is
kept as `pair-*.db.corrupt-<date>` while the pair is rebuilt. No crash loops.

A rebuild compares your local folder with Drive instead of downloading everything:

| Local file… | Result |
|---|---|
| identical to Drive | kept (checksum match), not downloaded |
| missing | downloaded |
| different from Drive | kept as a conflicted copy, Drive's version downloaded — or, with *prefer newer*, uploaded as a new version if it's the newer one (Drive keeps the old version in its history) |
| not on Drive, but in Drive's **trash** (same folder, name, content) | it was deleted on Drive → moved to your local trash, not re-uploaded |
| not on Drive at all | uploaded by the next sync (listed first; Drive's trash is emptied after ~30 days, so older deletions can't be told apart from new files) |
| a `.gdoc`-style link to a document that's gone | moved to your local trash |

Rebuild by hand (stop the service first; the command refuses while it runs):

```sh
gdrivesync pair rebuild "My Drive" --dry-run        # preview
gdrivesync pair rebuild "My Drive"                  # differing files → conflicted copies
gdrivesync pair rebuild "My Drive" --prefer-newer   # newer local files → new versions on Drive
gdrivesync config --prefer-newer-on-rebuild on      # use that for automatic rebuilds too
```

*Prefer newer* is off by default: it trusts file timestamps, and a restore with tools
that reset them (e.g. `cp` without `-p`) would make old copies look newest. Drive's version
history can undo it, but conflicted copies are the zero-risk option.

The service and the commands that change things (`sync`, `pull`, `pair rebuild`,
`pair remove`, `doctor --fix`) take a per-pair lock, so they never work on the same folder
at once; read-only commands (`--dry-run`, `log`, `pair list`) always work.
