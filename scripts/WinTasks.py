#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""Running windows for the CDE panel: list them the way a task list does, and
activate / minimize / maximize / close them the way a pager should (EWMH).

Activation switches to the window's workspace FIRST (xfwm4's default would pull
the window to the current workspace) and sends _NET_ACTIVE_WINDOW as a pager
(source 2) with a real X timestamp (0 makes xfwm4 treat it as an application's
request and may only flash the window). The timestamp comes from
PyQt5.QtX11Extras; without it the requests carry CurrentTime.

Window properties are whatever the applications put there, so they are read
defensively: lists only as 32-bit values of the expected type, titles bounded in
length and cleaned of control and bidi characters, tooltips never rendered as
rich text, _NET_WM_ICON read in bounded pieces (an application may store several
2048x2048 icons), and a window that misbehaves or vanishes mid-read is skipped.
"""
import array
import functools
import html
import os
import socket
import time
import unicodedata

from PyQt5 import QtCore, QtGui
from Xlib import X, Xatom, display as xdisplay
from Xlib.protocol import event as xevent

STICKY = 0xFFFFFFFF     # _NET_WM_DESKTOP of a window shown on all workspaces
TITLE_MAX_BYTES = 1024  # bytes of a title property read at most

_d = None
_atoms = {}


def _disp():
    global _d
    if _d is None:
        _d = xdisplay.Display()
    return _d


def _atom(name):
    if name not in _atoms:
        _atoms[name] = _disp().intern_atom(name)
    return _atoms[name]


def _ints(w, name, typ=Xatom.CARDINAL):
    """A list property of type `typ` in 32-bit format as a list of ints; None if it
    is missing, of another type or format, or the window is gone."""
    try:
        p = w.get_full_property(_atom(name), typ)
    except Exception:       # XError; python-xlib raises AttributeError/TypeError when the
        return None         # property is deleted or changes type between its two reads
    if p is None or p.format != 32 or p.property_type != typ:
        return None
    try:
        return [int(v) for v in p.value]
    except (TypeError, ValueError):
        return None


def _atom_list(w, name):
    return _ints(w, name, Xatom.ATOM) or []


def _text(w, name):
    """A text property (8-bit format), at most TITLE_MAX_BYTES of it, or None."""
    try:
        p = w.get_property(_atom(name), X.AnyPropertyType, 0, TITLE_MAX_BYTES // 4)
    except Exception:
        return None
    if p is None or p.format != 8:
        return None
    v = p.value
    if isinstance(v, str):
        return v
    try:
        return bytes(v).decode('latin-1' if p.property_type == Xatom.STRING else 'utf-8', 'replace')
    except Exception:
        return None


ICON_MAX_PX = 256       # bigger _NET_WM_ICON entries are skipped
ICON_MAX_ENTRIES = 16   # entries looked at per window


def read_icon(w, atom, want=16):
    """Window w's _NET_WM_ICON entry closest to `want` px (>=), as a QImage, or None.
    Only the 2-word entry headers and the one chosen entry are fetched, entries over
    ICON_MAX_PX are skipped, at most ICON_MAX_ENTRIES entries are looked at, and the
    pixels are copied without per-pixel Python work."""
    best, off = None, 0
    try:
        for _ in range(ICON_MAX_ENTRIES):
            h = w.get_property(atom, Xatom.CARDINAL, off, 2)
            if h is None or h.format != 32 or len(h.value) < 2:
                break
            wd, ht = int(h.value[0]), int(h.value[1])
            if wd <= 0 or ht <= 0 or wd * ht * 4 > h.bytes_after:
                break                                   # bad or truncated entry
            if wd <= ICON_MAX_PX and ht <= ICON_MAX_PX and (
                    best is None or (best[0] < want and wd > best[0]) or (want <= wd < best[0])):
                best = (wd, ht, off + 2)
            if wd * ht * 4 == h.bytes_after:
                break                                   # that was the last entry
            off += 2 + wd * ht
        if best is None:
            return None
        wd, ht, off = best
        p = w.get_property(atom, Xatom.CARDINAL, off, wd * ht)
        if p is None or p.format != 32 or len(p.value) != wd * ht:
            return None                                 # changed meanwhile
        v = p.value
        if isinstance(v, array.array) and v.itemsize == 4:
            buf = v.tobytes()
        else:
            buf = array.array('I', (x & 0xffffffff for x in v)).tobytes()
    except Exception:
        return None
    return QtGui.QImage(buf, wd, ht, wd * 4, QtGui.QImage.Format_ARGB32).copy()


def icon_of(wid, want=16):
    """The window's _NET_WM_ICON closest to `want` px (>=), as a QImage, or None."""
    return read_icon(_disp().create_resource_object('window', wid), _atom('_NET_WM_ICON'), want)


