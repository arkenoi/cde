#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""The system tray (SysTray.py) and its bump in the folded strip (PanelStrip.py).

Runs offscreen (QT_QPA_PLATFORM=offscreen), without an X server: the tray's layout and
bookkeeping run on a SysTray without an X connection (FakeTray) and stand-in X
windows. Docking real icons, the Composite capture and clicks are checked by hand in
an X session.
"""
import ast
import os
import sys
import time
import types

import pytest

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "scripts"))

pytest.importorskip("PyQt5")
pytest.importorskip("Xlib")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402
from Xlib import X, error as xerror  # noqa: E402

try:
    import Globals  # noqa: E402
    import PanelStrip  # noqa: E402
    import SysTray  # noqa: E402
except ImportError as exc:  # pragma: no cover - depends on the host
    pytest.skip(f"app Qt deps not importable here: {exc}", allow_module_level=True)

BG, TS, BS = "#aeb2c3", "#e3e5ec", "#4d505f"
S = PanelStrip.PanelStrip.STRIP
PAD = PanelStrip.PanelStrip.PAD


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def palette(monkeypatch):
    monkeypatch.setattr(Globals, "colorshash",
                        {"bg_color_5": BG, "ts_color_5": TS, "bs_color_5": BS}, raising=False)


class Gone(xerror.XError):
    """What python-xlib raises for a window that no longer exists."""
    def __init__(self):
        Exception.__init__(self, "BadWindow")


class FakeTray(SysTray.SysTray):
    """A SysTray without an X connection: layout, mapping and bookkeeping only. Its
    icons' cells are plain widgets in the container."""
    def __init__(self, container, isz=22):
        QtCore.QObject.__init__(self)
        self.area = self.container = container
        self.isz, self.cell = isz, isz + SysTray.CELL_PAD
        self.icons, self.retries, self.pending = {}, {}, set()
        self.active, self.released = True, False
        self.scheduled, self.evacuated, self.stopped = [], [], []
        self.captureTimer = QtCore.QTimer(self)
        self.changeTimer = QtCore.QTimer(self)
        self.changeTimer.setSingleShot(True)
        self.mapPending = set()
        self.mapTimer = QtCore.QTimer(self)
        self.mapTimer.setSingleShot(True)
        self.d = types.SimpleNamespace(flush=lambda: None, sync=lambda: None)
        self.damage_ev, self.sel, self.opcode, self.xembed_info, self.wm_state = None, 501, 502, 503, 504
        self.owner = None
        self.root = types.SimpleNamespace(id=1)
        self.xerrors, self._bgpx = {}, None

    def add(self, wid, mapped=True, xwin=None):
        cell = QtWidgets.QWidget(self.container)
        cell.resize(self.cell, self.cell)
        ic = SysTray.TrayIcon(wid, xwin, cell)
        ic.mapped, ic.w, ic.h = mapped, self.isz, self.isz
        self.icons[wid] = ic
        return ic

    def schedule(self, ic):
        self.scheduled.append(ic.wid)

    def stop_capture(self, ic):
        self.stopped.append(ic.wid)

    def evacuate(self, ic, cell):
        self.evacuated.append(ic.wid)


class FakeWin:
    """A stand-in X window: properties, map state and the requests made to it."""
    def __init__(self, props=None, w=22, h=22, depth=32):
        self.props = props or {}
        self.calls = []
        self.geom = types.SimpleNamespace(width=w, height=h, depth=depth)

    def get_property(self, atom, typ, offset, length):
        self.calls.append(("get_property", atom, offset, length))
        p = self.props.get(atom)
        if p is None:
            return None
        fmt, value = p
        return types.SimpleNamespace(format=fmt, value=value[offset:offset + length])

    def map(self):
        self.calls.append(("map",))

    def unmap(self):
        self.calls.append(("unmap",))

    def get_geometry(self):
        return self.geom

    def configure(self, **kw):
        self.calls.append(("configure", kw))

    def clear_area(self, *a, **kw):
        self.calls.append(("clear_area",))

    def get_image(self, x, y, w, h, fmt, planes):
        self.calls.append(("get_image", w, h))
        return types.SimpleNamespace(depth=self.geom.depth, data=bytes([10, 20, 30, 255]) * (w * h))


