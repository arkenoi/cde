#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Qubes wallpaper in CDE colours: the logo of the stock Qubes wallpaper (Qubes Steel,
from dom0's qubes-artwork package, never shipped here) drawn over a workspace's CDE
backdrop, in that workspace's colour set.

The logo's opacity is taken from the stock image (white logo over a flat colour):
the near-opaque Q becomes a solid face in the colour set's top-shadow colour with a
soft bottom-shadow drop shadow, the translucent cubes stay translucent in the same
colour. Also the workspaces' Gradient: an ordered (8x8 Bayer) dither from the colour
set's background (the colour picked for the workspace, at the top) through select to
bottom shadow, made pixel for pixel at screen
size (never rescaled, which is what smears a dither). Pure Qt, no extra packages.
SPDX-License-Identifier: MIT
"""
import glob
import os
import re

from PyQt5 import QtCore, QtGui

SOURCES = ['/usr/share/wallpapers/Qubes_Steel/contents/images/*.png']
GRADIENT_START = 0.0     # the Gradient begins at the selected (background) colour
GHOST = 0.85             # opacity of the translucent cubes
SHADOW = 0.6             # opacity of the Q's drop shadow
EDGE = 0.5               # opacity of the shade on the Q's lower-right inner edge

_gray_cache = {}


def find_source(w, h):
    """The stock wallpaper image whose aspect ratio is closest to w:h (then the
    smallest one at least h high), or None."""
    best = None
    for pat in SOURCES:
        for f in glob.glob(pat):
            m = re.match(r'(\d+)x(\d+)\.png$', os.path.basename(f))
            if not m:
                continue
            sw, sh = int(m.group(1)), int(m.group(2))
            key = (abs(sw / sh - w / h) > 0.01 and abs(sw / sh - w / h), sh < h, sh)
            if best is None or key < best[0]:
                best = (key, f)
    return best[1] if best else None


def _gray(src, w, h):
    """(Grayscale8 image of the logo source scaled into w x h, its background level, x, y)."""
    k = (src, os.path.getmtime(src), w, h)
    if k in _gray_cache:
        return _gray_cache[k]
    img = QtGui.QImage(src)
    if img.isNull():
        return None
    g = img.convertToFormat(QtGui.QImage.Format_Grayscale8)
    bgl = QtGui.qGray(img.pixel(5, 5))
    s = min(w / g.width(), h / g.height())
    g = g.scaled(max(1, round(g.width() * s)), max(1, round(g.height() * s)),
                 QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
    g = g.convertToFormat(QtGui.QImage.Format_Grayscale8)   # smooth scaling returns 32-bit
    r = (g, bgl, (w - g.width()) // 2, (h - g.height()) // 2)
    _gray_cache.clear()
    _gray_cache[k] = r
    return r


def _layer(gray, color, alpha_of):
    """ARGB image: `color` with per-pixel alpha = alpha_of(gray value)."""
    if gray.format() != QtGui.QImage.Format_Grayscale8:
        gray = gray.convertToFormat(QtGui.QImage.Format_Grayscale8)
    ptr = gray.constBits()
    ptr.setsize(gray.bytesPerLine() * gray.height())
    data = bytes(ptr)
    idx = QtGui.QImage(data, gray.width(), gray.height(), gray.bytesPerLine(), QtGui.QImage.Format_Indexed8)
    c = QtGui.QColor(color)
    idx.setColorTable([QtGui.qRgba(c.red(), c.green(), c.blue(), max(0, min(255, int(alpha_of(v))))) for v in range(256)])
    return idx.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)   # owns its pixels


def _blur(img, f):
    w, h = img.width(), img.height()
    small = img.scaled(max(1, w // f), max(1, h // f), QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
    return small.scaled(w, h, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)


#: 8x8 Bayer matrix (ordered dither thresholds 0..63)
B8 = [[0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
      [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
      [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
      [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]]


def dither_gradient(w, h, stops, start=GRADIENT_START):
    """w x h image: top to bottom down the colour ramp `stops` (only those colours,
    ordered dither between neighbours), beginning `start` of the way down it."""
    cols = [QtGui.QColor(c).rgb() for c in stops]
    n = len(cols) - 1
    col = QtGui.QImage(8, h, QtGui.QImage.Format_RGB32)
    for y in range(h):
        p = (start + (1 - start) * y / max(1, h - 1)) * n
        k = min(int(p), n - 1)
        f = p - k
        a, b = cols[k], cols[k + 1]
        row = B8[y % 8]
        for x in range(8):
            col.setPixel(x, y, b if (row[x] + 0.5) / 64 < f else a)
    out = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
    p = QtGui.QPainter(out)
    p.drawTiledPixmap(0, 0, w, h, QtGui.QPixmap.fromImage(col))
    p.end()
    return out


def cover(path, w, h):
    """The image file zoomed to fill w x h (centre kept), or None."""
    img = QtGui.QImage(path)
    if img.isNull():
        return None
    img = img.scaled(w, h, QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
    return img.copy((img.width() - w) // 2, (img.height() - h) // 2, w, h).convertToFormat(QtGui.QImage.Format_RGB32)


def background(tile_png, w, h):
    """The backdrop (as the panel rendered it) filling w x h; a screen-sized one is kept."""
    t = QtGui.QImage(tile_png)
    if t.isNull():
        return None
    out = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
    p = QtGui.QPainter(out)
    p.drawTiledPixmap(0, 0, w, h, QtGui.QPixmap.fromImage(t))
    p.end()
    return out


def compose(tile_png, out_png, colors, w, h):
    """Write out_png: the backdrop tile_png filling w x h with the Qubes logo in
    colors = {'ts': .., 'bs': .., 'sel': ..}. False if there is nothing to draw it from."""
    src = find_source(w, h)
    base = background(tile_png, w, h)
    if base is None:
        return False
    if src is None:
        print('Qubes wallpaper: no stock Qubes wallpaper found (qubes-artwork); backdrop only')
        return base.save(out_png, 'PNG')
    g = _gray(src, w, h)
    if g is None:
        return base.save(out_png, 'PNG')
    gray, bgl, x, y = g
    span = max(1, 255 - bgl)

    def a(v):                                  # logo opacity from the stock image
        return max(0, min(255, (v - bgl) * 255 / span))

    def solid(v):
        o = a(v)
        return 0 if o < 180 else 255 if o > 235 else (o - 180) * 255 / 55

    ghost = _layer(gray, colors['ts'], lambda v: max(0, a(v) - solid(v)) * GHOST)
    face = _layer(gray, colors['ts'], solid)
    shadow = _blur(_layer(gray, colors['bs'], lambda v: solid(v) * SHADOW), 3)
    edge = _layer(gray, colors['sel'], solid)
    ep = QtGui.QPainter(edge)                  # keep only the face's lower-right rim
    ep.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationOut)
    ep.drawImage(-2, -2, face)
    ep.end()
    edge = _blur(edge, 2)

    p = QtGui.QPainter(base)
    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
    p.drawImage(x, y, ghost)
    p.drawImage(x + 3, y + 3, shadow)
    p.drawImage(x, y, face)
    p.setOpacity(EDGE)
    p.drawImage(x, y, edge)
    p.end()
    return base.save(out_png, 'PNG')


if __name__ == '__main__':     # QubesWallpaper.py tile.png out.png ts bs sel W H
    import sys
    app = QtGui.QGuiApplication(sys.argv[:1])
    a = sys.argv[1:]
    ok = compose(a[0], a[1], {'ts': a[2], 'bs': a[3], 'sel': a[4]}, int(a[5]), int(a[6]))
    sys.exit(0 if ok else 1)
