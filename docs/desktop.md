# Desktop integration

`gdrivesync install-desktop` sets up whichever file manager you have: Nautilus (Ubuntu,
GNOME), COSMIC Files (Pop!_OS), or both. Run it again if you install the other one later.

| | Nautilus | COSMIC Files |
|---|---|---|
| Right-click: open in Drive, copy link, remove local copy | ✓ | ✓ |
| Synced folders in the sidebar | ✓ | ✓ |
| Double-click `.gdoc` files to open them | ✓ | ✓ |
| Status emblems and "Sync status" column | ✓ | not supported by COSMIC Files |
| Sync now from the folder background | ✓ | use the status icon's menu |

## Nautilus (Files) integration

```sh
sudo apt install python3-nautilus     # once: lets Nautilus load Python extensions
gdrivesync install-desktop            # extension, file types, sidebar bookmarks
nautilus -q                           # restart Files to load it
```

With the service running, items in your synced folders get:

- **an emblem** — ✓ up to date, ⟳ syncing, ! error or conflicted copy — and a
  **"Sync status" column** in list view (right-click the column header to add it);
- **right-click → Open in Google Drive / Copy Google Drive Link**;
- on sub-folders, **Remove Local Copy (Keep on Drive)…** — selective sync, after
  a confirmation (undo with `gdrivesync exclude remove <path>`);
- on the folder background, **Sync with Google Drive Now**.

Double-clicking a `.gdoc` / `.gsheet` / `.gslides` file opens it in your browser
(`gdrivesync open <file>` does the same from a terminal). Each synced folder also gets a
sidebar bookmark. `gdrivesync install-desktop --uninstall` removes all of it.

If emblems don't appear, check the service is running (`systemctl --user status
gdrivesync`) and that Nautilus loaded the extension (`nautilus -q`, then reopen it).

## COSMIC Files integration

```sh
gdrivesync install-desktop            # right-click menu, file types, sidebar folders
```

There's nothing to restart. The right-click menu gets **Open in Google Drive**, **Copy
Google Drive Link** and, on folders, **Remove Local Copy (Keep on Drive)…**. COSMIC shows
them on every file, so on one that isn't synced they just tell you so. They work on one item
at a time and need the sync service running. Copying a link opens a small window with a
**Copy Link** button, because COSMIC only lets a program use the clipboard from its own
window.

COSMIC Files has no way to show emblems, so look at the status icon for how syncing is
going. If you want emblems per file, install Nautilus next to it (`sudo apt install nautilus
python3-nautilus`) and run `gdrivesync install-desktop` again.

The menu and sidebar entries are added to COSMIC's own settings, in
`~/.config/cosmic/com.system76.CosmicFiles/v1/` (`context_actions` and `favorites`). Your
own entries there are kept, also by `--uninstall`.

## Status icon and settings window

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gtk-3.0 \
                 gir1.2-ayatanaappindicator3-0.1      # the .deb installs these
gdrivesync install-desktop      # also adds the app to the launcher + status icon at login
gdrivesync tray &               # start the status icon now
gdrivesync settings             # or open "Google Drive Sync" from the app launcher
```

The **status icon** is a cloud whose colour says how things stand: green with a check when
everything is up to date, blue with spinning arrows while files sync, red with "!" when
something can't sync, orange with a padlock when you need to sign in again, and grey when
syncing is paused, offline or the service isn't running. (The arrows stand still if you've
turned on *Reduce animation* in GNOME's Accessibility settings.) Its menu opens your folders, syncs now, pauses/resumes, lists
recent activity and opens settings. You get a desktop notification when a file was edited in
two places (and a conflicted copy was kept), when something can't sync, or when the service
stops.

The **settings window**:

| Status | Folders |
|---|---|
| ![Status page](screenshots/settings-status.png) | ![Folders page](screenshots/settings-folders.png) |
| **Log** | **Settings** |
| ![Log page](screenshots/settings-log.png) | ![Settings page](screenshots/settings-settings.png) |

- **Status** — overall state, Sync Now / Pause, each folder, problems, recent activity.
- **Folders** — add or remove folder pairs; bring back folders you stopped syncing locally.
- **Settings** — how often to check Drive, the daily full check, the rebuild conflict rule,
  sync and status icon at login, file manager integration, operation log and ignore file.
- **Log** — the sync service's own log (live, newest first) and the operation log, with
  search, a *warnings & errors* / *deletions & conflicts* filter, and copy-to-clipboard
  for bug reports. The status icon's **Show log…** opens it, and clicking its
  "N items couldn't sync" line opens it filtered to problems
  (`gdrivesync settings --page log --problems` does the same).
- **Account** — who you're signed in as, storage, sign in again.

Changes go through the same `gdrivesync` commands described in these docs. Some settings need the
service restarted; the window offers a button for that.
