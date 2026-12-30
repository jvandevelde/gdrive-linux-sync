"""`gdrivesync install-desktop`: hook gdrivesync into the desktop (GNOME or COSMIC).

* Nautilus extension → ~/.local/share/nautilus-python/extensions/
* COSMIC Files right-click actions and sidebar favourites (see cosmic.py)
* file types for the .gdoc/.gsheet/… link files + a handler that opens them in
  the browser (double-click in the file manager)
* a sidebar bookmark per synced folder (Nautilus and GTK file dialogs)

The file manager parts are installed for whichever of the two is present.
Everything goes in the user's home; `--uninstall` removes it again.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from gdrivesync import config, cosmic

MIME_TYPES = [
    "application/x-gdrivesync-gdoc",
    "application/x-gdrivesync-gsheet",
    "application/x-gdrivesync-gslides",
    "application/x-gdrivesync-gdraw",
    "application/x-gdrivesync-gform",
    "application/x-gdrivesync-glink",
]
DESKTOP_ID = "gdrivesync-open.desktop"
APP_ID = "io.github.jvandevelde.GDriveSync"
SETTINGS_ID = APP_ID + ".Settings"  # the settings window's GTK application ID
BOOKMARK_TAG = "gdrivesync"


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def paths() -> dict[str, Path]:
    data = _data_home()
    return {
        "extension": data / "nautilus-python/extensions/gdrivesync_nautilus.py",
        "mime": data / "mime/packages/gdrivesync.xml",
        "desktop": data / "applications" / DESKTOP_ID,
        "bookmarks": _config_home() / "gtk-3.0/bookmarks",  # GTK 4 Nautilus reads it too
        # named after the window's app ID, so GNOME matches the two
        "app": data / "applications" / f"{SETTINGS_ID}.desktop",
        "old_app": data / "applications" / f"{APP_ID}.desktop",  # older installs
        "autostart": _config_home() / "autostart/gdrivesync-tray.desktop",
    }


def desktop_dir() -> Path:
    return Path(str(resources.files("gdrivesync") / "desktop"))


def system_python() -> str | None:
    """The distro Python that has PyGObject (the venv's Python usually doesn't)."""
    for exe in ("/usr/bin/python3", "/usr/bin/python3.12", "/usr/bin/python3.13",
                "/usr/bin/python3.11", "/usr/bin/python3.10"):
        if os.path.exists(exe) and subprocess.run(
            [exe, "-c", "import gi"], capture_output=True
        ).returncode == 0:
            return exe
    return None


def cli_exe() -> str:
    found = shutil.which("gdrivesync")
    if found:
        return found
    candidate = Path(sys.executable).parent / "gdrivesync"
    return str(candidate) if candidate.exists() else "gdrivesync"


def app_entry(cli: str) -> str:
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Google Drive Sync",
        "Comment=Settings and status for gdrivesync",
        f"Exec={cli} settings",
        "Icon=folder-remote",
        "Categories=Network;FileTransfer;GTK;",
        "Keywords=google;drive;sync;cloud;",
        "StartupNotify=true",
        "",
    ])


def tray_autostart_entry(cli: str) -> str:
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Google Drive Sync status icon",
        f"Exec={cli} tray",
        "Icon=folder-remote",
        "NoDisplay=true",
        "X-GNOME-Autostart-enabled=true",
        "X-GNOME-Autostart-Delay=5",
        "",
    ])


def file_managers() -> dict[str, bool]:
    """Which supported file managers are here. Nautilus if we can't tell."""
    has_cosmic = cosmic.installed()
    return {"cosmic": has_cosmic,
            "nautilus": shutil.which("nautilus") is not None or not has_cosmic}


def nautilus_python_installed() -> bool:
    patterns = [
        "/usr/lib/*/nautilus/extensions-4/libnautilus-python.so",
        "/usr/lib/nautilus/extensions-4/libnautilus-python.so",
        "/usr/lib*/nautilus/extensions-3.0/libnautilus-python.so",
        "/usr/lib/*/nautilus/extensions-3.0/libnautilus-python.so",
    ]
    return any(glob.glob(p) for p in patterns)


def _gdrivesync_exe() -> str:
    found = shutil.which("gdrivesync")
    return found or f"{sys.executable} -m gdrivesync"


def _run(cmd: list[str]) -> None:
    if shutil.which(cmd[0]):
        subprocess.run(cmd, check=False, capture_output=True)


def _desktop_entry() -> str:
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Google Drive (gdrivesync)",
        "Comment=Open Google Docs, Sheets and Slides links in the browser",
        f"Exec={_gdrivesync_exe()} open %f",
        "Icon=web-browser",
        "NoDisplay=true",
        "Terminal=false",
        "MimeType=" + ";".join(MIME_TYPES) + ";",
        "",
    ])


def _bookmark_lines(settings: config.Settings) -> list[str]:
    return [f"{p.root.resolve().as_uri()} {p.name}" for p in settings.pairs]


