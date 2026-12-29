# How sync works

## Two-way sync

| You do | Result |
|---|---|
| Add / edit / delete a file locally | Uploaded / updated / moved to Drive's trash |
| Rename or move a file or folder locally | Renamed/moved on Drive (no re-upload) |
| Change something on drive.google.com | Applied locally within ~45 s (configurable `poll_interval_s`) |
| Edit the same file on both sides | Drive's version wins the name; yours is kept as `… (conflicted copy …)` and uploaded too |
| Edit on one side, delete on the other | The edit wins; the file comes back |
| Delete a folder in which something was just edited or added on Drive | Those files come back, in their folders; the rest is trashed. Folders you excluded from sync stay on Drive too |
| Rename/delete a `.gdoc` link file | Renames / trashes the Google Doc |

Safety nets: deleted files go to the desktop trash or Drive's trash, never straight to
oblivion. A file only counts as deleted if it's really gone: ignored files, folders that
can't be read, and folders replaced by a symbolic link are left alone on Drive (the last two
show up as problems). A pair stops syncing while its folder is missing, or is a different
folder with files missing from it, such as the empty mount point of a disk that isn't mounted.

If a large share of a pair's files vanish at once, the deletion is held back until you
decide: see [Many files deleted at once](troubleshooting.md#many-files-deleted-at-once).

Files still being written (modified in the last few seconds) are uploaded once they settle.

Interrupted uploads (crash, power loss, network drop) are resumed under the same
Drive file id, so they never leave duplicates; big uploads and downloads continue
from where they stopped instead of starting over.

## The first download (`pull`)

- Mirrors each pair's Drive folder into its local folder, 4 downloads in parallel,
  verifying each file's MD5 and setting its modified time to Drive's.
- Google Docs/Sheets/Slides become small `.gdoc`/`.gsheet`/`.gslides` JSON files with the link.
- Re-running is cheap: unchanged files are skipped, renames/moves on Drive become local renames.
- A local file that differs from Drive is **never overwritten** — it's renamed to
  `name (conflicted copy <date>).ext` and the Drive version is downloaded.
- `pull` itself is download-only; `sync` / the service do both directions.

## Other devices and missed changes

Your phone, the web and other computers all change the same Drive; their changes arrive
through Drive's change feed within one poll interval. Two safety nets cover the feed itself:

- **Rejected feed position** (e.g. after restoring an old backup of the sync state): detected
  automatically. The service compares the whole folder with Drive, applies the differences
  with the usual rules (local edits kept, conflicts → conflicted copies, nothing re-downloaded
  that hasn't changed), and continues from a fresh position. If Drive rejects it again within
  10 minutes the service stops retrying and logs an error instead of re-listing Drive in a loop.
- **Daily full check**: every 24 h each pair is compared with Drive in full. If that finds
  anything the feed missed, it's applied and a warning is logged
  (`journalctl --user -u gdrivesync | grep "full check"`). `gdrivesync pair list` shows when
  each pair was last checked.
