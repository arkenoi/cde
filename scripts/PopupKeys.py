#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Global Xfce keyboard shortcuts while a panel menu is open.

An open Qt menu (any QMenu, or a window with the Qt::Popup flag) holds an X keyboard
grab, so the passive key grabs behind Xfce's shortcuts (xfwm4's /xfwm4/custom and
xfsettingsd's /commands/custom in the xfce4-keyboard-shortcuts channel) cannot fire:
every key goes to the menu, which ignores what it doesn't use. One application-wide
event filter, active only while a popup is open, hands those keys back:

  - Ctrl, Alt or Super pressed: close the menu(s) at once, so the rest of the chord
    reaches the X server ungrabbed and xfwm4 / xfsettingsd handle it natively (with
    their own grabs, e.g. Alt+Tab cycling). Shift doesn't close (menus use it).
  - a key bound by Xfce (read from xfconf), Print or an XF86 key (media, brightness,
    ...) that still reaches the menu: swallowed, and on its release the menus close
    and the key is replayed to the X server with XTest, with the modifiers it was
    pressed with, so whoever grabs it gets it. Print and XF86 keys are replayed even
    when xfconf doesn't list them (volume or power daemons grab those); if nobody does,
    such a key goes to the focused window, as it would with no menu open. Other keys
    (a plain Ctrl+letter, say) are never replayed, so none ends up in a qube's window
    unasked; a key pressed fast in the same burst as Ctrl/Alt/Super is replayed when
    the menu closes, as its release never reaches the menu.
  - a bare Super binding: replayed on Super's release if no other key came between.
  - a shortcut whose command opens one of our own Qubes menus only closes the menu.

