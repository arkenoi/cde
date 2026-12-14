#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""The lock button. A click locks the screen (lockbuttoncommand). Its right-click menu
(cdepanel.contextMenuEvent) has Lock now and Inhibit screensaver.

Inhibit screensaver asks the session's screensaver and power manager over D-Bus not to
blank, lock or suspend on idle: xfce4-power-manager (org.freedesktop.PowerManagement.
Inhibit, which also keeps the display on) and the screensaver itself (org.xfce.ScreenSaver,
or org.freedesktop.ScreenSaver for others). Both drop the request when the panel's D-Bus
connection goes, so the screen locks on idle again once the panel quits or crashes; and
it is not kept across panel restarts. Locking by hand still works while inhibited.

While inhibited the padlock is drawn open: its shackle lifted out of the body (made from
the lock sprite's own pixels, so it follows the palette).
"""
from PyQt5 import QtCore, QtGui
import Globals
from PicButtonCommand import PicButtonCommand

try:
    from PyQt5 import QtDBus
except ImportError:            # no QtDBus: the button only locks
    QtDBus = None

APP = 'CDE panel'
REASON = 'Screensaver inhibited from the panel'
#: (service, path, interface); each answers Inhibit(app, reason) -> cookie, UnInhibit(cookie)
SERVICES = (
    ('org.freedesktop.PowerManagement', '/org/freedesktop/PowerManagement/Inhibit',
     'org.freedesktop.PowerManagement.Inhibit'),
    ('org.xfce.ScreenSaver', '/org/xfce/ScreenSaver', 'org.xfce.ScreenSaver'),
    ('org.freedesktop.ScreenSaver', '/org/freedesktop/ScreenSaver', 'org.freedesktop.ScreenSaver'),
)
TIMEOUT = 1000      # ms per D-Bus call
RECHECK = 10000     # ms between looks for a restarted service while inhibited


def _value(reply, default):
    """A QDBusReply's value, or default when the call failed (PyQt5's value() raises
    ValueError on an error reply, e.g. serviceOwner() of a name nobody owns)."""
    try:
        return reply.value() if reply.isValid() else default
    except ValueError:
        return default


class Inhibitor(QtCore.QObject):
    """Holds the inhibits for the panel's lifetime. on: inhibited (at least one service
    accepted); cookies: each service asked, with its cookie (None: it refused) and owner."""
    changed = QtCore.pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on = False
        self.cookies = {}           # service name -> (service, cookie or None, its owner then)
        self.bus = QtDBus.QDBusConnection.sessionBus() if QtDBus is not None else None
        if self.bus is not None and not self.bus.isConnected():
            self.bus = None
        # a service that restarts has forgotten us: while inhibited, look now and then
        # whether a service has a new owner, and ask that one again. (Not QDBusServiceWatcher
        # or a NameOwnerChanged connection: with PyQt5 both can deadlock - the D-Bus thread
        # waits for the GIL that the main thread holds while it waits for that thread.)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(RECHECK)
        self.timer.timeout.connect(self.recheck)

    def available(self):
        """The services there are to ask, if any."""
        if self.bus is None:
            return []
        reg = self.bus.interface()
        return [s for s in SERVICES if _value(reg.isServiceRegistered(s[0]), False)]

    def _call(self, svc, method, args):
        msg = QtDBus.QDBusMessage.createMethodCall(svc[0], svc[1], svc[2], method)
        msg.setArguments(args)
        msg.setAutoStartService(False)
        reply = self.bus.call(msg, QtDBus.QDBus.Block, TIMEOUT)
        if reply.type() != QtDBus.QDBusMessage.ReplyMessage:
            print('inhibit: %s.%s: %s' % (svc[0], method, reply.errorMessage()))
            return None
        return reply.arguments()

    def _owner(self, name):
        return _value(self.bus.interface().serviceOwner(name), '') or ''   # no owner: an error reply

    def _inhibit(self, svc):
        r = self._call(svc, 'Inhibit', [APP, REASON])
        cookie = r[0] if r and isinstance(r[0], int) else None
        self.cookies[svc[0]] = (svc, cookie, self._owner(svc[0]))   # refused: not asked again

    def set(self, on):
        on = bool(on)
        if on and not self.on:
            for svc in self.available():
                self._inhibit(svc)
            self.on = any(c[1] is not None for c in self.cookies.values())   # nobody accepted: off
            if not self.on:
                self.cookies.clear()
        elif not on and self.on:
            for svc, cookie, owner in self.cookies.values():
                if cookie is not None and self._owner(svc[0]) == owner:
                    self._call(svc, 'UnInhibit', [QtDBus.QDBusArgument(cookie, QtCore.QMetaType.UInt)])
            self.cookies.clear()
            self.on = False
        if self.on:
            self.timer.start()
        else:
            self.timer.stop()
        self.changed.emit(self.on)
        return self.on

    def recheck(self):
        for svc in SERVICES:
            owner = self._owner(svc[0])
            had = self.cookies.get(svc[0])
            if had is not None and had[2] == owner:
                continue
            self.cookies.pop(svc[0], None)      # an old owner's cookie means nothing to a new one
            if owner:
                self._inhibit(svc)


#: the padlock in the 34x38 lock sprites (lockwithbg, lockwithbgpressed), sprite pixels
SHACKLE = (11, 9, 22, 15)       # x0, y0, x1, y1 (inclusive): the shackle above the body
BODY_TOP = 16                   # the row where the legs go into the body
LEFT_LEG = (11, 15)             # columns of each leg (outline, light, mid, black, highlight)
RIGHT_LEG = (18, 22)
LIFT = 4                        # rows the shackle is lifted when open
GAP = 3                         # rows from the left leg's end to the body


def open_lock(pm):
    """The lock sprite pm with the padlock open: the shackle lifted LIFT rows, its left
    leg out of the body, the right one still in it."""
    img = pm.toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
    k = max(1, int(round(img.height() / 38.0)))
    src = img.copy()

    def R(x0, y0, x1, y1):
        return QtCore.QRect(x0 * k, y0 * k, (x1 - x0 + 1) * k, (y1 - y0 + 1) * k)

    def px(x, y):
        return QtGui.QColor(src.pixel(x * k, y * k))

    x0, y0, x1, y1 = SHACKLE
    p = QtGui.QPainter(img)
    p.fillRect(R(x0, y0, x1, y1), px(5, 5))                          # the cell's background
    p.drawImage(R(x0, y0 - LIFT, x1, y1 - LIFT), src, R(x0, y0, x1, y1))
    l0, l1 = LEFT_LEG
    r0, r1 = RIGHT_LEG
    for y in range(y1 - LIFT + 1, BODY_TOP):                         # the right leg, still in
        p.drawImage(R(r0, y, r1, y), src, R(r0, y1, r1, y1))
    end = BODY_TOP - GAP                                              # the left leg, out:
    for y in range(y1 - LIFT + 1, end):
        p.drawImage(R(l0, y, l1, y), src, R(l0, y1, l1, y1))
    p.fillRect(R(l0 + 1, end, l1 - 1, end), px(l1 - 1, y1))          # its end
    p.fillRect(R(l0 + 1, BODY_TOP, l1, BODY_TOP), px(l1 + 1, BODY_TOP))           # its hole closed
    p.end()
    return QtGui.QPixmap.fromImage(img)


class LockButton(PicButtonCommand):
    isLockButton = True

    def __init__(self, filebg, filebgpressed, command, opts, parent):
        super().__init__(filebg, filebgpressed, '', command, opts, parent)
        self.inhibitor = Inhibitor(self)
        self.inhibitor.changed.connect(self._changed)
        self._open = {}
        self.updateTip()

    def updateTip(self):
        if self.inhibitor.on:
            self.setToolTip('Screensaver inhibited: the screen does not blank or lock by itself\n'
                            'Click: lock now, right click: let it lock again')
        else:
            self.setToolTip('Lock the screen\nRight click: inhibit the screensaver')

    def _changed(self, on):
        self.updateTip()
        self.update()

    def lockNow(self):
        self.runApp()

    def setInhibited(self, on):
        if not self.inhibitor.set(on) and on:
            print('inhibit: no screensaver or power manager answered')

    def menuItems(self, menu):
        """Its items in the panel's right-click menu."""
        menu.addAction('Lock now').triggered.connect(self.lockNow)
        a = menu.addAction('Inhibit screensaver')
        a.setCheckable(True)
        a.setChecked(self.inhibitor.on)
        if not self.inhibitor.on and not self.inhibitor.available():
            a.setEnabled(False)
            a.setText('Inhibit screensaver (no screensaver running)')
        a.toggled.connect(self.setInhibited)

    def sprite(self, tag):
        img = Globals.IMG[tag].img
        if not self.inhibitor.on:
            return img
        c = self._open.get(tag)
        if c is None or c[0] != img.cacheKey():          # palette changed: redraw
            c = self._open[tag] = (img.cacheKey(), open_lock(img))
        return c[1]

    def paintEvent(self, event):
        down = self.isDown() or self.isChecked()
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), self.sprite(self.filebgpressedtag if down else self.filebgtag))
        p.end()
