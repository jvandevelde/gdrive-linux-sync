# Configuration

| What | How |
|---|---|
| Folders to sync | `gdrivesync pair add/remove/list` |
| Skip a subfolder (selective sync) | `gdrivesync exclude add ~/Google\ Drive/Videos` — removes the local copy on the next sync (it stays on Drive; waits for any not-yet-uploaded changes inside first; ignored files, which are never uploaded, go to the desktop trash). `exclude remove <path>` brings it back, `exclude list` shows them. |
| Ignore files by pattern | `~/.config/gdrivesync/ignore` (gitignore-style) |
| How often to check Drive | `gdrivesync config --poll-interval 30` (seconds, default 45) |
| Uploads/downloads at the same time | `gdrivesync config --max-transfers 8` (default 4) |
| Full comparison with Drive | `gdrivesync config --full-check-hours 12` (default 24, `0` = off). Run one now: `gdrivesync sync --full` (add `--dry-run` to preview) |

Everything lives in `~/.config/gdrivesync/settings.json`; restart the service after
changes (`systemctl --user restart gdrivesync`). Older single-folder configs are
migrated automatically to a pair called "My Drive".

## Ignored files

Ignored by default: `*.part *.swp *.tmp *~ ~$* .~lock.*# .#* .goutputstream-* .directory`.
Add your own patterns (gitignore-style) to `~/.config/gdrivesync/ignore`. Ignoring only
stops local changes from being uploaded: files that are already on Drive stay there, and
are still downloaded. To keep a folder off this computer, use `gdrivesync exclude`.

All commands and options are in the [Command reference](cli.md).
