#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""System tray (XEmbed, freedesktop System Tray spec) for the CDE panel in Qubes dom0.

The panel becomes the tray manager (_NET_SYSTEM_TRAY_S<screen>) and shows the
icons as a matrix: as many rows as the panel height allows, columns added as
icons arrive. Icons paint themselves; for qube icons Qubes' GUI daemon applies
its own colouring (trayicon_mode) before the icon ever reaches the tray, so the
tray never changes their colours. Cells use the default 24-bit visual. With
Composite every icon is redirected (hidden, still clickable) and drawn by its cell:
qube icons (24-bit, on the Qubes agent's white holder) with the white keyed out;
dom0 GTK/Qt icons draw with real alpha, as the tray offers them a 32-bit visual.

Docked icons are reparented on Qt's own X connection and added to its save-set,
so if the panel dies they go back to the root window instead of being destroyed
(the Qubes GUI daemon re-docks them when a tray manager appears again).
SPDX-License-Identifier: MIT
"""
import ctypes
import os
import select
import threading
from PyQt5 import QtCore, QtGui, QtWidgets
from Xlib import X, Xatom, display as xdisplay, error as xerror
from Xlib.protocol import event as xevent
try:
    from Xlib.ext import composite as xcomposite, damage as xdamage
except ImportError:  # pragma: no cover
    xcomposite = xdamage = None
from PicButton import PicButton

REQUEST_DOCK, BEGIN_MESSAGE, CANCEL_MESSAGE = 0, 1, 2
XEMBED_EMBEDDED_NOTIFY = 0
XEMBED_MAPPED = 1
ALL_DESKTOPS = 0xFFFFFFFF


class _ClickWatch(threading.Thread):
    """Sees left clicks on tray icons without taking them from the icon.

    The icon's owner (Qubes' GUI daemon for a qube icon) selects ButtonPress on its
    window, which nobody else may do, and the press does not propagate to our cell. So
    each cell gets a passive Button1 grab in synchronous mode (like a window manager's
    click-to-focus): the press comes to us first, the pointer frozen, and is replayed at
    once to the icon (AllowEvents ReplayPointer), which then gets it as usual.

    A frozen pointer freezes the whole desktop, so this runs on its own X connection in
    its own thread, independent of the panel's Qt loop, and replays before anything
    else can go wrong. Only this thread uses this connection."""

    def __init__(self, callback):
        super().__init__(name='tray-clicks', daemon=True)
        self.cb = callback
        self.d = xdisplay.Display()
        self.d.set_error_handler(lambda *a: None)   # e.g. a cell destroyed before its grab
        self.root = self.d.screen().root
        self.a_active = self.d.intern_atom('_NET_ACTIVE_WINDOW')
        self.a_desk = self.d.intern_atom('_NET_CURRENT_DESKTOP')
        self.rfd, self.wfd = os.pipe()
        self.lock = threading.Lock()
        self.todo = []
        self.quit = False

    def grab(self, wid):
        with self.lock:
            self.todo.append(wid)
        os.write(self.wfd, b'g')

    def stop(self):
        self.quit = True
        try:
            os.write(self.wfd, b'q')
        except OSError:
            pass

    def _card(self, atom):
        p = self.root.get_full_property(atom, X.AnyPropertyType)
        return int(p.value[0]) if p is not None and len(p.value) else None

    def run(self):
        fd = self.d.fileno()
        while not self.quit:
            try:
                r = select.select([fd, self.rfd], [], [])[0]
                if self.rfd in r:
                    os.read(self.rfd, 512)
                    with self.lock:
                        todo, self.todo = self.todo, []
                    for wid in todo:
                        self.d.create_resource_object('window', wid).grab_button(
                            1, X.AnyModifier, True, X.ButtonPressMask,
                            X.GrabModeSync, X.GrabModeAsync, X.NONE, X.NONE)
                    self.d.flush()
                while self.d.pending_events():
                    ev = self.d.next_event()
                    if ev.type != X.ButtonPress:
                        continue
                    active = desk = None
                    try:
                        # read before the icon gets the press: Qubes' GUI daemon then
                        # focuses the icon, which can change the active window
                        active, desk = self._card(self.a_active), self._card(self.a_desk)
                    except Exception:
                        pass
                    finally:
                        self.d.allow_events(X.ReplayPointer, ev.time)
                        self.d.flush()
                    self.cb(ev.window.id, ev.time, active, desk)
            except xerror.ConnectionClosedError:
                return
            except Exception as e:
                print('systray: click watch: ' + repr(e), flush=True)


class _QtXcb:
    """reparent/save-set/round-trip on Qt's own xcb connection (via QtX11Extras)."""
    def __init__(self):
        self.c = None
        try:
            from PyQt5.QtX11Extras import QX11Info
            try:
                from PyQt5 import sip
            except ImportError:
                import sip
            self.c = ctypes.c_void_p(sip.unwrapinstance(QX11Info.connection()))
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
            L.xcb_flush.argtypes = [ctypes.c_void_p]
            self.libc.free.argtypes = [ctypes.c_void_p]
        except Exception as e:
            print('systray: no QtX11Extras (' + repr(e) + '); icons may be lost if the panel crashes')
            self.c = None

    def ok(self):
        return self.c is not None

    def reparent(self, win, parent, x, y, keep):
        self.lib.xcb_reparent_window(self.c, win, parent, x, y)
        self.lib.xcb_change_save_set(self.c, 0 if keep else 1, win)   # 0 = insert, 1 = delete
        self.sync()

    def sync(self):
        cookie = self.lib.xcb_get_input_focus(self.c)
        r = self.lib.xcb_get_input_focus_reply(self.c, cookie, None)
        if r:
            self.libc.free(r)


