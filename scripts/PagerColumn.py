#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""The column right of the pager, laid out to mirror the one on its left:
keyboard flag level with the lock (top row of workspace buttons), EXIT level with
the push-pin (bottom row), and the busy light between them, just above EXIT - all on
the column's centre line.

The busy cell is drawn without its light (hddlightempty) and the light is a small
overlay, so it can sit across the two sprite cells. Positions are in sprite pixels
(busy cell 33x38, EXIT cell 33x39), scaled with the panel.
SPDX-License-Identifier: MIT
"""
from PyQt5 import QtCore, QtGui, QtWidgets
import Globals
from PicButton import PicButtonBlink

CENTER_X = 14          # the column's centre line (the busy light's centre in its sprite)
FLAG_CY = 18           # the lock's centre row in its 38-row cell
LIGHT = (2, 13, 26, 19)    # the light in the hddlight sprites: x0, y0, x1, y1


class BusyCell(PicButtonBlink):
    """The busy light's cell, minus the light (drawn by BusyLight)."""
    light = None

    def updateBlinker(self):
        was = self.blinkOn
        super().updateBlinker()
        # Only here, never from paintEvent: the light is a see-through overlay on this
        # cell, so repainting it repaints the cell, whose paintEvent would ask again.
        if self.blinkOn != was and self.light is not None:
            self.light.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), Globals.IMG['hddlightempty'].img)
        p.end()


class BusyLight(QtWidgets.QWidget):
    def __init__(self, busy, parent):
        super().__init__(parent)
        self.busy = busy
        busy.light = self
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.show()

    def paintEvent(self, event):
        src = Globals.IMG['hddlighthi' if self.busy.blinkOn else 'hddlight'].img
        k = src.height() / 38.0
        x0, y0, x1, y1 = LIGHT
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.drawPixmap(QtCore.QRectF(self.rect()), src, QtCore.QRectF(x0 * k, y0 * k, (x1 - x0) * k, (y1 - y0) * k))
        p.end()


class Column(QtCore.QObject):
    """Places the flag (optional) and the busy light in the column's VBox."""
    def __init__(self, vbox, busy, exitb, flag=None):
        super().__init__(vbox)
        self.vbox, self.busy, self.exitb, self.flag = vbox, busy, exitb, flag
        self.light = BusyLight(busy, vbox)
        vbox.installEventFilter(self)
        QtCore.QTimer.singleShot(0, self.place)

    def eventFilter(self, o, e):
        if e.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            QtCore.QTimer.singleShot(0, self.place)      # after VBox has moved its buttons
        return False

    def place(self):
        b, x = self.busy, self.exitb
        if b.height() <= 0 or x.height() <= 0:
            return
        fac = b.height() / 38.0
        cx = b.x() + CENTER_X * fac
        if self.flag is not None:
            fw = round(self.flag.FLAG_W * fac) + 2          # + its 1px frame
            fh = round(self.flag.FLAG_H * fac) + 2
            fy = round(b.y() + FLAG_CY * fac - fh / 2)
            self.flag.setGeometry(int(round(cx - fw / 2)), fy, fw, fh)
            self.flag.raise_()
            top = fy + fh
        else:
            top = b.y() + (FLAG_CY + 4) * fac
        x0, y0, x1, y1 = LIGHT
        lw, lh = round((x1 - x0) * fac), max(1, round((y1 - y0) * fac))
        cy = (top + x.y() + x.label_top()) / 2
        self.light.setGeometry(int(round(cx - lw / 2)), int(round(cy - lh / 2)), lw, lh)
        self.light.raise_()
