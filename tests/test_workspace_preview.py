#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""WorkspacePreview.py: which windows the hover preview reads (stand-in X display),
how it scales them onto the small screen, its colours, the click-to-pick of the
embedded picture, and the workspace button's hover hooks (PicButtonToggle.py).

Runs offscreen (QT_QPA_PLATFORM=offscreen), no X server or window manager needed.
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
import WinTasks  # noqa: E402
import WorkspacePreview as WP  # noqa: E402

PALETTE = {
    "bg_color_5": "#aeb2c3", "ts_color_5": "#e3e5ec", "bs_color_5": "#4d505f", "fg_color_5": "#000000",
    "bg_color_3": "#8998ab", "ts_color_3": "#c9d1da", "bs_color_3": "#464d54",
    "sel_color_3": "#7a8999", "fg_color_3": "#000000",
}


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def x(monkeypatch):
    return _fake_x11.install(monkeypatch)


@pytest.fixture
def palette(monkeypatch):
    # the Globals module the code under test sees (other tests may re-import modules)
    for g in {id(m): m for m in (Globals, WP.Globals, sys.modules.get("Globals")) if m}.values():
        monkeypatch.setattr(g, "colorshash", dict(PALETTE), raising=False)
        monkeypatch.setattr(g, "font", "", raising=False)
        monkeypatch.setattr(g, "fontSize", 12, raising=False)


def _icon(px):
    return [px, px] + [0xff336699] * (px * px)


# ------------------------------------------------------------------ reading windows
def test_windows_on_filters_and_geometry(x):
    x.root.props["_NET_ACTIVE_WINDOW"] = [0x12]
    x.add(0x10, geom=(110, 130, 400, 300), props={
        "_NET_WM_DESKTOP": [1], "_NET_FRAME_EXTENTS": [2, 3, 20, 4], "_NET_WM_NAME": b"a\x1bb",
        "_NET_WM_ICON": _icon(16)})
    x.add(0x11, props={"_NET_WM_DESKTOP": [0]})                                  # other workspace
    x.add(0x12, geom=(0, 0, 50, 60), props={"_NET_WM_DESKTOP": [1], "WM_NAME": b"top"})
    x.add(0x13, props={"_NET_WM_DESKTOP": [WinTasks.STICKY]})                     # sticky
    x.add(0x14, props={"_NET_WM_DESKTOP": [1], "_NET_WM_STATE": ["_NET_WM_STATE_SKIP_PAGER"]})
    x.add(0x15, props={"_NET_WM_DESKTOP": [1], "_NET_WM_WINDOW_TYPE": ["_NET_WM_WINDOW_TYPE_DOCK"]})
    x.add(0x16, props={"_NET_WM_DESKTOP": [1]}, gone=True)
    x.add(0x17, props={"_NET_WM_DESKTOP": [1], "_NET_WM_STATE": ["_NET_WM_STATE_HIDDEN"],
                       "_NET_WM_ICON": _icon(16), "WM_NAME": b"mini"})
    x.add(0x18, props={})                                                        # no desktop
    x.set_clients(stacking=[0x10, 0x11, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x12])
    wins = WP.windows_on(1)
    assert [w.wid for w in wins] == [0x10, 0x17, 0x12]                           # bottom to top
    a, m, top = wins
    assert (a.x, a.y, a.w, a.h) == (108, 110, 405, 324)                          # frame included
    assert a.title == "a b" and not a.active and not a.hidden
    assert a.icon is not None and a.icon.width() == 16
    assert m.hidden and m.icon is None                                           # not drawn: no icon read
    assert not any(n == "_NET_WM_ICON" for n, _, _ in x.wins[0x17].reads)
    assert top.active and top.title == "top"


def test_windows_on_skips_only_bad_windows(x):
    P = _fake_x11.Prop
    x.add(0x10, props={"_NET_WM_DESKTOP": [0], "WM_NAME": b"fine"})
    x.add(0x11, props={"_NET_WM_DESKTOP": [0], "_NET_WM_STATE": P("ATOM", 8, bytes([5, 250, 77])),
                       "_NET_WM_WINDOW_TYPE": P("ATOM", 8, b"\x01")})       # 8-bit atom lists
    x.add(0x12, props={"_NET_WM_DESKTOP": [0]}, vanish_after=3)               # gone mid-read
    x.add(0x13, props={"_NET_WM_DESKTOP": [0], "_NET_FRAME_EXTENTS": TypeError("changed")})
    x.add(0x14, props={"_NET_WM_DESKTOP": P("CARDINAL", 8, b"\x00")})       # not a 32-bit desktop
    x.set_clients()
    assert [w.wid for w in WP.windows_on(0)] == [0x10, 0x11, 0x13]


