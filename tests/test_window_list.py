#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""WindowList.py, the window switcher: which windows get a row, the rows (titles,
tooltips, lazy icons, scrolling, the row cap), what the mouse buttons do, where the
popup goes, and the workspace button's click hooks (PicButtonToggle.py).

Runs offscreen (QT_QPA_PLATFORM=offscreen) on a stand-in X display (_fake_x11), no
X server or window manager needed.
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

import _fake_x11  # noqa: E402
import Globals  # noqa: E402
import WinTasks as WT  # noqa: E402
import WindowList as WL  # noqa: E402

PALETTE = {"bg_color_5": "#aeb2c3", "ts_color_5": "#e3e5ec", "bs_color_5": "#4d505f",
           "sel_color_5": "#9a9eae", "fg_color_5": "#000000", "bg_color_3": "#8998ab"}


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def x(monkeypatch):
    d = _fake_x11.install(monkeypatch)
    for g in {id(m): m for m in (Globals, WL.WorkspacePreview.Globals)}.values():
        monkeypatch.setattr(g, "colorshash", dict(PALETTE), raising=False)
        monkeypatch.setattr(g, "font", "", raising=False)
        monkeypatch.setattr(g, "fontSize", 12, raising=False)
    return d


def _win(wid, title="w", desk=0, hidden=False, maximized=False):
    w = WT.Win()
    w.wid, w.inst, w.cls, w.title, w.desk = wid, "app", "App", title, desk
    w.hidden, w.maximized, w._icon = hidden, maximized, None
    return w


def test_windows_on(monkeypatch):
    wins = [_win(1, desk=0), _win(2, desk=1), _win(3, desk=WT.STICKY), _win(4, desk=None),
            _win(5, desk=1, hidden=True)]
    monkeypatch.setattr(WT, "snapshot", lambda: wins)
    assert [w.wid for w in WL.windows_on(1)] == [2, 3, 5]
    assert [w.wid for w in WL.windows_on(0)] == [1, 3]


def test_rows(app, x, monkeypatch):
    reads = []
    monkeypatch.setattr(WT, "icon_of", lambda wid, want=16: reads.append(wid))
    pop = WL.WindowList(5)
    hostile = "<img src=/dev/zero>\u202e" + "\u0301" * 9 + "x" * 500
    pop.fill([_win(1, "Terminal"), _win(2, hostile), _win(3, "min", hidden=True)], active=1, width=300)
    assert [r.win.wid for r in pop.rows] == [1, 2, 3]
    assert [r.active for r in pop.rows] == [True, False, False]
    assert pop.rows[1].title == WT.clean_title(hostile) and len(pop.rows[1].title) <= 200
    doc = QtGui.QTextDocument()
    doc.setHtml(pop.rows[1].toolTip())
    assert "<img" not in doc.toHtml() and doc.toPlainText().startswith("<img src=/dev/zero>")
    assert not pop.findChildren(QtWidgets.QScrollArea)
    assert reads == []                                   # no icon read before a row is painted
    pop.adjustSize()
    img = QtGui.QImage(pop.size(), QtGui.QImage.Format_RGB32)
    pop.render(img)
    assert sorted(reads) == [1, 2, 3]
    r0 = pop.rows[0].geometry()
    assert QtGui.QColor(img.pixel(r0.right() - 4, r0.center().y())).name() == PALETTE["sel_color_5"]
    r1 = pop.rows[1].geometry()
    assert QtGui.QColor(img.pixel(r1.right() - 4, r1.center().y())).name() == PALETTE["bg_color_5"]
    pop.close()


def test_many_rows_scroll_and_cap(app, x, monkeypatch):
    reads = []
    monkeypatch.setattr(WT, "icon_of", lambda wid, want=16: reads.append(wid))
    pop = WL.WindowList(5)
    pop.fill([_win(i, "w%d" % i) for i in range(300)], width=260, max_rows=10)
    assert len(pop.findChildren(QtWidgets.QScrollArea)) == 1
    assert len(pop.rows) == WL.MAX_ROWS
    labels = [lab.text() for lab in pop.findChildren(QtWidgets.QLabel)]
    assert "\u2026 and 100 more windows" in labels
    pop.adjustSize()
    assert pop.height() < 10 * (WL._Row.H + 2) + 100
    pop.render(QtGui.QImage(pop.size(), QtGui.QImage.Format_RGB32))
    assert 0 < len(reads) < 20                           # only the rows in view
    pop.close()


def test_empty(app, x):
    pop = WL.WindowList(5)
    pop.fill([])
    assert [lab.text() for lab in pop.findChildren(QtWidgets.QLabel)] == ["(no windows)"]
    pop.close()


