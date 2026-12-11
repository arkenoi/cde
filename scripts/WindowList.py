#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""Window switcher for the CDE panel: clicking the button of the workspace you are
already on pops up the workspace preview (WorkspacePreview.py) with one button per
window under it, like the Xfce panel's window buttons (tasklist) stood on end.

Each row: the window icon and its title. The active window's button is pressed
in; minimized windows are shown in parentheses, in italics.
Left click: activate (the active window: minimize, as in the Xfce tasklist; a
minimized one: restore). Middle click: close. Right click: Minimize/Restore,
Maximize/Unmaximize, Close. Clicking a window in the picture activates it.
Only reads window properties and sends the standard EWMH requests (WinTasks.py).
"""
from PyQt5 import QtCore, QtGui, QtWidgets
import WinTasks as WT
import WorkspacePreview
from WorkspacePreview import color as _c, panel_font, bevel

MAX_ROWS = 200          # window buttons made at most (an application can open any number of windows)


def windows_on(desktop):
    """Windows a task list shows for `desktop` (0-based), sticky ones included, in
    _NET_CLIENT_LIST order."""
    return [w for w in WT.snapshot()
            if w.desk is not None and (w.desk == desktop or w.desk == WT.STICKY)]


class _Row(QtWidgets.QAbstractButton):
    """One window button: raised CDE bevel; pressed in for the active window."""
    H = 26

    def __init__(self, win, active, popup):
        super().__init__(popup)
        self.win, self.active, self.popup = win, active, popup
        self.title = win.label()                        # cleaned, length-capped
        self.setFixedHeight(self.H)
        self.setMouseTracking(True)
        self.setFont(panel_font())
        self.setToolTip(WT.plain_tooltip(WT.elide_px(self.title, 600, self.font())))

    def sizeHint(self):
        return QtCore.QSize(260, self.H)

    @WT.guarded
    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        n = self.popup.colorset
        bg, ts, bs = _c('bg_color_%d' % n, '#aeb2c3'), _c('ts_color_%d' % n, '#e3e5ec'), _c('bs_color_%d' % n, '#4d505f')
        fg = _c('fg_color_%d' % n, '#000000')
        down = self.active or self.isDown()
        r = self.rect()
        p.fillRect(r, _c('sel_color_%d' % n, '#9a9eae') if down else (bg.lighter(108) if self.underMouse() else bg))
        bevel(p, r, bs if down else ts, ts if down else bs, 2)
        x = 6
        icon = self.win.icon(20)                        # read on first paint only
        if icon is not None:
            p.drawImage(QtCore.QRect(x, (r.height() - 18) // 2, 18, 18), icon)
        x += 24
        f = QtGui.QFont(self.font())
        f.setItalic(bool(self.win.hidden))
        p.setFont(f)
        title = '(%s)' % self.title if self.win.hidden else self.title
        col = QtGui.QColor(fg)
        if self.win.hidden:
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

    @WT.guarded
    def mouseReleaseEvent(self, e):
        inside = self.rect().contains(e.pos())
        super().mouseReleaseEvent(e)
        if not inside:
            return
        w = self.win
        if e.button() == QtCore.Qt.LeftButton:
            if self.active and not w.hidden:
                WT.minimize(w.wid)
            else:
                WT.activate(w.wid)
            self.popup.close()
        elif e.button() == QtCore.Qt.MiddleButton:
            WT.close(w.wid)
            self.popup.close()

    @WT.guarded
    def contextMenuEvent(self, e):
        if WT.window_menu(self, self.win, e.globalPos()):
            self.popup.close()


class WindowList(QtWidgets.QFrame):
    """The popup: a raised CDE frame holding the picture and one button per window."""
    def __init__(self, colorset):
        super().__init__(None, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.colorset = colorset
        self.rows = []
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setFont(panel_font())
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(2)

    @WT.guarded
    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        n = self.colorset
        p.fillRect(self.rect(), _c('bg_color_%d' % n, '#aeb2c3'))
        bevel(p, self.rect(), _c('ts_color_%d' % n, '#e3e5ec'), _c('bs_color_%d' % n, '#4d505f'), 2)
        p.end()

    def _note(self, text):
        lab = QtWidgets.QLabel(text)
        lab.setFont(self.font())
        lab.setStyleSheet('color: %s; padding: 2px 10px;' % _c('fg_color_%d' % self.colorset, '#000000').name())
        self.layout().addWidget(lab)
        return lab

    def fill(self, wins, active=0, width=None, max_rows=None):
        """One row per window in wins ([WinTasks.Win]); `active` is the active window's id.
        More than max_rows rows scroll."""
        lay = self.layout()
        if not wins:
            self._note('(no windows)')
            return
        more = len(wins) - MAX_ROWS
        wins = wins[:MAX_ROWS]
        if width is None:
            fm = QtGui.QFontMetrics(self.font())
            width = min(420, max(220, max(fm.horizontalAdvance(w.label()) for w in wins) + 60))
        box = lay
        if max_rows is not None and len(wins) > max_rows:
            # more rows than fit on the screen: scroll them instead of growing off-screen
            sa = QtWidgets.QScrollArea(self)
            sa.setFrameShape(QtWidgets.QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            sa.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
            inner = QtWidgets.QWidget()
            sa.viewport().setAutoFillBackground(False)
            inner.setAutoFillBackground(False)
            box = QtWidgets.QVBoxLayout(inner)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(lay.spacing())
            sa.setWidget(inner)
            sa.setWidgetResizable(True)
            sa.setFixedSize(width + sa.verticalScrollBar().sizeHint().width(),
                            max_rows * (_Row.H + lay.spacing()))
            lay.addWidget(sa)
        for w in wins:
            row = _Row(w, w.wid == active, self)
            row.setFixedWidth(width)
            box.addWidget(row)
            self.rows.append(row)
        if more > 0:
            self._note('\u2026 and %d more windows' % more)


_open = None


def show_for(button, desktop, name, colorset, panelset=5):
    """The window switcher for workspace `desktop` (0-based): the workspace preview
    (the same picture as on hover) with one button per window under it, in one frame,
    above (or below) `button`. colorset: the workspace's colour set, panelset: the
    panel's (rows and frame)."""
    global _open
    try:
        if _open is not None and _open.isVisible():
            _open.close()
    except RuntimeError:
        pass
    try:
        WorkspacePreview.popup().hide()                 # the hover preview turns into this
    except Exception:
        pass
    popup = WindowList(panelset)
    try:
        canvas = WorkspacePreview.WorkspacePreview(popup)
        scr = canvas.prepare(button, desktop, name, colorset, panelset, list_minimized=False)
        canvas.on_pick = lambda wid: (WT.activate(wid), popup.close())
        popup.layout().addWidget(canvas)
        g = button.mapToGlobal(QtCore.QPoint(0, 0))
        room = max(g.y() - scr.top(), scr.bottom() - g.y() - button.height()) - 4
        max_rows = max(3, (room - canvas.height() - 40) // (_Row.H + popup.layout().spacing()))
        popup.fill(windows_on(desktop), WT.focused_window(), width=canvas.width(), max_rows=max_rows)
        popup.adjustSize()
        g = button.mapToGlobal(QtCore.QPoint(button.width() // 2 - popup.width() // 2, 0))
        y = g.y() - popup.height() - 4
        if y < scr.top():
            y = g.y() + button.height() + 4
        y = max(scr.top(), min(y, scr.bottom() - popup.height()))     # never (partly) off-screen
        x = max(scr.left(), min(g.x(), scr.right() - popup.width()))
        popup.move(x, y)
        popup.show()
    except Exception:
        popup.deleteLater()                             # not half-built and left behind
        raise
    _open = popup
    return popup