def test_windows_on_icon_cap(x):
    n = WP.MAX_ICONS + 10
    for i in range(n):
        x.add(0x100 + i, props={"_NET_WM_DESKTOP": [0], "_NET_WM_ICON": _icon(16)})
    x.set_clients()
    wins = WP.windows_on(0)
    with_icon = [w for w in wins if w.icon is not None]
    assert len(with_icon) == WP.MAX_ICONS
    assert with_icon == wins[-WP.MAX_ICONS:]                                     # the topmost ones


# ------------------------------------------------------------------ geometry
def _pw(wid, x, y, w, h, title="t", hidden=False, active=False):
    p = WP.PWin()
    p.wid, p.x, p.y, p.w, p.h, p.title = wid, x, y, w, h, title
    p.icon, p.hidden, p.active, p._xwin = None, hidden, active, None
    return p


def test_prepare_scales_the_whole_root_window(app, x, palette):
    """Window positions are root coordinates: the picture is all monitors, as in a pager."""
    x.size = (3200, 900)                                                         # two 1600x900 monitors
    x.add(0x10, geom=(2000, 100, 800, 450), props={"_NET_WM_DESKTOP": [0]})       # on the right one
    x.set_clients()
    pv = WP.WorkspacePreview()
    button = QtWidgets.QPushButton()
    pv.prepare(button, 0, "One", 3)
    assert (pv.sw, pv.sh) == (3200, 900)
    r, sr = pv.window_rect(pv.wins[0]), pv.screen_rect()
    assert sr.contains(r)
    assert r.x() - sr.x() == int(2000 * pv.sc)


def test_header_counts_what_is_drawn(app, palette):
    pv = WP.WorkspacePreview()
    wins = [_pw(1, 0, 0, 100, 100), _pw(2, 5000, 100, 100, 100),                # off the screen
            _pw(3, -50, -50, 100, 100), _pw(4, 0, 0, 10, 10, hidden=True)]
    pv.layout_for(wins, 1600, 900, "One", 3)
    assert [w.wid for w in pv.drawn] == [1, 3]
    _render(pv)
    assert [wid for _, wid in pv._hits] == [1, 3]


def test_flips_below_without_room_above(app, x, palette):
    scr = QtWidgets.QApplication.desktop().screenGeometry()
    host = QtWidgets.QWidget()
    host.setGeometry(scr.left() + 10, scr.top() + 5, 60, 40)
    button = QtWidgets.QPushButton(host)
    button.setGeometry(0, 0, 60, 40)
    host.show()
    pv = WP.WorkspacePreview()
    try:
        pv.show_for(button, 0, "One", 3)
        top = button.mapToGlobal(QtCore.QPoint(0, 0)).y()
        assert pv.geometry().top() >= top + button.height()                       # not over its button
    finally:
        pv.close()
        host.close()


def test_scaling_wide_and_tall_screens(app, palette):
    pv = WP.WorkspacePreview()
    pv.layout_for([], 1600, 900, "One", 3)
    assert abs(pv.sc - 150 / 900) < 1e-9                                         # height-bound
    assert (pv.pw, pv.ph) == (266, 150)
    pv.layout_for([], 5120, 1440, "One", 3)
    assert abs(pv.sc - 480 / 5120) < 1e-9                                        # width-bound (32:9)
    assert (pv.pw, pv.ph) == (480, 135)
    assert pv.width() == pv.pw + 12
    assert pv.height() == pv.head + pv.ph + 12


def test_window_rects(app, palette):
    pv = WP.WorkspacePreview()
    big, tiny = _pw(1, 600, 300, 800, 450), _pw(2, 0, 0, 5, 5)
    pv.layout_for([big, tiny], 1600, 900, "One", 3)
    sr = pv.screen_rect()
    assert sr == QtCore.QRect(6, pv.head + 2, 266, 150)
    assert pv.window_rect(big) == QtCore.QRect(sr.x() + 100, sr.y() + 50, 133, 75)
    assert pv.window_rect(tiny).size() == QtCore.QSize(6, 6)                     # never invisible


