"""The status icon's SVGs: up to date with their generator, and one per state."""

import runpy
import xml.etree.ElementTree as ET
from pathlib import Path

import gdrivesync
from gdrivesync.desktop import ui_common

ICONS = Path(gdrivesync.__file__).parent / "desktop/icons"
GEN = runpy.run_path(str(Path(__file__).parents[1] / "packaging/tray-icons.py"))


def test_committed_icons_match_the_generator():
    wanted = GEN["icons"]()
    have = {p.name: p.read_text() for p in ICONS.glob("gdrivesync-*.svg")}
    assert have == wanted, "icons are out of date: run packaging/tray-icons.py"


def test_every_state_and_frame_has_an_icon():
    assert GEN["SYNC_FRAMES"] == ui_common.SYNC_FRAMES
    states = ["stopped", "paused", "signed_out", "offline", "error", "syncing", "synced"]
    assert set(states) == set(ui_common.ICONS)  # every state summarize() returns
    names = {ui_common.tray_icon(s, f) for s in states for f in range(ui_common.SYNC_FRAMES)}
    for name in names:
        ET.parse(ICONS / f"{name}.svg")  # exists and is well-formed
    assert ui_common.tray_icon("syncing", ui_common.SYNC_FRAMES + 1) == "gdrivesync-syncing-1"