class Win(object):
    """One task-list window."""
    __slots__ = ('wid', 'inst', 'cls', 'title', 'desk', 'hidden', 'maximized', '_icon')

    def icon(self, want=16):
        """The window's icon, read on first use only."""
        if self._icon is None:
            self._icon = icon_of(self.wid, want) or False
        return self._icon or None

    def label(self):
        """Title for display: cleaned, else the window class."""
        return clean_title(self.title) or clean_title(self.cls)


_BLANKS = frozenset('\u115f\u1160\u3164\uffa0\u2800\u17b4\u17b5')   # fillers that draw as nothing
_BIDI = frozenset('\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e'
                  '\u2066\u2067\u2068\u2069')            # marks, embeddings, overrides, isolates


MAX_MARKS = 4


def clean_title(s, limit=200):
    """Window titles are any text an application chooses. Control characters (Cc),
    bidi marks/embeddings/overrides/isolates, separators (line, paragraph, odd spaces)
    and blank fillers become a space, runs of whitespace one space. Joiners (ZWJ/ZWNJ),
    variation selectors, private-use glyphs (icon fonts) and everything else are kept.
    At most MAX_MARKS combining marks per base character (enough for Hebrew, Thai,
    Tibetan or Devanagari clusters; endless stacks paint over neighbouring rows), none
    at the start. The length is capped."""
    out, marks = [], 0
    for ch in (s or '')[:4 * limit]:
        cat = unicodedata.category(ch)
        if cat == 'Cc' or cat[0] == 'Z' or ch in _BIDI or ch in _BLANKS:
            out.append(' ')
            marks = 0
        elif cat[0] == 'M':
            if out and out[-1] != ' ' and marks < MAX_MARKS:
                out.append(ch)
                marks += 1
        else:
            out.append(ch)
            marks = 0
    return ' '.join(''.join(out).split())[:limit]


def elide_px(text, px, font=None):
    """Elide by width in pixels (character caps do not bound wide glyphs)."""
    fm = QtGui.QFontMetrics(font if font is not None else QtGui.QFont())
    return fm.elidedText(text, QtCore.Qt.ElideRight, px)


def plain_tooltip(s):
    """Tooltip text for a window title: Qt renders a tooltip that looks like HTML as
    rich text (markup, <img src=...> file reads), so escape it, as one unwrapped line
    (callers pass cleaned, length-capped text)."""
    if not s:
        return ''
    return '<p style="white-space:pre">%s</p>' % html.escape(s)


def guarded(fn):
    """For Qt event handlers and slots: an exception is printed instead of reaching Qt
    (PyQt5 aborts the whole process on an unhandled exception there)."""
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            print('window list: %s: %r' % (fn.__name__, e))
    return run


PANEL_CLASSES = ('cdepanel', 'cdepanel.py', 'CdePanel')
_host = None


def _is_panel(w, inst, cls):
    """One of the panel's own windows (the panel, its drawers...): its WM_CLASS, or
    its _NET_WM_PID on this machine (WM_CLIENT_MACHINE)."""
    if inst in PANEL_CLASSES or cls in PANEL_CLASSES:
        return True
    pid = _ints(w, '_NET_WM_PID')
    if not pid or pid[0] != os.getpid():
        return False
    global _host
    if _host is None:
        _host = socket.gethostname()
    return _text(w, 'WM_CLIENT_MACHINE') == _host


