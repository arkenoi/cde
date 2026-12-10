#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Window list for the CDE panel: clicking the workspace button of the workspace
you are already on pops up its windows as a vertical column of buttons, like the
Xfce panel's window buttons (tasklist) stood on end.

Each row: the qube's label colour, the window icon, "[qube] title". The active
window's button is pressed in; minimized windows are shown in parentheses.
Left click: activate (the active window: minimize, as in the Xfce tasklist; a
minimized one: restore). Middle click: close. Right click: Minimize/Restore,
Maximize/Unmaximize, Close.
Only reads window properties and sends the standard EWMH requests.
SPDX-License-Identifier: MIT
"""
from PyQt5 import QtCore, QtGui, QtWidgets
import Globals
import WinTasks as WT
from WinTasks import activate, minimize, toggle_maximize, close


MAX_ROWS = 200          # window buttons made at most (a qube can open any number of windows)


class Win(object):
    __slots__ = ('xwin', 'title', 'color', 'src', 'minimized', 'active', 'maximized')

    @property
    def icon(self):
        return self.src.icon(20)        # read on first paint only: rows scrolled out cost nothing


def windows_on(desktop):
    """Windows the Xfce tasklist would show for `desktop` (0-based), in its order."""
    active = WT.active_window()
    out = []
    for w in WT.snapshot():
        if w.desk is None or (w.desk != desktop and w.desk != WT.STICKY):
            continue
        if w.vm is None and 'cdepanel' in ('%s %s' % (w.inst, w.cls)).lower():
            continue                    # the panel itself (and its drawers); never a qube window
        x = Win()
        x.xwin, x.title, x.src, x.color = w.wid, w.label(), w, w.color
        x.minimized, x.maximized, x.active = w.hidden, w.maximized, w.wid == active
        out.append(x)
    return out


def _c(key, fallback):
    try:
        return QtGui.QColor(Globals.colorshash[key])
    except Exception:
        return QtGui.QColor(fallback)


class _Row(QtWidgets.QAbstractButton):
    """One window button: raised CDE bevel; pressed in for the active window."""
    H = 26

    def __init__(self, win, popup):
        super().__init__(popup)
        self.win, self.popup = win, popup
        self.setFixedHeight(self.H)
        self.setMouseTracking(True)
        # title = WinTasks label (cleaned, [qube] prefix); pixel-bounded, plain text
        self.setToolTip(WT.plain_tooltip(WT.elide_px(win.title, 600, self.font())))

    def sizeHint(self):
        return QtCore.QSize(260, self.H)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        n = self.popup.colorset
        bg, ts, bs = _c('bg_color_%d' % n, '#93abbf'), _c('ts_color_%d' % n, '#d0dbe3'), _c('bs_color_%d' % n, '#4e5b65')
        fg = _c('fg_color_%d' % n, '#ffffff')
        down = self.win.active or self.isDown()
        r = self.rect()
        p.fillRect(r, _c('sel_color_%d' % n, '#7b93a8') if down else (bg.lighter(108) if self.underMouse() else bg))
        top, bot = (bs, ts) if down else (ts, bs)
        for i in range(2):
            rr = r.adjusted(i, i, -i - 1, -i - 1)
            p.setPen(top); p.drawLine(rr.topLeft(), rr.topRight()); p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(bot); p.drawLine(rr.bottomLeft(), rr.bottomRight()); p.drawLine(rr.topRight(), rr.bottomRight())
        x = 4
        if self.win.color is not None:          # the qube's label colour
            p.fillRect(x, 4, 4, r.height() - 8, self.win.color)
        x += 8
        if self.win.icon is not None:
            p.drawImage(QtCore.QRect(x, (r.height() - 18) // 2, 18, 18), self.win.icon)
        x += 24
        f = QtGui.QFont(getattr(Globals, 'font', None) or 'Charis SIL')
        f.setPixelSize(max(12, int(getattr(Globals, 'fontSize', 13))))
        f.setItalic(self.win.minimized)
        p.setFont(f)
        title = '(%s)' % self.win.title if self.win.minimized else self.win.title
        col = QtGui.QColor(fg)
        if self.win.minimized:
            col.setAlpha(170)
        p.setPen(col)
        tr = QtCore.QRect(x, 0, r.width() - x - 6, r.height())
        p.drawText(tr, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                   QtGui.QFontMetrics(f).elidedText(title, QtCore.Qt.ElideRight, tr.width()))
        p.end()

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def mouseReleaseEvent(self, e):
        inside = self.rect().contains(e.pos())
        super().mouseReleaseEvent(e)
        if not inside:
            return
        w = self.win
        if e.button() == QtCore.Qt.LeftButton:
            if w.active and not w.minimized:
                minimize(w.xwin)
            else:
                activate(w.xwin)
            self.popup.close()
        elif e.button() == QtCore.Qt.MiddleButton:
            close(w.xwin)
            self.popup.close()

    def contextMenuEvent(self, e):
        w = self.win
        m = QtWidgets.QMenu(self)
        a_min = m.addAction('Restore' if w.minimized else 'Minimize')
        a_max = m.addAction('Unmaximize' if w.maximized else 'Maximize')
        m.addSeparator()
        a_close = m.addAction('Close')
        act = m.exec_(e.globalPos())
        if act is a_min:
            activate(w.xwin) if w.minimized else minimize(w.xwin)
        elif act is a_max:
            toggle_maximize(w.xwin, not w.maximized)
        elif act is a_close:
            close(w.xwin)
        if act is not None:
            self.popup.close()


class WindowList(QtWidgets.QFrame):
    """The popup: a raised CDE frame holding one button per window."""
    def __init__(self, colorset):
        super().__init__(None, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.colorset = colorset
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(2)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        n = self.colorset
        bg, ts, bs = _c('bg_color_%d' % n, '#93abbf'), _c('ts_color_%d' % n, '#d0dbe3'), _c('bs_color_%d' % n, '#4e5b65')
        r = self.rect()
        p.fillRect(r, bg)
        for i in range(2):
            rr = r.adjusted(i, i, -i - 1, -i - 1)
            p.setPen(ts); p.drawLine(rr.topLeft(), rr.topRight()); p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(bs); p.drawLine(rr.bottomLeft(), rr.bottomRight()); p.drawLine(rr.topRight(), rr.bottomRight())
        p.end()

    def fill(self, wins, width=None, max_rows=None):
        lay = self.layout()
        if not wins:
            lab = QtWidgets.QLabel('(no windows)')
            lab.setStyleSheet('color: %s; padding: 4px 10px;' % _c('fg_color_%d' % self.colorset, '#ffffff').name())
            lay.addWidget(lab)
            return
        more = len(wins) - MAX_ROWS
        wins = wins[:MAX_ROWS]
        if width is None:
            fm = QtGui.QFontMetrics(QtGui.QFont(getattr(Globals, 'font', None) or 'Charis SIL'))
            width = min(420, max(220, max(fm.horizontalAdvance(w.title) for w in wins) + 60))
        box = lay
        if max_rows is not None and len(wins) > max_rows:
            # more rows than fit on the screen: scroll them instead of growing off-screen
            sa = QtWidgets.QScrollArea(self)
            sa.setFrameShape(QtWidgets.QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            sa.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
            inner = QtWidgets.QWidget()
            sa.viewport().setAutoFillBackground(False)
            box = QtWidgets.QVBoxLayout(inner)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(lay.spacing())
            sa.setWidget(inner)
            sa.setWidgetResizable(True)
            sa.setFixedSize(width + sa.verticalScrollBar().sizeHint().width(),
                            max_rows * (_Row.H + lay.spacing()))
            lay.addWidget(sa)
        for w in wins:
            row = _Row(w, self)
            row.setFixedWidth(width)
            box.addWidget(row)
        if more > 0:
            lab = QtWidgets.QLabel('… and %d more windows' % more)
            lab.setStyleSheet('color: %s; padding: 2px 10px;' % _c('fg_color_%d' % self.colorset, '#ffffff').name())
            lay.addWidget(lab)


_open = None


def show_for(button, desktop, colorset=5, name='', wscolor='#8998ab'):
    """The window switcher: the workspace preview (the same picture as on hover) with
    one button per window under it, in one frame, above (or below) `button`."""
    global _open
    try:
        if _open is not None and _open.isVisible():
            _open.close()
    except RuntimeError:
        pass
    import WorkspacePreview
    try:
        WorkspacePreview.popup().hide()        # the hover preview turns into this
    except Exception:
        pass
    popup = WindowList(colorset)
    canvas = WorkspacePreview.WorkspacePreview(popup)
    scr = canvas.prepare(button, desktop, name, wscolor, list_minimized=False)
    canvas.on_pick = lambda xwin: (activate(xwin.id), popup.close())
    popup.layout().addWidget(canvas)
    g = button.mapToGlobal(QtCore.QPoint(button.width() // 2 - popup.width() // 2, 0))
    room = max(g.y() - scr.top(), scr.bottom() - g.y() - button.height()) - 4
    max_rows = max(3, (room - canvas.height() - 40) // (_Row.H + popup.layout().spacing()))
    popup.fill(windows_on(desktop), width=canvas.width(), max_rows=max_rows)
    popup.adjustSize()
    g = button.mapToGlobal(QtCore.QPoint(button.width() // 2 - popup.width() // 2, 0))
    y = g.y() - popup.height() - 4
    if y < scr.top():
        y = g.y() + button.height() + 4
    y = max(scr.top(), min(y, scr.bottom() - popup.height()))     # never (partly) off-screen
    x = max(scr.left(), min(g.x(), scr.right() - popup.width()))
    popup.move(x, y)
    popup.show()
    _open = popup
    return popup
