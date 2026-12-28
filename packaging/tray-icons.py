#!/usr/bin/env python3
"""Write the status icon's SVGs into src/gdrivesync/desktop/icons/.

A cloud in the state's colour with a white symbol, drawn on a 24 px grid. Full
colour (not "-symbolic"), so the top bar shows them as they are instead of
recolouring them white. "Syncing" also gets SYNC_FRAMES rotated copies of its
arrows, which the tray cycles through. Run it after changing a design here;
tests/test_tray_icons.py fails if the committed files are out of date.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src/gdrivesync/desktop/icons"
SYNC_FRAMES = 8  # the two arrows repeat every half turn: 8 × 22.5°

# GNOME palette, dark enough to read on a light top bar too.
GREEN, BLUE, RED, ORANGE, GREY = "#26a269", "#1c71d8", "#c01c28", "#e66100", "#77767b"
CX, CY = 12.5, 14.0  # centre of the cloud's body, where the symbol goes

CLOUD = (  # overlapping shapes in one colour read as one silhouette
    '<circle cx="7" cy="15" r="4.5"/><circle cx="12.5" cy="11" r="6"/>'
    '<circle cx="18" cy="15" r="4.5"/><rect x="7" y="12" width="11" height="7.5"/>'
)
LINE = 'fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"'


def _arrows(angle: float) -> str:
    """Two curved arrows chasing each other around the centre, turned by angle°."""
    r, sweep = 3.4, 120
    parts = []
    for start in (angle + 210, angle + 30):
        a0, a1 = math.radians(start), math.radians(start + sweep)
        x0, y0 = CX + r * math.cos(a0), CY + r * math.sin(a0)
        x1, y1 = CX + r * math.cos(a1), CY + r * math.sin(a1)
        parts.append(f'<path {LINE} d="M{x0:.2f} {y0:.2f}A{r} {r} 0 0 1 {x1:.2f} {y1:.2f}"/>')
        # arrowhead: a triangle pointing along the arc's direction at its end
        tx, ty = -math.sin(a1), math.cos(a1)  # tangent (clockwise in screen space)
        nx, ny = math.cos(a1), math.sin(a1)  # outward normal
        tip = (x1 + 1.9 * tx, y1 + 1.9 * ty)
        left = (x1 + 1.9 * nx, y1 + 1.9 * ny)
        right = (x1 - 1.9 * nx, y1 - 1.9 * ny)
        pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in (tip, left, right))
        parts.append(f'<polygon fill="#fff" points="{pts}"/>')
    return "".join(parts)


SYMBOLS = {
    "synced": (GREEN, f'<path {LINE} d="M8.6 14.3l2.7 2.7 5-5.4"/>'),
    "paused": (GREY, '<g fill="#fff"><rect x="9.9" y="10.5" width="2.2" height="7" rx=".6"/>'
                     '<rect x="13" y="10.5" width="2.2" height="7" rx=".6"/></g>'),
    "error": (RED, f'<path {LINE} d="M12.5 10.2v4.2"/><circle fill="#fff" cx="12.5" cy="17.3" r="1.3"/>'),
    "offline": (GREY, f'<path {LINE} d="M9.8 11.3l5.4 5.4m0-5.4l-5.4 5.4"/>'),
    "signed_out": (ORANGE, '<rect fill="#fff" x="9.6" y="13.4" width="5.8" height="4.6" rx="1"/>'
                           '<path fill="none" stroke="#fff" stroke-width="1.6" '
                           'd="M10.9 13.6v-1.4a1.6 1.6 0 0 1 3.2 0v1.4"/>'),
    "stopped": (GREY, ""),
}


def svg(colour: str, symbol: str, opacity: float = 1.0) -> str:
    fade = f' opacity="{opacity}"' if opacity < 1 else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
            f'<g fill="{colour}"{fade}>{CLOUD}</g>{symbol}</svg>\n')


def icons() -> dict[str, str]:
    """File name → SVG text, for every icon the tray uses."""
    out = {f"gdrivesync-{state}.svg": svg(colour, symbol, 0.55 if state == "stopped" else 1.0)
           for state, (colour, symbol) in SYMBOLS.items()}
    for i in range(SYNC_FRAMES):
        out[f"gdrivesync-syncing-{i}.svg"] = svg(BLUE, _arrows(i * 180 / SYNC_FRAMES))
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = icons()
    for old in OUT.glob("gdrivesync-*.svg"):
        if old.name not in wanted:
            old.unlink()
    for name, text in wanted.items():
        (OUT / name).write_text(text)
    print(f"wrote {len(wanted)} icons to {OUT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
