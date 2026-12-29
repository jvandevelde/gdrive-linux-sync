# Installation

## 1. Create a Google OAuth client

gdrivesync signs in with your own Google OAuth client. In
[Google Cloud Console](https://console.cloud.google.com/):

1. Create a project and enable the **Google Drive API**.
2. Configure the OAuth consent screen (External, add yourself as a test user).
3. Create an OAuth client of type **Desktop app** and download the JSON to
   `~/.config/gdrivesync/client_secret.json`.

> Note: with the consent screen in "Testing" mode, refresh tokens expire after
> 7 days. Publishing the app to "In production" (unverified is fine for
> personal use) avoids that; you'll just see an "unverified app" warning once.

## 2. Install the package

On Ubuntu 24.04 or later, download the newest `.deb` from
[Releases](https://github.com/jvandevelde/gdrive-linux-sync/releases/latest) and run this
in the folder you saved it to:

```sh
sudo apt install ./gdrivesync_*_all.deb
```

The package carries its own copies of the Python libraries it needs (Google's API
client, watchdog, …), because Ubuntu's are too old on 24.04. They're kept apart in
`/usr/lib/gdrivesync` and don't affect other programs;
`/usr/share/doc/gdrivesync/BUNDLED.txt` lists them. They aren't updated by
`apt upgrade`, so install a newer release (or rebuild) now and then to pick up
their fixes.

To build the `.deb` yourself or install from source, see [Development](development.md).

## 3. Choose what to sync

Sync one or more **pairs** of local folder ⇄ Drive folder:

```sh
gdrivesync login
gdrivesync ls /                              # browse Drive (ls /Work, ls <id>, …)
gdrivesync pair add ~/'Google Drive' /       # all of My Drive…
# …or separate folders instead (pairs can't overlap):
gdrivesync pair add ~/Work /Work
gdrivesync pair add ~/Pictures/Phone /Photos/Phone --create
gdrivesync pair list
gdrivesync pull --dry-run                    # preview the first download
gdrivesync sync                              # one two-way pass for every pair, then exit
```

See [Configuration](configuration.md) to skip subfolders or ignore files by pattern.

## 4. Run it in the background

```sh
systemctl --user enable --now gdrivesync
journalctl --user -u gdrivesync -f      # watch what it's doing
```

The service runs the initial `pull` itself if you haven't yet. (If you installed from
source, [install the service file](development.md#install-from-source) first.)

## 5. Add the desktop integration

Emblems and menus in Files, a status icon and a settings window: see
[Desktop integration](desktop.md).
