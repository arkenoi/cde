#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""The CDE panel minimized: a thin raised strip along the bottom edge, as wide as
the panel and where the panel's bottom edge was.
Left end: the panel menu. Right end: restore the full panel. Resting the pointer on
the rest of the strip unfolds the panel for a peek.
The strip reserves its own height on screen (an X11 strut).
With the system tray (SysTray.py), the tray icons ride along in a one-row bump that
rises out of the middle of the strip; the bump sits over windows, it reserves nothing.
The push-pin under the panel's lock (PinButton) keeps a peeked panel open.
"""
from PyQt5 import QtCore, QtGui, QtWidgets
import Globals
from PicButton import PicButton


class PanelStrip(QtWidgets.QWidget):
    STRIP = 8       # strip height
    BTN = 26        # end-button width
    HOVER_MS = 350  # resting this long on the strip unfolds the panel for a peek
    PAD = 6         # the bump's padding around the icon row

    def __init__(self, panel):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint)
        self.panel = panel
        self.setAttribute(QtCore.Qt.WA_X11NetWmWindowTypeDock)   # sticky, no focus, kept on top
        self.setWindowTitle('CDE panel (minimized)')
        self.bump = QtCore.QRect()  # the tray's bump, in widget coordinates (null: none)
        self.shift = 0          # the bump pushed down by this much while it rises or sinks
        self.wellw = 0          # width of the icon well in the bump
        self._watched = None    # the tray whose changes the strip follows
        self.setMouseTracking(True)
        # resting on the strip (not on the end buttons or the bump) unfolds the panel for a peek;
        # it folds back once the pointer has left it
        self.hoverTimer = QtCore.QTimer(self)
        self.hoverTimer.setSingleShot(True)
        self.hoverTimer.timeout.connect(lambda: self.panel.restoreFromStrip(peek=True))

    # ------------------------------------------------------------ colours
    def _c(self, k):
        return QtGui.QColor(Globals.colorshash['%s_color_%d' % (k, int(self.panel.opts.panelcolor))])

    def trayColor(self):
        return self._c('bg')            # the icons sit on the panel colour, as in the panel

    # ------------------------------------------------------------ geometry
    def tray(self):
        ta = getattr(self.panel, 'trayArea', None)
        return ta.tray if ta is not None else None

    def bumpLayout(self):
        """(icons shown, bump width, bump height) for the panel's width: one row of
        tray icons, never more than half the strip wide; (0, 0, 0) without icons."""
        tray = self.tray()
        if tray is None:
            return 0, 0, 0
        maxn = max(1, (self.panel.width() // 2) // tray.cell)
        n = min(len(tray.mapped()), maxn)
        if not n:
            return 0, 0, 0
        return n, n * tray.cell + 4 + 2 * self.PAD, tray.cell + 2 * self.PAD

    def targetGeometry(self):
        """The strip's place: the panel's bottom STRIP pixels, so it is always on the
        same screen, at the same x and as wide as the panel that folded into it; with
        tray icons, as much higher as the bump stands out of it."""
        g = self.panel.geometry()
        H = max(self.STRIP, self.bumpLayout()[2])
        return QtCore.QRect(g.x(), g.y() + g.height() - H, g.width(), H)

    def trayChanged(self):
        """Icons came, went or changed size: while folded, the bump follows."""
        if self.isVisible() and not getattr(self.panel, '_folding', False):
            self.relayout()

    def relayout(self):
        tray = self.tray()
        if tray is not None and tray is not self._watched:
            tray.changed.connect(self.trayChanged)      # whenever the tray came to be
            self._watched = tray
        n, bw, bh = self.bumpLayout()
        g = self.targetGeometry()
        W, H = g.width(), g.height()
        self.setFixedSize(W, H)
        self.move(g.topLeft())
        self.wellw = n * tray.cell + 4 if n else 0
        self.bump = QtCore.QRect((W - bw) // 2, 0, bw, H) if n else QtCore.QRect()
        self.shift = 0
        if tray is not None and tray.container is self:
            tray.layout(self.bump.x() + self.PAD + 2, self.PAD + 1, 1, max(1, n))
            for ic in tray.visible():
                ic.cell.setVisible(True)
        self.setMask(self.maskFor(self.bumpHeight()))
        self.update()
        QtCore.QTimer.singleShot(0, self.setStrut)

    def bumpHeight(self):
        return 0 if self.bump.isNull() else self.height() - self.STRIP

    def maskFor(self, h):
        """The strip plus the bottom `h` pixels of the bump (h rises during the fold)."""
        W, H = self.width(), self.height()
        region = QtGui.QRegion(0, H - self.STRIP, W, self.STRIP)
        if not self.bump.isNull() and h > 0:
            region = region.united(QtGui.QRegion(self.bump.x(), H - self.STRIP - int(h), self.bump.width(), int(h)))
        return region

    def setRise(self, h):
        """Animation step: the bump stands `h` pixels out of the strip, its bevelled top
        edge always showing (it slides out of the strip rather than being uncovered).
        The icons show once it is all the way up."""
        if self.bump.isNull():
            return
        self.shift = self.bumpHeight() - int(h)
        tray = self.tray()
        if tray is not None and tray.container is self:
            for ic in tray.visible():
                ic.cell.setVisible(self.shift == 0)
        self.setMask(self.maskFor(int(h)))
        self.update()

    def strutValues(self):
        """_NET_WM_STRUT_PARTIAL for the strip: the space from the strip's top edge to
        the bottom of the whole X screen (the root window), along the strip's width.
        The bump is not reserved."""
        g = self.geometry()
        top = g.y() + g.height() - self.STRIP
        root = QtWidgets.QApplication.primaryScreen().virtualGeometry()
        bottom = max(0, root.y() + root.height() - top)
        return [0, 0, 0, bottom, 0, 0, 0, 0, 0, 0, g.x(), g.x() + g.width() - 1]

    def setStrut(self):
        """Reserve the strip at the bottom of the screen, so maximized windows stay
        clear of it (X11 only; fails soft)."""
        try:
            from Xlib import display, Xatom
            d = display.Display()
            try:
                w = d.create_resource_object('window', int(self.winId()))
                partial = self.strutValues()
                w.change_property(d.intern_atom('_NET_WM_STRUT_PARTIAL'), Xatom.CARDINAL, 32, partial)
                w.change_property(d.intern_atom('_NET_WM_STRUT'), Xatom.CARDINAL, 32, partial[:4])
                d.flush()
            finally:
                d.close()
        except Exception as e:
            print('panel strip: strut: ' + repr(e))

    def stripRect(self):
        return QtCore.QRect(0, self.height() - self.STRIP, self.width(), self.STRIP)

    def leftButton(self):
        return QtCore.QRect(0, self.height() - self.STRIP, self.BTN, self.STRIP)

    def rightButton(self):
        return QtCore.QRect(self.width() - self.BTN, self.height() - self.STRIP, self.BTN, self.STRIP)

    def onStrip(self, pos):
        """True on the strip between its end buttons and off the tray's bump (where
        resting means: peek)."""
        if self.leftButton().contains(pos) or self.rightButton().contains(pos):
            return False
        if not self.bump.isNull() and self.bump.contains(pos):
            return False
        return self.stripRect().contains(pos)

    # ------------------------------------------------------------ drawing
    def _bevel(self, p, r, up=True, n=2):
        ts, bs = self._c('ts'), self._c('bs')
        for i in range(n):
            rr = r.adjusted(i, i, -i, -i)        # QRect right()/bottom() are the last pixel
            p.setPen(ts if up else bs)
            p.drawLine(rr.topLeft(), rr.topRight())
            p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(bs if up else ts)
            p.drawLine(rr.bottomLeft(), rr.bottomRight())
            p.drawLine(rr.topRight(), rr.bottomRight())

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        bg = self._c('bg')
        tray = self.tray()
        strip = self.stripRect()
        p.fillRect(strip, bg)
        self._bevel(p, strip)
        if not self.bump.isNull():
            p.save()
            if self.shift:      # rising or sinking: it comes out of the strip, not over it
                p.setClipRect(QtCore.QRect(0, 0, self.width(), strip.y()))
            bump = self.bump.translated(0, self.shift)
            p.fillRect(bump, bg)
            self._bevel(p, bump.adjusted(0, 0, 0, 2))    # open at the bottom: it merges into the strip
            if self.wellw:
                well = QtCore.QRect(bump.x() + self.PAD, bump.y() + self.PAD - 1, self.wellw, tray.cell + 4)
                p.fillRect(well, self.trayColor())
                self._bevel(p, well, up=False, n=1)
            p.restore()
            p.setPen(self._c('bs'))     # the strip's bottom edge runs on under the bump
            for i in range(2):
                p.drawLine(self.bump.left(), strip.bottom() - i, self.bump.right(), strip.bottom() - i)
        for r, kind in ((self.leftButton(), 'menu'), (self.rightButton(), 'restore')):
            p.fillRect(r.adjusted(1, 1, -1, -1), bg)
            self._bevel(p, r.adjusted(1, 1, -1, -1), n=1)
            p.setPen(self._c('bs'))
            p.setBrush(self._c('bs'))
            cx, cy = r.center().x(), r.center().y() + 1
            if kind == 'restore':       # small up-pointing triangle
                p.drawPolygon(QtGui.QPolygon([QtCore.QPoint(cx - 4, cy + 2), QtCore.QPoint(cx + 4, cy + 2),
                                              QtCore.QPoint(cx, cy - 2)]))
            else:                       # window-menu bar
                p.drawRect(cx - 5, cy - 1, 10, 2)
        p.end()

    # ------------------------------------------------------------ input
    def mousePressEvent(self, e):
        if self.rightButton().contains(e.pos()):
            self.panel.restoreFromStrip()
        elif self.leftButton().contains(e.pos()):
            self.panel.showPanelMenu(self.mapToGlobal(self.leftButton().topLeft()), above=True)
        else:
            super().mousePressEvent(e)

    def leaveEvent(self, e):
        self.hoverTimer.stop()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e):
        if self.onStrip(e.pos()):
            if not self.hoverTimer.isActive():
                self.hoverTimer.start(self.HOVER_MS)
        else:
            self.hoverTimer.stop()
        tip = ''
        if self.rightButton().contains(e.pos()):
            tip = 'Restore the panel'
        elif self.leftButton().contains(e.pos()):
            tip = 'Panel menu'
        self.setToolTip(tip)
        super().mouseMoveEvent(e)


class FoldOverlay(QtWidgets.QWidget):
    """Stand-in for the panel while it folds: a snapshot drawn at a shrinking height
    with its top border kept on the moving top edge, so the frame stays intact."""
    def __init__(self):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint
                         | QtCore.Qt.X11BypassWindowManagerHint)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.pm, self.k, self.x0, self.bottom = None, 0, 0, 0

    def setup(self, pm, k, x, bottom):
        """pm: the panel snapshot; k: its top border height; x, bottom: where the
        panel's left and bottom edges are (the overlay grows and shrinks upwards)."""
        self.pm, self.k, self.x0, self.bottom = pm, k, x, bottom

    def setH(self, h):
        h = max(self.k + 1, int(h))
        self.setGeometry(self.x0, self.bottom - h, self.pm.width(), h)
        self.repaint()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        W, H, h = self.pm.width(), self.pm.height(), self.height()
        k = min(self.k, h)
        p.drawPixmap(0, 0, self.pm, 0, 0, W, k)                     # top border, riding the edge
        p.drawPixmap(0, k, self.pm, 0, H - (h - k), W, h - k)       # the rest, from the bottom up
        p.end()


