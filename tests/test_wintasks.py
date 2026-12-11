#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""WinTasks.py: title cleaning, plain-text tooltips, bounded _NET_WM_ICON reads, the
task-list snapshot and the EWMH requests, on a stand-in X display (_fake_x11).

Runs offscreen (QT_QPA_PLATFORM=offscreen), no X server or window manager needed.
"""
import os
import sys

import pytest

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "scripts"))

pytest.importorskip("PyQt5")
pytest.importorskip("Xlib")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402

import _fake_x11  # noqa: E402
from _fake_x11 import ROOT_MASK  # noqa: E402
import WinTasks  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def x(monkeypatch):
    return _fake_x11.install(monkeypatch)


# ------------------------------------------------------------------ titles
@pytest.mark.parametrize("raw, clean", [
    ("Terminal", "Terminal"),
    ("  a\tb\n\nc\x00d\x1b[31m ", "a b c d [31m"),
    ("left\u202eright\u202c", "left right"),             # bidi override
    ("a\u2066iso\u2069b\u202ac\u202dd", "a iso b c d"),  # isolates, embedding, override
    ("l\u200er\u200fa\u061cb", "l r a b"),               # LRM, RLM, ALM
    ("line\u2028para\u2029end", "line para end"),
    ("ideo\u3000space\u00a0nb", "ideo space nb"),
    ("blank\u3164\u2800filler", "blank filler"),
    ("\x7fdel\x85nel", "del nel"),
    ("<b>bold</b> & <img src=/dev/zero>", "<b>bold</b> & <img src=/dev/zero>"),
    (None, ""),
    ("", ""),
])
def test_clean_title(raw, clean):
    assert WinTasks.clean_title(raw) == clean


@pytest.mark.parametrize("keep", [
    "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",   # Persian with ZWNJ
    "\u0915\u094d\u200d\u0937",                         # Devanagari half form (ZWJ)
    "\u0915\u094d\u0937\u0924\u094d\u0930\u093f\u092f",  # conjuncts with viramas
    "\U0001f468\u200d\U0001f469\u200d\U0001f467",        # emoji family (ZWJ sequence)
    "\u2764\ufe0f \U0001f44d\U0001f3fd",                   # variation selector, skin tone
    "\ue0b0 \uf113 main \uf07c ~/src",                    # icon-font (private use) glyphs
    "zero\u200bwidth",                                     # zero-width space: harmless
    "\u0932\u0921\u093c\u094b\u0902",                       # Devanagari: nukta, vowel sign, anusvara
    "\u05e9\u05c1\u05bc\u05b8\u0591",                       # Hebrew: shin dot, dagesh, vowel, accent
    "\u0e01\u0e34\u0e4a\u0e4c",                              # Thai: vowel and two tone marks
    "\u0f40\u0f74\u0f7e\u0f83",                              # Tibetan stack
    "\u0627\u064e\u0651\u0670",                              # Arabic: fatha, shadda, alef above
    "\u1820\u180b\u1821",                                    # Mongolian free variation selector
    "\u05d0\u05b7\u034f\u05b0",                              # combining grapheme joiner
])
def test_clean_title_keeps_scripts_emoji_and_icon_glyphs(keep):
    assert WinTasks.clean_title(keep) == keep


def test_clean_title_combining_marks():
    zalgo = "a" + "\u0301" * 20 + "b"
    assert WinTasks.clean_title(zalgo) == "a" + "\u0301" * WinTasks.MAX_MARKS + "b"
    assert WinTasks.clean_title("\u0301\u0301x") == "x"            # none at the start
    assert WinTasks.clean_title("x \u0301y") == "x y"              # none after a space


def test_clean_title_length_cap():
    assert len(WinTasks.clean_title("x" * 5000)) == 200
    assert WinTasks.clean_title(" " * 100000 + "late") == ""        # input sliced before the loop
    assert WinTasks.clean_title("abcdef", limit=3) == "abc"


@pytest.mark.parametrize("s", [
    "<b>bold</b>",
    "<img src=/dev/zero>",
    "<a href='file:///etc/passwd'>x</a> &amp; &lt;",
    "plain title",
])
def test_plain_tooltip_never_rich_text(app, s):
    tip = WinTasks.plain_tooltip(s)
    doc = QtGui.QTextDocument()
    doc.setHtml(tip)
    assert doc.toPlainText() == s                       # shown literally
    out = doc.toHtml()
    assert "<img" not in out and "<a " not in out and "<b>" not in out
    assert WinTasks.plain_tooltip("") == ""


def test_elide_px_bounds_wide_glyphs(app):
    f = QtGui.QFont()
    s = WinTasks.elide_px("\uff37" * 300, 120, f)        # fullwidth letters
    assert QtGui.QFontMetrics(f).horizontalAdvance(s) <= 120
    assert 0 < len(s) < 300


# ------------------------------------------------------------------ icons
def _entry(w, h, argb):
    return [w, h] + [argb] * (w * h)


def _read(x, data, want=16):
    w = x.add(5, props={"_NET_WM_ICON": data})
    return WinTasks.read_icon(w, WinTasks._atom("_NET_WM_ICON"), want), w


def test_read_icon_picks_closest_not_smaller(app, x):
    data = _entry(16, 16, 0xff112233) + _entry(32, 32, 0xff445566) + _entry(48, 48, 0xff778899)
    img, _ = _read(x, data, want=20)
    assert (img.width(), img.height()) == (32, 32)
    assert img.pixel(3, 3) == 0xff445566
    img, _ = _read(x, data, want=16)
    assert img.width() == 16 and img.pixel(0, 0) == 0xff112233
    img, _ = _read(x, data, want=64)                    # none big enough: the largest
    assert img.width() == 48


def test_read_icon_skips_huge_entries_without_reading_them(app, x):
    data = _entry(2048, 2048, 0xffffffff) + _entry(24, 24, 0xff000080)
    img, w = _read(x, data, want=32)
    assert img.width() == 24
    # headers (2 words) plus one 24x24 read: the 2048x2048 pixels are never fetched
    assert max(length for _, _, length in w.reads) == 24 * 24


def test_read_icon_only_huge(app, x):
    img, w = _read(x, _entry(1024, 1024, 0xffffffff))
    assert img is None
    assert all(length == 2 for _, _, length in w.reads)


@pytest.mark.parametrize("data", [
    [16, 16] + [0] * 10,        # truncated: says 256 pixels, has 10
    [0, 16],                    # zero width
    [16, 0] + [0] * 16,
    [16],                       # half a header
    [],
])
def test_read_icon_bad_data(app, x, data):
    img, _ = _read(x, data)
    assert img is None


def test_read_icon_bounded_entry_count(app, x):
    data = []
    for _ in range(1000):
        data += _entry(1, 1, 0xff000000)
    img, w = _read(x, data, want=16)
    assert img is not None and img.width() == 1
    assert len(w.reads) <= WinTasks.ICON_MAX_ENTRIES + 1


def test_read_icon_missing_or_gone(app, x):
    w = x.add(6)
    assert WinTasks.read_icon(w, WinTasks._atom("_NET_WM_ICON")) is None
    w.gone = True
    assert WinTasks.read_icon(w, WinTasks._atom("_NET_WM_ICON")) is None


def test_win_icon_read_once(app, x, monkeypatch):
    calls = []
    monkeypatch.setattr(WinTasks, "icon_of", lambda wid, want=16: calls.append(wid))
    w = WinTasks.Win()
    w.wid, w._icon = 7, None
    assert w.icon() is None and w.icon() is None
    assert calls == [7]


# ------------------------------------------------------------------ snapshot
def _setup_windows(x):
    x.add(0x10, wm_class=("xterm", "XTerm"), props={
        "_NET_WM_NAME": "shell\u202e".encode(), "_NET_WM_DESKTOP": [0],
        "_NET_WM_STATE": []})
    x.add(0x11, wm_class=("dock", "Dock"), props={
        "_NET_WM_WINDOW_TYPE": ["_NET_WM_WINDOW_TYPE_DOCK"], "_NET_WM_DESKTOP": [0]})
    x.add(0x12, wm_class=("desk", "Desk"), props={
        "_NET_WM_WINDOW_TYPE": ["_NET_WM_WINDOW_TYPE_DESKTOP"], "_NET_WM_DESKTOP": [0]})
    x.add(0x13, wm_class=("tool", "Tool"), props={
        "_NET_WM_STATE": ["_NET_WM_STATE_SKIP_TASKBAR"], "_NET_WM_DESKTOP": [0]})
    x.add(0x14, wm_class=("cdepanel.py", "cdepanel"), props={"_NET_WM_DESKTOP": [STICKY]})
    x.add(0x15, wm_class=("python3", "Python3"), props={
        "_NET_WM_PID": [os.getpid()], "WM_CLIENT_MACHINE": b"testhost", "_NET_WM_DESKTOP": [0]})
    x.add(0x16, wm_class=("gimp", "Gimp"), props={
        "WM_NAME": b"Dialog", "_NET_WM_DESKTOP": [2],
        "_NET_WM_STATE": ["_NET_WM_STATE_HIDDEN", "_NET_WM_STATE_MAXIMIZED_VERT",
                          "_NET_WM_STATE_MAXIMIZED_HORZ"]})
    x.add(0x17, wm_class=("gone", "Gone"), gone=True)
    x.add(0x18, wm_class=None, props={"_NET_WM_DESKTOP": [STICKY],
                                      "_NET_WM_STATE": ["_NET_WM_STATE_MAXIMIZED_VERT"]})
    x.add(0x19, wm_class=("other", "Other"), props={"_NET_WM_PID": [os.getpid() + 1]})
    # same PID as the panel, but another machine's client: listed
    x.add(0x1a, wm_class=("remote", "Remote"), props={
        "_NET_WM_PID": [os.getpid()], "WM_CLIENT_MACHINE": b"elsewhere", "_NET_WM_DESKTOP": [1]})
    # a class merely containing the panel's name is not the panel
    x.add(0x1b, wm_class=("mycdepanel-notes", "Notes"), props={"_NET_WM_DESKTOP": [1]})
    x.set_clients()


STICKY = WinTasks.STICKY


def test_snapshot_filters_and_fields(x):
    _setup_windows(x)
    wins = WinTasks.snapshot()
    assert [w.wid for w in wins] == [0x10, 0x16, 0x18, 0x19, 0x1a, 0x1b]
    a, b, c, d = wins[:4]
    assert (a.inst, a.cls, a.desk, a.hidden, a.maximized) == ("xterm", "XTerm", 0, False, False)
    assert a.label() == "shell"
    assert (b.title, b.desk, b.hidden, b.maximized) == ("Dialog", 2, True, True)
    assert (c.inst, c.cls, c.desk, c.maximized, c.title) == (None, None, STICKY, False, "")
    assert d.desk is None
    assert all(w._icon is None for w in wins)           # icons are read lazily


def test_snapshot_empty(x):
    assert WinTasks.snapshot() == []


def test_snapshot_skips_only_the_bad_window(x):
    """One window with odd or vanishing properties must not hide the others."""
    P = _fake_x11.Prop
    x.add(0x20, wm_class=("a", "A"), props={"_NET_WM_DESKTOP": [0], "WM_NAME": b"ok"})
    # atom lists stored as 8-bit data or as CARDINALs: ignored, the window stays
    x.add(0x21, wm_class=("b", "B"), props={"_NET_WM_DESKTOP": [0],
                                            "_NET_WM_WINDOW_TYPE": P("ATOM", 8, bytes([1, 44, 200])),
                                            "_NET_WM_STATE": P("CARDINAL", 32, [x.intern_atom(
                                                "_NET_WM_STATE_HIDDEN")])})
    x.add(0x22, wm_class=("c", "C"), props={"_NET_WM_DESKTOP": P("CARDINAL", 8, b"\x01")})
    x.add(0x23, wm_class=("d", "D"), props={"_NET_WM_DESKTOP": [0], "_NET_WM_NAME": AttributeError("x")})
    x.add(0x24, wm_class=("e", "E"), props={"_NET_WM_DESKTOP": [0]}, vanish_after=2)  # gone mid-read
    x.add(0x25, wm_class=("f", "F"), props={"_NET_WM_DESKTOP": TypeError("changed type")})
    x.add(0x26, wm_class=("g", "G"), props={"_NET_WM_DESKTOP": [1], "_NET_WM_NAME": "\u00e9t\u00e9".encode()})
    x.set_clients()
    wins = {w.wid: w for w in WinTasks.snapshot()}
    # the one that vanished after its first reads comes out without a workspace, which
    # the window lists leave out; it does not cost the others their place
    assert wins.pop(0x24).desk is None
    assert sorted(wins) == [0x20, 0x21, 0x22, 0x23, 0x25, 0x26]
    assert wins[0x21].hidden is False                   # a CARDINAL is not an atom list
    assert wins[0x22].desk is None and wins[0x25].desk is None
    assert wins[0x23].title == ""
    assert wins[0x20].title == "ok" and wins[0x26].title == "\u00e9t\u00e9"


def test_titles_read_bounded(x):
    w = x.add(0x30, wm_class=("a", "A"), props={"_NET_WM_NAME": b"t" * 100000})
    x.set_clients()
    (win,) = WinTasks.snapshot()
    assert len(win.title) == WinTasks.TITLE_MAX_BYTES
    assert ("_NET_WM_NAME", 0, WinTasks.TITLE_MAX_BYTES // 4) in w.reads


def test_wm_name_latin1(x):
    x.add(0x31, wm_class=("a", "A"), props={"WM_NAME": "caf\u00e9".encode("latin-1")})
    x.set_clients()
    assert WinTasks.snapshot()[0].title == "caf\u00e9"


def test_usable(x, monkeypatch):
    monkeypatch.setattr(WinTasks, "_usable", None)
    monkeypatch.setattr(QtGui.QGuiApplication, "platformName", staticmethod(lambda: "xcb"))
    assert WinTasks.usable() is True
    monkeypatch.setattr(WinTasks, "_usable", None)
    del x.root.props["_NET_SUPPORTING_WM_CHECK"]
    assert WinTasks.usable() is False                   # no window manager (yet)
    x.root.props["_NET_SUPPORTING_WM_CHECK"] = [2]
    assert WinTasks.usable() is False                   # looked for again only after 30 s
    monkeypatch.setattr(WinTasks, "_usable_at", 0.0)
    assert WinTasks.usable() is True
    monkeypatch.setattr(WinTasks, "_usable", None)
    monkeypatch.setattr(QtGui.QGuiApplication, "platformName", staticmethod(lambda: "wayland"))
    assert WinTasks.usable() is False
    assert WinTasks._usable == "no-x11"


def test_guarded_swallows_and_reports(capsys):
    @WinTasks.guarded
    def boom():
        raise ValueError("x")
    assert boom() is None
    assert "boom" in capsys.readouterr().out


def test_focused_window(x):
    x.root.props["_NET_CURRENT_DESKTOP"] = [0]
    x.add(0x10, wm_class=("xterm", "XTerm"), props={"_NET_WM_DESKTOP": [0]})
    x.add(0x11, wm_class=("xterm", "XTerm"), props={"_NET_WM_DESKTOP": [0]})
    x.add(0x12, wm_class=("xterm", "XTerm"), props={"_NET_WM_DESKTOP": [0],
                                                     "_NET_WM_STATE": ["_NET_WM_STATE_HIDDEN"]})
    x.add(0x13, wm_class=("xterm", "XTerm"), props={"_NET_WM_DESKTOP": [1]})
    x.add(0x14, wm_class=("cdepanel.py", "cdepanel"), props={"_NET_WM_DESKTOP": [STICKY]})
    x.set_clients(stacking=[0x11, 0x10, 0x12, 0x13, 0x14])
    x.root.props["_NET_ACTIVE_WINDOW"] = [0x11]
    assert WinTasks.focused_window() == 0x11            # a window has the focus: that one
    x.root.props["_NET_ACTIVE_WINDOW"] = [0x14]
    assert WinTasks.focused_window() == 0x10            # the panel: the topmost shown window here
    x.root.props["_NET_ACTIVE_WINDOW"] = [0]
    assert WinTasks.focused_window() == 0


# ------------------------------------------------------------------ EWMH requests
def test_activate_switches_workspace_first(x):
    x.root.props["_NET_CURRENT_DESKTOP"] = [0]
    x.root.props["_NET_ACTIVE_WINDOW"] = [0x10]
    x.add(0x20, props={"_NET_WM_DESKTOP": [2]})
    assert WinTasks.activate(0x20) is True
    # both go to the root window, with the masks a window manager listens on
    assert x.sent == [("_NET_CURRENT_DESKTOP", 1, [2, 4242, 0, 0, 0], 1, ROOT_MASK),
                      ("_NET_ACTIVE_WINDOW", 0x20, [2, 4242, 0x10, 0, 0], 1, ROOT_MASK)]


def test_activate_same_or_sticky_workspace(x):
    x.root.props["_NET_CURRENT_DESKTOP"] = [1]
    x.add(0x21, props={"_NET_WM_DESKTOP": [1]})
    x.add(0x22, props={"_NET_WM_DESKTOP": [STICKY]})
    WinTasks.activate(0x21)
    WinTasks.activate(0x22)
    assert [s[0] for s in x.sent] == ["_NET_ACTIVE_WINDOW", "_NET_ACTIVE_WINDOW"]


def test_activate_gone_window_sends_nothing(x):
    assert WinTasks.activate(0x99) is False
    x.add(0x9a, props={"_NET_WM_DESKTOP": []})          # empty: no crash, nothing sent
    assert WinTasks.activate(0x9a) is False
    assert x.sent == []


def test_minimize_maximize_close(x):
    x.add(0x30)
    WinTasks.minimize(0x30)
    WinTasks.toggle_maximize(0x30, True)
    WinTasks.toggle_maximize(0x30, False)
    WinTasks.close(0x30)
    v, h = x.intern_atom("_NET_WM_STATE_MAXIMIZED_VERT"), x.intern_atom("_NET_WM_STATE_MAXIMIZED_HORZ")
    assert x.sent == [("WM_CHANGE_STATE", 0x30, [3, 0, 0, 0, 0], 1, ROOT_MASK),
                      ("_NET_WM_STATE", 0x30, [1, v, h, 2, 0], 1, ROOT_MASK),
                      ("_NET_WM_STATE", 0x30, [0, v, h, 2, 0], 1, ROOT_MASK),
                      ("_NET_CLOSE_WINDOW", 0x30, [4242, 2, 0, 0, 0], 1, ROOT_MASK)]


# ------------------------------------------------------------------ window menu
def _win(wid, hidden=False, maximized=False):
    w = WinTasks.Win()
    w.wid, w.hidden, w.maximized = wid, hidden, maximized
    return w


@pytest.mark.parametrize("hidden, maximized, pick, expect", [
    (False, False, "Minimize", [("WM_CHANGE_STATE", 0x40, [3, 0, 0, 0, 0])]),
    (False, False, "Maximize", [("_NET_WM_STATE", 0x40, None)]),
    (False, True, "Unmaximize", [("_NET_WM_STATE", 0x40, None)]),
    (False, False, "Close", [("_NET_CLOSE_WINDOW", 0x40, [4242, 2, 0, 0, 0])]),
    (True, False, "Restore", [("_NET_ACTIVE_WINDOW", 0x40, None)]),
    (False, False, None, []),
])
def test_window_menu(app, x, monkeypatch, hidden, maximized, pick, expect):
    x.add(0x40, props={"_NET_WM_DESKTOP": [0]})
    x.root.props["_NET_CURRENT_DESKTOP"] = [0]
    seen = []

    def fake_exec(menu, pos):
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        seen.append(texts)
        return next((a for a in menu.actions() if a.text() == pick), None)
    monkeypatch.setattr(QtWidgets.QMenu, "exec_", fake_exec)
    import Globals
    panel = QtWidgets.QWidget()
    panel.setStyleSheet("QMenu { background: #123456; }")
    monkeypatch.setattr(Globals, "cdepanel", panel, raising=False)
    sheets = []
    real_exec = fake_exec

    def exec_and_look(menu, pos):
        sheets.append(menu.styleSheet())
        return real_exec(menu, pos)
    monkeypatch.setattr(QtWidgets.QMenu, "exec_", exec_and_look)
    parent = QtWidgets.QWidget()
    chosen = WinTasks.window_menu(parent, _win(0x40, hidden, maximized), QtCore.QPoint(0, 0))
    assert sheets == ["QMenu { background: #123456; }"]                # the panel's menu style
    app.processEvents()                     # Restore activates from a zero timer
    assert chosen == (pick is not None)
    assert seen[0] == ["Restore" if hidden else "Minimize",
                       "Unmaximize" if maximized else "Maximize", "Close"]
    assert [(n, w) for n, w, _, _, _ in x.sent] == [(n, w) for n, w, _ in expect]
    assert all(dest == 1 and mask == ROOT_MASK for _, _, _, dest, mask in x.sent)
    for (_, _, got, _, _), (_, _, want) in zip(x.sent, expect):
        if want is not None:
            assert got == want
    if pick in ("Maximize", "Unmaximize"):
        assert x.sent[0][2][0] == (1 if pick == "Maximize" else 0)
