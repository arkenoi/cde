#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""System tray for the CDE panel (XEmbed, freedesktop System Tray Protocol).

With opts.systray on, the panel becomes the tray manager (_NET_SYSTEM_TRAY_S<screen>)
and shows the icons as a matrix left of the workspace buttons: as many rows as the
panel height allows, a column added whenever those are full, at most a quarter of the
screen wide (icons that don't fit are hidden). The icon size follows the panel's
scale. When the panel folds into its strip (PanelStrip.py), the icons move into a
one-row bump in the middle of the strip.

The icons sit on the panel colour:
  - an icon drawn with the default (24-bit) visual is embedded as it is, in a cell
    whose X background is the panel colour; icons with a ParentRelative background
    (what GTK and Qt use) show that colour through;
  - when the X server has Composite and DAMAGE, the tray offers a 32-bit (ARGB)
    visual (_NET_SYSTEM_TRAY_VISUAL). An icon drawn with it has real transparency:
    it is redirected (not drawn by the server, still clickable) and its cell paints
    the captured picture over the panel colour after every change.

Docked icons are reparented on Qt's own X connection and put in its save-set with
XFIXES "unmap, to the root window": however the panel ends (Quit, Restart, a crash),
the X server puts them back on the root window unmapped instead of destroying them,
and their programs dock them again when a tray appears. A clean exit and losing the
selection to another tray hand them back the same way (SysTray.release, let_go).

Other programs' windows can vanish at any moment: the errors of requests without a
reply on such windows are only counted (SysTray.xerrors); a vanished icon is removed
on its DestroyNotify.
"""
import ctypes
from PyQt5 import QtCore, QtGui, QtWidgets
from Xlib import X, Xatom, display as xdisplay, error as xerror
from Xlib.protocol import event as xevent
try:
    from Xlib.ext import composite as xcomposite, damage as xdamage
except ImportError:  # pragma: no cover - python-xlib without the extensions
    xcomposite = xdamage = None
from PicButton import PicButton

REQUEST_DOCK = 0                # _NET_SYSTEM_TRAY_OPCODE (balloon messages 1, 2 are ignored)
WM_STATE_WITHDRAWN = 0
XEMBED_EMBEDDED_NOTIFY = 0
XEMBED_MAPPED = 1
MAX_ICON_PIXELS = 64 * 64       # never capture or convert a bigger picture than this
TRAY_MAX_SCREEN_FRACTION = 0.25 # the panel's icon matrix never gets wider than this
CELL_PAD = 4                    # a cell is the icon plus this (2 px around it)
ICON_MIN, ICON_MAX = 16, 48     # icon size range, whatever the panel's scale


def icon_size(scale):
    """Icon size in pixels for the panel's scale (1.0 = the default 85 px panel):
    22 px at the default, an even number of pixels, never below 16 nor above 48."""
    try:
        s = float(scale)
    except (TypeError, ValueError):
        s = 1.0
    if not s > 0:                       # also NaN
        s = 1.0
    return max(ICON_MIN, min(ICON_MAX, 2 * int(round(11 * s))))


def matrix(n, rows, maxcols=None):
    """Where n icons go: a list of (column, row) for the shown ones, filled column by
    column, and the number of icons left over (no room in `maxcols` columns)."""
    rows = max(1, int(rows))
    room = n if maxcols is None else rows * max(1, int(maxcols))
    shown = min(n, room)
    return [divmod(i, rows) for i in range(shown)], n - shown


def read_ints(w, atom, n):
    """At most `n` 32-bit values of a property (never more, however big the property
    is); [] if it is missing or not 32-bit."""
    p = w.get_property(atom, X.AnyPropertyType, 0, n)
    if p is None or p.format != 32:
        return []
    return [int(v) for v in p.value[:n]]


def embed_mapped(info):
    """Whether an icon wants to be shown, from its _XEMBED_INFO values
    [version, flags]. An icon without (complete) _XEMBED_INFO is shown."""
    if len(info) < 2:
        return True
    return bool(info[1] & XEMBED_MAPPED)


def from_argb(data, w, h):
    """An icon drawn with real alpha (32-bit visual: premultiplied BGRA rows) as a
    QImage (ARGB32), or None if it is no icon-sized picture (or the data is short).
    Colour values above their alpha (invalid premultiplied pixels) are clamped."""
    n = w * h
    if w <= 0 or h <= 0 or n > MAX_ICON_PIXELS or len(data) < n * 4:
        return None
    out = bytearray(data[:n * 4])
    for i in range(0, n * 4, 4):
        a = out[i + 3]
        if a == 0:
            out[i:i + 3] = b'\0\0\0'
        elif a < 255:
            for k in range(i, i + 3):
                out[k] = min(255, out[k] * 255 // a)
    return QtGui.QImage(bytes(out), w, h, w * 4, QtGui.QImage.Format_ARGB32).copy()



class _QtXcb:
    """Reparent and save-set on Qt's own xcb connection (through QtX11Extras): the cells
    are Qt's windows, so only that connection's save-set covers the icons in them."""
    def __init__(self):
        self.c = None
        self.xf = None
        try:
            from PyQt5.QtX11Extras import QX11Info
            try:
                from PyQt5 import sip
            except ImportError:
                import sip
            conn = QX11Info.connection()
            if conn is None:
                raise RuntimeError('Qt is not on X11')
            self.c = ctypes.c_void_p(sip.unwrapinstance(conn))
            self.lib = ctypes.CDLL('libxcb.so.1')
            self.libc = ctypes.CDLL(None)
            L = self.lib
            L.xcb_reparent_window.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int16, ctypes.c_int16]
            L.xcb_reparent_window.restype = ctypes.c_uint
            L.xcb_change_save_set.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint32]
            L.xcb_change_save_set.restype = ctypes.c_uint
            L.xcb_get_input_focus.argtypes = [ctypes.c_void_p]
            L.xcb_get_input_focus.restype = ctypes.c_uint
            L.xcb_get_input_focus_reply.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
            L.xcb_get_input_focus_reply.restype = ctypes.c_void_p
            self.libc.free.argtypes = [ctypes.c_void_p]
        except Exception as e:
            print('systray: no QtX11Extras/libxcb (' + repr(e) + ')')
            self.c = None
            return
        try:
            xf = ctypes.CDLL('libxcb-xfixes.so.0')
            xf.xcb_xfixes_query_version.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
            xf.xcb_xfixes_query_version.restype = ctypes.c_uint
            xf.xcb_xfixes_query_version_reply.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
            xf.xcb_xfixes_query_version_reply.restype = ctypes.c_void_p
            xf.xcb_xfixes_change_save_set.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8,
                                                      ctypes.c_uint8, ctypes.c_uint32]
            xf.xcb_xfixes_change_save_set.restype = ctypes.c_uint
            # an XFIXES request needs the version handshake first (Qt makes one; a second
            # is harmless), and no reply means no XFIXES on this server
            r = xf.xcb_xfixes_query_version_reply(self.c, xf.xcb_xfixes_query_version(self.c, 5, 0), None)
            if r:
                self.libc.free(r)
                self.xf = xf
        except Exception as e:
            print('systray: no XFIXES (' + repr(e) + '); icons show up as small windows if the panel crashes')

    def ok(self):
        return self.c is not None

    def reparent(self, win, parent, x, y, keep):
        self.lib.xcb_reparent_window(self.c, win, parent, x, y)
        if self.xf is not None:
            # if the panel's connection closes, the server puts the icon on the root
            # window UNMAPPED (a plain save-set maps it: a stray window for the window
            # manager to frame); the next tray docks it
            self.xf.xcb_xfixes_change_save_set(self.c, 0 if keep else 1, 1, 1, win)   # insert/delete, root, unmap
        else:
            self.lib.xcb_change_save_set(self.c, 0 if keep else 1, win)            # 0 = insert, 1 = delete
        self.sync()

    def sync(self):
        cookie = self.lib.xcb_get_input_focus(self.c)
        r = self.lib.xcb_get_input_focus_reply(self.c, cookie, None)
        if r:
            self.libc.free(r)


class _Cell(QtWidgets.QWidget):
    """The native window an icon is embedded in, filled with the panel colour (also its
    X background, which ParentRelative icons show). For an ARGB icon the cell draws the
    captured picture; the icon window itself is redirected and not drawn."""
    isLauncher = isDrawer = isWorkspaceButton = False     # for the panel's right-click menu

    def __init__(self, tray, parent):
        super().__init__(parent)
        self.tray = tray
        self.ic = None

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), self.tray.color())
        if self.ic is not None and self.ic.img is not None:
            x, y = self.tray.offset(self.ic)
            p.drawImage(x, y, self.ic.img)
        p.end()


class TrayIcon:
    def __init__(self, wid, xwin, cell):
        self.wid, self.xwin, self.cell = wid, xwin, cell
        self.mapped = True
        self.w = self.h = 0
        self.forced = 0         # times its size was put back after it resized itself
        self.argb = False       # drawn with the 32-bit visual: captured, painted by the cell
        self.img = None         # the captured picture (ARGB icons)
        self.damage = None
        self.retries = 0
        self.overflow = False   # no room for it in the matrix: hidden, not captured


class SysTray(QtCore.QObject):
    """Owns the tray selection. `area` is the widget the icon matrix lives in; the
    icons can move to another container (the folded strip) with move_to."""
    changed = QtCore.pyqtSignal()       # icons came, went, (un)mapped or resized -> relayout

    def __init__(self, area, isz=None):
        super().__init__(area)
        self.area = self.container = area
        self.isz = isz or icon_size(1.0)
        self.cell = self.isz + CELL_PAD
        self.icons = {}                 # window id -> TrayIcon, in docking order
        self.retries = {}               # window id -> times it was taken away and docked again
        self.active = False
        self.released = False
        self.owner = None
        self.xerrors = {}               # X error name -> count (see xerror)
        self._bgpx = None
        self.d = xdisplay.Display()
        self.d.set_error_handler(self.xerror)
        self.root = self.d.screen().root
        self.qx = _QtXcb()
        self.composite = False          # can ARGB icons be redirected and captured?
        self.damage_ev = None           # DamageNotify's event code on this connection
        try:
            if xcomposite and xdamage and self.d.has_extension('Composite') and self.d.has_extension('DAMAGE'):
                self.d.composite_query_version()
                self.d.damage_query_version()
                # python-xlib registers a *clone* of xdamage.DamageNotify (extension_add_event),
                # so isinstance() never matches: compare the event code instead
                self.damage_ev = self.d.extension_event.DamageNotify
                self.composite = True
        except Exception as e:
            print('systray: no Composite/DAMAGE, icons use the default visual: ' + repr(e))
        self.pending = set()
        self.captureTimer = QtCore.QTimer(self)
        self.captureTimer.setSingleShot(True)
        self.captureTimer.timeout.connect(self.capture_pending)
        # one relayout for a burst of changes (many icons docking at once)
        self.changeTimer = QtCore.QTimer(self)
        self.changeTimer.setSingleShot(True)
        self.changeTimer.timeout.connect(self.changed.emit)
        # one look at an icon's _XEMBED_INFO per burst (an icon toggling it nonstop)
        self.mapPending = set()
        self.mapTimer = QtCore.QTimer(self)
        self.mapTimer.setSingleShot(True)
        self.mapTimer.timeout.connect(self.apply_mapped_pending)
        A = self.d.intern_atom
        self.sel = A('_NET_SYSTEM_TRAY_S%d' % self.d.get_default_screen())
        self.opcode, self.manager = A('_NET_SYSTEM_TRAY_OPCODE'), A('MANAGER')
        self.xembed, self.xembed_info = A('_XEMBED'), A('_XEMBED_INFO')
        self.wm_state = A('WM_STATE')
        if not self.qx.ok():
            # the cells are Qt's windows: only Qt's own connection can keep the icons in
            # them alive when the panel ends; without it every Quit would destroy them
            print('systray: not starting the tray: it needs PyQt5.QtX11Extras '
                  '(e.g. the python3-pyqt5.qtx11extras package) and libxcb.so.1', flush=True)
            return
        self.owner = self.root.create_window(-1, -1, 1, 1, 0, X.CopyFromParent, X.InputOutput,
                                             X.CopyFromParent, override_redirect=True,
                                             event_mask=X.StructureNotifyMask | X.PropertyChangeMask)
        self.owner.change_property(A('_NET_SYSTEM_TRAY_ORIENTATION'), Xatom.CARDINAL, 32, [0])  # horizontal
        # with Composite, offer a 32-bit visual: GTK and Qt icons then draw with real
        # transparency, which the cells paint over the panel colour
        self.argb = self.composite and self.argb_visual()
        self.owner.change_property(A('_NET_SYSTEM_TRAY_VISUAL'), Xatom.VISUALID, 32,
                                   [self.argb or self.d.screen().root_visual])
        self.owner.change_property(A('_NET_WM_NAME'), A('UTF8_STRING'), 8, b'CDE panel tray')
        self.notifier = QtCore.QSocketNotifier(self.d.fileno(), QtCore.QSocketNotifier.Read, self)
        self.notifier.activated.connect(self.pump)
        # python-xlib also reads events off the socket while it waits for a reply (get_image,
        # sync, ... outside pump); those sit in its queue and the socket no longer wakes us.
        # Drain them whenever Qt is about to wait: a DamageNotify left there unacknowledged
        # would freeze the icon (the server reports again only after damage_subtract)
        ed = QtCore.QAbstractEventDispatcher.instance()
        if ed is not None:
            ed.aboutToBlock.connect(self.drain)
        prev = self.d.get_selection_owner(self.sel)
        self.time = self.server_time()
        self.owner.set_selection_owner(self.sel, self.time)
        self.d.sync()
        if self.d.get_selection_owner(self.sel) != self.owner:
            print('systray: could not become the tray manager')
            self.destroy_owner()
            return
        self.prev_owner = None
        if prev != X.NONE:
            print('systray: took the tray over from window 0x%x' % prev.id)
            # GTK keeps its icons with a tray whose window still exists, and when that
            # window goes it waits for the next MANAGER: announce again then
            prev.change_attributes(event_mask=X.StructureNotifyMask)
            self.prev_owner = prev.id
        self.active = True
        self.announce()
        QtCore.QTimer.singleShot(0, self.pump)

    def announce(self):
        """Tell the clients that a tray is here (MANAGER): they (re)dock their icons."""
        ev = xevent.ClientMessage(window=self.root, client_type=self.manager,
                                  data=(32, [self.time, self.sel, self.owner.id, 0, 0]))
        self.root.send_event(ev, event_mask=X.StructureNotifyMask)
        self.d.flush()

    def server_time(self):
        """A real server timestamp for the selection and MANAGER (ICCCM: not
        CurrentTime): append nothing to a property of the owner window and take the
        time of the PropertyNotify that follows. Nothing else can be queued yet."""
        self.owner.change_property(self.d.intern_atom('_CDE_PANEL_TRAY_TIME'), Xatom.STRING, 8, b'',
                                   mode=X.PropModeAppend)
        self.d.flush()
        while True:
            ev = self.d.next_event()
            if ev.type == X.PropertyNotify and ev.window.id == self.owner.id:
                return ev.time

    def xerror(self, err, request=None):
        """Error handler for requests without a reply (configure, map, reparent, ...):
        their window has usually just vanished, which is normal for other programs'
        windows. Counted, not printed; a vanished icon goes on its DestroyNotify."""
        name = type(err).__name__
        self.xerrors[name] = self.xerrors.get(name, 0) + 1

    # ------------------------------------------------------------ X events
    def pump(self, *_):
        if self.released:
            return
        try:
            while self.d.pending_events():
                self.handle(self.d.next_event())
        except Exception as e:          # a Qt slot must never raise
            print('systray: ' + repr(e), flush=True)

    def drain(self):
        if not self.released and getattr(self.d.display, 'event_queue', None):
            self.pump()

    def handle(self, ev):
        if self.damage_ev is not None and ev.type == self.damage_ev:
            for ic in self.icons.values():
                if ic.damage is not None and ic.wid == ev.drawable.id:
                    # the damage is subtracted when the icon is captured: until then the
                    # server reports no more (an icon repainting nonstop can't flood us)
                    self.schedule(ic)
                    break
            return
        if ev.type == X.ClientMessage and ev.client_type == self.opcode:
            fmt, data = ev.data
            if self.active and fmt == 32 and len(data) > 2 and data[1] == REQUEST_DOCK:
                self.dock(int(data[2]))
        elif ev.type == X.SelectionClear and ev.atom == self.sel:
            print('systray: another program took the tray over')
            self.active = False
            self.let_go()
        elif ev.type == X.DestroyNotify and self.prev_owner is not None and ev.window.id == self.prev_owner:
            self.prev_owner = None      # the tray we took over is gone: its icons can come now
            if self.active:
                self.announce()
        elif ev.type == X.DestroyNotify and ev.window.id in self.icons:
            self.remove(ev.window.id, destroyed=True)
        elif ev.type == X.ReparentNotify and ev.window.id in self.icons:
            ic = self.icons[ev.window.id]
            try:
                cur = ic.xwin.query_tree().parent.id
            except xerror.XError:
                cur = None
            # events arrive late: only act if the icon really is somewhere else now
            if cur is not None and cur != int(ic.cell.winId()) and cur == ev.parent.id:
                # taken away (usually a window manager racing us): try to get it back
                wid = ev.window.id
                self.remove(wid)
                n = self.retries.get(wid, 0)
                if n < 3 and self.active:
                    self.retries[wid] = n + 1
                    QtCore.QTimer.singleShot(400, lambda: self.dock(wid))
        elif ev.type == X.PropertyNotify and ev.window.id in self.icons and ev.atom == self.xembed_info:
            self.mapPending.add(ev.window.id)
            if not self.mapTimer.isActive():
                self.mapTimer.start(50)
        elif ev.type == X.ConfigureNotify and ev.window.id in self.icons:
            ic = self.icons[ev.window.id]
            if (ev.width, ev.height) != (ic.w, ic.h):
                ic.w, ic.h = ev.width, ev.height
                if ic.damage is not None:
                    self.schedule(ic)
                if (ic.w, ic.h) != (self.isz, self.isz) and ic.forced < 3:
                    ic.forced += 1          # it resized itself: put it back (a few times at most)
                    ic.xwin.configure(width=self.isz, height=self.isz)
                    self.d.flush()
                self.place(ic)

    # ------------------------------------------------------------ docking
    def new_cell(self, container):
        cell = _Cell(self, container)
        cell.setAttribute(QtCore.Qt.WA_NativeWindow)
        cell.setFixedSize(self.cell, self.cell)
        cid = int(cell.winId())
        self.d.create_resource_object('window', cid).change_attributes(background_pixel=self.bg_pixel())
        return cell, cid

    def embed(self, ic, cid):
        x, y = self.offset(ic)
        self.qx.reparent(ic.wid, cid, x, y, True)

    def own_windows(self):
        """The panel's own windows: the manager window, the cells and Qt's top-levels
        (only those that already have a native window: winId() would create one)."""
        own = {int(ic.cell.winId()) for ic in self.icons.values()}
        own.update(int(w.winId()) for w in QtWidgets.QApplication.topLevelWidgets()
                   if w.windowHandle() is not None)
        if self.owner is not None:
            own.add(self.owner.id)
        return own

    def dockable(self, w, parent, attrs):
        """A dock request names any window id. Take only what looks like a tray icon:
        never the root window or the panel's own windows. A window that is shown or
        managed by the window manager (WM_STATE), or sits inside another window, is
        taken only if it is an XEmbed client (_XEMBED_INFO), e.g. an icon a crashed tray
        left behind; another program's ordinary window is never swallowed."""
        pid = getattr(parent, 'id', parent)     # query_tree() gives 0 for the root window
        if not pid or w.id == self.root.id or w.id in self.own_windows():
            return False
        if read_ints(w, self.xembed_info, 2):
            return True
        state = read_ints(w, self.wm_state, 1)
        managed = bool(state) and state[0] != WM_STATE_WITHDRAWN
        return pid == self.root.id and attrs.map_state == X.IsUnmapped and not managed

    def dock(self, wid, tries=0):
        if wid in self.icons or not self.active:
            return
        w = self.d.create_resource_object('window', wid)
        # events first: once a reply below shows the window existed after this, its
        # vanishing later is reported (DestroyNotify) and removes it
        w.change_attributes(event_mask=X.StructureNotifyMask | X.PropertyChangeMask)
        try:
            g = w.get_geometry()
            parent = w.query_tree().parent
            attrs = w.get_attributes()
            ok = self.dockable(w, parent, attrs)
        except xerror.XError:
            return                      # gone already
        if not ok:
            w.change_attributes(event_mask=X.NoEventMask)
            self.d.flush()
            print('systray: not docking window 0x%x: not a tray icon' % wid, flush=True)
            return
        if parent.id != self.root.id and tries < 5:
            # a window manager framed it (e.g. after another tray crashed): let it go
            # first, then embed
            w.unmap()
            self.d.flush()
            QtCore.QTimer.singleShot(300, lambda: self.dock(wid, tries + 1))
            return
        cell, cid = self.new_cell(self.container)
        ic = TrayIcon(wid, w, cell)
        cell.ic = ic
        ic.argb = g.depth == 32
        ic.w, ic.h = g.width, g.height
        self.icons[wid] = ic
        if (g.width, g.height) != (self.isz, self.isz):
            w.configure(width=self.isz, height=self.isz)   # every icon the tray's size
            ic.w = ic.h = self.isz
        self.d.sync()
        self.embed(ic, cid)
        ev = xevent.ClientMessage(window=w, client_type=self.xembed,
                                  data=(32, [X.CurrentTime, XEMBED_EMBEDDED_NOTIFY, 0, cid, 0]))
        w.send_event(ev, event_mask=X.NoEventMask)
        self.d.flush()
        if ic.argb and self.composite:
            self.start_capture(ic)
        self.apply_mapped(ic)           # after redirecting: an ARGB icon never shows unblended
        if ic.damage is not None:
            # a client that painted before the redirect may not paint again, and the
            # first capture can race its paint: ask for a repaint once it is settled
            QtCore.QTimer.singleShot(400, lambda: self.refresh(ic))

    # ------------------------------------------------------------ ARGB icons
    def start_capture(self, ic):
        ic.xwin.composite_redirect_window(xcomposite.RedirectManual)   # not drawn, still clickable
        ic.damage = ic.xwin.damage_create(xdamage.DamageReportNonEmpty)
        self.d.flush()
        self.schedule(ic)

    def stop_capture(self, ic):
        if ic.damage is None:
            return
        self.d.damage_destroy(ic.damage)
        ic.xwin.composite_unredirect_window(xcomposite.RedirectManual)
        self.d.flush()
        ic.damage, ic.img = None, None

    def schedule(self, ic):
        self.pending.add(ic.wid)
        if not self.captureTimer.isActive():
            self.captureTimer.start(30)         # coalesce bursts (animated icons)

    def capture_pending(self):
        pending, self.pending = self.pending, set()
        for wid in pending:
            ic = self.icons.get(wid)
            if ic is None or ic.damage is None or ic.overflow:
                continue        # (an overflow icon is captured when it gets room again)
            try:
                self.d.damage_subtract(ic.damage)       # report its next paint
                g = ic.xwin.get_geometry()
                # never read more than the cell shows, whatever size the icon has
                w, h = min(g.width, self.cell), min(g.height, self.cell)
                raw = ic.xwin.get_image(0, 0, w, h, X.ZPixmap, 0xffffffff)
                ic.img = from_argb(raw.data, w, h) if raw.depth == 32 else None
            except Exception as e:
                # e.g. BadMatch while the icon or its cell is not viewable yet: try again
                ic.retries += 1
                if ic.retries <= 5:
                    QtCore.QTimer.singleShot(200 * ic.retries, lambda ic=ic: self.schedule(ic))
                else:
                    print('systray: capture failed: ' + repr(e), flush=True)
                continue
            ic.retries = 0
            ic.cell.update()

    def refresh(self, ic):
        if self.icons.get(ic.wid) is not ic or ic.damage is None:
            return
        ic.xwin.clear_area(exposures=True)      # Expose: the client paints again
        self.d.flush()
        self.schedule(ic)

    def argb_visual(self):
        for dp in self.d.screen().allowed_depths:
            if dp.depth == 32:
                for v in dp.visuals:
                    if v.visual_class == X.TrueColor:
                        return v.visual_id
        return None

    def apply_mapped_pending(self):
        pending, self.mapPending = self.mapPending, set()
        for wid in pending:
            if wid in self.icons:
                self.apply_mapped(self.icons[wid])

    def apply_mapped(self, ic):
        try:
            want = embed_mapped(read_ints(ic.xwin, self.xembed_info, 2))
        except xerror.XError:
            want = False                # gone: its DestroyNotify removes it
        if want:
            ic.xwin.map()
        else:
            ic.xwin.unmap()
        self.d.flush()
        if want != ic.mapped or ic.cell.isVisible() != (want and not ic.overflow):
            ic.mapped = want
            ic.cell.setVisible(want and not ic.overflow)
            self.changed_later()

    # ------------------------------------------------------------ undocking
    def evacuate(self, ic, cell):
        """Never destroy a cell with an icon still inside (that would destroy the other
        program's window): move it to the root window first, unmapped."""
        try:
            inside = ic.xwin.query_tree().parent.id == int(cell.winId())
        except xerror.XError:
            return
        if inside:
            ic.xwin.unmap()             # the next tray maps it; unmapped, no window manager takes it
            # a round trip: the reparent below goes over Qt's connection and must not
            # overtake the unmap (reparenting a mapped window maps it on the root)
            self.d.sync()
            self.qx.reparent(ic.wid, self.root.id, 0, 0, False)

    def remove(self, wid, destroyed=False):
        ic = self.icons.pop(wid, None)
        if destroyed:
            self.retries.pop(wid, None)
        if ic:
            self.pending.discard(wid)
            self.mapPending.discard(wid)
            if not destroyed:
                self.stop_capture(ic)
                self.evacuate(ic, ic.cell)
            ic.cell.ic = None
            ic.cell.deleteLater()
            self.changed_later()

    def let_go(self):
        """Another tray owns the selection now. Hand back what is still ours, empty the
        matrix and destroy the manager window: a program that follows its tray's window
        (Qt does) moves to the new tray once that window is gone."""
        for wid in list(self.icons):
            self.remove(wid)
        self.retries.clear()
        self.destroy_owner()
        self.changed_later()

    def destroy_owner(self):
        if self.owner is None:
            return
        self.owner.destroy()            # also gives up the selection, if still ours
        self.d.flush()
        self.owner = None

    def release(self):
        """Clean exit: hand the icons back to the root window and give up the selection.
        Safe to call more than once."""
        if self.released:
            return
        self.released = True
        self.active = False
        self.captureTimer.stop()
        self.changeTimer.stop()
        self.mapTimer.stop()
        try:
            self.notifier.setEnabled(False)
        except Exception:
            pass
        for ic in list(self.icons.values()):
            self.stop_capture(ic)
            self.evacuate(ic, ic.cell)
        self.icons.clear()
        self.retries.clear()
        try:
            self.destroy_owner()
        except Exception:               # the connection may already be gone at exit
            pass

    # ------------------------------------------------------------ layout
    def changed_later(self):
        if not self.changeTimer.isActive():
            self.changeTimer.start(0)

    def mapped(self):
        return [ic for ic in self.icons.values() if ic.mapped]

    def visible(self):
        return [ic for ic in self.icons.values() if ic.mapped and not ic.overflow]

    def offset(self, ic):
        return max(0, (self.cell - ic.w) // 2), max(0, (self.cell - ic.h) // 2)

    def place(self, ic):
        x, y = self.offset(ic)
        ic.xwin.configure(x=x, y=y)
        self.d.flush()

    def layout(self, x0, y0, rows, maxcols=None):
        """Put the shown icons column by column (in docking order) from x0, y0; returns
        the number of columns. At most `maxcols` columns: the icons that docked last
        are hidden when there is no room for them."""
        mapped = self.mapped()
        pos, _ = matrix(len(mapped), rows, maxcols)
        for i, ic in enumerate(mapped):
            over = i >= len(pos)
            if over != ic.overflow:
                ic.overflow = over
                ic.cell.setVisible(not over)
                if not over and ic.damage is not None:
                    self.schedule(ic)
            if not over:
                c, r = pos[i]
                ic.cell.move(x0 + c * self.cell, y0 + r * self.cell)
                ic.cell.raise_()
        return max(c for c, r in pos) + 1 if pos else 0

    def set_icon_size(self, isz):
        """The panel's scale changed: resize the cells and ask every icon for the new
        size."""
        if isz == self.isz:
            return
        self.isz, self.cell = isz, isz + CELL_PAD
        for ic in self.icons.values():
            ic.cell.setFixedSize(self.cell, self.cell)
            ic.forced = 0
            ic.xwin.configure(width=isz, height=isz)
            ic.w = ic.h = isz
            self.place(ic)
            if ic.damage is not None:
                self.schedule(ic)
        self.changed.emit()

    def move_to(self, container):
        """Move every icon into new cells inside `container` (re-embedding on Qt's
        connection, like docking), e.g. between the full panel and the folded strip."""
        if container is self.container:
            return
        self.container = container
        for ic in list(self.icons.values()):
            old = ic.cell
            new, nid = self.new_cell(container)
            new.ic = ic
            ic.cell = new
            self.embed(ic, nid)
            new.setVisible(ic.mapped and not ic.overflow)
            self.evacuate(ic, old)      # only acts if the move above failed
            old.ic = None
            old.deleteLater()
        self.changed.emit()

    # ------------------------------------------------------------ colours
    def color(self):
        return self.container.trayColor()

    def bg_pixel(self):
        c = self.color()
        return (c.red() << 16) | (c.green() << 8) | c.blue()

    def recolor(self):
        """The panel colour changed (the panel calls this after a colour change, never
        from a paint event): new cell backgrounds, and a repaint of the icons that show
        them (ParentRelative). Nothing to do if the colour is the same."""
        px = self.bg_pixel()
        if px == self._bgpx or self.released:
            return
        self._bgpx = px
        for ic in self.icons.values():
            ic.cell.update()
            self.d.create_resource_object('window', int(ic.cell.winId())).change_attributes(background_pixel=px)
            ic.xwin.clear_area(0, 0, 0, 0, True)
        self.d.flush()


class TrayArea(PicButton):
    """The tray column's body in the panel: a sunken well in the panel colour holding
    the icon matrix. Duck-types PicButton for VBox (w0/h0 in unscaled panel units)."""
    MARGIN = 3

    def __init__(self, opts, panel, parent):
        super().__init__('pagerspacerleftlauncher', 'pagerspacerleftlauncher', 'empty', opts, parent)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, False)
        import Globals
        self.G = Globals
        self.opts, self.panel = opts, panel
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.tray = None
        self.h0 = Globals.IMG['pagerspacerleftdrawer'].img.height() + Globals.IMG['pagerspacerleftlauncher'].img.height()
        self.w0 = self.wantW0(0)
        self._resizeTimer = QtCore.QTimer(self)        # one panel relayout per burst
        self._resizeTimer.setSingleShot(True)
        self._resizeTimer.timeout.connect(lambda: self.panel.trayResized())

    def start(self):
        if self.tray is None:
            self.tray = SysTray(self, icon_size(self.G.scalefactor))
            self.tray.changed.connect(self.relayout)
            QtWidgets.QApplication.instance().aboutToQuit.connect(self.tray.release)
            self.relayout()

    def _c(self, k):
        return QtGui.QColor(self.G.colorshash['%s_color_%d' % (k, int(self.opts.panelcolor))])

    def trayColor(self):
        return self._c('bg')

    def cellSize(self):
        return self.tray.cell if self.tray else icon_size(self.G.scalefactor) + CELL_PAD

    def rows(self):
        return max(1, (self.height() - 2 * self.MARGIN) // self.cellSize())

    def maxcols(self):
        scr = QtWidgets.QApplication.primaryScreen()
        sw = scr.geometry().width() if scr is not None else 1920
        return max(1, int(sw * TRAY_MAX_SCREEN_FRACTION) // self.cellSize())

    def wantW0(self, cols):
        """Unscaled width for `cols` icon columns (an empty well is one column wide)."""
        return (max(1, cols) * self.cellSize() + 2 * self.MARGIN) / float(self.G.scalefactor)

    def relayout(self):
        if self.tray is None or self.tray.container is not self:
            return
        isz = icon_size(self.G.scalefactor)
        if isz != self.tray.isz:
            self.tray.set_icon_size(isz)        # emits changed: relayout again
            return
        rows = self.rows()
        y0 = (self.height() - rows * self.tray.cell) // 2
        cols = self.tray.layout(self.MARGIN, y0, rows, self.maxcols())
        want = self.wantW0(cols)
        if abs(want - self.w0) > 0.5:
            self.w0 = want
            if not self._resizeTimer.isActive():
                self._resizeTimer.start(0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), self.trayColor())
        # the well's edge: a shadow line along its top and left
        r = self.rect().adjusted(1, 1, -2, -2)
        p.setPen(self._c('bs'))
        p.drawLine(r.topLeft(), r.topRight())
        p.drawLine(r.topLeft(), r.bottomLeft())
        p.end()