class PinButton(PicButton):
    """Push-pin in the empty space under the lock: pinned, a panel unfolded by hovering
    the minimized strip stays open instead of folding back."""
    def __init__(self, panel, opts, parent):
        super().__init__('lockbottom', 'lockbottom', 'empty', opts, parent)
        self.panel = panel
        self.setCheckable(True)
        self.setChecked(bool(getattr(opts, 'panelsticky', False)))
        self.toggled.connect(self.onToggle)
        self.updateTip()

    def updateTip(self):
        self.setToolTip('Pinned: the panel stays open' if self.isChecked()
                        else 'Pin: keep the panel open after unfolding it by hovering')

    def onToggle(self, on):
        self.panel.opts.panelsticky = bool(on)
        self.updateTip()
        self.panel.saveAll()
        self.update()

    def paintEvent(self, event):
        # the cell scaled like every other panel sprite; the pin drawn on top as pixel
        # art at screen pixels (scaling a 1px outline smears it at uneven sizes)
        pc = int(self.panel.opts.panelcolor)
        dpr = self.devicePixelRatioF()
        w, h = int(round(self.width() * dpr)), int(round(self.height() * dpr))
        if w <= 0 or h <= 0:
            return
        key = (self.isChecked(), Globals.colorshash.get('ts_color_%d' % pc), Globals.colorshash.get('bs_color_%d' % pc),
               Globals.IMG['lockbottom'].img.cacheKey(), w, h)
        if getattr(self, '_pinKey', None) != key:
            self._pinKey, self._pinImg = key, pin_sprite(Globals.IMG['lockbottom'].img, self.isChecked(), pc, w, h)
            self._pinImg.setDevicePixelRatio(dpr)
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, self._pinImg)
        p.end()


