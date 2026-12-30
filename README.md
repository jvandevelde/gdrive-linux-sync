# gdrive-linux-sync

Dropbox-style Google Drive sync for Ubuntu (GNOME) and Pop!_OS (COSMIC), with file manager
integration. Personal project.

- **Two-way sync** of one or more folder pairs, running as a background service.
- **File manager integration**: *Open in Google Drive* and selective sync from the
  right-click menu, in Nautilus and COSMIC Files; status emblems in Nautilus.
- **Status icon and settings window**, with notifications when something needs attention.
- **Careful with your data**: conflicting edits are kept as copies, deletions go to the
  trash, and mass deletions are held back until you confirm.
- **Built for real life**: large trees, flaky networks, parallel and resumable transfers.

![Settings window, Status page](docs/screenshots/settings-status.png)

## Quick start

1. Create a Google OAuth client of type **Desktop app** and save its JSON as
   `~/.config/gdrivesync/client_secret.json`
   ([step by step](docs/google-oauth.md)).
2. On Ubuntu or Pop!_OS 24.04 or later, add the apt repository and install it
   ([or download the `.deb`](docs/installation.md#2-install-the-package)):
   ```sh
   sudo wget -O /etc/apt/keyrings/gdrivesync.gpg https://jvandevelde.github.io/gdrive-linux-sync/gdrivesync.gpg
   sudo wget -O /etc/apt/sources.list.d/gdrivesync.sources https://jvandevelde.github.io/gdrive-linux-sync/gdrivesync.sources
   sudo apt update
   sudo apt install gdrivesync
   ```
3. Sign in, choose what to sync, and start the service:
   ```sh
   gdrivesync login
   gdrivesync pair add ~/'Google Drive' /       # all of My Drive, or e.g. ~/Work /Work
   gdrivesync pull --dry-run                    # preview the first download
   systemctl --user enable --now gdrivesync
   ```
4. Add the Files integration and status icon:
   ```sh
   gdrivesync install-desktop
   nautilus -q                                  # restart Files to load it (not on COSMIC)
   gdrivesync tray &                            # starts by itself from the next login
   ```

## Documentation

| Page | What's in it |
|---|---|
| [Installation](docs/installation.md) | Installing and updating, choosing folders, running the service |
| [Google OAuth client](docs/google-oauth.md) | Creating your Google sign-in client: Personal mode, or a published app |
| [Desktop integration](docs/desktop.md) | GNOME and COSMIC: file manager menus and emblems, status icon, settings window |
| [Configuration](docs/configuration.md) | Selective sync, ignore patterns, polling, parallel transfers |
| [Command reference](docs/cli.md) | Every `gdrivesync` command and its options |
| [How sync works](docs/how-sync-works.md) | What happens on edits, deletes, conflicts and missed changes |
| [Dry run and logs](docs/dry-run-and-logs.md) | Previewing changes, the operation log, the service log |
| [Troubleshooting](docs/troubleshooting.md) | Sign-in problems, held-back deletions, duplicates, rebuilding sync state |
| [Development](docs/development.md) | Installing from source, building the `.deb`, tests, releases, the apt repository |
| [Design](docs/DESIGN.md) | Architecture and implementation notes |
