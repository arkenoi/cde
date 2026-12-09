#!/usr/bin/python3
"""Print, as JSON, the colours xfwm4 takes from the GTK theme for its
decoration colour symbols (active_color_1, active_hilight_1, ...).

This mirrors xfwm4's src/ui_style.c (getUIStyleColor / getUIStyleString,
identical in 4.20.0 and master) and the ui_part/ui_state table in
src/settings.c:
  - the colour is the style context's "color" (fg) or "background-color"
    (bg/light/dark/mid) of a realized GTK widget, with the temporary style
    class "gtkstyle-fallback" and the state flag of the symbol;
  - "light" / "dark" multiply HLS lightness AND saturation by 1.3 / 0.7
    (clamped to 0..1), "mid" averages the two shaded colours channel-wise;
  - a translucent non-"bg" colour is blended over the same state's "bg";
  - channels are written as int(c * 255) (truncated).

Needs PyGObject (GTK 3) and an X display; uses whatever GTK theme the session
has (XSETTINGS) unless GTK_THEME is set.  dom0's system python3 has both.

  XfwmGtkColors.py            -> {"active_color_1": "#rrggbb", ...}
SPDX-License-Identifier: MIT
"""
import colorsys
import json
import sys

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

LIGHTNESS_MULT = 1.3
DARKNESS_MULT = 0.7

#: symbol -> (part, state), from xfwm4 settings.c (indices 6..23 of the table;
#: the text/border symbols 0..5 are not needed here)
SYMBOLS = {
    "active_color_1": ("bg", "selected"),
    "active_hilight_1": ("light", "selected"),
    "active_shadow_1": ("dark", "selected"),
    "active_mid_1": ("mid", "selected"),
    "active_color_2": ("bg", "normal"),
    "active_hilight_2": ("light", "normal"),
    "active_shadow_2": ("dark", "normal"),
    "active_mid_2": ("mid", "normal"),
    "inactive_color_1": ("bg", "insensitive"),
    "inactive_hilight_1": ("light", "insensitive"),
    "inactive_shadow_1": ("dark", "insensitive"),
    "inactive_mid_1": ("mid", "insensitive"),
    "inactive_color_2": ("bg", "normal"),
    "inactive_hilight_2": ("light", "normal"),
    "inactive_shadow_2": ("dark", "normal"),
    "inactive_mid_2": ("mid", "normal"),
}

STATES = {
    "normal": Gtk.StateFlags.NORMAL,
    "active": Gtk.StateFlags.ACTIVE,
    "prelight": Gtk.StateFlags.PRELIGHT,
    "selected": Gtk.StateFlags.SELECTED,
    "insensitive": Gtk.StateFlags.INSENSITIVE,
}


def _shade(rgb, value):
    h, l, s = colorsys.rgb_to_hls(*rgb)
    l = max(min(l * value, 1.0), 0.0)
    s = max(min(s * value, 1.0), 0.0)
    return colorsys.hls_to_rgb(h, l, s)


def _style_color(win, part, state):
    """(r, g, b, a) floats like getUIStyleColor, or None."""
    ctx = win.get_style_context()
    ctx.save()
    ctx.add_class("gtkstyle-fallback")
    flags = STATES[state]
    try:
        if part == "fg":
            c = ctx.get_property("color", flags)
        else:
            c = ctx.get_property("background-color", flags)
    finally:
        ctx.restore()
    rgb = (c.red, c.green, c.blue)
    if part == "light":
        rgb = _shade(rgb, LIGHTNESS_MULT)
    elif part == "dark":
        rgb = _shade(rgb, DARKNESS_MULT)
    elif part == "mid":
        a, b = _shade(rgb, LIGHTNESS_MULT), _shade(rgb, DARKNESS_MULT)
        rgb = tuple((x + y) / 2 for x, y in zip(a, b))
    return rgb + (c.alpha,)


def style_string(win, part, state):
    r, g, b, a = _style_color(win, part, state)
    if a < 1 and part != "bg":
        br, bgr, bb, _ = _style_color(win, "bg", state)
        r, g, b = r * a + br * (1 - a), g * a + bgr * (1 - a), b * a + bb * (1 - a)
    return "#%02x%02x%02x" % tuple(int(v * 0xff) for v in (r, g, b))


def resolve():
    win = Gtk.Window()
    win.realize()            # getUIStyleColor requires a realized widget
    try:
        return {sym: style_string(win, part, state) for sym, (part, state) in SYMBOLS.items()}
    finally:
        win.destroy()


if __name__ == "__main__":
    if not Gtk.init_check(sys.argv)[0]:
        sys.stderr.write("XfwmGtkColors: no display\n")
        sys.exit(2)
    json.dump(resolve(), sys.stdout)
    sys.stdout.write("\n")
