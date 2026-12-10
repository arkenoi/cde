#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Each workspace's colours: its colour set from the palette (workspacecolors), with a
slight tone of its primary favorite qube's label colour, and workspaces without one
kept apart from each other.

  - Tone: the colour set's background takes the label colour's hue, muted, at its own
    perceived lightness (Oklab), so it reads as a dusty version of the label and text
    contrast stays about what the palette made it; workspacetint (default 0.25, 0 = off)
    sets how colourful (between the palette colour's and the label's, scaled down). The
    shades
    (top/bottom shadow, select, foreground) are derived from the new background with
    CDE's own rules (MotifColors). A black or gray label has no hue: such a workspace
    gets a slightly greyer, "slate" version of its colour instead.
  - Spread (workspacespread, default on): a workspace without a favorite whose colour is
    close to that of a lower-numbered workspace also without one (they share a colour
    set, or the palette's sets are near each other) is turned round the hue circle,
    keeping its lightness, to the nearby hue that sets it furthest apart; if none does
    better, it keeps the palette's colour. Workspaces with a favorite are not compared,
    so a favorite loading or changing never moves another workspace.
The workspace buttons, their wallpapers (ThemeBackdrops) and the workspace preview and
window list headers all take their colours from colorset(), so they always agree.
The label colour comes from qubesd (Favorites, dom0's own data; remembered in
opts.workspacelabelcache for the next start); anything that is not a plain #rrggbb is
ignored. Without favorites, or outside Qubes, only the spread
applies. SPDX-License-Identifier: MIT
"""
import math
import re

import Globals

TINT = 0.25          # default share of the label colour
LABEL_CHROMA = 0.6   # the label's colourfulness, scaled down: a tone, never the label itself
CLOSE = 0.05         # backgrounds nearer than this (Oklab distance) count as alike
SPREAD_TURNS = (20, -20, 35, -35, 50, -50)   # degrees round the Oklab hue circle
SPREAD_MIN_CHROMA = 0.035                    # a grey is given this much colour to turn

_HEX = re.compile(r'\A#[0-9a-fA-F]{6}\Z')


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _hex(rgb):
    return '#%02x%02x%02x' % tuple(max(0, min(255, int(round(v)))) for v in rgb)


# Oklab (Bjorn Ottosson): lightness L is what the eye sees as lightness, and mixing or
# turning a, b keeps the hue honest (an RGB mix of blue-grey and yellow is olive-green)
def _lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gam(c):
    c = max(0.0, min(1.0, c))
    return 255.0 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055)


def oklab(h):
    r, g, b = (_lin(v) for v in _rgb(h))
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def from_oklab(L, a, b):
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return _hex((_gam(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
                 _gam(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
                 _gam(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)))


def _dist(x, y):
    return sum((p - q) ** 2 for p, q in zip(oklab(x), oklab(y))) ** 0.5


def palette_set(n, opts=None):
    """Colour set n of the current palette: {'bg', 'fg', 'ts', 'bs', 'sel'} (#rrggbb), from
    the panel's loaded colours, else (no panel running, e.g. a theme script) the file."""
    c = getattr(Globals, 'colorshash', None) or {}
    if 'bg_color_%d' % n not in c and opts is not None:
        import os
        import MotifColors
        c = MotifColors.readMotifColors2(getattr(opts, 'ncolors', 8), os.path.normpath(
            os.path.join(Globals.palettedir, opts.currentpalettefile)))
    return {k: c.get('%s_color_%d' % (k, n), '#808080') for k in ('bg', 'fg', 'ts', 'bs', 'sel')}


def derive(bg):
    """fg / ts / bs / sel for background bg, by CDE's rules (as the palette's own sets).
    Only MotifColors' pure functions: its palette globals are not touched."""
    import MotifColors as M
    rgb = M.bbpToRGB(M.encode16bpp(bg))
    b = M.Brightness(rgb)
    if b < M.XmCOLOR_DARK_THRESHOLD:
        f = M.CalculateColorsForDarkBackground
    elif b > M.XmCOLOR_LITE_THRESHOLD:
        f = M.CalculateColorsForLightBackground
    else:
        f = M.CalculateColorsForMediumBackground
    fg, sel, bs, ts = f(rgb)
    to = lambda c: _hex([int(v) >> 8 for v in c])
    return {'bg': bg, 'fg': to(fg), 'ts': to(ts), 'bs': to(bs), 'sel': to(sel)}


def toned(bg, label, t):
    """bg in the label colour's hue, muted, at bg's own perceived lightness (Oklab): its
    colourfulness moves t of the way from bg's own to LABEL_CHROMA of the label's. The
    hue is the label's outright: any hue between two far-apart ones (blue-grey and
    yellow, teal and red) reads as a third label colour (green, purple). A hueless
    (black / gray) label makes bg greyer instead."""
    if t <= 0:
        return bg
    L, a, b = oklab(bg)
    _, la, lb = oklab(label)
    cl = math.hypot(la, lb)
    if cl < 0.03:                                    # black, gray: no hue to lean to
        k = max(0.0, 1.0 - 1.6 * t)
        return from_oklab(L, a * k, b * k)
    c = (1 - t) * math.hypot(a, b) + t * LABEL_CHROMA * cl
    return from_oklab(L, c * la / cl, c * lb / cl)


def _turned(bg, deg):
    L, a, b = oklab(bg)
    c = max(math.hypot(a, b), SPREAD_MIN_CHROMA)
    h = math.atan2(b, a) + math.radians(deg)
    return from_oklab(L, c * math.cos(h), c * math.sin(h))


def _favorite_names(opts, ws):
    try:
        import Favorites
        return Favorites.favorites(opts, ws)
    except Exception:
        return []


def _label(opts, ws):
    """The primary favorite qube's label colour on workspace ws, or None. Until qubesd has
    answered, the colour remembered from last time (opts.workspacelabelcache), so the
    workspaces don't start untinted and change a moment later."""
    names = _favorite_names(opts, ws)
    if not names:
        return None
    col = None
    try:
        import Favorites
        if names[0] in Favorites._info:              # read (None: no such qube any more)
            qi = Favorites._info[names[0]]
            col = qi.get('color') if isinstance(qi, dict) else None
        else:
            cache = getattr(opts, 'workspacelabelcache', None)
            col = cache.get(names[0]) if isinstance(cache, dict) else None
    except Exception:
        return None
    return col if isinstance(col, str) and _HEX.match(col) else None


def labels_now(opts):
    """{favorite qube: label colour} for every workspace's primary qube qubesd has told us
    about (for opts.workspacelabelcache)."""
    out = {}
    try:
        import Favorites
        for ws in range(1, int(getattr(opts, 'nworkspaces', 0) or 0) + 1):
            names = Favorites.favorites(opts, ws)
            if names and isinstance(Favorites._info.get(names[0]), dict):
                col = Favorites._info[names[0]].get('color')
                if isinstance(col, str) and _HEX.match(col):
                    out[names[0]] = col
    except Exception:
        pass
    return out


def _set_nr(opts, ws):
    wc = getattr(opts, 'workspacecolors', None) or []
    d = getattr(opts, 'defaultworkspacecolor', 2)
    try:
        return int(wc[ws]) if ws < len(wc) else int(d)
    except (TypeError, ValueError):
        return 2


def _strength(opts):
    try:
        return max(0.0, min(1.0, float(getattr(opts, 'workspacetint', TINT))))
    except (TypeError, ValueError):
        return TINT


def compute(opts):
    """{workspace number: colour set} for workspaces 1..nworkspaces."""
    n = int(getattr(opts, 'nworkspaces', 0) or 0)
    t = _strength(opts)
    spread = bool(getattr(opts, 'workspacespread', True))
    out, plain = {}, []          # plain: colours of the workspaces without a favorite so far
    for ws in range(1, n + 1):
        cs = palette_set(_set_nr(opts, ws), opts)
        if _favorite_names(opts, ws):
            label = _label(opts, ws)
            if label and t > 0:
                cs = derive(toned(cs['bg'], label, t))
            out[ws] = cs
            continue
        # no favorite: kept apart from the other workspaces without one (never from the
        # toned ones, so loading or changing a favorite elsewhere does not move this one)
        if spread and plain and min(_dist(cs['bg'], p) for p in plain) < CLOSE:
            own = min(_dist(cs['bg'], p) for p in plain)
            best, score = None, own
            for deg in SPREAD_TURNS:
                bg = _turned(cs['bg'], deg)
                d = min(_dist(bg, p) for p in plain)
                if d > score + 0.005:
                    best, score = bg, d
                if score >= CLOSE:
                    break
            if best is not None:
                cs = derive(best)
        out[ws] = cs
        plain.append(cs['bg'])
    return out


def colorset(opts, ws):
    """Workspace ws's colours: {'bg', 'fg', 'ts', 'bs', 'sel'}."""
    try:
        return compute(opts).get(ws) or palette_set(_set_nr(opts, ws), opts)
    except Exception as e:
        print('workspace colours: %r' % (e,))
        return palette_set(_set_nr(opts, ws), opts)


def signature(opts):
    """Changes whenever any workspace's colours change."""
    return tuple(sorted((ws, tuple(sorted(cs.items()))) for ws, cs in compute(opts).items()))