#: the lock sprite's greys: light edge, body, dark right edge, black bottom
PIN_GREYS = {'W': '#dddfdc', 'g': '#929491', 'k': '#414240', '#': '#000100'}


PIN_SIZE = 1.1      # the pin, relative to its first design in sprite pixels


def _pin_shapes(pinned, s=1.0):
    """Parts of a push-pin, axis vertical through pixel centres, needle down:
    (x0, y0, x1, y1, kind); kind 'n' is the needle (always one pixel wide)."""
    return [(-4.4 * s, -8.4 * s, 4.4 * s, -4.6 * s, 'cap'), (-2.4 * s, -4.6 * s, 2.4 * s, 0.4 * s, 'collar'),
            (-5.4 * s, 0.6 * s, 5.4 * s, 2.4 * s, 'flange'),
            (-0.4, 2.6 * s, 0.4, (4.4 if pinned else 8.4) * s, 'n')]


def pin_pixels(pinned, s=1.0):
    """{(x, y): code} of the pin: upright with the needle stuck in when pinned, lying
    on its side (needle to the left) when not. Shaded like the lock: light top/left
    edge, dark right/bottom edge, and the lock's etched outline (s: shadow on the
    top/left side, T: highlight on the bottom/right)."""
    shapes = _pin_shapes(pinned, s)

    def part(x, y):
        u, v = (x, y) if pinned else (y, -x)          # lying: turned a quarter
        for x0, y0, x1, y1, kind in shapes:
            if x0 <= u <= x1 and y0 <= v <= y1:
                if kind == 'cap' and abs(u) >= 4 * s and v <= -8 * s:
                    return None                       # rounded cap
                return kind
        return None

    n = int(14 * max(1.0, s)) + 1
    R = range(-n, n + 1)
    inside = {(x, y): part(x, y) for x in R for y in R}
    out = {}
    for (x, y), k in inside.items():
        if k is None:
            continue
        if k == 'n':
            out[(x, y)] = '#'
            continue
        up, left = inside.get((x, y - 1)), inside.get((x - 1, y))
        down, right = inside.get((x, y + 1)), inside.get((x + 1, y))
        if down in (None, 'n') and k != 'collar':
            out[(x, y)] = '#'
        elif right in (None, 'n'):
            out[(x, y)] = 'k'
        elif up in (None, 'n') or left in (None, 'n'):
            out[(x, y)] = 'W'
        else:
            out[(x, y)] = 'g'

    def pocket(x, y):
        # outside, but hemmed in along the pin's axis (under the cap / above the
        # flange, beside the collar): no outline there, it only makes dots
        reach = range(1, int(round(7 * s)) + 1)
        if pinned:
            return any(inside.get((x, y - d)) for d in (1, 2)) and any(inside.get((x, y + d)) for d in reach)
        return any(inside.get((x - d, y)) for d in (1, 2)) and any(inside.get((x + d, y)) for d in reach)

    for (x, y), k in inside.items():
        if k is not None:
            continue
        side = inside.get((x + 1, y)) if pinned else inside.get((x, y + 1))      # the collar's own sides
        side2 = inside.get((x - 1, y)) if pinned else inside.get((x, y - 1))
        if pocket(x, y) and not ((side == 'collar') or (side2 == 'collar')):
            continue
        if not pinned and inside.get((x - 1, y)) == 'flange':
            continue                                  # lying: the flange's cap side
        if inside.get((x + 1, y)) or inside.get((x, y + 1)):
            out[(x, y)] = 's'
        elif inside.get((x - 1, y)) or inside.get((x, y - 1)):
            out[(x, y)] = 'T'
    return out