def fix_contrast(out, n, bg):
    """Grey icons (the Qubes widgets are mid-grey line drawings) can vanish into the
    panel colour. Judge what is actually seen (icon pixel blended over the panel): if
    the icon is mostly grey and its visible pixels are too close to the panel's
    lightness, redraw its grey pixels light (dark panel) or dark (light panel), keeping
    alpha and relative shading; coloured pixels (warning dots...) stay as they are."""
    lum = lambda r, g, b: (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    bl = lum(bg.red(), bg.green(), bg.blue())
    grey, total, dsum = 0, 0, 0.0
    for i in range(n):
        b, g, r, a = out[i * 4:i * 4 + 4]
        if a < 64:
            continue
        total += 1
        if max(r, g, b) - min(r, g, b) < 40:
            grey += 1
            al = a / 255.0
            dsum += abs(al * lum(r, g, b) + (1 - al) * bl - bl)
    if not total or grey < 0.6 * total or dsum / grey >= 0.3:
        return
    # an icon drawn in light AND dark (outline and highlight, like the CDE icons) shows on
    # any panel: leave it alone
    seen = [lum(*out[i * 4:i * 4 + 3][::-1]) for i in range(n) if out[i * 4 + 3] >= 192]
    if seen and max(seen) - min(seen) > 0.6:
        return
    dark_panel = bl < 0.5
    # a grey line taken off white comes back as half-transparent black: make the
    # strongest grey pixel solid again and scale the rest (anti-aliasing) with it
    amax = max([out[i * 4 + 3] for i in range(n) if out[i * 4 + 3] and
                max(out[i * 4:i * 4 + 3]) - min(out[i * 4:i * 4 + 3]) < 40] or [255])
    for i in range(n):
        b, g, r, a = out[i * 4:i * 4 + 4]
        if a == 0 or max(r, g, b) - min(r, g, b) >= 40:
            continue
        l = lum(r, g, b)
        v = int(255 * (1.0 - 0.35 * l)) if dark_panel else int(255 * 0.35 * l)
        out[i * 4:i * 4 + 4] = bytes((v, v, v, min(255, a * 255 // amax)))


def from_argb(data, w, h, panel=None):
    """An icon drawn with real alpha (32-bit visual: premultiplied BGRA) as a QImage
    (ARGB32), with the grey-icon contrast fix."""
    n = w * h
    out = bytearray(data[:n * 4])
    for i in range(n):
        a = out[i * 4 + 3]
        if 0 < a < 255:
            for k in range(3):
                out[i * 4 + k] = min(255, out[i * 4 + k] * 255 // a)
        elif a == 0:
            out[i * 4:i * 4 + 3] = b'\0\0\0'
    if panel is not None:
        fix_contrast(out, n, panel)
    return QtGui.QImage(bytes(out), w, h, w * 4, QtGui.QImage.Format_ARGB32).copy()


def unwhite(data, w, h, thr=190, panel=None, all_white=False):
    """Icons here arrive drawn on white (qube icons on the Qubes agent's white holder,
    dom0 icons on our white cell background). Take the white out again:
      - the background region: light pixels (all channels >= thr) connected to the
        icon's edge -- or, for dom0 icons, every pixel;
      - in that region every pixel is un-blended from white ("colour to alpha"): pure
        white becomes transparent, the light anti-aliasing fringe becomes the icon's
        own colour at partial opacity, so no white dots or halo remain;
      - white enclosed inside a qube icon (Bluetooth's "B", a padlock's body) is kept.
    `data` is BGRX; returns a QImage (ARGB32)."""
    n = w * h
    px = [(data[i * 4 + 2], data[i * 4 + 1], data[i * 4]) for i in range(n)]
    if all_white:
        reg = bytearray(b'\x01' * n)
    else:
        reg = bytearray(n)
        stack = [i for i in range(n) if (i < w or i >= n - w or i % w in (0, w - 1)) and min(px[i]) >= thr]
        for i in stack:
            reg[i] = 1
        while stack:
            i = stack.pop()
            x, y = i % w, i // w
            for j in ((i + 1) if x + 1 < w else -1, (i - 1) if x > 0 else -1, (i + w) if y + 1 < h else -1, (i - w) if y > 0 else -1):
                if j >= 0 and not reg[j] and min(px[j]) >= thr:
                    reg[j] = 1
                    stack.append(j)
    out = bytearray(n * 4)
    for i in range(n):
        r, g, b = px[i]
        if reg[i]:
            al = max(255 - r, 255 - g, 255 - b) / 255.0
            if al < 0.06:
                continue                    # (near) pure white: transparent
            f = lambda c: max(0, min(255, int(round(255 - (255 - c) / al))))
            out[i * 4:i * 4 + 4] = bytes((f(b), f(g), f(r), int(round(al * 255))))
        else:
            out[i * 4:i * 4 + 4] = bytes((b, g, r, 255))
    if panel is not None:
        fix_contrast(out, n, panel)
    return QtGui.QImage(bytes(out), w, h, w * 4, QtGui.QImage.Format_ARGB32).copy()


class _Cell(QtWidgets.QWidget):
    """Native window an icon is embedded in; plain panel colour (also its X background,
    which GTK's ParentRelative icons show through). For a qube icon the real icon window
    is hidden by the X server (Composite) and the cell draws its de-whited picture."""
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
        self.forced = 0
        self.img = None         # de-whited picture (when keying)
        self.qube = False       # icon from a qube (Qubes' white holder) or a dom0 program
        self.damage = None


class SysTray(QtCore.QObject):
    """Owns the tray selection; `area` is the widget the icon matrix lives in."""
    changed = QtCore.pyqtSignal()       # number of visible icons changed -> relayout panel
    clicked = QtCore.pyqtSignal(object, object, object, object)   # from _ClickWatch's thread

    def __init__(self, area, cell=26):
        super().__init__(area)
        self.area, self.cell = area, cell
        self.container = area           # widget the icon cells live in (panel or strip)
        self.isz = cell - 4             # icon size inside a cell
        self.icons = {}
        self.retries = {}
        self.d = xdisplay.Display()
        self.root = self.d.screen().root
        self.qx = _QtXcb()
        self.keying = False     # can we hide qube icons and draw them without their white?
        self.damage_ev = None   # DamageNotify's event code on this connection
        try:
            if xcomposite and xdamage and self.d.has_extension('Composite') and self.d.has_extension('DAMAGE'):
                self.d.composite_query_version()
                self.d.damage_query_version()
                # python-xlib registers a *clone* of xdamage.DamageNotify (extension_add_event),
                # so isinstance() never matches: compare the event code instead
                self.damage_ev = self.d.extension_event.DamageNotify
                self.keying = True
        except Exception as e:
            print('systray: no Composite/Damage, qube icons keep their white background: ' + repr(e))
        self.pending = set()
        self.captureTimer = QtCore.QTimer(self)
        self.captureTimer.setSingleShot(True)
        self.captureTimer.timeout.connect(self.capture_pending)
        A = self.d.intern_atom
        self.sel = A('_NET_SYSTEM_TRAY_S%d' % self.d.get_default_screen())
        self.opcode, self.manager = A('_NET_SYSTEM_TRAY_OPCODE'), A('MANAGER')
        self.xembed, self.xembed_info = A('_XEMBED'), A('_XEMBED_INFO')
        self.owner = self.root.create_window(-1, -1, 1, 1, 0, X.CopyFromParent, X.InputOutput,
                                             X.CopyFromParent, override_redirect=True,
                                             event_mask=X.StructureNotifyMask)
        self.owner.change_property(A('_NET_SYSTEM_TRAY_ORIENTATION'), Xatom.CARDINAL, 32, [0])
        # with keying, offer a 32-bit (ARGB) visual: GTK and Qt icons then draw with real
        # transparency, which is captured as is (a white key would also eat an icon's own
        # white and light grey). Qubes' qube icons ignore the visual (guid paints them).
        self.argb = self.keying and self.argb_visual()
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
        self.owner.set_selection_owner(self.sel, X.CurrentTime)
        self.d.sync()
        if self.d.get_selection_owner(self.sel) != self.owner:
            print('systray: could not become the tray manager')
            return
        if prev != X.NONE:
            print('systray: took the tray over from window 0x%x' % prev.id)
        # tell clients (Qubes GUI daemon, GTK) that a tray is here: they (re)dock
        # a left click on an icon whose app has a window open takes you to that window
        self.pend = None
        self.clicks = None
        self.clicked.connect(self.on_click)
        try:
            self.clicks = _ClickWatch(self.clicked.emit)
            self.clicks.start()
        except Exception as e:
            print('systray: no click watch: ' + repr(e))
            self.clicks = None
        ev = xevent.ClientMessage(window=self.root, client_type=self.manager,
                                  data=(32, [X.CurrentTime, self.sel, self.owner.id, 0, 0]))
        self.root.send_event(ev, event_mask=X.StructureNotifyMask)
        self.d.flush()
        QtCore.QTimer.singleShot(0, self.pump)

    # ------------------------------------------------------------ X events
    def pump(self, *_):
        try:
            while self.d.pending_events():
                self.handle(self.d.next_event())
        except xerror.XError as e:
            print('systray: ' + repr(e))

    def drain(self):
        if getattr(self.d.display, 'event_queue', None):
            self.pump()

    def handle(self, ev):
        if self.damage_ev is not None and ev.type == self.damage_ev:
            for ic in self.icons.values():
                if ic.damage is not None and ic.wid == ev.drawable.id:
                    try:
                        self.d.damage_subtract(ic.damage)
                    except xerror.XError:
                        pass
                    self.schedule(ic)
                    break
            return
        if ev.type == X.ClientMessage and ev.client_type == self.opcode:
            fmt, data = ev.data
            if data[1] == REQUEST_DOCK:
                self.dock(data[2])
        elif ev.type == X.SelectionClear and ev.atom == self.sel:
            print('systray: another program took the tray over')
            self.icons.clear()
            self.changed.emit()
        elif ev.type == X.MapNotify and ev.override and self.pend is not None and ev.event.id == self.root.id:
            # a popup appeared after the click: the icon showed a menu, so don't jump away
            try:
                vm = self.str_prop(ev.window, '_QUBES_VMNAME')
            except xerror.XError:
                vm = None
            key = self.pend['key']
            if vm == (key[1] if key[0] == 'qube' else None):
                self.pend['menu'] = True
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
                if n < 3:
                    self.retries[wid] = n + 1
                    QtCore.QTimer.singleShot(400, lambda: self.dock(wid))
        elif ev.type == X.PropertyNotify and ev.window.id in self.icons and ev.atom == self.xembed_info:
            self.apply_mapped(self.icons[ev.window.id])
        elif ev.type == X.ConfigureNotify and ev.window.id in self.icons:
            ic = self.icons[ev.window.id]
            if (ev.width, ev.height) != (ic.w, ic.h):
                ic.w, ic.h = ev.width, ev.height
                if ic.damage is not None:
                    self.schedule(ic)
                if (ic.w, ic.h) != (self.isz, self.isz) and ic.forced < 3:
                    ic.forced += 1          # it resized itself: put it back (a few times at most)
                    try:
                        ic.xwin.configure(width=self.isz, height=self.isz)
                        self.d.flush()
                    except xerror.XError:
                        pass
                self.place(ic)

    # ------------------------------------------------------------ docking
    def dock(self, wid, tries=0):
        if wid in self.icons:
            return
        w = self.d.create_resource_object('window', wid)
        try:
            w.change_attributes(event_mask=X.StructureNotifyMask | X.PropertyChangeMask)
            g = w.get_geometry()
            parent = w.query_tree().parent
        except xerror.XError:
            return
        if parent.id != self.root.id and tries < 5:
            # a window manager framed it (e.g. after the panel crashed and the icons
            # fell back to the root window): let it go first, then embed
            try:
                w.unmap()
                self.d.flush()
            except xerror.XError:
                return
            QtCore.QTimer.singleShot(300, lambda: self.dock(wid, tries + 1))
            return
        cell = _Cell(self, self.container)
        cell.setAttribute(QtCore.Qt.WA_NativeWindow)
        cell.setFixedSize(self.cell, self.cell)
        cid = int(cell.winId())
        ic = TrayIcon(wid, w, cell)
        cell.ic = ic
        ic.w, ic.h = g.width, g.height
        self.icons[wid] = ic
        try:
            self.d.create_resource_object('window', cid).change_attributes(background_pixel=self.bg_pixel())
            # icons that adapt (GTK) get the cell size; Qubes icons have a fixed size: centre them
            # every icon gets the tray's icon size, like Xfce's tray does; for qube icons
            # Qubes passes the size on to the qube, so the app redraws to fit
            if (g.width, g.height) != (self.isz, self.isz):
                w.configure(width=self.isz, height=self.isz)
                ic.w = ic.h = self.isz
            self.d.sync()
            x, y = self.offset(ic)
            if self.qx.ok():
                self.qx.reparent(wid, cid, x, y, True)
            else:
                w.reparent(self.d.create_resource_object('window', cid), x, y)
                w.change_save_set(X.SetModeInsert)
                self.d.sync()
            ev = xevent.ClientMessage(window=w, client_type=self.xembed,
                                      data=(32, [X.CurrentTime, XEMBED_EMBEDDED_NOTIFY, 0, cid, 0]))
            w.send_event(ev, event_mask=X.NoEventMask)
            self.d.flush()
            if self.clicks is not None:
                self.clicks.grab(cid)
        except xerror.XError as e:
            print('systray: dock failed: ' + repr(e))
            self.icons.pop(wid, None)
            cell.deleteLater()
            return
        ic.qube = self.is_qube_icon(w)
        if self.keying:
            self.start_keying(ic)       # every icon: qube ones lose Qubes' white, all get contrast
        self.apply_mapped(ic)           # after redirecting: an ARGB icon never shows unblended
        if ic.damage is not None:
            # a client that painted before the redirect may not paint again, and the
            # first capture can race its paint: ask for a repaint once it is settled
            QtCore.QTimer.singleShot(400, lambda: self.refresh(ic))

    # ------------------------------------------------------------ qube icons without white
    def start_keying(self, ic):
        try:
            ic.xwin.composite_redirect_window(xcomposite.RedirectManual)   # hidden, still clickable
            ic.damage = ic.xwin.damage_create(xdamage.DamageReportNonEmpty)
            self.d.flush()
        except xerror.XError as e:
            print('systray: keying failed: ' + repr(e))
            ic.damage = None
            return
        self.schedule(ic)

    def stop_keying(self, ic):
        if ic.damage is None:
            return
        try:
            self.d.damage_destroy(ic.damage)
            ic.xwin.composite_unredirect_window(xcomposite.RedirectManual)
            self.d.flush()
        except xerror.XError:
            pass
        ic.damage, ic.img = None, None

    def schedule(self, ic):
        self.pending.add(ic.wid)
        if not self.captureTimer.isActive():
            self.captureTimer.start(30)         # coalesce bursts (animated icons)

    def capture_pending(self):
        for wid in list(self.pending):
            ic = self.icons.get(wid)
            if ic is None or ic.damage is None:
                continue
            try:
                g = ic.xwin.get_geometry()
                raw = ic.xwin.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xffffffff)
                if raw.depth == 32 and not ic.qube:      # dom0 icon with real alpha (ARGB visual)
                    ic.img = from_argb(raw.data, g.width, g.height, panel=self.color())
                else:
                    ic.img = unwhite(raw.data, g.width, g.height, panel=self.color(), all_white=True)   # no white fill either
            except Exception as e:
                # e.g. BadMatch while the icon or its cell is not viewable yet: try again
                ic.retries = getattr(ic, 'retries', 0) + 1
                if ic.retries <= 5:
                    QtCore.QTimer.singleShot(200 * ic.retries, lambda ic=ic: self.schedule(ic))
                else:
                    print('systray: capture failed: ' + repr(e), flush=True)
                continue
            ic.retries = 0
            ic.cell.update()
        self.pending.clear()

    def refresh(self, ic):
        if self.icons.get(ic.wid) is not ic or ic.damage is None:
            return
        try:
            ic.xwin.clear_area(exposures=True)      # Expose: the client paints again
            self.d.flush()
        except xerror.XError:
            pass
        self.schedule(ic)

    def argb_visual(self):
        for dp in self.d.screen().allowed_depths:
            if dp.depth == 32:
                for v in dp.visuals:
                    if v.visual_class == X.TrueColor:
                        return v.visual_id
        return None

    def is_qube_icon(self, w):
        try:
            return w.get_full_property(self.d.intern_atom('_QUBES_VMNAME'), X.AnyPropertyType) is not None
        except xerror.XError:
            return False

    def apply_mapped(self, ic):
        try:
            p = ic.xwin.get_full_property(self.xembed_info, X.AnyPropertyType)
            want = (p is None) or bool(p.value[1] & XEMBED_MAPPED)
            if want:
                ic.xwin.map()
            else:
                ic.xwin.unmap()
            self.d.flush()
        except xerror.XError:
            want = False
        if want != ic.mapped or not ic.cell.isVisible():
            ic.mapped = want
            ic.cell.setVisible(want)
            self.changed.emit()

    def evacuate(self, ic, cell):
        """Never destroy a cell with an icon still inside (that would destroy the other
        program's window, e.g. Qubes' window for a qube icon): move it to the root first."""
        try:
            if ic.xwin.query_tree().parent.id == int(cell.winId()):
                ic.xwin.unmap()
                self.d.flush()
                if self.qx.ok():
                    self.qx.reparent(ic.wid, self.root.id, 0, 0, False)
                else:
                    ic.xwin.reparent(self.root, 0, 0)
                    self.d.sync()
        except xerror.XError:
            pass

    def remove(self, wid, destroyed=False):
        ic = self.icons.pop(wid, None)
        if ic:
            if not destroyed:
                self.stop_keying(ic)
                self.evacuate(ic, ic.cell)
            ic.cell.deleteLater()
            self.changed.emit()

    def release(self):
        """Clean exit: hand the icons back to the root window."""
        if self.clicks is not None:
            self.clicks.stop()
        for ic in list(self.icons.values()):
            self.stop_keying(ic)
            try:
                ic.xwin.unmap()     # the next tray maps it; unmapped, no window manager grabs it
                self.d.flush()
                if self.qx.ok():
                    self.qx.reparent(ic.wid, self.root.id, 0, 0, False)
                else:
                    ic.xwin.reparent(self.root, 0, 0)
            except Exception:
                pass
        self.icons.clear()
        try:
            self.owner.destroy()
            self.d.flush()
        except Exception:
            pass

    # ------------------------------------------------------------ click: go to the app's window
    # An icon belongs to the windows of the same app: for a qube icon, windows of the same
    # qube (_QUBES_VMNAME, never another qube's) with the same WM_CLASS class, which Qubes'
    # GUI daemon sets to "<qube>:<class>" on every window, tray icons included (xside.c,
    # handle_wmclass); for a dom0 icon, dom0 windows of the same process and class. An icon
    # that only has the daemon's default class (the qube name, no "<qube>:") matches nothing.
    def str_prop(self, w, name):
        p = w.get_full_property(self.d.intern_atom(name), X.AnyPropertyType)
        if p is None:
            return None
        v = p.value
        return v.decode('utf-8', 'replace') if isinstance(v, bytes) else str(v)

    def card_prop(self, w, name):
        p = w.get_full_property(self.d.intern_atom(name), X.AnyPropertyType)
        return int(p.value[0]) if p is not None and len(p.value) else None

    def list_prop(self, w, name):
        p = w.get_full_property(self.d.intern_atom(name), X.AnyPropertyType)
        return [int(v) for v in p.value] if p is not None else []

    def app_key(self, w):
        try:
            vm = self.str_prop(w, '_QUBES_VMNAME')
            cls = w.get_wm_class()
            pid = self.card_prop(w, '_NET_WM_PID')
        except xerror.XError:
            return None
        c = cls[1] if cls else ''
        if vm:
            if not c.startswith(vm + ':') or len(c) == len(vm) + 1:
                return None
            return ('qube', vm, c[len(vm) + 1:].lower())
        return ('dom0', pid, c.lower()) if c else None

    def app_windows(self, key):
        """The app's managed windows (the window manager's client list), topmost first,
        normal windows before dialogs and the like."""
        skip = {self.d.intern_atom('_NET_WM_WINDOW_TYPE_' + t) for t in
                ('DOCK', 'DESKTOP', 'TOOLBAR', 'MENU', 'SPLASH', 'NOTIFICATION')}
        normal = self.d.intern_atom('_NET_WM_WINDOW_TYPE_NORMAL')
        order = self.list_prop(self.root, '_NET_CLIENT_LIST_STACKING') or self.list_prop(self.root, '_NET_CLIENT_LIST')
        main, other = [], []
        for wid in reversed(order):
            w = self.d.create_resource_object('window', wid)
            try:
                if self.app_key(w) != key:
                    continue
                types = self.list_prop(w, '_NET_WM_WINDOW_TYPE')
            except xerror.XError:
                continue
            if skip.intersection(types):
                continue
            (main if (not types or normal in types) else other).append(wid)
        return main + other

    def shown_here(self, wid, desk):
        w = self.d.create_resource_object('window', wid)
        try:
            d = self.card_prop(w, '_NET_WM_DESKTOP')
            hidden = self.d.intern_atom('_NET_WM_STATE_HIDDEN') in self.list_prop(w, '_NET_WM_STATE')
        except xerror.XError:
            return False
        return not hidden and (d is None or d == ALL_DESKTOPS or d == desk)

    def on_click(self, cell_id, t, active, desk):
        ic = next((i for i in self.icons.values() if int(i.cell.winId()) == cell_id), None)
        if ic is None:
            return
        key = self.app_key(ic.xwin)
        if key is None:
            try:
                cls = ic.xwin.get_wm_class()
            except xerror.XError:
                cls = None
            print('systray: icon 0x%x: no app class (WM_CLASS %r), not looking for its window' % (ic.wid, cls), flush=True)
            return
        try:
            wins = self.app_windows(key)
            if active in wins and self.shown_here(active, desk):
                return                  # already in front here: the click is the app's (e.g. hide)
        except xerror.XError:
            return
        self.pend = {'key': key, 't': t, 'menu': False}
        try:
            self.root.change_attributes(event_mask=X.SubstructureNotifyMask)   # to see a menu pop up
            self.d.flush()
        except xerror.XError:
            pass
        p = self.pend
        # let the app react to the click first (show its window, open a menu, hide it)
        QtCore.QTimer.singleShot(350, lambda: self.bring(p, 1))

    def bring(self, p, attempt):
        if self.pend is not p:
            return                      # superseded by a newer click
        key = p['key']
        try:
            if p['menu']:
                print('systray: %s icon opened a menu, staying here' % ':'.join(map(str, key[1:])), flush=True)
                return self.click_done(p)
            wins = self.app_windows(key)
            if not wins:
                if attempt == 1:        # it may still be mapping a window it had hidden
                    QtCore.QTimer.singleShot(900, lambda: self.bring(p, 2))
                    return
                return self.click_done(p)
            target = wins[0]
            cur = self.card_prop(self.root, '_NET_CURRENT_DESKTOP')
            active = self.card_prop(self.root, '_NET_ACTIVE_WINDOW')
            if target == active and self.shown_here(target, cur):
                return self.click_done(p)
            tw = self.d.create_resource_object('window', target)
            d = self.card_prop(tw, '_NET_WM_DESKTOP')
            mask = X.SubstructureRedirectMask | X.SubstructureNotifyMask
            switched = d is not None and d != ALL_DESKTOPS and d != cur
            if switched:
                # switch first: activating alone may instead bring the window here
                # (xfwm4 activate_action "bring", clientActivate)
                self.root.send_event(xevent.ClientMessage(
                    window=self.root, client_type=self.d.intern_atom('_NET_CURRENT_DESKTOP'),
                    data=(32, [d, p['t'], 0, 0, 0])), event_mask=mask)
            # source 2 = pager: honoured whatever focus-stealing prevention says
            self.root.send_event(xevent.ClientMessage(
                window=tw, client_type=self.d.intern_atom('_NET_ACTIVE_WINDOW'),
                data=(32, [2, p['t'], 0, 0, 0])), event_mask=mask)
            self.d.flush()
            QtCore.QTimer.singleShot(500, lambda: self.check_shown(key, target, cur, d if switched else None, p['t']))
        except xerror.XError as e:
            print('systray: could not bring the window: ' + repr(e), flush=True)
        self.click_done(p)

    def check_shown(self, key, target, prev, desk, t):
        """A qube app that hides its window while it is on another desktop leaves a ghost:
        Qubes' GUI daemon unmaps with a plain XUnmapWindow (xside.c, MSG_UNMAP), which the
        window manager never sees for a window it has already unmapped for the desktop
        switch, and when the window manager maps it again the daemon unmaps it at once
        ("WM tried to map, revert"). Nothing tells such a ghost apart beforehand, so if the
        window did not appear, go back to the desktop the click was made on.
        Focus is settled asynchronously (the click itself focuses the panel, Qubes' GUI
        daemon focuses the icon, the desktop switch picks a window): if the window is
        there but something else ended up focused, ask once more."""
        try:
            cur = self.card_prop(self.root, '_NET_CURRENT_DESKTOP')
            if desk is not None and cur != desk:
                return                  # the user has moved on already
            w = self.d.create_resource_object('window', target)
            try:
                shown = w.get_attributes().map_state == X.IsViewable
            except xerror.XError:
                shown = False
            if shown:
                if self.card_prop(self.root, '_NET_ACTIVE_WINDOW') != target:
                    self.root.send_event(xevent.ClientMessage(
                        window=w, client_type=self.d.intern_atom('_NET_ACTIVE_WINDOW'),
                        data=(32, [2, t, 0, 0, 0])),
                        event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
                    self.d.flush()
                return
            if desk is None:
                return                  # nothing was switched: nothing to undo
            self.root.send_event(xevent.ClientMessage(
                window=self.root, client_type=self.d.intern_atom('_NET_CURRENT_DESKTOP'),
                data=(32, [prev, X.CurrentTime, 0, 0, 0])),
                event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            self.d.flush()
            print('systray: %s window 0x%x did not appear (its app hid it), back to desktop %d'
                  % (':'.join(map(str, key[1:])), target, prev + 1), flush=True)
        except Exception as e:          # never let a Qt slot raise
            print('systray: check_shown: ' + repr(e), flush=True)

    def click_done(self, p):
        if self.pend is p:
            self.pend = None
            try:
                self.root.change_attributes(event_mask=0)
                self.d.flush()
            except xerror.XError:
                pass

    # ------------------------------------------------------------ layout
    def visible(self):
        return [ic for ic in self.icons.values() if ic.mapped]

    def offset(self, ic):
        return max(0, (self.cell - ic.w) // 2), max(0, (self.cell - ic.h) // 2)

    def place(self, ic):
        x, y = self.offset(ic)
        try:
            ic.xwin.configure(x=x, y=y)
            self.d.flush()
        except xerror.XError:
            pass

    def layout(self, x0, y0, rows):
        """Put the visible icons column by column; returns the number of columns."""
        vis = sorted(self.visible(), key=lambda ic: ic.wid)
        rows = max(1, rows)
        for i, ic in enumerate(vis):
            c, r = divmod(i, rows)
            ic.cell.move(x0 + c * self.cell, y0 + r * self.cell)
            ic.cell.raise_()
        return (len(vis) + rows - 1) // rows

    def move_to(self, container):
        """Move every icon into new cells inside `container` (re-embedding on Qt's
        connection, like docking), e.g. between the full panel and the minimized strip."""
        if container is self.container:
            return
        self.container = container
        for ic in list(self.icons.values()):
            new = _Cell(self, container)
            new.ic = ic
            new.setAttribute(QtCore.Qt.WA_NativeWindow)
            new.setFixedSize(self.cell, self.cell)
            nid = int(new.winId())
            old, ic.cell = ic.cell, new
            try:
                self.d.create_resource_object('window', nid).change_attributes(background_pixel=self.bg_pixel())
                self.d.flush()
                x, y = self.offset(ic)
                if self.qx.ok():
                    self.qx.reparent(ic.wid, nid, x, y, True)
                else:
                    ic.xwin.reparent(self.d.create_resource_object('window', nid), x, y)
                    self.d.sync()
                if self.clicks is not None:
                    self.clicks.grab(nid)
            except xerror.XError:
                pass
            new.setVisible(ic.mapped)
            self.evacuate(ic, old)      # only acts if the move above failed
            old.deleteLater()
        self.changed.emit()

    # ------------------------------------------------------------ colours
    def color(self):
        return self.container.trayColor()

    def bg_pixel(self):
        if self.keying:
            return 0xffffff     # icons draw on white (as qube icons arrive); we take it out
        c = self.color()
        return (c.red() << 16) | (c.green() << 8) | c.blue()


    def recolor(self):
        for ic in self.icons.values():
            ic.cell.update()
            try:
                self.d.create_resource_object('window', int(ic.cell.winId())).change_attributes(
                    background_pixel=self.bg_pixel())
                ic.xwin.clear_area(0, 0, 0, 0, True)     # let ParentRelative icons repaint
            except xerror.XError:
                pass
        self.d.flush()


class TrayArea(PicButton):
    """The tray column body: a sunken well in the panel colour holding the icon matrix.
    Duck-types PicButton for VBox (w0/h0 in unscaled panel units)."""
    MARGIN = 3

    def __init__(self, opts, panel, parent):
        super().__init__('pagerspacerleftlauncher', 'pagerspacerleftlauncher', 'empty', opts, parent)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, False)
        import Globals
        self.G = Globals
        self.opts, self.panel = opts, panel
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.h0 = Globals.IMG['pagerspacerleftdrawer'].img.height() + Globals.IMG['pagerspacerleftlauncher'].img.height()
        self.w0 = 12
        self.tray = None
        self._last = None
        self.setToolTip('')

    def start(self):
        if self.tray is None:
            self.tray = SysTray(self)
            self.tray.changed.connect(self.relayout)
            QtWidgets.QApplication.instance().aboutToQuit.connect(self.tray.release)
            self.relayout()

    def _c(self, k):
        return QtGui.QColor(self.G.colorshash['%s_color_%d' % (k, int(self.opts.panelcolor))])

    def trayColor(self):
        # icons sit on the panel colour; qube icons lose the white background the Qubes
        # agent gives them. Without Composite that isn't possible: then a white well,
        # into which those white backgrounds disappear
        if self.tray is not None and not self.tray.keying:
            return QtGui.QColor('#ffffff')
        return self._c('bg')

    def rows(self):
        cell = self.tray.cell if self.tray else 26
        return max(1, (self.height() - 2 * self.MARGIN) // cell)

    def relayout(self):
        if self.tray is None or self.tray.container is not self:
            return
        cell, rows = self.tray.cell, self.rows()
        y0 = (self.height() - rows * cell) // 2
        cols = self.tray.layout(self.MARGIN, y0, rows)
        want = (max(1, cols) * cell + 2 * self.MARGIN) / float(self.G.scalefactor)
        if abs(want - self.w0) > 0.5:
            self.w0 = want
            QtCore.QTimer.singleShot(0, self.panel.trayResized)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        bg = self.trayColor()
        if self.tray is not None and self._last is not None and bg != self._last:
            self.tray.recolor()
        self._last = bg
        p.fillRect(self.rect(), self._c('bg'))
        r = self.rect().adjusted(1, 1, -2, -2)
        p.fillRect(r, bg)
        for i, (top, bot) in enumerate(((self._c('bs'), self._c('bg')),)):
            p.setPen(top)
            p.drawLine(r.topLeft(), r.topRight()); p.drawLine(r.topLeft(), r.bottomLeft())
            p.setPen(bot)
            p.drawLine(r.bottomLeft(), r.bottomRight()); p.drawLine(r.topRight(), r.bottomRight())
        p.end()
