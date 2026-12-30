#!/usr/bin/env python3
"""Right-click actions for file managers without extensions (COSMIC Files):
`gdrivesync file-action open|copy-link|remove-local PATH`.

COSMIC offers the actions on every file, synced or not, and shows nothing itself
when one fails, so every outcome that needs explaining gets a dialog here.
Like the Nautilus extension, it asks the running sync service over D-Bus.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import ui_gio  # noqa: E402
from ui_common import ACTION_ID  # noqa: E402


def find_root(path: str, roots: list[str]) -> tuple[str, str] | None:
    """(path as the service knows it, its synced folder), also through symlinks."""
    for candidate in (path, os.path.join(os.path.realpath(os.path.dirname(path)),
                                         os.path.basename(path))):
        for root in roots:
            if candidate == root or candidate.startswith(root.rstrip("/") + "/"):
                return candidate, root
    return None


class ActionApp(Adw.Application):
    def __init__(self, action: str, paths: list[str]):
        # Each right-click is its own process, so one never waits for another.
        super().__init__(application_id=ACTION_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.action, self.paths = action, paths
        self.path = os.path.abspath(paths[0])
        self.client = None
        self.dialog = None
        self._started = False

    def do_activate(self):
        if self.client is not None:
            return
        self.hold()  # until finish(): most of the time there is no window
        self.client = ui_gio.ServiceClient()
        if len(self.paths) > 1:
            self.message("Select one item at a time",
                         "Google Drive actions work on a single file or folder.")
            return
        self.client.on_availability(self._service)

    def finish(self):
        self.quit()

    # -------------------------------------------------- dialogs
    def _dialog(self, heading: str, body: str) -> Adw.AlertDialog:
        self.dialog = Adw.AlertDialog(heading=heading, body=body)
        return self.dialog

    def message(self, heading: str, body: str):
        dlg = self._dialog(heading, body)
        dlg.add_response("ok", "OK")
        dlg.connect("response", lambda *_: self.finish())
        dlg.present(None)

    # -------------------------------------------------- steps
    def _service(self, available: bool):
        if self._started:  # it came or went while a dialog was open
            return
        self._started = True
        if not available:
            self.message("Google Drive sync isn't running",
                         "Start it from the status icon or in Google Drive Sync, "
                         "then try again.")
            return
        self.client.call("GetRoots", None, self._roots)

    def _roots(self, result, error):
        if result is None:
            self.message("Couldn't reach Google Drive sync", error or "")
            return
        name = os.path.basename(self.path)
        found = find_root(self.path, result[0])
        if found is None:
            self.message(f"“{name}” isn't synced with Google Drive",
                         "It isn't inside any of your synced folders.")
            return
        self.path, root = found
        if self.action == "remove-local":
            if self.path == root:
                self.message(f"“{name}” is a whole synced folder",
                             "To stop syncing it, remove it under Folders in "
                             "Google Drive Sync.")
            else:
                self.confirm_removal(name)
            return
        self.client.call("GetDriveLink", GLib.Variant("(s)", (self.path,)), self._link)

    def _link(self, result, error):
        if not (result and result[0]):
            self.message("No Google Drive link yet", error or "It isn't on Drive yet.")
        elif self.action == "open":
            ui_gio.open_uri(result[0])
            self.finish()
        else:
            self.show_link(result[0])

    def show_link(self, link: str):
        # Wayland lets a program set the clipboard only in answer to a click or
        # key press in its own window, so this can't just copy it unasked.
        dlg = self._dialog("Google Drive link", "")
        dlg.set_extra_child(Gtk.Label(label=link, selectable=True, wrap=True,
                                      wrap_mode=2, max_width_chars=48))
        dlg.add_response("close", "Close")
        dlg.add_response("copy", "Copy Link")
        dlg.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("copy")
        dlg.set_close_response("close")

        def answered(_dlg, response):
            if response == "copy":
                self.copy(link)
            else:
                self.finish()
        dlg.connect("response", answered)
        dlg.present(None)

    def copy(self, link: str):
        # The clipboard belongs to this process and would be emptied with it, so
        # stay (without a window) until something else is copied.
        clipboard = Gdk.Display.get_default().get_clipboard()
        ui_gio.set_clipboard(link)
        clipboard.connect("changed", lambda cb: None if cb.is_local() else self.finish())

    def confirm_removal(self, name: str):
        dlg = self._dialog(
            f"Remove the local copy of “{name}”?",
            "The folder stays on Google Drive but is no longer synced to this computer. "
            "Anything inside that hasn't been uploaded yet is uploaded first; "
            "ignored files, which are never uploaded, go to the trash. "
            "To get it back, open Google Drive Sync and go to Folders.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("remove", "Remove Local Copy")
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def done(_result, error):
            if error:
                self.message(f"Couldn't remove the local copy of “{name}”", error)
            else:
                self.finish()

        def answered(_dlg, response):
            if response == "remove":
                self.client.call("Exclude", GLib.Variant("(s)", (self.path,)), done)
            else:
                self.finish()
        dlg.connect("response", answered)
        dlg.present(None)


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] not in ("open", "copy-link", "remove-local"):
        print("usage: gdrivesync_action.py open|copy-link|remove-local PATH", file=sys.stderr)
        return 2
    return ActionApp(sys.argv[1], sys.argv[2:]).run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
