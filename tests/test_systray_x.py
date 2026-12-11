#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""The system tray against a real X server: docking, the save-set, the XEmbed
handshake, removal on destroy, moving between containers (the fold), release, the
panel's Quit, a crash, and losing the selection to another tray.

Each test starts a private Xvfb (skipped when Xvfb is not installed) and a tray
process (systray_x_helper.py) on it; the test itself plays the tray icon's program
and a second tray with python-xlib. Nothing here uses the session's own display:
the X server is always named explicitly.
"""
import json
import os
import queue
import select
import shutil
import signal
import subprocess
import sys
import threading
import time

import pytest

pytest.importorskip("Xlib")
pytest.importorskip("PyQt5.QtX11Extras")
XVFB = shutil.which("Xvfb")
if XVFB is None:  # pragma: no cover - depends on the host
    pytest.skip("Xvfb is not installed", allow_module_level=True)

from Xlib import X, display, error as xerror  # noqa: E402
from Xlib.protocol import event as xevent  # noqa: E402

HELPER = os.path.join(os.path.dirname(__file__), "systray_x_helper.py")


@pytest.fixture(scope="module")
def xserver(tmp_path_factory):
    """A private Xvfb; yields its display name (":N")."""
    r, w = os.pipe()
    proc = subprocess.Popen([XVFB, "-displayfd", str(w), "-nolisten", "tcp", "-noreset",
                             "-screen", "0", "640x480x24"],
                            pass_fds=(w,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(w)
    num = b""
    deadline = time.monotonic() + 10
    while not num.endswith(b"\n") and time.monotonic() < deadline:
        if select.select([r], [], [], 0.2)[0]:
            chunk = os.read(r, 16)
            if not chunk:
                break
            num += chunk
    os.close(r)
    if not num.strip():
        proc.kill()
        pytest.skip("Xvfb did not start")
    home = tmp_path_factory.mktemp("xhome")
    try:
        yield ":" + num.decode().strip(), home
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


class Tray:
    """The tray process (systray_x_helper.py) on the private X server."""
    def __init__(self, name, home, **extra_env):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DBUS_", "XDG_", "QT_", "SYSTRAY_TEST_"))}
        env.update(DISPLAY=name, QT_QPA_PLATFORM="xcb", HOME=str(home), XDG_RUNTIME_DIR=str(home),
                   XAUTHORITY=str(home / "no-xauthority"), PYTHONUNBUFFERED="1", **extra_env)
        os.chmod(home, 0o700)
        self.errpath = home / ("stderr-%d.txt" % time.monotonic_ns())
        self.err = open(self.errpath, "w")
        self.p = subprocess.Popen([sys.executable, HELPER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.err, env=env, text=True)
        self.lines = queue.Queue()
        self.log = []                   # the tray's own log lines
        threading.Thread(target=self._reader, daemon=True).start()
        try:
            self.info = self.read(timeout=20)
        except AssertionError as exc:   # pragma: no cover - depends on the host
            self.close()
            pytest.skip("the tray process cannot start on Xvfb here: %s" % exc)

    def stderr(self):
        self.err.flush()
        return self.errpath.read_text()

    def _reader(self):
        for line in self.p.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def read(self, timeout=10):
        """The next JSON answer (the tray's own log lines are skipped)."""
        while True:
            try:
                line = self.lines.get(timeout=timeout)
            except queue.Empty:
                raise AssertionError("the tray process did not answer")
            if line is None:
                raise AssertionError("the tray process ended")
            if line.startswith("{"):
                return json.loads(line)
            self.log.append(line)

    def ask(self, cmd):
        self.p.stdin.write(cmd + "\n")
        self.p.stdin.flush()
        return self.read()

    def send(self, cmd):
        self.p.stdin.write(cmd + "\n")
        self.p.stdin.flush()

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait(5)
        self.err.close()


@pytest.fixture
def x(xserver):
    """(our X connection, a function starting a tray process); everything ends with
    the test."""
    name, home = xserver
    d = display.Display(name)
    d.screen().root.change_attributes(event_mask=X.StructureNotifyMask)   # to see MANAGER
    d.sync()
    trays = []

    def start(need_xfixes=True, **extra_env):
        t = Tray(name, home, **extra_env)
        trays.append(t)
        if need_xfixes and t.info["ready"] and not t.info["unmap_on_death"]:   # pragma: no cover
            pytest.skip("no XFIXES on this X server")
        return t
    try:
        yield d, start
    finally:
        for t in trays:
            t.close()
        d.close()


def atom(d, n):
    return d.intern_atom(n)


def wait_event(d, pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while d.pending_events():
            ev = d.next_event()
            if pred(ev):
                return ev
        time.sleep(0.02)
    return None


def wait_until(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def make_icon(d, xembed=True):
    s = d.screen()
    w = s.root.create_window(0, 0, 22, 22, 0, s.root_depth, background_pixel=0xFF0000,
                             event_mask=X.StructureNotifyMask)
    if xembed:
        w.change_property(atom(d, "_XEMBED_INFO"), atom(d, "_XEMBED_INFO"), 32, [0, 1])
    d.flush()
    return w


def request_dock(d, w):
    owner = d.get_selection_owner(atom(d, "_NET_SYSTEM_TRAY_S0"))
    owner.send_event(xevent.ClientMessage(window=owner, client_type=atom(d, "_NET_SYSTEM_TRAY_OPCODE"),
                                          data=(32, [X.CurrentTime, 0, w.id, 0, 0])), event_mask=X.NoEventMask)
    d.flush()


def parent(w):
    return w.query_tree().parent.id


def mapped(w):
    return w.get_attributes().map_state != X.IsUnmapped


def alive(d, wid):
    try:
        d.create_resource_object("window", wid).get_geometry()
        return True
    except xerror.XError:
        return False


def start_and_dock(d, start, n=1):
    tray = start()
    assert tray.info["ready"]
    icons = [make_icon(d) for _ in range(n)]
    for w in icons:
        request_dock(d, w)
    assert wait_until(lambda: all(parent(w) != d.screen().root.id for w in icons))
    return tray, icons


# ---------------------------------------------------------------- tests
def test_manager_announcement_and_xembed_handshake(x):
    d, start = x
    root = d.screen().root
    tray = start()
    info = tray.info
    assert info["ready"] and info["unmap_on_death"]
    sel = atom(d, "_NET_SYSTEM_TRAY_S0")
    ev = wait_event(d, lambda e: e.type == X.ClientMessage and e.client_type == atom(d, "MANAGER"))
    assert ev is not None
    t, a_sel, owner = ev.data[1][:3]
    assert a_sel == sel and owner == info["owner"]
    assert t != X.CurrentTime                                       # a real server timestamp
    assert d.get_selection_owner(sel).id == info["owner"]
    ow = d.create_resource_object("window", owner)
    assert ow.get_full_property(atom(d, "_NET_SYSTEM_TRAY_VISUAL"), X.AnyPropertyType) is not None

    icon = make_icon(d)
    request_dock(d, icon)
    note = wait_event(d, lambda e: e.type == X.ClientMessage and e.window.id == icon.id
                      and e.client_type == atom(d, "_XEMBED"))
    assert note is not None and note.data[1][1] == 0                # XEMBED_EMBEDDED_NOTIFY
    cell = note.data[1][3]
    assert parent(icon) == cell != root.id
    assert d.create_resource_object("window", cell).query_tree().parent.id == info["a"]
    assert wait_until(lambda: mapped(icon))
    assert icon.get_geometry().width == 22
    assert tray.ask("count")["count"] == 1


def test_a_crash_leaves_the_icons_unmapped_on_the_root_window(x):
    """However the panel ends, the server keeps its icons (save-set) and puts them on
    the root window unmapped, not as stray windows."""
    d, start = x
    tray, (icon,) = start_and_dock(d, start)
    tray.send("crash")
    tray.p.wait(5)
    root = d.screen().root.id
    assert wait_until(lambda: alive(d, icon.id) and parent(icon) == root)
    assert not mapped(icon)
    assert d.get_selection_owner(atom(d, "_NET_SYSTEM_TRAY_S0")) == X.NONE


def test_quit_like_the_panel_and_the_next_tray_takes_the_icons(x):
    d, start = x
    tray, (icon,) = start_and_dock(d, start)
    tray.send("quit")                   # process_launch.exitProgram(): SIGINT, no cleanup code runs
    assert tray.p.wait(5) == -signal.SIGINT
    root = d.screen().root.id
    assert wait_until(lambda: alive(d, icon.id) and parent(icon) == root)
    assert not mapped(icon)
    tray2 = start()                     # the next tray: the icon's program docks again
    request_dock(d, icon)
    assert wait_until(lambda: parent(icon) != root)
    assert tray2.ask("count")["count"] == 1


def test_destroyed_icons_are_removed_and_the_fold_moves_the_rest(x):
    d, start = x
    tray, (one, two) = start_and_dock(d, start, 2)
    two.destroy()
    d.flush()
    assert wait_until(lambda: tray.ask("count")["count"] == 1)
    cell_box = lambda w: d.create_resource_object("window", parent(w)).query_tree().parent.id
    assert cell_box(one) == tray.info["a"]
    tray.ask("move b")                  # the fold: into the strip
    assert cell_box(one) == tray.info["b"]
    tray.ask("move a")                  # the unfold: back into the panel
    assert cell_box(one) == tray.info["a"]
    assert wait_until(lambda: mapped(one))


def test_release_hands_the_icons_back(x):
    d, start = x
    tray, (icon,) = start_and_dock(d, start)
    owner = tray.info["owner"]
    assert tray.ask("release")["released"]
    assert parent(icon) == d.screen().root.id and not mapped(icon)
    assert not alive(d, owner)
    assert d.get_selection_owner(atom(d, "_NET_SYSTEM_TRAY_S0")) == X.NONE


def test_losing_the_selection_hands_the_icons_back(x):
    d, start = x
    tray, (icon,) = start_and_dock(d, start)
    owner = tray.info["owner"]
    me = d.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask)
    me.change_property(atom(d, "_TEST_TIME"), atom(d, "STRING"), 8, b"", mode=X.PropModeAppend)
    d.flush()
    t = wait_event(d, lambda e: e.type == X.PropertyNotify and e.window.id == me.id).time
    me.set_selection_owner(atom(d, "_NET_SYSTEM_TRAY_S0"), t)
    d.flush()
    assert wait_until(lambda: parent(icon) == d.screen().root.id and not alive(d, owner))
    assert not mapped(icon)
    assert tray.ask("count")["count"] == 0


def test_other_programs_windows_are_not_swallowed(x):
    d, start = x
    tray = start()
    root = d.screen().root
    app = make_icon(d, xembed=False)    # an ordinary, shown, managed window
    app.change_property(atom(d, "WM_STATE"), atom(d, "WM_STATE"), 32, [1, 0])
    app.map()
    d.flush()
    request_dock(d, app)
    request_dock(d, root)
    request_dock(d, types_id(d, tray.info["owner"]))
    assert tray.ask("count")["count"] == 0
    assert parent(app) == root.id and mapped(app)


def types_id(d, wid):
    return d.create_resource_object("window", wid)


def test_announces_again_when_the_tray_it_replaced_goes(x):
    """GTK keeps its icons with a tray whose window still exists and docks again only
    on a MANAGER that comes after that window is gone."""
    d, start = x
    sel, manager = atom(d, "_NET_SYSTEM_TRAY_S0"), atom(d, "MANAGER")
    old = d.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask)
    old.change_property(atom(d, "_TEST_TIME"), atom(d, "STRING"), 8, b"", mode=X.PropModeAppend)
    d.flush()
    t = wait_event(d, lambda e: e.type == X.PropertyNotify and e.window.id == old.id).time
    old.set_selection_owner(sel, t)
    d.sync()
    tray = start()
    is_manager = lambda e: e.type == X.ClientMessage and e.client_type == manager
    first = wait_event(d, is_manager)
    assert first is not None and first.data[1][2] == tray.info["owner"]
    assert wait_event(d, is_manager, timeout=0.5) is None       # once, while the old tray is there
    old.destroy()
    d.flush()
    again = wait_event(d, is_manager)
    assert again is not None and again.data[1][2] == tray.info["owner"]


def test_without_qtx11extras_the_tray_does_not_start(x):
    """Without Qt's own connection the icons could not outlive the panel (every Quit
    would destroy them), so the tray refuses to start rather than take icons."""
    d, start = x
    tray = start(need_xfixes=False, SYSTRAY_TEST_NO_X11EXTRAS="1")
    assert not tray.info["ready"]
    assert d.get_selection_owner(atom(d, "_NET_SYSTEM_TRAY_S0")) == X.NONE
    assert "needs PyQt5.QtX11Extras" in "".join(tray.log)


def test_icons_that_come_and_go_fast_leave_no_noise(x):
    """Icons destroyed right after docking: the tray ends up empty, still answers, and
    prints no X errors (they are expected with other programs' windows)."""
    d, start = x
    tray = start()
    icons = [make_icon(d) for _ in range(50)]   # all at once: python-xlib reuses a freed window id
    for w in icons:
        request_dock(d, w)
        w.destroy()
        d.flush()
    assert wait_until(lambda: tray.ask("count")["count"] == 0, timeout=10)
    survivor = make_icon(d)
    request_dock(d, survivor)
    assert wait_until(lambda: parent(survivor) != d.screen().root.id)
    err = tray.stderr()
    assert "error" not in err.lower(), err
