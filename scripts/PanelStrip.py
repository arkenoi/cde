#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""The CDE panel minimized: a thin raised strip along the bottom edge, as wide as
the panel, with the system tray as a single-row bump in the middle, the keyboard
layout flag at its right end (when the panel shows one).
Left end: the panel's window menu. Right end: restore the full panel.
The strip reserves its own height on screen (strut); the bump sits over windows.
SPDX-License-Identifier: MIT
"""
from PyQt5 import QtCore, QtGui, QtWidgets
import Globals


class PanelStrip(QtWidgets.QWidget):
    STRIP = 8       # strip height
    BTN = 26        # end-button width
    PAD = 6         # bump padding around the icon row

    def __init__(self, panel):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint)
        self.panel = panel
        self.setAttribute(QtCore.Qt.WA_X11NetWmWindowTypeDock)   # sticky, no focus, kept on top
        self.setWindowTitle('CDE panel (minimized)')
        self.bump = QtCore.QRect()
        self.shift = 0          # bump pushed down by this much while it rises/sinks
        self.setMouseTracking(True)
        # resting on the strip (not the tray bump, not the end buttons) unfolds the
        # panel for a peek; it folds back once the pointer has left it
        self.hoverTimer = QtCore.QTimer(self)
        self.hoverTimer.setSingleShot(True)
        self.hoverTimer.timeout.connect(lambda: self.panel.restoreFromStrip(peek=True))
        self.flag = None        # the keyboard layout flag, a second one living in the bump
        self.wellw = 0
        if getattr(panel, 'kbdFlag', None) is not None:
            try:
                import KbdLayout
                self.flag = KbdLayout.KbdFlag(panel, self)
            except Exception as ex:
                print('panel strip: keyboard flag: ' + repr(ex))

    # ------------------------------------------------------------ colours
    def _c(self, k):
        return QtGui.QColor(Globals.colorshash['%s_color_%d' % (k, int(self.panel.opts.panelcolor))])

    def trayColor(self):
        ta = getattr(self.panel, 'trayArea', None)
        return ta.trayColor() if ta is not None else self._c('bg')     # same as the full panel

    # ------------------------------------------------------------ geometry
    def tray(self):
        ta = getattr(self.panel, 'trayArea', None)
        return ta.tray if ta is not None else None

    def flagSize(self):
        """The flag as on the panel, made smaller if it would not fit the icon row."""
        if self.flag is None:
            return 0, 0
        tray = self.tray()
        cell = tray.cell if tray else 26
        pf = self.panel.kbdFlag
        fw, fh = (pf.width(), pf.height()) if pf.width() > 2 else (self.flag.FLAG_W + 2, self.flag.FLAG_H + 2)
        if fh > cell - 4:
            fw, fh = max(8, round((fw - 2) * (cell - 6) / max(1, fh - 2)) + 2), cell - 4
        return fw, fh

    def relayout(self):
        tray = self.tray()
        scr = QtWidgets.QApplication.primaryScreen().geometry()
        W = self.panel.width()
        cell = tray.cell if tray else 26
        # the bump never takes more than half the strip: icons beyond that stay hidden
        maxn = max(1, (W // 2) // cell)
        n = min(len(tray.mapped()), maxn) if tray else 0
        fw, fh = self.flagSize()
        self.wellw = n * cell + 4 if n else 0
        inner = self.wellw + (self.PAD if n and fw else 0) + fw
        bw = inner + 2 * self.PAD if inner else 0
        bh = cell + 2 * self.PAD if inner else 0
        H = max(self.STRIP, bh)
        self.setFixedSize(W, H)
        self.move(scr.x() + (scr.width() - W) // 2, scr.y() + scr.height() - H)
        self.bump = QtCore.QRect((W - bw) // 2, 0, bw, H) if inner else QtCore.QRect()
        self.shift = 0
        if tray is not None and tray.container is self:
            tray.layout(self.bump.x() + self.PAD + 2, self.PAD + 1, 1, maxn)
        if self.flag is not None:
            # right of the tray well, centred on the icon row
            fx = self.bump.x() + self.PAD + self.wellw + (self.PAD if n else 0)
            fy = self.PAD - 1 + (cell + 4 - fh) // 2
            self.flag.setGeometry(fx, fy, fw, fh)
            self.flag.setVisible(True)
            self.flag.raise_()
        region = QtGui.QRegion(0, H - self.STRIP, W, self.STRIP)
        if inner:
            region = region.united(QtGui.QRegion(self.bump))
        self.setMask(region)
        self.update()
        QtCore.QTimer.singleShot(0, self.setStrut)

    def bumpHeight(self):
        return 0 if self.bump.isNull() else self.height() - self.STRIP

    def maskFor(self, h):
        """Strip plus the bottom `h` pixels of the bump (for the fold animation)."""
        W, H = self.width(), self.height()
        region = QtGui.QRegion(0, H - self.STRIP, W, self.STRIP)
        if not self.bump.isNull() and h > 0:
            region = region.united(QtGui.QRegion(self.bump.x(), H - self.STRIP - h, self.bump.width(), h))
        return region

    def setRise(self, h):
        """Animation step: the bump stands `h` pixels out of the strip, its bevelled top
        edge always showing (it slides out of the strip rather than being uncovered)."""
        if self.bump.isNull():
            return
        self.shift = self.bumpHeight() - int(h)
        tray = self.tray()
        if tray is not None and tray.container is self:
            for ic in tray.visible():
                ic.cell.setVisible(self.shift == 0)     # icons appear once the bump is up
        if self.flag is not None:
            self.flag.setVisible(self.shift == 0)
        self.setMask(self.maskFor(int(h)))
        self.update()

    def setStrut(self):
        """Reserve the strip (not the bump) at the bottom of the screen."""
        try:
            from Xlib import display, Xatom
            d = display.Display()
            w = d.create_resource_object('window', int(self.winId()))
            g = self.geometry()
            w.change_property(d.intern_atom('_NET_WM_STRUT_PARTIAL'), Xatom.CARDINAL, 32,
                              [0, 0, 0, self.STRIP, 0, 0, 0, 0, 0, 0, g.x(), g.x() + g.width() - 1])
            w.change_property(d.intern_atom('_NET_WM_STRUT'), Xatom.CARDINAL, 32, [0, 0, 0, self.STRIP])
            d.flush()
            d.close()
        except Exception as e:
            print('panel strip: strut: ' + repr(e))

    def leftButton(self):
        return QtCore.QRect(0, self.height() - self.STRIP, self.BTN, self.STRIP)

    def rightButton(self):
        return QtCore.QRect(self.width() - self.BTN, self.height() - self.STRIP, self.BTN, self.STRIP)

    # ------------------------------------------------------------ drawing
    def _bevel(self, p, r, up=True, n=2):
        ts, bs = self._c('ts'), self._c('bs')
        for i in range(n):
            rr = r.adjusted(i, i, -i - 1, -i - 1)
            p.setPen(ts if up else bs)
            p.drawLine(rr.topLeft(), rr.topRight())
            p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(bs if up else ts)
            p.drawLine(rr.bottomLeft(), rr.bottomRight())
            p.drawLine(rr.topRight(), rr.bottomRight())

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        bg = self._c('bg')
        W, H = self.width(), self.height()
        strip = QtCore.QRect(0, H - self.STRIP, W, self.STRIP)
        p.fillRect(strip, bg)
        self._bevel(p, strip)
        if not self.bump.isNull():
            p.save()
            if self.shift:      # rising/sinking: comes out of the strip, not over it
                p.setClipRect(QtCore.QRect(0, 0, W, H - self.STRIP))
            bump = self.bump.translated(0, self.shift)
            p.fillRect(bump, bg)
            self._bevel(p, bump.adjusted(0, 0, 0, 2))     # open at the bottom: merges into the strip
            if self.wellw:
                cell = self.tray().cell
                well = QtCore.QRect(bump.x() + self.PAD, bump.y() + self.PAD - 1, self.wellw, cell + 4)
                p.fillRect(well, self.trayColor())
                self._bevel(p, well, up=False, n=1)
            p.restore()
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

    def onStrip(self, pos):
        if self.leftButton().contains(pos) or self.rightButton().contains(pos):
            return False
        if not self.bump.isNull() and self.bump.contains(pos):
            return False
        return pos.y() >= self.height() - self.STRIP

    def leaveEvent(self, e):
        self.hoverTimer.stop()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e):
        if self.onStrip(e.pos()):
            if not self.hoverTimer.isActive():
                self.hoverTimer.start(350)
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


from PicButton import PicButton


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
        key = (self.isChecked(), Globals.colorshash.get('ts_color_%d' % pc), Globals.colorshash.get('bs_color_%d' % pc),
               Globals.IMG['lockbottom'].img.cacheKey(), w, h)
        if getattr(self, '_pinKey', None) != key and w > 0 and h > 0:
            self._pinKey, self._pinImg = key, pin_sprite(Globals.IMG['lockbottom'].img, self.isChecked(), pc, w, h)
            self._pinImg.setDevicePixelRatio(dpr)
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, self._pinImg)
        p.end()


#: the lock sprite's greys: light edge, body, stripes, dark right edge, black bottom
PIN_GREYS = {'W': '#dddfdc', 'g': '#929491', 'd': '#626461', 'k': '#414240', '#': '#000100'}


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
            out[(x, y)] = 'g' if k != 'cap' or (y % 2) else 'g'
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
    under the lock (sprite column 17.5) and level with the EXIT label across the
    pager (row 17.5), at whole screen pixels."""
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
