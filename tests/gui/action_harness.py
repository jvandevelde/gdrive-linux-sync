"""Drives the real right-click action dialogs (GTK 4 + libadwaita) against the
real sync service. Only opening the browser is faked."""

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, Gio  # noqa: E402

from guitest import done, pump, wait  # noqa: E402

import gdrivesync_action as act  # noqa: E402
import ui_gio  # noqa: E402

ROOT = os.environ["SYNC_ROOT"]
opened = []
ui_gio.open_uri = opened.append


class App(act.ActionApp):
    count = 0
    finished = False

    def __init__(self, *args):
        super().__init__(*args)
        App.count += 1  # they share a process here, so each needs its own ID
        self.set_application_id(f"{act.ACTION_ID}.Test{App.count}")

    def finish(self):
        self.finished = True


def start(action, *paths):
    app = App(action, list(paths))
    app.register(None)
    app.activate()
    return app


def dialog(app, heading):
    wait(lambda: app.dialog is not None, what=f"dialog “{heading}”")
    pump(0.3)
    assert app.dialog.get_heading() == heading, app.dialog.get_heading()
    assert app.dialog.get_mapped(), "the dialog isn't on screen"
    return app.dialog


def answer(app, response):
    app.dialog.emit("response", response)
    app.dialog.force_close()
    wait(lambda: app.finished, what="finished")


if os.environ.get("NO_SERVICE"):
    app = start("open", ROOT + "/a.txt")
    dialog(app, "Google Drive sync isn't running")
    answer(app, "ok")
    done()

# open: straight to the browser, also for the synced folder itself or via a symlink
for path, part in ((ROOT + "/Docs/report.pdf", "/file/d/"), (ROOT, "/folders/"),
                   (os.path.join(os.path.dirname(ROOT), "link/Docs"), "/folders/")):
    app = start("open", path)
    wait(lambda: app.finished, what=f"opened {path}")
    assert app.dialog is None and part in opened[-1], opened

# not something we can act on: say why
app = start("open", "/etc/hostname")
dialog(app, "“hostname” isn't synced with Google Drive")
answer(app, "ok")
app = start("open", ROOT + "/Docs", ROOT + "/Videos")
dialog(app, "Select one item at a time")
answer(app, "ok")
app = start("copy-link", ROOT + "/not-there.txt")
dialog(app, "No Google Drive link yet")
answer(app, "ok")
app = start("remove-local", ROOT)
dialog(app, f"“{os.path.basename(ROOT)}” is a whole synced folder")
answer(app, "ok")

# copy: on the clipboard, and it stays until something else is copied
app = start("copy-link", ROOT + "/Docs/report.pdf")
dialog(app, "Google Drive link")
app.dialog.emit("response", "copy")
app.dialog.force_close()
got = []
clipboard = Gdk.Display.get_default().get_clipboard()
clipboard.read_text_async(None, lambda c, r: got.append(c.read_text_finish(r)))
wait(lambda: got, what="clipboard")
assert "/file/d/" in got[0], got
pump(0.5)
assert not app.finished
other = Gio.Subprocess.new(
    [sys.executable, "-c",
     "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk, Gdk, GLib;"
     "Gtk.init(); Gdk.Display.get_default().get_clipboard().set('other');"
     "GLib.timeout_add(5000, exit); GLib.MainLoop().run()"], Gio.SubprocessFlags.NONE)
wait(lambda: app.finished, what="finished once something else is copied")
other.force_exit()

# remove: only after confirming
app = start("remove-local", ROOT + "/Docs")
dialog(app, "Remove the local copy of “Docs”?")
answer(app, "cancel")
app = start("remove-local", ROOT + "/Videos")
dialog(app, "Remove the local copy of “Videos”?")
answer(app, "remove")
done()
