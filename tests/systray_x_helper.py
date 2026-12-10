#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""Helper process for test_systray_x.py: a SysTray in two plain container widgets, on
the private X server the test started (the test sets DISPLAY). It reports in JSON
lines on stdout and takes one command per line on stdin:

  count         the docked icons and their cells
  move a|b      move the icons into container a or b (as the fold/unfold does)
  release       SysTray.release() and stay alive
  quit          end like the panel's Quit (process_launch.exitProgram: SIGINT)
  crash         SIGKILL itself
"""
import json
import os
import signal
import sys

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, SCRIPTS)

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402

signal.signal(signal.SIGINT, signal.SIG_DFL)     # as the panel does: SIGINT ends it at once
app = QtWidgets.QApplication(sys.argv[:1])
if os.environ.get("SYSTRAY_TEST_NO_X11EXTRAS"):
    sys.modules["PyQt5.QtX11Extras"] = None     # as on a system without the package
import SysTray  # noqa: E402


class Box(QtWidgets.QWidget):
    def trayColor(self):
        return QtGui.QColor("#aeb2c3")


boxes = {"a": Box(), "b": Box()}
for k, box in boxes.items():
    box.setGeometry(10, 10 if k == "a" else 100, 300, 60)
    box.show()
tray = SysTray.SysTray(boxes["a"])
tray.changed.connect(lambda: tray.layout(0, 0, 1))


def say(**kw):
    print(json.dumps(kw), flush=True)


def icons():
    return {str(w): int(ic.cell.winId()) for w, ic in tray.icons.items()}


def command(*_):
    line = sys.stdin.readline()
    if not line:
        app.quit()
        return
    cmd = line.split()
    if cmd[0] == "count":
        say(count=len(tray.icons), cells=icons())
    elif cmd[0] == "move":
        tray.move_to(boxes[cmd[1]])
        tray.layout(0, 0, 1)
        say(moved=cmd[1], cells=icons())
    elif cmd[0] == "release":
        tray.release()
        say(released=True)
    elif cmd[0] == "quit":
        import process_launch
        process_launch.exitProgram()
    elif cmd[0] == "crash":
        os.kill(os.getpid(), signal.SIGKILL)


notifier = QtCore.QSocketNotifier(sys.stdin.fileno(), QtCore.QSocketNotifier.Read)
notifier.activated.connect(command)
app.processEvents()
say(ready=tray.active, owner=tray.owner.id if tray.owner else 0,
    a=int(boxes["a"].winId()), b=int(boxes["b"].winId()), unmap_on_death=tray.qx.xf is not None)
app.exec_()