def test_minimized_lines(app, palette):
    pv = WP.WorkspacePreview()
    pv.layout_for([_pw(1, 0, 0, 10, 10)], 1600, 900, "One", 3)
    h0 = pv.height()
    lh = QtGui.QFontMetrics(pv.font()).height() + 2
    pv.layout_for([_pw(1, 0, 0, 10, 10)] + [_pw(i, 0, 0, 10, 10, hidden=True) for i in range(3)],
                  1600, 900, "One", 3)
    assert pv.height() == h0 + 3 * lh
    many = [_pw(i, 0, 0, 10, 10, hidden=True) for i in range(30)]
    pv.layout_for(many, 1600, 900, "One", 3)
    assert pv.height() == h0 + (WP.MAX_MINI_LINES + 1) * lh                      # "... and N more"
    pv.layout_for(many, 1600, 900, "One", 3, list_minimized=False)
    assert pv.height() == h0


# ------------------------------------------------------------------ paint
def _render(pv):
    img = QtGui.QImage(pv.size(), QtGui.QImage.Format_RGB32)
    pv.render(img)
    return img


def test_paint_colours(app, palette):
    pv = WP.WorkspacePreview()
    back = _pw(1, 0, 0, 900, 600, "back")
    front = _pw(2, 600, 300, 900, 540, "front", active=True)
    pv.layout_for([back, front, _pw(3, 0, 0, 10, 10, "m", hidden=True)], 1600, 900, "Two", 3)
    img = _render(pv)
    col = lambda p: QtGui.QColor(img.pixel(p)).name()                            # noqa: E731
    sr = pv.screen_rect()
    assert col(QtCore.QPoint(sr.right() - 3, sr.top() + 3)) == PALETTE["bg_color_3"]   # the screen
    rb, rf = pv.window_rect(back), pv.window_rect(front)
    assert col(QtCore.QPoint(rb.left() + 5, rb.bottom() - 5)) == PALETTE["ts_color_3"]  # body
    assert col(QtCore.QPoint(rb.left(), rb.center().y())) == PALETTE["bs_color_3"]     # outline
    assert col(QtCore.QPoint(rb.right() - 3, rb.top() + 2)) == PALETTE["sel_color_3"]  # title strip
    assert col(QtCore.QPoint(rf.right() - 3, rf.top() + 2)) == PALETTE["bs_color_3"]   # focused strip
    assert col(QtCore.QPoint(1, pv.height() // 2)) != PALETTE["bg_color_5"]              # bevel
    assert col(QtCore.QPoint(3, pv.height() // 2)) == PALETTE["bg_color_5"]              # frame
    assert [wid for _, wid in pv._hits] == [1, 2]                                # minimized: no target


def test_pick_topmost(app, palette):
    holder = QtWidgets.QWidget()
    pv = WP.WorkspacePreview(holder)
    a, b = _pw(1, 0, 0, 900, 600), _pw(2, 600, 300, 900, 540)
    pv.layout_for([a, b], 1600, 900, "Two", 3, list_minimized=False)
    _render(pv)
    picked = []
    pv.on_pick = picked.append

    def click(pt):
        ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(pt),
                               QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        pv.mousePressEvent(ev)
    overlap = pv.window_rect(a).intersected(pv.window_rect(b)).center()
    click(overlap)
    click(pv.window_rect(a).topLeft() + QtCore.QPoint(2, 2))
    click(QtCore.QPoint(1, 1))
    assert picked == [2, 1]


def test_hostile_titles_stay_in_their_strip(app, palette):
    pv = WP.WorkspacePreview()
    w = _pw(1, 300, 300, 800, 400, WinTasks.clean_title("x" + "\u0301" * 50 + "\u202e" + "W" * 400))
    pv.layout_for([w], 1600, 900, "One", 3)
    img = _render(pv)
    r = pv.window_rect(w)
    below = r.adjusted(2, QtGui.QFontMetrics(pv.font()).height() + 2, -2, -2)
    seen = {QtGui.QColor(img.pixel(px, py)).name()
            for px in range(below.left(), below.right(), 3) for py in range(below.top(), below.bottom(), 3)}
    assert seen == {PALETTE["ts_color_3"]}                                       # no ink in the body


# ------------------------------------------------------------------ the button hooks
@pytest.fixture
def ws_button(app, monkeypatch, palette, tmp_path):
    import PicButton
    import PicButtonToggle
    img = types.SimpleNamespace(img=QtGui.QPixmap(20, 20))
    for g in {id(m): m for m in (PicButton.Globals, PicButtonToggle.Globals)}.values():
        monkeypatch.setattr(g, "configdir", str(tmp_path), raising=False)
        monkeypatch.setattr(g, "IMG", {"pb": img, "pbp": img}, raising=False)
    opts = types.SimpleNamespace(workspacelabels=["Zero", "One", "Two"], workspacecolors=[0, 3, 6],
                                 defaultworkspacecolor=2, panelcolor=5, workspacepreview=True)
    import WorkspaceFuncs
    monkeypatch.setattr(WorkspaceFuncs, "getCurrentWorkspace", lambda: 2)    # never ask a real X server
    monkeypatch.setattr(WinTasks, "usable", lambda: True)
    b = PicButtonToggle.PicButtonWorkspace("pb", "pbp", "", opts, None)
    b.setWorkspaceNr(1)
    return b


def test_workspace_look(ws_button):
    assert ws_button.workspaceLook() == ("One", 3)
    ws_button.setWorkspaceNr(5)                                                   # beyond the lists
    assert ws_button.workspaceLook() == ("5", 2)


def test_hover_shows_and_leave_hides(ws_button, monkeypatch):
    calls = []

    class FakePopup(object):
        def show_for(self, *a):
            calls.append(("show",) + a[1:])

        def hide(self):
            calls.append(("hide",))
    fp = FakePopup()
    monkeypatch.setattr(WP, "popup", lambda: fp)
    monkeypatch.setattr(WP, "_popup", fp)
    ws_button.enterEvent(QtCore.QEvent(QtCore.QEvent.Enter))
    assert ws_button.previewTimer.isActive()
    assert ws_button.previewTimer.interval() == WP.HOVER_MS
    ws_button.previewTimer.timeout.emit()
    assert calls[-1] == ("show", 0, "One", 3, 5)
    ws_button.leaveEvent(QtCore.QEvent(QtCore.QEvent.Leave))
    assert calls[-1] == ("hide",) and not ws_button.previewTimer.isActive()
    ws_button.enterEvent(QtCore.QEvent(QtCore.QEvent.Enter))
    ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(2, 2),
                           QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
    ws_button.mousePressEvent(ev)
    assert calls[-1] == ("hide",) and not ws_button.previewTimer.isActive()


def test_hover_preview_opt_out_and_no_window_manager(ws_button, monkeypatch):
    shown = []
    monkeypatch.setattr(WP, "popup", lambda: types.SimpleNamespace(show_for=lambda *a: shown.append(a)))
    ws_button.opts.workspacepreview = False
    ws_button.enterEvent(QtCore.QEvent(QtCore.QEvent.Enter))
    assert not getattr(ws_button, "previewTimer", None) or not ws_button.previewTimer.isActive()
    ws_button.opts.workspacepreview = True
    monkeypatch.setattr(WinTasks, "usable", lambda: False)
    ws_button.showPreview()
    assert shown == []


def test_workspacepreview_default_and_config(tmp_path, ws_button, monkeypatch):
    """The option has a default in CdePanel's defaultopts (so an older config file gets
    it), and a `workspacepreview: false` written to the config file comes back and is kept."""
    import ast
    from Opts import Opts
    src = open(os.path.join(SCRIPTS, "cdepanel.py"), encoding="utf-8").read()
    found = [n for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Assign) and len(n.targets) == 1
             and isinstance(n.targets[0], ast.Attribute) and n.targets[0].attr == "workspacepreview"
             and isinstance(n.targets[0].value, ast.Name) and n.targets[0].value.id == "defaultopts"]
    assert len(found) == 1 and isinstance(found[0].value, ast.Constant) and found[0].value.value is True
    o = Opts()
    o.workspacepreview = False
    f = str(tmp_path / "config")
    o.save(f)
    back, defaults = Opts(), Opts()
    back.load(f)
    defaults.workspacepreview = True
    back.addMissing(defaults)
    assert back.workspacepreview is False
    for k in ("workspacelabels", "workspacecolors", "defaultworkspacecolor", "panelcolor"):
        setattr(back, k, getattr(ws_button.opts, k))
    ws_button.opts = back
    ws_button.enterEvent(QtCore.QEvent(QtCore.QEvent.Enter))
    assert not getattr(ws_button, "previewTimer", None) or not ws_button.previewTimer.isActive()