def _release(row, button, end=(5, 5)):
    row.mousePressEvent(QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(5, 5), button,
                                          button, QtCore.Qt.NoModifier))
    row.mouseReleaseEvent(QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, QtCore.QPointF(*end), button,
                                            QtCore.Qt.NoButton, QtCore.Qt.NoModifier))


@pytest.mark.parametrize("which, button, sent", [
    (1, QtCore.Qt.LeftButton, ["_NET_ACTIVE_WINDOW"]),       # another window: activate
    (0, QtCore.Qt.LeftButton, ["WM_CHANGE_STATE"]),          # the active one: minimize
    (2, QtCore.Qt.LeftButton, ["_NET_ACTIVE_WINDOW"]),       # minimized: restore
    (1, QtCore.Qt.MiddleButton, ["_NET_CLOSE_WINDOW"]),
])
def test_row_clicks(app, x, monkeypatch, which, button, sent):
    monkeypatch.setattr(WT, "icon_of", lambda wid, want=16: None)
    for wid in (0x10, 0x11, 0x12):
        x.add(wid, props={"_NET_WM_DESKTOP": [0]})
    x.root.props["_NET_CURRENT_DESKTOP"] = [0]
    pop = WL.WindowList(5)
    pop.fill([_win(0x10), _win(0x11), _win(0x12, hidden=True)], active=0x10, width=260)
    pop.show()
    row = pop.rows[which]
    _release(row, button)
    assert [s[0] for s in x.sent] == sent
    assert x.sent[0][1] == row.win.wid
    assert not pop.isVisible()


def test_row_right_click(app, x, monkeypatch):
    got = []
    monkeypatch.setattr(WT, "window_menu", lambda parent, w, pos: got.append(w.wid) or True)
    pop = WL.WindowList(5)
    pop.fill([_win(0x10)], width=260)
    pop.show()
    row = pop.rows[0]
    row.contextMenuEvent(QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, QtCore.QPoint(3, 3)))
    assert got == [0x10] and not pop.isVisible()


def test_show_for_places_popup_on_screen(app, x, monkeypatch):
    monkeypatch.setattr(WT, "icon_of", lambda wid, want=16: None)
    x.root.props["_NET_ACTIVE_WINDOW"] = [0x10]
    x.add(0x10, wm_class=("xterm", "XTerm"), geom=(50, 60, 400, 300),
          props={"_NET_WM_DESKTOP": [0], "WM_NAME": b"one"})
    x.add(0x11, wm_class=("xterm", "XTerm"), props={"_NET_WM_DESKTOP": [1], "WM_NAME": b"two"})
    x.set_clients()
    scr = QtWidgets.QApplication.desktop().screenGeometry()
    host = QtWidgets.QWidget()
    host.setGeometry(scr.left() + 10, scr.bottom() - 60, 60, 50)
    button = QtWidgets.QPushButton(host)
    button.setGeometry(0, 0, 60, 50)
    host.show()
    pop = WL.show_for(button, 0, "One", 3, 5)
    try:
        assert [r.win.wid for r in pop.rows] == [0x10]
        assert pop.rows[0].active
        g = pop.geometry()
        assert scr.contains(g)
        assert g.bottom() < button.mapToGlobal(QtCore.QPoint(0, 0)).y()   # above the button
        canvas = pop.findChild(WL.WorkspacePreview.WorkspacePreview)
        assert canvas is not None and canvas.embedded and not canvas.list_minimized
        assert [w.wid for w in canvas.wins] == [0x10]
        canvas.on_pick(0x10)
        assert [s[0] for s in x.sent] == ["_NET_ACTIVE_WINDOW"] and not pop.isVisible()
    finally:
        pop.close()
        host.close()


# ------------------------------------------------------------------ the button hooks
@pytest.fixture
def ws_button(app, monkeypatch, tmp_path):
    import PicButton
    import PicButtonToggle
    img = types.SimpleNamespace(img=QtGui.QPixmap(20, 20))
    for g in {id(m): m for m in (PicButton.Globals, PicButtonToggle.Globals)}.values():
        monkeypatch.setattr(g, "configdir", str(tmp_path), raising=False)
        monkeypatch.setattr(g, "IMG", {"pb": img, "pbp": img}, raising=False)
    opts = types.SimpleNamespace(workspacelabels=["Zero", "One", "Two"], workspacecolors=[0, 3, 6],
                                 defaultworkspacecolor=2, panelcolor=5, workspaceswitcher=True)
    monkeypatch.setattr(WT, "usable", lambda: True)
    b = PicButtonToggle.PicButtonWorkspace("pb", "pbp", "", opts, None)
    b.setWorkspaceNr(2)
    b.resize(40, 30)
    return b