def install(settings: config.Settings, *, bookmarks: bool = True,
            tray_autostart: bool = True) -> list[str]:
    """Install everything; returns human-readable notes."""
    notes = []
    p = paths()
    pkg = resources.files("gdrivesync") / "desktop"
    managers = file_managers()

    if managers["nautilus"]:
        p["extension"].parent.mkdir(parents=True, exist_ok=True)
        p["extension"].write_text((pkg / "gdrivesync_nautilus.py").read_text())
        notes.append(f"Nautilus extension → {p['extension']}")

    p["mime"].parent.mkdir(parents=True, exist_ok=True)
    p["mime"].write_text((pkg / "gdrivesync-mime.xml").read_text())
    _run(["update-mime-database", str(_data_home() / "mime")])
    p["desktop"].parent.mkdir(parents=True, exist_ok=True)
    p["desktop"].write_text(_desktop_entry())
    _run(["update-desktop-database", str(p["desktop"].parent)])
    for mt in MIME_TYPES:
        _run(["xdg-mime", "default", DESKTOP_ID, mt])
    notes.append("Google Docs link files (.gdoc, .gsheet, …) now open in the browser")

    cli = cli_exe()
    p["old_app"].unlink(missing_ok=True)
    p["app"].write_text(app_entry(cli))
    notes.append("“Google Drive Sync” settings app added to the app grid")
    if tray_autostart:
        p["autostart"].parent.mkdir(parents=True, exist_ok=True)
        p["autostart"].write_text(tray_autostart_entry(cli))
        notes.append("Status icon starts at login (start it now: gdrivesync tray &)")

    if bookmarks and settings.pairs:
        existing = p["bookmarks"].read_text().splitlines() if p["bookmarks"].exists() else []
        known = {line.split(" ", 1)[0] for line in existing}
        added = [b for b in _bookmark_lines(settings) if b.split(" ", 1)[0] not in known]
        if added:
            p["bookmarks"].parent.mkdir(parents=True, exist_ok=True)
            p["bookmarks"].write_text("\n".join(existing + added) + "\n")
            notes.append(f"Sidebar bookmarks added: {', '.join(b.split(' ', 1)[1] for b in added)}")

    if managers["cosmic"]:
        notes += _install_cosmic(settings, bookmarks)
    if managers["nautilus"]:
        if not nautilus_python_installed():
            notes.append("⚠ python3-nautilus isn't installed — the extension needs it: "
                         "sudo apt install python3-nautilus")
        notes.append("Restart Nautilus to load the extension: nautilus -q")
    return notes


def _roots(settings: config.Settings) -> list[Path]:
    return [p.root.resolve() for p in settings.pairs]


def _cosmic_step(key: str, step) -> tuple[object, list[str]]:
    """Run one change to a COSMIC Files setting; a file we can't read is left alone."""
    try:
        return step(), []
    except (OSError, ValueError) as e:
        return None, [f"⚠ Left {cosmic.config_path(key)} unchanged: {e}"]


def _install_cosmic(settings: config.Settings, bookmarks: bool) -> list[str]:
    _, notes = _cosmic_step(cosmic.ACTIONS, lambda: cosmic.install_actions(cli_exe()))
    if not notes:
        notes = ["Google Drive actions added to the right-click menu in COSMIC Files"]
    if bookmarks and settings.pairs:
        added, problems = _cosmic_step(
            cosmic.FAVORITES, lambda: cosmic.add_favorites(_roots(settings)))
        notes += problems
        if added:
            notes.append("COSMIC Files sidebar: added " + ", ".join(f.name for f in added))
    return notes


def uninstall(settings: config.Settings) -> list[str]:
    p = paths()
    removed = []
    for key in ("extension", "mime", "desktop", "app", "old_app", "autostart"):
        if p[key].exists():
            p[key].unlink()
            removed.append(str(p[key]))
    _run(["update-mime-database", str(_data_home() / "mime")])
    _run(["update-desktop-database", str(p["desktop"].parent)])
    if p["bookmarks"].exists():
        ours = {b.split(" ", 1)[0] for b in _bookmark_lines(settings)}
        lines = p["bookmarks"].read_text().splitlines()
        kept = [line for line in lines if line.split(" ", 1)[0] not in ours]
        if kept != lines:
            p["bookmarks"].write_text("\n".join(kept) + ("\n" if kept else ""))
            removed.append("sidebar bookmarks")
    # Whatever is installed now: the file manager may have been removed since.
    problems = []
    for key, what, step in (
        (cosmic.ACTIONS, "COSMIC Files right-click actions", cosmic.remove_actions),
        (cosmic.FAVORITES, "COSMIC Files sidebar folders",
         lambda: cosmic.remove_favorites(_roots(settings))),
    ):
        done, notes = _cosmic_step(key, step)
        problems += notes
        if done:
            removed.append(what)
    restart = ["Restart Nautilus: nautilus -q"] if file_managers()["nautilus"] else []
    return [f"removed {r}" for r in removed] + problems + restart