# ---------------------------------------------------------------- sizes and matrix
def test_icon_size_follows_the_panel_scale_within_bounds():
    assert SysTray.icon_size(1.0) == 22               # the default 85 px panel
    sizes = [SysTray.icon_size(s / 10.0) for s in range(1, 60)]
    assert sizes == sorted(sizes)                     # grows with the panel
    assert min(sizes) == SysTray.ICON_MIN == 16
    assert max(sizes) == SysTray.ICON_MAX == 48
    assert all(s % 2 == 0 for s in sizes)
    # a whole cell is never bigger than what the tray captures at most
    assert (SysTray.ICON_MAX + SysTray.CELL_PAD) ** 2 <= SysTray.MAX_ICON_PIXELS


@pytest.mark.parametrize("scale", [0, -1, None, "x", float("nan")])
def test_icon_size_falls_back_on_a_broken_scale(scale):
    assert SysTray.icon_size(scale) == 22


@pytest.mark.parametrize("n,rows,maxcols,pos,left", [
    (0, 2, None, [], 0),
    (1, 2, None, [(0, 0)], 0),
    (5, 2, None, [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0)], 0),     # column by column
    (5, 3, 1, [(0, 0), (0, 1), (0, 2)], 2),                         # no room: the rest is left over
    (4, 1, 2, [(0, 0), (1, 0)], 2),                                 # one row (the strip's bump)
    (3, 0, None, [(0, 0), (1, 0), (2, 0)], 0),                      # never less than one row
])
def test_matrix(n, rows, maxcols, pos, left):
    assert SysTray.matrix(n, rows, maxcols) == (pos, left)


@pytest.mark.parametrize("scale", [0.7, 1.0, 1.2, 1.5, 2.0, 3.0])
def test_tray_column_fits_the_panel_at_every_scale(scale):
    """The tray column is as high as the pager spacer (16 + 61 sprite px): its rows of
    icon cells fit in it, and its width is whole columns plus the margins."""
    cell = SysTray.icon_size(scale) + SysTray.CELL_PAD
    height = int(77 * scale)
    area = types.SimpleNamespace(MARGIN=SysTray.TrayArea.MARGIN, height=lambda: height,
                                 cellSize=lambda: cell, G=types.SimpleNamespace(scalefactor=scale))
    rows = SysTray.TrayArea.rows(area)
    assert rows >= 1
    assert rows * cell + 2 * area.MARGIN <= height
    assert (rows + 1) * cell + 2 * area.MARGIN > height     # no room left for another row
    for cols in (0, 1, 3):
        w = SysTray.TrayArea.wantW0(area, cols) * scale
        assert abs(w - (max(1, cols) * cell + 2 * area.MARGIN)) < 1e-6


# ---------------------------------------------------------------- layout in the panel
@pytest.mark.parametrize("isz", [16, 22, 32, 48])
@pytest.mark.parametrize("n,rows", [(1, 2), (4, 2), (5, 2), (7, 3)])
def test_layout_puts_icons_column_by_column(app, isz, n, rows):
    area = QtWidgets.QWidget()
    tray = FakeTray(area, isz)
    icons = [tray.add(0x400000 + i) for i in range(n)]
    cols = tray.layout(3, 5, rows)
    assert cols == (n + rows - 1) // rows
    for i, ic in enumerate(icons):
        c, r = divmod(i, rows)
        assert ic.cell.pos() == QtCore.QPoint(3 + c * tray.cell, 5 + r * tray.cell)
    cells = [ic.cell.geometry() for ic in icons]
    assert not any(a.intersects(b) for i, a in enumerate(cells) for b in cells[i + 1:])


def test_layout_hides_what_does_not_fit_and_brings_it_back(app):
    area = QtWidgets.QWidget()
    tray = FakeTray(area)
    icons = [tray.add(0x400000 + i) for i in range(5)]
    icons[3].damage = object()          # a captured (ARGB) icon
    assert tray.layout(0, 0, 2, maxcols=1) == 1
    assert [ic.overflow for ic in icons] == [False, False, True, True, True]
    assert all(ic.cell.isHidden() for ic in icons[2:])
    assert [ic.wid for ic in tray.visible()] == [0x400000, 0x400001]
    tray.scheduled.clear()
    assert tray.layout(0, 0, 2, maxcols=3) == 3
    assert not any(ic.overflow or ic.cell.isHidden() for ic in icons)
    assert tray.scheduled == [0x400003]  # captured again when it gets room