def snapshot():
    """Windows a task list shows (no docks/desktops/skip-taskbar, not the panel's own),
    in _NET_CLIENT_LIST order. A window that vanishes or misbehaves is left out."""
    d = _disp()
    root = d.screen().root
    skip = (_atom('_NET_WM_WINDOW_TYPE_DOCK'), _atom('_NET_WM_WINDOW_TYPE_DESKTOP'))
    out = []
    for wid in _ints(root, '_NET_CLIENT_LIST', Xatom.WINDOW) or []:
        try:
            w = d.create_resource_object('window', wid)
            wmc = w.get_wm_class()
            types = _atom_list(w, '_NET_WM_WINDOW_TYPE')
            state = _atom_list(w, '_NET_WM_STATE')
            if any(t in types for t in skip) or _atom('_NET_WM_STATE_SKIP_TASKBAR') in state:
                continue
            inst, cls = (wmc or (None, None))
            if _is_panel(w, inst, cls):
                continue
            x = Win()
            x.wid = wid
            x.inst, x.cls = inst, cls
            x.title = _text(w, '_NET_WM_NAME') or _text(w, 'WM_NAME') or ''
            desk = _ints(w, '_NET_WM_DESKTOP')
            x.desk = desk[0] if desk else None
            x.hidden = _atom('_NET_WM_STATE_HIDDEN') in state
            x.maximized = (_atom('_NET_WM_STATE_MAXIMIZED_VERT') in state and
                           _atom('_NET_WM_STATE_MAXIMIZED_HORZ') in state)
            x._icon = None
        except Exception:
            continue                                    # closed meanwhile, or a bad property
        out.append(x)
    return out


def current_desktop():
    v = _ints(_disp().screen().root, '_NET_CURRENT_DESKTOP')
    return v[0] if v else 0


def active_window():
    v = _ints(_disp().screen().root, '_NET_ACTIVE_WINDOW', Xatom.WINDOW)
    return v[0] if v else 0


def root_size():
    """The whole X screen (all monitors): window positions are relative to it."""
    s = _disp().screen()
    return s.width_in_pixels, s.height_in_pixels


def focused_window():
    """The active window; while one of the panel's own windows has the focus (the panel
    takes it when it is clicked), the window that had it before: the topmost task-list
    window on the current workspace (or sticky) that is not minimized. 0: none."""
    a = active_window()
    if not a:
        return 0
    try:
        w = _disp().create_resource_object('window', a)
        wmc = w.get_wm_class()
        if not _is_panel(w, *(wmc or (None, None))):
            return a
    except Exception:
        return a
    cur = current_desktop()
    wins = {x.wid: x for x in snapshot() if not x.hidden and x.desk in (cur, STICKY)}
    for wid in reversed(_ints(_disp().screen().root, '_NET_CLIENT_LIST_STACKING', Xatom.WINDOW) or []):
        if wid in wins:
            return wid
    return 0


_usable, _usable_at = None, 0.0


def usable():
    """Whether the window lists can work here: Qt on X11 (xcb) and an EWMH window
    manager (_NET_SUPPORTING_WM_CHECK). Says why not once; a missing window manager
    is looked for again after 30 s (the panel may start first)."""
    global _usable, _usable_at
    if _usable is True or _usable == 'no-x11' or (_usable is False and time.time() - _usable_at < 30):
        return _usable is True
    first = _usable is None
    try:
        if QtGui.QGuiApplication.platformName() != 'xcb':
            _usable = 'no-x11'
            print('window lists: not on X11 (%s), workspace preview and window switcher off'
                  % QtGui.QGuiApplication.platformName())
            return False
        ok = bool(_ints(_disp().screen().root, '_NET_SUPPORTING_WM_CHECK', Xatom.WINDOW))
    except Exception:
        ok = False
    _usable, _usable_at = ok, time.time()
    if not ok and first:
        print('window lists: no EWMH window manager, workspace preview and window switcher off for now')
    return ok


_warned_ts = False


def _timestamp():
    global _warned_ts
    try:
        from PyQt5.QtX11Extras import QX11Info
        return QX11Info.appUserTime() or QX11Info.appTime() or X.CurrentTime
    except Exception:
        if not _warned_ts:
            _warned_ts = True
            print('window lists: PyQt5.QtX11Extras missing, window requests go without a timestamp')
        return X.CurrentTime


def _send(win, typ, data):
    d = _disp()
    ev = xevent.ClientMessage(window=win, client_type=_atom(typ), data=(32, (list(data) + [0] * 5)[:5]))
    d.screen().root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
    d.flush()


def activate(wid):
    """Switch to the window's workspace, restore it if minimized, raise and focus it."""
    d = _disp()
    root = d.screen().root
    w = d.create_resource_object('window', wid)
    desk = _ints(w, '_NET_WM_DESKTOP')                  # re-read: it may have moved or gone
    if not desk:
        return False
    ts = _timestamp()
    if desk[0] != STICKY and desk[0] != current_desktop():
        _send(root, '_NET_CURRENT_DESKTOP', [desk[0], ts])
    _send(w, '_NET_ACTIVE_WINDOW', [2, ts, active_window()])
    return True