@pytest.mark.parametrize("current, button, opens", [
    (2, QtCore.Qt.LeftButton, True),
    (1, QtCore.Qt.LeftButton, False),       # another workspace: just switch, as before
    (2, QtCore.Qt.RightButton, False),
])
def test_click_current_workspace_opens_switcher(ws_button, monkeypatch, current, button, opens):
    import WorkspaceFuncs
    monkeypatch.setattr(WorkspaceFuncs, "getCurrentWorkspace", lambda: current)
    calls = []
    monkeypatch.setattr(WL, "show_for", lambda *a: calls.append(a))
    _release(ws_button, button)
    assert calls == ([(ws_button, 1, "Two", 6, 5)] if opens else [])


@pytest.mark.parametrize("end, opt, usable", [
    ((200, 5), True, True),         # the click ended off the button: dragged away
    ((5, 5), False, True),          # opts.workspaceswitcher off
    ((5, 5), True, False),          # no X11 / EWMH window manager
])
def test_switcher_not_opened(ws_button, monkeypatch, end, opt, usable):
    import WorkspaceFuncs
    monkeypatch.setattr(WorkspaceFuncs, "getCurrentWorkspace", lambda: 2)
    monkeypatch.setattr(WT, "usable", lambda: usable)
    ws_button.opts.workspaceswitcher = opt
    calls = []
    monkeypatch.setattr(WL, "show_for", lambda *a: calls.append(a))
    _release(ws_button, QtCore.Qt.LeftButton, end)
    assert calls == []
    _release(ws_button, QtCore.Qt.LeftButton) if (opt and usable) else None
    assert len(calls) == (1 if (opt and usable) else 0)    # and the next proper click works


def test_failed_switcher_leaves_nothing_behind(app, x, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("broken")
    monkeypatch.setattr(WL, "windows_on", broken)
    made = []
    real = WL.WindowList.__init__

    def track(self, *a):
        real(self, *a)
        made.append(self)
    monkeypatch.setattr(WL.WindowList, "__init__", track)
    button = QtWidgets.QPushButton()
    with pytest.raises(RuntimeError):
        WL.show_for(button, 0, "One", 3, 5)
    assert len(made) == 1 and not made[0].isVisible()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    with pytest.raises(RuntimeError):
        made[0].isVisible()                             # the C++ object is gone


def test_handlers_never_raise_into_qt(app, x, monkeypatch, capsys):
    pop = WL.WindowList(5)
    pop.fill([_win(0x10)], width=260)

    def broken(*a, **k):
        raise RuntimeError("bad")
    monkeypatch.setattr(WT, "activate", broken)
    monkeypatch.setattr(WT, "window_menu", broken)
    row = pop.rows[0]
    _release(row, QtCore.Qt.LeftButton)
    row.contextMenuEvent(QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, QtCore.QPoint(3, 3)))
    monkeypatch.setattr(WT.Win, "icon", broken)
    pop.adjustSize()
    pop.render(QtGui.QImage(pop.size(), QtGui.QImage.Format_RGB32))
    out = capsys.readouterr().out
    assert "mouseReleaseEvent" in out and "contextMenuEvent" in out and "paintEvent" in out
    pop.close()


def test_workspaceswitcher_default_and_config(tmp_path, ws_button, monkeypatch):
    """The option has a default in CdePanel's defaultopts (so an older config file gets
    it), and a `workspaceswitcher: false` written to the config file comes back and is kept."""
    import ast
    from Opts import Opts
    src = open(os.path.join(SCRIPTS, "cdepanel.py"), encoding="utf-8").read()
    found = [n for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Assign) and len(n.targets) == 1
             and isinstance(n.targets[0], ast.Attribute) and n.targets[0].attr == "workspaceswitcher"
             and isinstance(n.targets[0].value, ast.Name) and n.targets[0].value.id == "defaultopts"]
    assert len(found) == 1 and isinstance(found[0].value, ast.Constant) and found[0].value.value is True
    o = Opts()
    o.workspaceswitcher = False
    f = str(tmp_path / "config")
    o.save(f)
    back, defaults = Opts(), Opts()
    back.load(f)
    defaults.workspaceswitcher = True
    back.addMissing(defaults)
    assert back.workspaceswitcher is False
    for k in ("workspacelabels", "workspacecolors", "defaultworkspacecolor", "panelcolor"):
        setattr(back, k, getattr(ws_button.opts, k))
    ws_button.opts = back
    import WorkspaceFuncs
    monkeypatch.setattr(WorkspaceFuncs, "getCurrentWorkspace", lambda: 2)
    calls = []
    monkeypatch.setattr(WL, "show_for", lambda *a: calls.append(a))
    _release(ws_button, QtCore.Qt.LeftButton)
    assert calls == []