def test_unmapped_icons_take_no_place(app):
    area = QtWidgets.QWidget()
    tray = FakeTray(area)
    a, b, c = tray.add(1), tray.add(2, mapped=False), tray.add(3)
    tray.layout(0, 0, 1)
    assert a.cell.pos().x() == 0 and c.cell.pos().x() == tray.cell
    assert tray.mapped() == [a, c]


def test_offset_centres_an_icon_in_its_cell(app):
    tray = FakeTray(QtWidgets.QWidget(), 22)
    ic = tray.add(1)
    assert tray.offset(ic) == (2, 2)
    ic.w, ic.h = 16, 10
    assert tray.offset(ic) == (5, 8)
    ic.w, ic.h = 400, 400               # an icon bigger than its cell: never a negative offset
    assert tray.offset(ic) == (0, 0)


# ---------------------------------------------------------------- X properties and pictures
def test_xembed_info_read_is_bounded_and_decides_mapping(app):
    tray = FakeTray(QtWidgets.QWidget())
    tray.xembed_info = 77
    huge = FakeWin({77: (32, [0, 0] + [1] * 1000000)})
    assert SysTray.read_ints(huge, 77, 2) == [0, 0]
    assert huge.calls == [("get_property", 77, 0, 2)]      # asks for 2 values, never more
    assert SysTray.read_ints(FakeWin({77: (8, b"\x01\x01")}), 77, 2) == []
    assert SysTray.read_ints(FakeWin(), 77, 2) == []

    shown, hidden, bare, short = (FakeWin({77: (32, [0, 1])}), FakeWin({77: (32, [0, 0])}),
                                  FakeWin(), FakeWin({77: (32, [0])}))
    for xwin, want in ((shown, True), (hidden, False), (bare, True), (short, True)):
        ic = tray.add(id(xwin), xwin=xwin)
        tray.apply_mapped(ic)
        assert ic.mapped is want
        assert ic.cell.isHidden() is not want
        assert xwin.calls[-1] == (("map",) if want else ("unmap",))


def test_from_argb_unpremultiplies_and_bounds():
    # premultiplied BGRA: half-transparent red, transparent garbage, opaque white,
    # and an invalid pixel (colour above its alpha)
    data = bytes([0, 0, 128, 128, 10, 20, 30, 0, 255, 255, 255, 255, 200, 0, 0, 100])
    img = SysTray.from_argb(data, 2, 2)
    assert img.format() == QtGui.QImage.Format_ARGB32
    assert img.pixel(0, 0) == 0x80FF0000
    assert img.pixel(1, 0) == 0x00000000
    assert img.pixel(0, 1) == 0xFFFFFFFF
    assert img.pixel(1, 1) == 0x640000FF          # clamped, not wrapped around
    assert SysTray.from_argb(b"\0" * 4 * 65 * 64, 65, 64) is None    # bigger than any icon
    assert SysTray.from_argb(b"\0" * 4, 0, 1) is None
    assert SysTray.from_argb(b"\0" * 7, 1, 2) is None               # short data
    t = time.monotonic()
    assert SysTray.from_argb(bytes([1, 2, 3, 200]) * 64 * 64, 64, 64).size() == QtCore.QSize(64, 64)
    assert time.monotonic() - t < 1.0


def test_capture_reads_at_most_the_cell(app):
    tray = FakeTray(QtWidgets.QWidget(), 22)
    tray.d = types.SimpleNamespace(damage_subtract=lambda dmg: None, flush=lambda: None)
    big = FakeWin(w=5000, h=5000, depth=32)      # an icon that made itself huge
    ic = tray.add(1, xwin=big)
    ic.damage = object()
    tray.pending = {1}
    tray.capture_pending()
    assert ("get_image", tray.cell, tray.cell) in big.calls
    assert ic.img.size() == QtCore.QSize(tray.cell, tray.cell)
    plain = FakeWin(depth=24)                    # not drawn with alpha: nothing to paint
    ic2 = tray.add(2, xwin=plain)
    ic2.damage = object()
    tray.pending = {2}
    tray.capture_pending()
    assert ic2.img is None