def minimize(wid):
    _send(_disp().create_resource_object('window', wid), 'WM_CHANGE_STATE', [3])    # IconicState


def toggle_maximize(wid, on):
    _send(_disp().create_resource_object('window', wid), '_NET_WM_STATE',
          [1 if on else 0, _atom('_NET_WM_STATE_MAXIMIZED_VERT'), _atom('_NET_WM_STATE_MAXIMIZED_HORZ'), 2])


def close(wid):
    _send(_disp().create_resource_object('window', wid), '_NET_CLOSE_WINDOW', [_timestamp(), 2])


# ------------------------------------------------------------------ Qt
def style_menu(m):
    """Give a menu the panel's menu look (its style sheet), as the panel's own menus
    have; a menu not parented to the panel does not inherit it."""
    try:
        import Globals
        m.setStyleSheet(Globals.cdepanel.styleSheet())
    except Exception:
        pass


def window_menu(parent, w, pos):
    """Right-click menu for window w (a Win): Restore/Minimize, Maximize/Unmaximize,
    Close, in the panel's menu style. Returns True if an item was chosen."""
    from PyQt5 import QtWidgets
    m = QtWidgets.QMenu(parent)
    style_menu(m)
    a_min = m.addAction('Restore' if w.hidden else 'Minimize')
    a_max = m.addAction('Unmaximize' if w.maximized else 'Maximize')
    m.addSeparator()
    a_close = m.addAction('Close')
    act = m.exec_(pos)
    wid = w.wid
    if act is a_min:
        if w.hidden:
            QtCore.QTimer.singleShot(0, guarded(lambda: activate(wid)))   # after the menu grab is gone
        else:
            minimize(wid)
    elif act is a_max:
        toggle_maximize(wid, not w.maximized)
    elif act is a_close:
        close(wid)
    return act is not None


# ------------------------------------------------------------------ Qt menu rows
MENU_MAX_ROWS = 200     # window rows a menu gets at most (their icons are read when it opens)


def row_icon(w, size=16):
    """The window's icon for a menu row, or a small window glyph."""
    pm = QtGui.QPixmap(size, size)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    img = w.icon(size)
    if img is not None:
        p.drawImage(QtCore.QRect(0, 0, size, size), img)
    else:
        p.fillRect(1, 2, size - 2, size - 4, QtGui.QColor('#e0e0e0'))
        p.fillRect(1, 2, size - 2, 3, QtGui.QColor('#808080'))
        p.setPen(QtGui.QColor('#000000'))
        p.drawRect(1, 2, size - 3, size - 5)
    p.end()
    return QtGui.QIcon(pm)


def add_window_rows(menu, wins, current, desk_name=None, width=360, max_rows=MENU_MAX_ROWS):
    """Menu rows for `wins` ([Win]): the windows on workspace `current` (0-based) and
    the sticky ones first, then, after a separator, the other workspaces' windows with
    the workspace's name (desk_name(desk), else its number) on the right.
    Each row: the window's icon, a filled square (an empty one: minimized) and the
    cleaned title, elided to `width` px. At most max_rows rows, then a disabled
    '... and N more windows' row. Returns the window rows' actions; each carries the
    window id in its property 'x11win'."""
    here = [w for w in wins if w.desk in (current, STICKY)]
    other = sorted((w for w in wins if w.desk is not None and w.desk not in (current, STICKY)),
                   key=lambda w: w.desk)
    shown = (here + other)[:max_rows]
    acts = []
    for group in (here, other):
        if group is other and other and acts and len(acts) < len(shown):
            menu.addSeparator()
        for w in group:
            if len(acts) >= len(shown):
                break
            label = ('\u25a1 ' if w.hidden else '\u25a0 ') + \
                elide_px(w.label(), width, menu.font()).replace('&', '&&')
            if group is other:
                label += '\t' + (desk_name(w.desk) if desk_name else str(w.desk + 1)).replace('&', '&&')
            a = menu.addAction(row_icon(w), label)
            a.setProperty('x11win', int(w.wid))
            acts.append(a)
    more = len(here) + len(other) - len(shown)
    if more > 0:
        menu.addAction('\u2026 and %d more windows' % more).setEnabled(False)
    return acts
