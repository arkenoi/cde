#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Hover preview for the CDE panel's workspace buttons (Qubes dom0).

Draws a workspace as a scaled-down screen with each window as a rectangle at
its real position and size: frame in the qube's label colour (_QUBES_LABEL_COLOR,
the colour Qubes puts on window borders), title bar with the window title
("[qube] App"), the window icon when it fits. Only window geometry, titles,
icons and Qubes properties are read; no window contents.
SPDX-License-Identifier: MIT
"""
from PyQt5 import QtCore, QtGui, QtWidgets
from Xlib import X, Xatom, display as xdisplay, error as xerror
import Globals
import KdeWindows
import WinTasks

MAX_ICONS = 64          # window icons read per preview (the topmost visible windows)
MAX_MINI_LINES = 8      # minimized windows listed by name under the hover preview

_d = None
_atoms = {}


def _disp():
    global _d
    if _d is None:
        _d = xdisplay.Display()
    return _d


def _atom(name):
    if name not in _atoms:
        _atoms[name] = _disp().intern_atom(name)
    return _atoms[name]


def _prop(w, name, typ=X.AnyPropertyType):
    try:
        p = w.get_full_property(_atom(name), typ)
        return p.value if p is not None else None
    except xerror.XError:
        return None


def _text(w, name):
    v = _prop(w, name)
    if v is None:
        return None
    return v.decode('utf-8', 'replace') if isinstance(v, bytes) else str(v)


def _icon(w, want=32):
    """Best _NET_WM_ICON of at least `want` px (or the largest) as a QImage: bounded reads
    of the qube-controlled property (WinTasks.read_icon)."""
    return WinTasks.read_icon(w, _atom('_NET_WM_ICON'), want)


def windows_on(desktop):
    """[(x, y, w, h, title, QColor|None, QImage|None, minimized)] bottom-to-top."""
    d = _disp()
    root = d.screen().root
    out = []
    for wid in _prop(root, '_NET_CLIENT_LIST_STACKING') or []:
        w = d.create_resource_object('window', wid)
        desk = _prop(w, '_NET_WM_DESKTOP')
        if not desk or desk[0] != desktop:          # sticky windows (0xffffffff) are skipped too
            continue
        types = _prop(w, '_NET_WM_WINDOW_TYPE') or []
        if any(t in types for t in (_atom('_NET_WM_WINDOW_TYPE_DOCK'), _atom('_NET_WM_WINDOW_TYPE_DESKTOP'))):
            continue
        state = _prop(w, '_NET_WM_STATE') or []
        if _atom('_NET_WM_STATE_SKIP_PAGER') in state:
            continue
        try:
            g = w.get_geometry()
            t = w.translate_coords(root, 0, 0)
        except xerror.XError:
            continue
        x, y = -t.x, -t.y
        ext = _prop(w, '_NET_FRAME_EXTENTS') or [0, 0, 0, 0]
        l, r, top, b = (list(ext) + [0, 0, 0, 0])[:4]
        try:
            # read the trusted qube name with errors visible: a window destroyed between
            # reads must not come out unprefixed, i.e. looking like a dom0 window
            pv = w.get_full_property(_atom('_QUBES_VMNAME'), X.AnyPropertyType)
        except xerror.XError:
            continue
        vm = None
        if pv is not None:
            vm = pv.value.decode('utf-8', 'replace') if isinstance(pv.value, bytes) else str(pv.value)
        title = WinTasks.clean_title(_text(w, '_NET_WM_NAME') or _text(w, 'WM_NAME') or '')
        col = _prop(w, '_QUBES_LABEL_COLOR')
        try:
            w.get_attributes()          # still there after the last read
        except xerror.XError:
            continue
        if vm:
            # the qube's title is untrusted: always prefix the daemon's qube name (a title
            # starting with '[' proves nothing); drop only an exact '[<this qube>] ' that
            # the GUI daemon itself adds with -T (KDE mode)
            if title.startswith('[%s] ' % vm):
                title = title[len(vm) + 3:]
            title = '[%s] %s' % (vm, title)
        color = QtGui.QColor((col[0] >> 16) & 255, (col[0] >> 8) & 255, col[0] & 255) if col else None
        out.append([x - l, y - top, g.width + l + r, g.height + top + b, title, color,
                    None, _atom('_NET_WM_STATE_HIDDEN') in state, w])
    # KDE: windows that are no X11 windows, each above as many X11 windows as in KWin's own order
    here = [w for w in KdeWindows.windows(WinTasks.Win.label) if w.desk == desktop and not w.skip_pager]
    for n, w in enumerate(here):
        out.insert(min(w.below + n, len(out)), list(w.at) + [w.label(), w.color, None, w.hidden, w])
    # icons: only for drawn (not minimized) windows, at most MAX_ICONS, topmost first
    n = 0
    for wn in reversed(out):
        if not wn[7] and n < MAX_ICONS:
            wn[6] = wn[8].icon(32) if wn[8].id < 0 else _icon(wn[8])
            n += 1
    return [tuple(wn) for wn in out]


class WorkspacePreview(QtWidgets.QWidget):
    """Popup above a workspace button."""
    MAXW, H = 480, 150

    def __init__(self, parent=None):
        if parent is None:      # the hover preview: a tooltip-like window
            super().__init__(None, QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        else:                   # embedded at the top of the window switcher
            super().__init__(parent)
        self.embedded = parent is not None
        self.list_minimized = True
        self.on_pick = None     # callable(xwin): a window rectangle was clicked
        self._hits = []
        self.wins, self.name, self.wscolor = [], '', '#8998ab'

    def _c(self, key, fallback):
        try:
            return QtGui.QColor(Globals.colorshash[key])
        except Exception:
            return QtGui.QColor(fallback)

    def show_for(self, button, desktop, name, wscolor):
        scr = self.prepare(button, desktop, name, wscolor)
        p = button.mapToGlobal(QtCore.QPoint(button.width() // 2 - self.width() // 2, -self.height() - 4))
        p.setX(max(scr.left(), min(p.x(), scr.right() - self.width())))
        p.setY(max(scr.top(), min(p.y(), scr.bottom() - self.height())))
        self.move(p)
        self.show()
        self.update()

    def prepare(self, button, desktop, name, wscolor, list_minimized=True):
        """Read the windows and size the widget; returns the button's screen geometry."""
        self.list_minimized = list_minimized
        self.wins, self.name, self.wscolor = windows_on(desktop), name, wscolor
        try:
            f = QtGui.QFont(Globals.font)
            f.setPixelSize(int(Globals.fontSize))
            self.setFont(f)
        except Exception:
            pass
        scr = QtWidgets.QApplication.desktop().screenGeometry(button)
        self.sw, self.sh = scr.width(), scr.height()
        self.sc = min(self.MAXW / self.sw, self.H / self.sh)
        self.pw, self.ph = int(self.sw * self.sc), int(self.sh * self.sc)
        fm = QtGui.QFontMetrics(self.font())
        self.head = fm.height() + 6
        self.mini = [wn for wn in self.wins if wn[7]]
        lines = len(self.mini) if len(self.mini) <= MAX_MINI_LINES else MAX_MINI_LINES + 1
        extra = lines * (fm.height() + 2) if list_minimized else 0
        self.setFixedSize(self.pw + 12, self.head + self.ph + 12 + extra)
        return scr

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        bg, ts, bs = self._c('bg_color_5', '#c6b2a8'), self._c('ts_color_5', '#e6dcd6'), self._c('bs_color_5', '#5c524d')
        fg = self._c('fg_color_5', '#000000')
        W, H = self.width(), self.height()
        p.fillRect(0, 0, W, H, bg)
        if not self.embedded:
            self._bevel(p, QtCore.QRect(0, 0, W, H), ts, bs, 2)
        p.setPen(fg)
        n = len(self.wins) - len(self.mini)
        p.drawText(QtCore.QRect(8, 2, W - 16, self.head), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                   self.name)
        p.drawText(QtCore.QRect(8, 2, W - 16, self.head), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight,
                   'empty' if not self.wins else f'{n} window' + ('s' if n != 1 else ''))
        # the screen: sunken, in the workspace button's colour
        sr = QtCore.QRect(6, self.head + 2, self.pw, self.ph)
        p.fillRect(sr, QtGui.QColor(self.wscolor))
        p.setClipRect(sr)
        small = QtGui.QFont(self.font())
        small.setPixelSize(max(10, int(self.font().pixelSize() * 0.85)) if self.font().pixelSize() > 0 else 11)
        sfm = QtGui.QFontMetrics(small)
        tb = sfm.height() + 2
        self._hits = []
        for x, y, w, h, title, color, icon, hidden, xwin in self.wins:
            if hidden:
                continue
            r = QtCore.QRect(sr.x() + int(x * self.sc), sr.y() + int(y * self.sc),
                             max(6, int(w * self.sc)), max(6, int(h * self.sc)))
            self._hits.append((r.intersected(sr), xwin))
            c = color or QtGui.QColor('#808080')
            body = QtGui.QColor((c.red() + 3 * 235) // 4, (c.green() + 3 * 235) // 4, (c.blue() + 3 * 235) // 4)
            p.fillRect(r, body)
            bar = QtCore.QRect(r.x(), r.y(), r.width(), min(tb, r.height()))
            p.fillRect(bar, c)
            p.setPen(QtGui.QColor('#000000'))
            p.drawRect(r.adjusted(0, 0, -1, -1))
            if r.height() > tb + 4 and r.width() > 30:
                p.setFont(small)
                p.setPen(QtGui.QColor('#ffffff') if (299 * c.red() + 587 * c.green() + 114 * c.blue()) < 150000 else QtGui.QColor('#000000'))
                p.save()
                p.setClipRect(bar, QtCore.Qt.IntersectClip)     # marks must not paint outside
                p.drawText(bar.adjusted(3, 0, -3, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                           sfm.elidedText(title, QtCore.Qt.ElideRight, bar.width() - 6))
                p.restore()
            if icon is not None:
                body = r.adjusted(1, tb, -1, -1)
                s = min(32, body.width() - 4, body.height() - 4)
                if s >= 12:
                    p.drawImage(QtCore.QRect(body.center().x() - s // 2, body.center().y() - s // 2, s, s), icon)
        p.setClipping(False)
        self._bevel(p, sr.adjusted(-2, -2, 2, 2), bs, ts, 2)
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
                           fm.elidedText('– ' + wn[4] + '  (minimized)', QtCore.Qt.ElideRight, W - 16))
                p.restore()
                yy += fm.height() + 2
            if len(self.mini) > MAX_MINI_LINES:
                p.drawText(QtCore.QRect(8, yy, W - 16, fm.height()), QtCore.Qt.AlignLeft,
                           '… and %d more minimized' % (len(self.mini) - MAX_MINI_LINES))
        p.end()

    def mousePressEvent(self, e):
        # embedded in the switcher: clicking a window's rectangle picks it (topmost first)
        if self.on_pick is not None and e.button() == QtCore.Qt.LeftButton:
            for r, xwin in reversed(self._hits):
                if r.contains(e.pos()):
                    self.on_pick(xwin)
                    return
        super().mousePressEvent(e)

    @staticmethod
    def _bevel(p, r, top, bottom, n):
        for i in range(n):
            rr = r.adjusted(i, i, -i - 1, -i - 1)
            p.setPen(top)
            p.drawLine(rr.topLeft(), rr.topRight())
            p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(bottom)
            p.drawLine(rr.bottomLeft(), rr.bottomRight())
            p.drawLine(rr.topRight(), rr.bottomRight())


_popup = None


def popup():
    global _popup
    if _popup is None:
        _popup = WorkspacePreview()
    return _popup
