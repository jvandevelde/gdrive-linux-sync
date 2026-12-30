# Installation

## 1. Create a Google OAuth client

gdrivesync signs in with your own Google OAuth client, which is free and takes a few minutes
to create. Follow [Setting up the Google OAuth client](google-oauth.md), which covers
Google's Personal mode (the simplest) and publishing an app to production. You end up with
a JSON file saved as `~/.config/gdrivesync/client_secret.json`.

> An app left in Google's "Testing" mode makes you sign in again every 7 days. Both ways
> on that page avoid it.

## 2. Install the package

On Ubuntu or Pop!_OS 24.04 or later, add the apt repository and install from it:

```sh
sudo wget -O /etc/apt/keyrings/gdrivesync.gpg https://jvandevelde.github.io/gdrive-linux-sync/gdrivesync.gpg
sudo wget -O /etc/apt/sources.list.d/gdrivesync.sources https://jvandevelde.github.io/gdrive-linux-sync/gdrivesync.sources
sudo apt update
sudo apt install gdrivesync
```

The first command saves the key the repository is signed with; it's trusted for this
repository only. If you installed a downloaded `.deb` before, do the same: your settings and
synced folders are kept.

Without the repository, download the newest `.deb` from
[Releases](https://github.com/jvandevelde/gdrive-linux-sync/releases/latest) and run
`sudo apt install ./gdrivesync_*_all.deb` in the folder you saved it to. You'll have to do
that again for every update.

### Updates

New versions arrive with your other updates, through Software Updater or:

```sh
sudo apt update && sudo apt upgrade
systemctl --user restart gdrivesync          # the running service keeps the old version until then
```

The package carries its own copies of the Python libraries it needs (Google's API
client, watchdog, …), because Ubuntu's are too old on 24.04. They're kept apart in
`/usr/lib/gdrivesync` and don't affect other programs;
`/usr/share/doc/gdrivesync/BUNDLED.txt` lists them. Security fixes for them come as new
versions of gdrivesync, so keep it up to date.

To have Ubuntu install new versions by itself, allow this repository in unattended upgrades.
You still need to restart the service, or log out and in, to start using them:

```sh
echo 'Unattended-Upgrade::Origins-Pattern { "origin=gdrivesync"; };' |
    sudo tee /etc/apt/apt.conf.d/52gdrivesync
```

If a new version gives you trouble, go back to an earlier one (the repository has the last
three), and hold it there until you want updates again:

```sh
apt list -a gdrivesync                       # the versions available
sudo apt install gdrivesync=0.6.0
sudo apt-mark hold gdrivesync                # later: sudo apt-mark unhold gdrivesync
```

### Uninstall

This leaves your synced files and settings alone:

```sh
systemctl --user disable --now gdrivesync
gdrivesync install-desktop --uninstall
sudo apt remove gdrivesync
sudo rm /etc/apt/sources.list.d/gdrivesync.sources /etc/apt/keyrings/gdrivesync.gpg
```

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

File manager menus (and emblems, in Nautilus), a status icon and a settings window: see
[Desktop integration](desktop.md).
