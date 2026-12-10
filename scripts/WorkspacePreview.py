#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""Hover preview for the CDE panel's workspace buttons.

Resting the pointer on a workspace button pops up a schematic of that workspace:
a scaled-down screen in the workspace's colour, with each window drawn as a
rectangle at its real position and size, a title strip with its title, and its
icon when it fits. Minimized windows are listed by name underneath.

The windows are drawn in the workspace's own palette colour set: body in its top
shadow colour, title strip in its select colour, the focused window's title strip
in its bottom shadow colour. The popup's frame is in the panel's colour set.

Only window geometry, titles and icons are read (through WinTasks), never window
contents. The window switcher (WindowList.py) embeds the same picture.
"""
from PyQt5 import QtCore, QtGui, QtWidgets
from Xlib import Xatom
import Globals
import WinTasks
from WinTasks import _disp, _atom, _ints, _atom_list, _text

HOVER_MS = 1000         # resting the pointer this long on a workspace button shows the preview
MAX_ICONS = 64          # window icons read per preview (the topmost visible windows)
MAX_MINI_LINES = 8      # minimized windows listed by name under the hover preview


class PWin(object):
    """One window as the preview draws it: frame geometry in root coordinates."""
    __slots__ = ('wid', 'x', 'y', 'w', 'h', 'title', 'icon', 'hidden', 'active', '_xwin')


def windows_on(desktop):
    """The windows on workspace `desktop` (0-based) as [PWin], bottom to top, in root
    window coordinates. Sticky windows, docks, desktops and skip-pager windows are left
    out, and so is a window that vanishes or misbehaves while it is read."""
    d = _disp()
    root = d.screen().root
    active = WinTasks.focused_window()
    skip = (_atom('_NET_WM_WINDOW_TYPE_DOCK'), _atom('_NET_WM_WINDOW_TYPE_DESKTOP'))
    out = []
    for wid in _ints(root, '_NET_CLIENT_LIST_STACKING', Xatom.WINDOW) or []:
        try:
            w = d.create_resource_object('window', wid)
            desk = _ints(w, '_NET_WM_DESKTOP')
            if not desk or desk[0] != desktop:
                continue
            types = _atom_list(w, '_NET_WM_WINDOW_TYPE')
            if any(t in types for t in skip):
                continue
            state = _atom_list(w, '_NET_WM_STATE')
            if _atom('_NET_WM_STATE_SKIP_PAGER') in state:
                continue
            g = w.get_geometry()
            t = w.translate_coords(root, 0, 0)
            ext = _ints(w, '_NET_FRAME_EXTENTS') or [0, 0, 0, 0]
            l, r, top, b = (list(ext) + [0, 0, 0, 0])[:4]
            title = WinTasks.clean_title(_text(w, '_NET_WM_NAME') or _text(w, 'WM_NAME') or '')
            w.get_attributes()                          # still there after the last read
            p = PWin()
            p.wid, p.x, p.y = wid, -t.x - l, -t.y - top
            p.w, p.h = g.width + l + r, g.height + top + b
            p.title, p.icon, p._xwin = title, None, w
            p.hidden = _atom('_NET_WM_STATE_HIDDEN') in state
            p.active = wid == active
        except Exception:
            continue                                    # closed meanwhile, or a bad property
        out.append(p)
    # icons: only for drawn (not minimized) windows, at most MAX_ICONS, topmost first
    n = 0
    for p in reversed(out):
        if not p.hidden and n < MAX_ICONS:
            p.icon = WinTasks.read_icon(p._xwin, _atom('_NET_WM_ICON'), 32)
            n += 1
    return out


def color(key, fallback):
    """A colour of the current palette (Globals.colorshash), e.g. 'bg_color_5'."""
    try:
        return QtGui.QColor(Globals.colorshash[key])
    except Exception:
        return QtGui.QColor(fallback)


def panel_font():
    """The panel's font (Settings), else Qt's default."""
    f = QtGui.QFont()
    name = getattr(Globals, 'font', None)
    if name:
        f = QtGui.QFont(name)
    try:
        if int(Globals.fontSize) > 0:
            f.setPixelSize(int(Globals.fontSize))
    except Exception:
        pass
    return f


def _ink(c):
    """Black or white, whichever reads better on c."""
    return QtGui.QColor('#000000') if (299 * c.red() + 587 * c.green() + 114 * c.blue()) >= 128000 \
        else QtGui.QColor('#ffffff')


def bevel(p, r, top, bottom, n):
    """CDE bevel: n lines of `top` on the top/left edges, `bottom` on the bottom/right."""
    for i in range(n):
        rr = r.adjusted(i, i, -i - 1, -i - 1)
        p.setPen(top)
        p.drawLine(rr.topLeft(), rr.topRight())
        p.drawLine(rr.topLeft(), rr.bottomLeft())
        p.setPen(bottom)
        p.drawLine(rr.bottomLeft(), rr.bottomRight())
        p.drawLine(rr.topRight(), rr.bottomRight())


class WorkspacePreview(QtWidgets.QWidget):
    """Popup above a workspace button (parent None), or the picture at the top of the
    window switcher (embedded)."""
    MAXW, H = 480, 150      # the screen picture fits in this box

    def __init__(self, parent=None):
        if parent is None:      # the hover preview: a tooltip-like window
            super().__init__(None, QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        else:                   # embedded at the top of the window switcher
            super().__init__(parent)
        self.embedded = parent is not None
        self.list_minimized = True
        self.on_pick = None     # callable(wid): a window rectangle was clicked
        self._hits = []
        self.wins, self.name, self.colorset, self.panelset = [], '', 2, 5
        self.mini, self.drawn = [], []

    def show_for(self, button, desktop, name, colorset, panelset=5):
        scr = self.prepare(button, desktop, name, colorset, panelset)
        g = button.mapToGlobal(QtCore.QPoint(button.width() // 2 - self.width() // 2, 0))
        y = g.y() - self.height() - 4
        if y < scr.top():                               # no room above: below the button
            y = g.y() + button.height() + 4
        y = max(scr.top(), min(y, scr.bottom() - self.height()))
        x = max(scr.left(), min(g.x(), scr.right() - self.width()))
        self.move(x, y)
        self.show()
        self.update()

    def prepare(self, button, desktop, name, colorset, panelset=5, list_minimized=True):
        """Read the windows and size the widget; returns the button's screen geometry.
        The picture is the whole X screen (all monitors), as in a pager: window
        positions are root window coordinates."""
        sw, sh = WinTasks.root_size()
        self.layout_for(windows_on(desktop), sw, sh, name, colorset, panelset, list_minimized)
        return QtWidgets.QApplication.desktop().screenGeometry(button)

    def layout_for(self, wins, sw, sh, name, colorset, panelset=5, list_minimized=True):
        """Size the widget for `wins` ([PWin]) on a sw x sh screen."""
        self.list_minimized = list_minimized
        self.wins, self.name, self.colorset, self.panelset = wins, name, colorset, panelset
        self.setFont(panel_font())
        self.sw, self.sh = max(1, sw), max(1, sh)
        self.sc = min(self.MAXW / self.sw, self.H / self.sh)
        self.pw, self.ph = int(self.sw * self.sc), int(self.sh * self.sc)
        fm = QtGui.QFontMetrics(self.font())
        self.head = fm.height() + 6
        self.mini = [wn for wn in self.wins if wn.hidden]
        self.drawn = [wn for wn in self.wins if not wn.hidden and
                      wn.x < self.sw and wn.y < self.sh and wn.x + wn.w > 0 and wn.y + wn.h > 0]
        lines = len(self.mini) if len(self.mini) <= MAX_MINI_LINES else MAX_MINI_LINES + 1
        extra = lines * (fm.height() + 2) if list_minimized else 0
        self.setFixedSize(self.pw + 12, self.head + self.ph + 12 + extra)

    def screen_rect(self):
        """Where the scaled-down screen is drawn."""
        return QtCore.QRect(6, self.head + 2, self.pw, self.ph)

    def window_rect(self, wn):
        """Where window wn is drawn (it may stick out of screen_rect)."""
        sr = self.screen_rect()
        return QtCore.QRect(sr.x() + int(wn.x * self.sc), sr.y() + int(wn.y * self.sc),
                            max(6, int(wn.w * self.sc)), max(6, int(wn.h * self.sc)))

    @WinTasks.guarded
    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        k, n = self.panelset, self.colorset
        bg, ts, bs = color('bg_color_%d' % k, '#aeb2c3'), color('ts_color_%d' % k, '#e3e5ec'), \
            color('bs_color_%d' % k, '#4d505f')
        fg = color('fg_color_%d' % k, '#000000')
        wbg, wts, wbs = color('bg_color_%d' % n, '#8998ab'), color('ts_color_%d' % n, '#c9d1da'), \
            color('bs_color_%d' % n, '#464d54')
        wsel, wfg = color('sel_color_%d' % n, '#7a8999'), color('fg_color_%d' % n, '#000000')
        W, H = self.width(), self.height()
        p.fillRect(0, 0, W, H, bg)
        if not self.embedded:
            bevel(p, QtCore.QRect(0, 0, W, H), ts, bs, 2)
        p.setPen(fg)
        nvis = len(self.drawn)                          # what the picture shows
        hr = QtCore.QRect(8, 2, W - 16, self.head)
        p.drawText(hr, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, self.name)
        p.drawText(hr, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight,
                   'empty' if not self.wins else '%d window%s' % (nvis, '' if nvis == 1 else 's'))
        # the screen: sunken, in the workspace's colour (like its button)
        sr = self.screen_rect()
        p.fillRect(sr, wbg)
        p.setClipRect(sr)
        small = QtGui.QFont(self.font())
        px = self.font().pixelSize()
        small.setPixelSize(max(10, int(px * 0.85)) if px > 0 else 11)
        sfm = QtGui.QFontMetrics(small)
        tb = sfm.height() + 2
        self._hits = []
        for wn in self.drawn:
            r = self.window_rect(wn)
            self._hits.append((r.intersected(sr), wn.wid))
            strip = wbs if wn.active else wsel
            p.fillRect(r, wts)
            bar = QtCore.QRect(r.x(), r.y(), r.width(), min(tb, r.height()))
            p.fillRect(bar, strip)
            p.setPen(wbs)
            p.drawRect(r.adjusted(0, 0, -1, -1))
            if r.height() > tb + 4 and r.width() > 30:
                p.setFont(small)
                p.setPen(wts if wn.active else wfg)
                if wn.active and abs(wts.lightness() - wbs.lightness()) < 80:
                    p.setPen(_ink(wbs))
                p.save()
                p.setClipRect(bar, QtCore.Qt.IntersectClip)     # marks must not paint outside
                p.drawText(bar.adjusted(3, 0, -3, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                           sfm.elidedText(wn.title, QtCore.Qt.ElideRight, bar.width() - 6))
                p.restore()
            if wn.icon is not None:
                body = r.adjusted(1, tb, -1, -1)
                s = min(32, body.width() - 4, body.height() - 4)
                if s >= 12:
                    p.drawImage(QtCore.QRect(body.center().x() - s // 2, body.center().y() - s // 2, s, s),
                                wn.icon)
        p.setClipping(False)
        bevel(p, sr.adjusted(-2, -2, 2, 2), bs, ts, 2)
        if self.mini and self.list_minimized:
            p.setFont(self.font())
            p.setPen(fg)
            fm = QtGui.QFontMetrics(self.font())
            yy = sr.bottom() + 6
            for wn in self.mini[:MAX_MINI_LINES]:
                line = QtCore.QRect(8, yy, W - 16, fm.height())
                p.save()
                p.setClipRect(line)                             # one row's ink stays in its row
                p.drawText(line, QtCore.Qt.AlignLeft,
                           fm.elidedText('\u2013 ' + wn.title + '  (minimized)', QtCore.Qt.ElideRight, W - 16))
                p.restore()
                yy += fm.height() + 2
            if len(self.mini) > MAX_MINI_LINES:
                p.drawText(QtCore.QRect(8, yy, W - 16, fm.height()), QtCore.Qt.AlignLeft,
                           '\u2026 and %d more minimized' % (len(self.mini) - MAX_MINI_LINES))
        p.end()

    @WinTasks.guarded
    def mousePressEvent(self, e):
        # embedded in the switcher: clicking a window's rectangle picks it (topmost first)
        if self.on_pick is not None and e.button() == QtCore.Qt.LeftButton:
            for r, wid in reversed(self._hits):
                if r.contains(e.pos()):
                    self.on_pick(wid)
                    return
        super().mousePressEvent(e)


_popup = None


def popup():
    """The one hover preview."""
    global _popup
    if _popup is None:
        _popup = WorkspacePreview()
    return _popup