def pin_sprite(bg, pinned, panelcolor, w, h):
    """The 'lockbottom' cell scaled to w x h screen pixels with the pin drawn in at
    screen pixels: each pin pixel is t x t screen pixels (t = the panel's scale,
    rounded down), the pin PIN_SIZE times its sprite-pixel design. Its box is centred
    under the lock (sprite column 17.5) at sprite row 17.5, at whole screen pixels."""
    f = h / 39.0                                  # screen pixels per sprite pixel
    t = max(1, int(f + 0.05))                     # screen pixels per pin pixel (never coarser than the design)
    px = pin_pixels(pinned, PIN_SIZE * f / t)
    img = bg.scaled(w, h, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation).toImage() \
        .convertToFormat(QtGui.QImage.Format_ARGB32)
    xs = [x for x, y in px]
    ys = [y for x, y in px]
    ox = int(round(17.5 * f - t * (min(xs) + max(xs) + 1) / 2.0))
    oy = int(round(17.5 * f - t * (min(ys) + max(ys) + 1) / 2.0))
    cols = dict(PIN_GREYS)
    cols['s'] = Globals.colorshash.get('bs_color_%d' % panelcolor, '#404040')
    cols['T'] = Globals.colorshash.get('ts_color_%d' % panelcolor, '#ffffff')
    p = QtGui.QPainter(img)
    for (x, y), c in px.items():
        p.fillRect(ox + x * t, oy + y * t, t, t, QtGui.QColor(cols[c]))
    p.end()
    return QtGui.QPixmap.fromImage(img)
