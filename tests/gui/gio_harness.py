"""Programs that can't be started must still report why (ui_gio, no display)."""

from guitest import done, wait  # noqa: I001

import ui_gio

MISSING = "/nonexistent/program"

got = []
ui_gio.run([MISSING], lambda *a: got.append(a))
wait(lambda: got, timeout=5, what="run() callback")
ok, out, err = got[0]
assert ok is False and out == "" and MISSING in err, got

got = []
stream = ui_gio.LineStream([MISSING], lambda line: None, lambda *a: got.append(a))
wait(lambda: got, timeout=5, what="LineStream on_exit")
ok, err = got[0]
assert ok is False and MISSING in err, got
stream.stop()
done()