def test_dock_of_a_vanished_window_is_dropped(app):
    tray = FakeTray(QtWidgets.QWidget())

    class GoneWin:
        id = 0x1234

        def change_attributes(self, **kw):
            pass                        # no reply: an error here is never raised

        def get_geometry(self):
            raise Gone()

    tray.d = types.SimpleNamespace(create_resource_object=lambda kind, wid: GoneWin())
    tray.dock(0x1234)
    assert tray.icons == {}


def test_release_hands_back_once(app):
    tray = FakeTray(QtWidgets.QWidget())
    tray.add(1), tray.add(2)
    destroyed = []
    tray.owner = types.SimpleNamespace(destroy=lambda: destroyed.append(1))
    tray.notifier = QtCore.QSocketNotifier(0, QtCore.QSocketNotifier.Read)
    tray.release()
    tray.release()
    assert tray.evacuated == [1, 2] and tray.stopped == [1, 2]
    assert destroyed == [1]
    assert tray.icons == {} and tray.released and not tray.active
    tray.dock(0x99)                    # no more docking after the release
    assert tray.icons == {}


def test_losing_the_selection_hands_back_and_drops_the_manager_window(app):
    """Another tray took over: the icons are handed back, the matrix empties, and the
    manager window goes (GTK icons move to a new tray only once it is gone)."""
    tray = FakeTray(QtWidgets.QWidget())
    tray.add(1), tray.add(2)
    destroyed = []
    tray.owner = types.SimpleNamespace(destroy=lambda: destroyed.append(1))
    tray.notifier = QtCore.QSocketNotifier(0, QtCore.QSocketNotifier.Read)
    tray.handle(types.SimpleNamespace(type=X.SelectionClear, atom=tray.sel))
    assert not tray.active
    assert tray.icons == {} and tray.evacuated == [1, 2]
    assert destroyed == [1] and tray.owner is None
    assert tray.changeTimer.isActive()          # the panel re-lays the emptied well
    dock = types.SimpleNamespace(type=X.ClientMessage, client_type=tray.opcode,
                                 data=(32, [0, SysTray.REQUEST_DOCK, 0x77, 0, 0]))
    tray.handle(dock)                           # no longer the tray: no docking
    assert tray.icons == {}
    tray.release()
    assert destroyed == [1]


# ---------------------------------------------------------------- the strip's bump
class FakePanel(QtWidgets.QWidget):
    def __init__(self, x, y, w, h):
        super().__init__()
        self.opts = types.SimpleNamespace(panelcolor=5, panelsticky=False)
        self.calls = []
        self.setGeometry(x, y, w, h)

    def restoreFromStrip(self, peek=False):
        self.calls.append(("restore", peek))

    def showPanelMenu(self, pos=None, above=False):
        self.calls.append(("menu", above))


def _strip_with_icons(x, y, w, isz, n):
    panel = FakePanel(x, y, w, 85)
    strip = PanelStrip.PanelStrip(panel)
    tray = FakeTray(strip, isz)
    icons = [tray.add(0x400000 + i) for i in range(n)]
    panel.trayArea = types.SimpleNamespace(tray=tray)
    strip.relayout()
    return panel, strip, tray, icons


@pytest.mark.parametrize("w,isz,n", [(1000, 22, 1), (1000, 22, 3), (1000, 22, 40),
                                     (400, 16, 2), (1600, 48, 5), (300, 48, 4)])
