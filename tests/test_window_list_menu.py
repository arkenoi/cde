#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""The right handle's Window List menu (CdePanel.showWindowList) and its rows
(WinTasks.add_window_rows): order, separator, labels, icons, where the menu opens
and what a chosen row does.

Runs offscreen (QT_QPA_PLATFORM=offscreen), no X server or window manager needed.
The CdePanel tests import cdepanel and skip where it cannot be imported (it needs
the `colors` package from requirements.txt).
"""
import os
import sys
import types

import pytest

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "scripts"))

pytest.importorskip("PyQt5")
pytest.importorskip("Xlib")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402

import WinTasks as WT  # noqa: E402

FILLED, EMPTY = "\u25a0 ", "\u25a1 "


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _win(wid, title="w", desk=0, hidden=False, icon=False):
    w = WT.Win()
    w.wid, w.inst, w.cls, w.title, w.desk = wid, "app", "App", title, desk
    w.hidden, w.maximized = hidden, False
    w._icon = False
    if icon:
        img = QtGui.QImage(16, 16, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor("#336699"))
        w._icon = img
    return w


WINS = [_win(1, "on two", desk=2), _win(2, "here", desk=1, icon=True), _win(3, "sticky", desk=WT.STICKY),
        _win(4, "on zero", desk=0, hidden=True), _win(5, "no desktop", desk=None),
        _win(6, "Tom & Jerry \u202e", desk=1, hidden=True)]


def test_rows_order_and_labels(app):
    menu = QtWidgets.QMenu()
    names = {0: "Zero", 2: "Two"}
    acts = WT.add_window_rows(menu, WINS, 1, names.get)
    assert [a.property("x11win") for a in acts] == [2, 3, 6, 4, 1]   # here+sticky, then by workspace
    texts = [a.text() for a in menu.actions()]
    assert texts == [FILLED + "here", FILLED + "sticky", EMPTY + "Tom && Jerry", "",
                     EMPTY + "on zero\tZero", FILLED + "on two\tTwo"]
    assert menu.actions()[3].isSeparator()
    assert all(not a.icon().isNull() for a in acts)                    # an icon or the glyph


def test_rows_without_other_workspaces_have_no_separator(app):
    menu = QtWidgets.QMenu()
    WT.add_window_rows(menu, [_win(1, desk=0)], 0)
    assert not any(a.isSeparator() for a in menu.actions())
    menu = QtWidgets.QMenu()
    acts = WT.add_window_rows(menu, [_win(1, desk=3)], 0)             # only elsewhere
    assert [a.text() for a in menu.actions()] == [FILLED + "w\t4"]
    assert len(acts) == 1


def test_row_cap_and_escaped_workspace_names(app, monkeypatch):
    reads = []
    monkeypatch.setattr(WT.Win, "icon", lambda self, want=16: reads.append(self.wid))
    menu = QtWidgets.QMenu()
    wins = [_win(i, "w%d" % i, desk=0) for i in range(250)] + [_win(999, "far", desk=1)]
    acts = WT.add_window_rows(menu, wins, 0, {1: "R&D"}.get)
    assert len(acts) == WT.MENU_MAX_ROWS and len(reads) == WT.MENU_MAX_ROWS   # icons: rows made only
    last = menu.actions()[-1]
    assert last.text() == "\u2026 and 51 more windows" and not last.isEnabled()
    assert not any(a.isSeparator() for a in menu.actions())          # the far window did not fit
    menu = QtWidgets.QMenu()
    WT.add_window_rows(menu, [_win(1, desk=1)], 0, {1: "R&D"}.get)
    assert menu.actions()[0].text().endswith("\tR&&D")


def test_long_titles_are_bounded_in_pixels(app):
    menu = QtWidgets.QMenu()
    WT.add_window_rows(menu, [_win(1, "\uff37" * 190, desk=0)], 0, width=200)
    text = menu.actions()[0].text()[len(FILLED):]
    assert QtGui.QFontMetrics(menu.font()).horizontalAdvance(text) <= 200


def test_row_icon(app):
    img = WT.row_icon(_win(1, icon=True)).pixmap(16, 16).toImage()
    assert QtGui.QColor(img.pixel(8, 8)).name() == "#336699"
    glyph = WT.row_icon(_win(2)).pixmap(16, 16).toImage()
    assert QtGui.QColor(glyph.pixel(8, 8)).name() == "#e0e0e0"


# ------------------------------------------------------------------ CdePanel.showWindowList
@pytest.fixture
def cdepanel(app, monkeypatch):
    try:
        import cdepanel
    except ImportError as exc:  # pragma: no cover - depends on the host
        pytest.skip(f"cdepanel not importable here: {exc}")
    monkeypatch.setattr(cdepanel, "ewmh", object())
    monkeypatch.setattr(cdepanel.WorkspaceFuncs, "getCurrentWorkspace", lambda: 2)
    monkeypatch.setattr(WT, "snapshot", lambda: list(WINS))
    return cdepanel


class FakePanel(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.opts = types.SimpleNamespace(workspacelabels=["Zero", "One", "Two", "Three"])
        self.setGeometry(100, 500, 400, 80)


@pytest.mark.parametrize("pos", [None, False, QtCore.QPoint(10, 890)])
def test_show_window_list(cdepanel, monkeypatch, pos):
    seen, activated = {}, []

    def fake_exec(menu, at):
        seen["at"], seen["h"] = QtCore.QPoint(at), menu.sizeHint().height()
        seen["texts"] = [a.text() for a in menu.actions()]
        return next(a for a in menu.actions() if a.property("x11win") == 1)
    monkeypatch.setattr(QtWidgets.QMenu, "exec_", fake_exec)
    monkeypatch.setattr(WT, "activate", activated.append)
    panel = FakePanel()
    if pos is None:
        cdepanel.CdePanel.showWindowList(panel)
    else:
        cdepanel.CdePanel.showWindowList(panel, pos)
    anchor = pos if isinstance(pos, QtCore.QPoint) else panel.mapToGlobal(QtCore.QPoint(360, 0))
    assert seen["at"] == QtCore.QPoint(anchor.x(), anchor.y() - seen["h"])  # opens above the anchor
    assert seen["texts"][0] == FILLED + "here"
    assert FILLED + "on two\tThree" in seen["texts"] and EMPTY + "on zero\tOne" in seen["texts"]
    assert activated == [1]


def test_show_window_list_empty(cdepanel, monkeypatch):
    monkeypatch.setattr(WT, "snapshot", lambda: [])
    seen = []
    monkeypatch.setattr(QtWidgets.QMenu, "exec_",
                        lambda menu, at: seen.append([(a.text(), a.isEnabled()) for a in menu.actions()]))
    cdepanel.CdePanel.showWindowList(FakePanel())
    assert seen == [[("(no windows)", False)]]