Without XTEST a matched command shortcut is run directly; an xfwm4 action then needs
a second press. SPDX-License-Identifier: MIT
"""
import ctypes
import os
import re
import shlex
import subprocess
import threading
import time

from PyQt5 import QtCore, QtWidgets

SHIFT, LOCK, CONTROL, MOD1, MOD2, MOD3, MOD4, MOD5 = (1 << i for i in range(8))
RELEVANT = SHIFT | CONTROL | MOD1 | MOD4
ACCEL_MODS = {'primary': CONTROL, 'control': CONTROL, 'ctrl': CONTROL, 'alt': MOD1, 'mod1': MOD1,
              'shift': SHIFT, 'super': MOD4, 'mod4': MOD4, 'meta': MOD4, 'hyper': MOD4}
Qt = QtCore.Qt
CLOSE_KEYS = {Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_Super_L, Qt.Key_Super_R,
              Qt.Key_Hyper_L, Qt.Key_Hyper_R}
SUPER_KEYS = {Qt.Key_Super_L, Qt.Key_Super_R, Qt.Key_Meta}
#: keys a menu uses itself: never taken from it unless Ctrl, Alt or Super is held
MENU_KEYS = {Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End,
             Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape,
             Qt.Key_Space, Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Select, Qt.Key_Menu}
#: xfwm4 "bindings" that are only used inside its own move/resize/cycle modes
XFWM4_MODE_KEYS = {'up_key', 'down_key', 'left_key', 'right_key', 'cancel_key'}
XK_PRINT = 0xff61
REFRESH_S = 30
DEBUG = bool(os.environ.get('CDE_POPUPKEYS_DEBUG'))
#: monotonic time menus were last closed for a shortcut (hover-opened menus check it,
#: so the pointer still resting on their entry doesn't open them again at once)
closed_at = 0.0


def recently_closed(s=1.5):
    return time.monotonic() - closed_at < s


def close_all_popups():
    global closed_at
    if QtWidgets.QApplication.activePopupWidget() is not None:
        closed_at = time.monotonic()
    for _ in range(16):
        w = QtWidgets.QApplication.activePopupWidget()
        if w is None:
            return
        w.close()


class _QtConn:
    """Flush / round trip on Qt's own X connection, so its ungrab has reached the
    server before anything is sent on another connection (requests on different
    connections are not ordered)."""
    def __init__(self):
        self.c = None
        try:
            from PyQt5.QtX11Extras import QX11Info
            try:
                from PyQt5 import sip
            except ImportError:
                import sip
            self.c = ctypes.c_void_p(sip.unwrapinstance(QX11Info.connection()))
            L = self.lib = ctypes.CDLL('libxcb.so.1')
            self.libc = ctypes.CDLL(None)
            L.xcb_get_input_focus.argtypes = [ctypes.c_void_p]
            L.xcb_get_input_focus.restype = ctypes.c_uint
            L.xcb_get_input_focus_reply.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
            L.xcb_get_input_focus_reply.restype = ctypes.c_void_p
            L.xcb_flush.argtypes = [ctypes.c_void_p]
            self.libc.free.argtypes = [ctypes.c_void_p]
        except Exception:
            self.c = None

    def sync(self):
        if self.c is None:
            QtWidgets.QApplication.processEvents()    # Qt flushes while processing events
            time.sleep(0.05)
            return
        r = self.lib.xcb_get_input_focus_reply(self.c, self.lib.xcb_get_input_focus(self.c), None)
        if r:
            self.libc.free(r)


def parse_accel(accel):
    """GTK accelerator ('<Primary><Alt>t', 'Print') -> (X modifier mask, key name)."""
    mods = 0
    for m in re.findall(r'<([^>]+)>', accel):
        mods |= ACCEL_MODS.get(m.lower(), 0)
    return mods, re.sub(r'<[^>]+>', '', accel)


class Bindings:
    """Xfce's custom shortcuts as {(keycode, mask): (kind, value)}, kind 'command'
    or 'xfwm4'; loaded in the background, refreshed now and then."""
    def __init__(self):
        self.map, self.when, self.busy = {}, 0.0, False
        self.lock = threading.Lock()

    def get(self):
        if time.monotonic() - self.when > REFRESH_S and not self.busy:
            self.busy = True
            threading.Thread(target=self._load, name='popupkeys-xfconf', daemon=True).start()
        with self.lock:
            return self.map

    def _load(self):
        try:
            out = subprocess.run(['xfconf-query', '-c', 'xfce4-keyboard-shortcuts', '-lv'],
                                 capture_output=True, text=True, timeout=3).stdout
            from Xlib import XK, display
            try:
                XK.load_keysym_group('xf86')
            except Exception:
                pass
            d = display.Display()     # own connection: this runs in a thread; fresh keymap
            m = {}
            for line in out.splitlines():
                mo = re.match(r'/(commands|xfwm4)/custom/(\S+)\s+(.*)$', line)
                if not mo or mo.group(2) == 'override' or not mo.group(3).strip():
                    continue
                if mo.group(1) == 'xfwm4' and mo.group(3).strip() in XFWM4_MODE_KEYS:
                    continue
                mods, name = parse_accel(mo.group(2))
                ks = (XK.string_to_keysym(name)
                      or (name.startswith('XF86') and XK.string_to_keysym('XF86_' + name[4:]))
                      or XK.string_to_keysym(name.lower()))     # python-xlib spells XF86_Foo
                if not ks:
                    continue
                for kc, _ in d.keysym_to_keycodes(ks):
                    m.setdefault((kc, mods), ('command' if mo.group(1) == 'commands' else 'xfwm4',
                                              mo.group(3).strip()))
            d.close()
            with self.lock:
                self.map = m
        except Exception:
            pass
        finally:
            self.when = time.monotonic()
            self.busy = False


def _own_menu(b):
    """A shortcut whose command opens one of our Qubes menus: it only closes the menu."""
    return b is not None and b[0] == 'command' and 'QubesMenu.py' in b[1]


class PopupKeyFilter(QtCore.QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._d = None
        self.qt = _QtConn()
        self.bindings = Bindings()
        self.bindings.get()                  # start loading now
        self.held = None                     # (keycode, mask) swallowed, replayed on release
        self.bare = None                     # Super keycode with a bare-Super binding
        self.last = None

    def disp(self):
        if self._d is None:
            from Xlib import display
            self._d = display.Display()
        return self._d

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t != QtCore.QEvent.KeyPress and t != QtCore.QEvent.KeyRelease:
            return False
        popup = QtWidgets.QApplication.activePopupWidget()
        if popup is None:
            self.held = self.bare = None
            return False
        if self.held and not self._alive(self.held[2]):
            self.held = None                  # its menu closed some other way (Esc, click)
        kc, key = ev.nativeScanCode(), ev.key()
        mask = ev.nativeModifiers() & RELEVANT
        if DEBUG:
            print('PopupKeys:', 'press' if t == QtCore.QEvent.KeyPress else 'release', 'kc', kc,
                  'key', hex(key), 'mask', mask, 'ks', hex(ev.nativeVirtualKey()), 'repeat', ev.isAutoRepeat(),
                  'bound', self.bindings.map.get((kc, mask)), 'held', self.held and self.held[:2], flush=True)
        ident = (t, kc, ev.timestamp())
        if ident == self.last:                # the same event, propagated to a parent
            return True
        if ev.isAutoRepeat():
            return self.held is not None and self.held[0] == kc
        if t == QtCore.QEvent.KeyRelease:
            if self.held and self.held[0] == kc:
                self.last = ident
                held, self.held = self.held, None
                QtCore.QTimer.singleShot(0, lambda: self.replay(held[0], held[1]))
                return True
            if self.bare == kc:
                self.last = ident
                self.bare = None
                QtCore.QTimer.singleShot(0, lambda: self.replay(kc, 0))
                return True
            return False
        # KeyPress
        binds = self.bindings.get()
        if key in CLOSE_KEYS:
            self.last = ident
            self.bare = None
            b = binds.get((kc, 0)) if key in SUPER_KEYS else None
            if b is not None and not _own_menu(b):
                self.bare = kc                # wait: Super alone, or Super + key?
                return True
            QtCore.QTimer.singleShot(0, self.close_now)
            return True
        self.bare = None
        if not mask & (CONTROL | MOD1 | MOD4):
            if key in MENU_KEYS or (ev.text() and ev.text().isprintable()):
                return False                  # the menu's own keys (navigation, mnemonics)
        b = binds.get((kc, mask))
        ks = ev.nativeVirtualKey()
        if b is not None or ks == XK_PRINT or 0x1008ff00 <= ks <= 0x1008ffff:
            self.last = ident
            if _own_menu(b):
                QtCore.QTimer.singleShot(0, self.close_now)   # our own menu's key: just close
            else:
                self.held = (kc, mask, popup)
            return True
        return False

    @staticmethod
    def _alive(w):
        try:
            return w.isVisible()
        except RuntimeError:                  # its C++ object is gone
            return False

    def close_now(self):
        """Close for Ctrl/Alt/Super. A bound key swallowed in the same burst (typed
        fast, before the close ran) is replayed now: its release won't reach us."""
        held, self.held, self.bare = self.held, None, None
        close_all_popups()
        self.qt.sync()
        if held:
            self.replay(held[0], held[1])

    def replay(self, kc, mask):
        """Close the menus, then press kc with `mask` down via XTest."""
        close_all_popups()
        self.qt.sync()
        try:
            d = self.disp()
            if not d.has_extension('XTEST'):
                raise RuntimeError('no XTEST')
            from Xlib import X
            from Xlib.ext import xtest
            down = d.screen().root.query_pointer().mask
            pressed = []
            mm = d.get_modifier_mapping()
            for bit in range(8):
                if mask & (1 << bit) and not down & (1 << bit):
                    codes = [c for c in mm[bit] if c]
                    if codes:
                        xtest.fake_input(d, X.KeyPress, codes[0])
                        pressed.append(codes[0])
            xtest.fake_input(d, X.KeyPress, kc)
            xtest.fake_input(d, X.KeyRelease, kc)
            for c in reversed(pressed):
                xtest.fake_input(d, X.KeyRelease, c)
            d.sync()
        except Exception:
            b = self.bindings.get().get((kc, mask))
            if b and b[0] == 'command':
                try:
                    subprocess.Popen(shlex.split(b[1]), start_new_session=True, cwd=os.path.expanduser('~'), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    pass


_filter = None


def install(app):
    """Install once per process (after the QApplication exists)."""
    global _filter
    if _filter is None:
        try:
            _filter = PopupKeyFilter(app)
            app.installEventFilter(_filter)
        except Exception as e:
            print('PopupKeys: not installed (%r)' % (e,))
    return _filter