def test_bump_geometry(app, palette, w, isz, n):
    panel, strip, tray, icons = _strip_with_icons(130, 515, w, isz, n)
    cell = isz + SysTray.CELL_PAD
    shown = min(n, max(1, (w // 2) // cell))          # at most half the strip wide
    H = cell + 2 * PAD
    assert strip.geometry() == QtCore.QRect(130, 600 - H, w, H)     # same bottom edge as the panel
    assert strip.bumpHeight() == H - S
    bump = strip.bump
    assert bump.width() == shown * cell + 4 + 2 * PAD
    assert bump.x() == (w - bump.width()) // 2 and bump.width() <= w // 2 + 4 + 2 * PAD
    well = QtCore.QRect(bump.x() + PAD, PAD - 1, strip.wellw, cell + 4)
    assert bump.contains(well)
    vis = [ic for ic in icons if not ic.cell.isHidden()]
    assert len(vis) == shown and all(ic.overflow for ic in icons[shown:])
    for i, ic in enumerate(vis):
        g = ic.cell.geometry()
        assert g.topLeft() == QtCore.QPoint(bump.x() + PAD + 2 + i * cell, PAD + 1)
        assert well.contains(g)
        assert not g.intersects(strip.leftButton()) and not g.intersects(strip.rightButton())
    # the shape: the strip plus the bump, nothing else
    mask = strip.mask()
    assert mask.contains(QtCore.QPoint(bump.x() + 1, 0))
    assert not mask.contains(QtCore.QPoint(bump.x() - 1, 0))
    assert mask.contains(QtCore.QPoint(0, H - 1)) and mask.contains(QtCore.QPoint(w - 1, H - S))


def test_no_tray_or_no_icons_no_bump(app, palette):
    panel, strip, tray, icons = _strip_with_icons(0, 515, 1000, 22, 0)
    assert strip.bump.isNull() and strip.bumpHeight() == 0
    assert strip.geometry() == QtCore.QRect(0, 600 - S, 1000, S)
    panel.trayArea.tray.add(1, mapped=False)          # an icon that does not want to be shown
    strip.relayout()
    assert strip.bump.isNull()


def test_bump_reserves_nothing(app, palette):
    root = QtWidgets.QApplication.primaryScreen().virtualGeometry()
    panel, strip, tray, icons = _strip_with_icons(200, root.y() + root.height() - 85, 900, 22, 3)
    assert strip.bumpHeight() > 0
    v = strip.strutValues()
    assert v[:4] == [0, 0, 0, S]
    assert v[10:] == [200, 200 + 900 - 1]


def test_bump_hit_areas(app, palette):
    panel, strip, tray, icons = _strip_with_icons(0, 515, 1000, 22, 3)
    W, H = strip.width(), strip.height()
    assert strip.leftButton() == QtCore.QRect(0, H - S, PanelStrip.PanelStrip.BTN, S)
    assert not strip.leftButton().contains(QtCore.QPoint(3, 2))      # above the strip: nothing
    assert strip.onStrip(QtCore.QPoint(100, H - 4))
    assert not strip.onStrip(QtCore.QPoint(W // 2, H - 4))          # the strip under the bump
    assert not strip.onStrip(QtCore.QPoint(W // 2, 3))              # the bump
    assert not strip.onStrip(QtCore.QPoint(100, 3))                 # above the strip
    ev = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(W // 2, 3),
                           QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
    strip.mouseMoveEvent(ev)
    assert not strip.hoverTimer.isActive()                          # resting on icons is no peek


def test_bump_rises_with_its_icons_hidden_until_up(app, palette):
    panel, strip, tray, icons = _strip_with_icons(0, 515, 1000, 22, 3)
    h, H = strip.bumpHeight(), strip.height()
    strip.setRise(0)
    assert strip.shift == h
    assert all(ic.cell.isHidden() for ic in icons)
    assert strip.mask() == QtGui.QRegion(0, H - S, 1000, S)
    strip.setRise(h / 2)
    assert all(ic.cell.isHidden() for ic in icons)
    assert strip.mask().contains(QtCore.QPoint(strip.bump.x() + 1, H - S - int(h / 2)))
    assert not strip.mask().contains(QtCore.QPoint(strip.bump.x() + 1, H - S - int(h / 2) - 1))
    strip.setRise(h)
    assert strip.shift == 0 and not any(ic.cell.isHidden() for ic in icons)
    strip.setRise(0)
    strip.relayout()                    # the end of an animation: everything shown again
    assert strip.shift == 0 and not any(ic.cell.isHidden() for ic in icons)


def test_bump_paints_raised_with_a_sunken_well(app, palette):
    panel, strip, tray, icons = _strip_with_icons(0, 515, 400, 22, 2)
    for ic in icons:
        ic.cell.hide()                  # only the strip's own painting
    img = strip.grab().toImage()
    b, H = strip.bump, strip.height()
    col = lambda x, y: img.pixelColor(x, y).name()
    assert col(b.x() + 20, 0) == TS                   # raised: light top edge
    assert col(b.x(), 20) == TS and col(b.right(), 20) == BS
    well_y = PAD - 1
    assert col(b.x() + PAD + 10, well_y) == BS        # sunken well: dark top edge
    assert col(b.x() + PAD + 10, well_y + 10) == BG   # on the panel colour
    assert col(b.x() + PAD + 10, H - S) == BG or col(b.x() + PAD + 10, H - S) == TS
    assert col(b.x() + 20, H - 1) == BS               # the strip's bottom edge runs on under it
    assert col(10 + PanelStrip.PanelStrip.BTN, H - S) == TS     # the strip beside it as before


# ---------------------------------------------------------------- panel wiring
def _cdepanel_tree():
    return ast.parse(open(os.path.join(SCRIPTS, "cdepanel.py"), encoding="utf-8").read())


def test_systray_is_off_by_default():
    found = [n for n in ast.walk(_cdepanel_tree())
             if isinstance(n, ast.Assign) and len(n.targets) == 1
             and isinstance(n.targets[0], ast.Attribute) and n.targets[0].attr == "systray"
             and isinstance(n.targets[0].value, ast.Name) and n.targets[0].value.id == "defaultopts"]
    assert len(found) == 1 and isinstance(found[0].value, ast.Constant) and found[0].value.value is False


def test_x_errors_of_requests_without_reply_are_only_counted():
    tray = FakeTray(QtWidgets.QWidget())
    for _ in range(3):
        tray.xerror(Gone())
    assert tray.xerrors == {"Gone": 3}


def test_cells_are_no_launchers_for_the_panel_menu(app):
    cell = SysTray._Cell(FakeTray(QtWidgets.QWidget()), None)
    assert not cell.isLauncher and not cell.isDrawer and not cell.isWorkspaceButton


class DockWin(FakeWin):
    def __init__(self, wid, props=None, mapped=False):
        super().__init__(props)
        self.id = wid
        self.attrs = types.SimpleNamespace(map_state=2 if mapped else 0)


@pytest.mark.parametrize("case,ok", [
    ("icon", True),                     # unmapped top-level, no WM_STATE: a plain icon
    ("xembed_framed", True),            # an XEmbed icon a crashed tray left framed
    ("app_window", False),              # another program's managed, shown window
    ("mapped_toplevel", False),         # shown on the root window, not XEmbed
    ("inside_other", False),            # a child of some other window, not XEmbed
    ("withdrawn_state", True),          # WM_STATE says Withdrawn: not managed
    ("root", False),
    ("own", False),
    ("no_parent", False),
])
def test_only_tray_icons_are_docked(app, case, ok):
    tray = FakeTray(QtWidgets.QWidget())
    tray.add(0x777)
    xe, ws = tray.xembed_info, tray.wm_state
    root = tray.root
    other = types.SimpleNamespace(id=0x999)
    w, parent = {
        "icon": (DockWin(0x100), root),
        "xembed_framed": (DockWin(0x101, {xe: (32, [0, 1]), ws: (32, [1, 0])}, mapped=True), other),
        "app_window": (DockWin(0x102, {ws: (32, [1, 0])}, mapped=True), other),
        "mapped_toplevel": (DockWin(0x103, mapped=True), root),
        "inside_other": (DockWin(0x104), other),
        "withdrawn_state": (DockWin(0x105, {ws: (32, [0, 0])}), root),
        "root": (DockWin(root.id), 0),
        "own": (DockWin(int(tray.icons[0x777].cell.winId())), root),
        "no_parent": (DockWin(0x106), 0),
    }[case]
    assert tray.dockable(w, parent, w.attrs) is ok


def test_xembed_info_changes_are_coalesced(app):
    tray = FakeTray(QtWidgets.QWidget())
    xwin = FakeWin({tray.xembed_info: (32, [0, 1])})
    ic = tray.add(5, xwin=xwin)
    ev = types.SimpleNamespace(type=X.PropertyNotify, window=types.SimpleNamespace(id=5), atom=tray.xembed_info)
    for _ in range(200):
        tray.handle(ev)
    assert tray.mapTimer.isActive() and tray.mapPending == {5}
    assert not [c for c in xwin.calls if c[0] == "get_property"]
    tray.apply_mapped_pending()
    assert len([c for c in xwin.calls if c[0] == "get_property"]) == 1
    assert ic.mapped


def test_recolor_only_when_the_colour_changes(app, palette):
    area = QtWidgets.QWidget()
    area.trayColor = lambda: QtGui.QColor(BG)
    tray = FakeTray(area)
    requests = []
    tray.d = types.SimpleNamespace(flush=lambda: None,
                                   create_resource_object=lambda kind, wid: types.SimpleNamespace(
                                       change_attributes=lambda **kw: requests.append(kw)))
    xwin = FakeWin()
    tray.add(1, xwin=xwin)
    tray.recolor()
    assert requests == [{"background_pixel": QtGui.QColor(BG).rgb() & 0xFFFFFF}]
    tray.recolor()                      # same colour: no X traffic
    assert len(requests) == 1 and xwin.calls == [("clear_area",)]
    area.trayColor = lambda: QtGui.QColor(TS)
    tray.recolor()
    assert len(requests) == 2 and xwin.calls == [("clear_area",)] * 2


def test_strip_follows_a_tray_that_starts_after_it(app, palette):
    panel = FakePanel(0, 515, 1000, 85)
    strip = PanelStrip.PanelStrip(panel)
    strip.relayout()                    # folded before the tray existed
    tray = FakeTray(strip)
    panel.trayArea = types.SimpleNamespace(tray=tray)
    strip.relayout()                    # the next fold
    strip.show()
    tray.add(1)
    tray.changed.emit()
    assert not strip.bump.isNull()
    strip.hide()


# ---------------------------------------------------------------- panel wiring
@pytest.fixture
def cdepanel_mod(app):
    try:
        import cdepanel
    except ImportError as exc:  # pragma: no cover - depends on the host
        pytest.skip(f"cdepanel not importable here: {exc}")
    return cdepanel


class PanelStub:
    """What CdePanel's tray and fold methods use of the panel, recorded."""
    def __init__(self):
        self.calls = []
        tray = types.SimpleNamespace(release=lambda: self.calls.append("release"),
                                     move_to=lambda c: self.calls.append(("move_to", c)))
        self.trayArea = types.SimpleNamespace(tray=tray, relayout=lambda: self.calls.append("relayout"))
        self.strip = types.SimpleNamespace(relayout=lambda: None, bumpHeight=lambda: 0,
                                           show=lambda: None, hide=lambda: None, setRise=lambda h: None)


def test_release_tray_releases(cdepanel_mod):
    p = PanelStub()
    p._tray = lambda: cdepanel_mod.CdePanel._tray(p)
    cdepanel_mod.CdePanel._releaseTray(p)
    assert p.calls == ["release"]


def test_shutdown_releases_first_even_if_saving_fails(cdepanel_mod):
    p = PanelStub()

    def save():
        p.calls.append("save")
        raise OSError("disk full")
    p.saveAll = save
    p._releaseTray = lambda: cdepanel_mod.CdePanel._releaseTray(p)
    p._tray = lambda: cdepanel_mod.CdePanel._tray(p)
    cdepanel_mod.CdePanel.cleanup_resources(p)
    assert p.calls[:2] == ["release", "save"]


def test_fold_and_unfold_move_the_icons(cdepanel_mod, monkeypatch):
    p = PanelStub()
    p._tray = lambda: cdepanel_mod.CdePanel._tray(p)
    p._overlay = lambda: types.SimpleNamespace(hide=lambda: None)
    monkeypatch.setattr(QtCore.QTimer, "singleShot", staticmethod(lambda *a: None))
    monkeypatch.setattr(cdepanel_mod.Globals, "EXECUTABLE", "cdepanel", raising=False)
    cdepanel_mod.CdePanel._finishFold(p)
    assert ("move_to", p.strip) in p.calls
    p.calls.clear()

    class Stop(Exception):
        pass

    def stop():
        raise Stop()
    p.hbox = types.SimpleNamespace(calcSetLayout=stop)     # everything after the move
    with pytest.raises(Stop):
        cdepanel_mod.CdePanel._unfoldPanel(p)
    assert p.calls == [("move_to", p.trayArea), "relayout"]
