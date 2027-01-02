#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Running windows for the CDE panel: list them, match them to menu entries
(qube-aware), and activate / minimize / close them the way a pager should.

Window identity in Qubes dom0 (from qubes-gui-daemon xside.c):
  - _QUBES_VMNAME is written by the GUI daemon; a qube cannot fake it. No such
    property = a dom0 window.
  - WM_CLASS of a qube window is forced to ("<qube>:<instance>", "<qube>:<class>").
    A window whose class the qube never set keeps the daemon's fallback
    (<qube>, <qube>): its qube is known, its app is not.
  - nothing else about the app (pid, role, desktop file) reaches dom0.
So the qube is always exact; the app is the best match of the window class
against the menu entries' X-Qubes-AppName / StartupWMClass / name, refusing ties.
Every window that matches no entry stays listed under its qube ("Other windows"),
so a bad guess can never hide a window.

Activation switches to the window's workspace FIRST (xfwm4's default would pull
the window to the current workspace) and sends _NET_ACTIVE_WINDOW as a pager
(source 2) with a real X timestamp (0 makes xfwm4 treat it as an app request).
SPDX-License-Identifier: MIT
"""
import array
import html
import os
import re
import unicodedata
import time

from PyQt5 import QtCore, QtGui
from Xlib import X, Xatom, display as xdisplay, error as xerror
from Xlib.protocol import event as xevent

import KdeWindows

STICKY = 0xFFFFFFFF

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


def _prop(w, name, typ=X.AnyPropertyType):
    try:
        p = w.get_full_property(_atom(name), typ)
        return p.value if p is not None else None
    except xerror.XError:
        return None


def _text(w, name):
    v = _prop(w, name)
    if v is None:
        return None
    return v.decode('utf-8', 'replace') if isinstance(v, bytes) else str(v)


ICON_MAX_PX = 256       # bigger _NET_WM_ICON entries are skipped (a qube may send up to 2048x2048)
ICON_MAX_ENTRIES = 16   # entries looked at per window


def read_icon(w, atom, want=16):
    """Window w's _NET_WM_ICON entry closest to `want` px (>=), as a QImage, or None.
    The property is qube-controlled (qubes.WindowIconUpdater stores up to 2048x2048), so
    only the 2-word entry headers and the one chosen entry are fetched, entries over
    ICON_MAX_PX are skipped and the pixels are copied without per-pixel Python work."""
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
    except xerror.XError:
        return None
    if p is None or p.format != 32 or len(p.value) != wd * ht:
        return None                                     # changed meanwhile
    v = p.value
    if isinstance(v, array.array) and v.itemsize == 4:
        buf = v.tobytes()
    else:
        buf = array.array('I', (x & 0xffffffff for x in v)).tobytes()
    return QtGui.QImage(buf, wd, ht, wd * 4, QtGui.QImage.Format_ARGB32).copy()


def icon_of(wid, want=16):
    """The window's _NET_WM_ICON closest to `want` px (>=), as a QImage, or None."""
    return read_icon(_disp().create_resource_object('window', wid), _atom('_NET_WM_ICON'), want)


class Win(object):
    """One task-list window."""
    __slots__ = ('wid', 'vm', 'inst', 'cls', 'title', 'desk', 'hidden', 'maximized',
                 'color', 'transient_for', '_icon')

    def icon(self, want=16):
        if self._icon is None:
            self._icon = icon_of(self.wid, want) or False
        return self._icon or None

    def label(self, with_vm=True):
        """Title for display: '[qube] title' (the frame's prefix), qube text is untrusted."""
        t = clean_title(self.title)
        # a row shown without its prefix (the list's own qube) whose title starts with
        # '[' gets the prefix anyway: a qube must not write a '[other] ...' look-alike
        if self.vm and (with_vm or t.startswith('[')):
            return '[%s] %s' % (self.vm, t)
        return t


_BLANKS = frozenset('\u115f\u1160\u3164\uffa0\u2800\u034f\u17b4\u17b5'
                    '\u180b\u180c\u180d\u180e\u180f')   # letters/symbols that draw as nothing


def clean_title(s, limit=200):
    """Titles come from qubes (any UTF-8 when guid allows UTF-8 titles): keep letters,
    marks, numbers, punctuation, symbols and plain spaces only. Control, format (bidi,
    zero-width), line/paragraph separators, private-use, unassigned and blank-drawing
    characters become a space, runs of whitespace one space. At most two combining marks
    per base character (stacked marks paint over neighbouring rows), none at the start
    (they would attach to the trusted prefix before it). The length is capped."""
    out, marks = [], 0
    for ch in (s or ''):
        cat = unicodedata.category(ch)
        if cat[0] in 'CZ' or ch in _BLANKS:
            out.append(' ')
            marks = 0
        elif cat[0] == 'M':
            if out and out[-1] != ' ' and marks < 2:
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
    """Tooltip text for a qube-supplied string: Qt renders a tooltip that looks like HTML
    as rich text (markup, <img src=...> file reads), so escape it, as one unwrapped line
    (callers pass cleaned, length-capped text)."""
    if not s:
        return ''
    return '<p style="white-space:pre">%s</p>' % html.escape(s)


def snapshot():
    """Windows a task list shows (no docks/desktops/skip-taskbar, not the panel's own),
    in _NET_CLIENT_LIST order."""
    d = _disp()
    root = d.screen().root
    skip = (_atom('_NET_WM_WINDOW_TYPE_DOCK'), _atom('_NET_WM_WINDOW_TYPE_DESKTOP'))
    out = []
    for wid in _prop(root, '_NET_CLIENT_LIST') or []:
        w = d.create_resource_object('window', wid)
        try:
            wmc = w.get_wm_class()
            tf = w.get_wm_transient_for()
        except xerror.XError:
            continue                                    # closed meanwhile
        types = _prop(w, '_NET_WM_WINDOW_TYPE') or []
        state = _prop(w, '_NET_WM_STATE') or []
        if any(t in types for t in skip) or _atom('_NET_WM_STATE_SKIP_TASKBAR') in state:
            continue
        x = Win()
        x.wid = wid
        x.vm = _text(w, '_QUBES_VMNAME') or None
        inst, cls = (wmc or (None, None))
        if x.vm:
            p = x.vm + ':'
            if inst and cls and inst.startswith(p) and cls.startswith(p):
                inst, cls = inst[len(p):], cls[len(p):]
            else:
                inst = cls = None                       # the daemon's (vm, vm) fallback: app unknown
        x.inst, x.cls = inst, cls
        if x.vm is None and 'cdepanel' in ('%s %s' % (inst, cls)).lower():
            continue                                    # the panel's own windows (drawers...)
        x.title = _text(w, '_NET_WM_NAME') or _text(w, 'WM_NAME') or ''
        desk = _prop(w, '_NET_WM_DESKTOP')
        x.desk = desk[0] if desk else None
        x.hidden = _atom('_NET_WM_STATE_HIDDEN') in state
        x.maximized = (_atom('_NET_WM_STATE_MAXIMIZED_VERT') in state and
                       _atom('_NET_WM_STATE_MAXIMIZED_HORZ') in state)
        col = _prop(w, '_QUBES_LABEL_COLOR')
        x.color = QtGui.QColor((col[0] >> 16) & 255, (col[0] >> 8) & 255, col[0] & 255) if col else None
        x.transient_for = tf.id if tf else None
        x._icon = None
        out.append(x)
    return out + [w for w in KdeWindows.windows(Win.label) if not w.skip]      # KDE: those that are no X11 windows


def current_desktop():
    v = _prop(_disp().screen().root, '_NET_CURRENT_DESKTOP')
    return v[0] if v else 0


def active_window():
    for w in KdeWindows.windows(Win.label):
        if w.active:
            return w.wid
    return _active_x11()


def _active_x11():
    v = _prop(_disp().screen().root, '_NET_ACTIVE_WINDOW')
    return v[0] if v else 0


def _timestamp():
    try:
        from PyQt5.QtX11Extras import QX11Info
        return QX11Info.appUserTime() or QX11Info.appTime() or X.CurrentTime
    except Exception:
        return X.CurrentTime


def _send(win, typ, data):
    d = _disp()
    ev = xevent.ClientMessage(window=win, client_type=_atom(typ), data=(32, (list(data) + [0] * 5)[:5]))
    d.screen().root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
    d.flush()


def activate(wid):
    """Switch to the window's workspace, restore it if minimized, raise and focus it."""
    if wid < 0:
        return KdeWindows.act(wid, 'activate')
    d = _disp()
    root = d.screen().root
    w = d.create_resource_object('window', wid)
    desk = _prop(w, '_NET_WM_DESKTOP')                  # re-read: it may have moved or gone
    if desk is None:
        return False
    ts = _timestamp()
    if desk[0] != STICKY and desk[0] != current_desktop():
        _send(root, '_NET_CURRENT_DESKTOP', [desk[0], ts])
    _send(w, '_NET_ACTIVE_WINDOW', [2, ts, _active_x11()])
    return True


def minimize(wid):
    if wid < 0:
        return KdeWindows.act(wid, 'minimize')
    _send(_disp().create_resource_object('window', wid), 'WM_CHANGE_STATE', [3])    # IconicState


def toggle_maximize(wid, on):
    if wid < 0:
        return KdeWindows.act(wid, 'maximize' if on else 'unmaximize')
    _send(_disp().create_resource_object('window', wid), '_NET_WM_STATE',
          [1 if on else 0, _atom('_NET_WM_STATE_MAXIMIZED_VERT'), _atom('_NET_WM_STATE_MAXIMIZED_HORZ'), 2])


def close(wid):
    if wid < 0:
        return KdeWindows.act(wid, 'close')
    _send(_disp().create_resource_object('window', wid), '_NET_CLOSE_WINDOW', [_timestamp(), 2])


# ------------------------------------------------------------------ menu entries
SHELLS = {'env', 'sh', 'bash', 'dash', 'zsh', 'exo-open', 'xdg-open', 'gtk-launch', 'flatpak',
          'qvm-run', 'python3', 'python'}


class Entry(object):
    """What a .desktop file says about the app it launches."""
    __slots__ = ('key', 'path', 'vm', 'app_id', 'swc', 'name', 'exec0', 'launches_dispvm')


def entry_from_desktop(path):
    """Entry for a .desktop file, or None."""
    try:
        from xdg import DesktopEntry
        de = DesktopEntry.DesktopEntry(path)
    except Exception:
        return None
    if de.get('X-CDE-QubesMenu'):
        return None                                     # our Qubes menu buttons own no windows
    e = Entry()
    e.path = path
    e.key = os.path.basename(path)                      # ~/.local overrides /usr: same entry
    e.vm = de.get('X-Qubes-VmName') or None
    base = os.path.basename(path)[:-len('.desktop')] if path.endswith('.desktop') else os.path.basename(path)
    e.app_id = de.get('X-Qubes-AppName') or (base if not e.vm else '')
    swc = de.get('StartupWMClass') or ''
    if e.vm:
        # qubesappmenus writes StartupWMClass=<X-Qubes-VmName>:<class>; anything else is ignored
        swc = swc[len(e.vm) + 1:] if swc.startswith(e.vm + ':') else ''
    e.swc = swc
    e.name = de.getName() or ''
    exe = de.getExec() or ''
    e.exec0 = None
    if not e.vm:
        try:
            import shlex
            argv = [a for a in shlex.split(exe) if not a.startswith('%')]
        except ValueError:
            argv = exe.split()
        while argv and (os.path.basename(argv[0]) in SHELLS or '=' in argv[0] or argv[0].startswith('-')):
            argv = argv[1:]
        e.exec0 = os.path.basename(argv[0]) if argv else None
    e.launches_dispvm = bool(e.vm) and (base.startswith('org.qubes-os.dispvm.') or ('--dispvm=' in exe))
    if e.vm and not e.app_id:
        m = re.search(r'qubes\.StartApp\+(\S+)', exe)
        e.app_id = m.group(1) if m else ''
    return e


def _keys(inst, cls):
    ks = {}
    for tier, k in ((0, inst), (0, cls), (1, inst.rsplit('.', 1)[-1]), (1, cls.rsplit('.', 1)[-1])):
        k = (k or '').lower()
        if k and (k not in ks or ks[k] > tier):
            ks[k] = tier
    return ks


def score(e, w):
    """Lower = better match of window w to entry e; None = no match (research tiers T1..T8)."""
    inst, cls = w.inst, w.cls
    if inst is None or cls is None:
        return None
    il, cl = inst.lower(), cls.lower()
    swc = (e.swc or '').lower()
    if swc and swc in (cl, il):
        return 1 if swc == cl else 2
    aid = (e.app_id or '').lower()
    if aid and aid in (il, cl):
        return 3
    wk = _keys(inst, cls)
    last = aid.rsplit('.', 1)[-1] if aid else ''
    if last and last in wk:
        return 4 + wk[last]
    if aid and aid in wk:
        return 4 + wk[aid]
    nm = re.sub(r'\s+', '-', (e.name or '').strip().lower())
    if nm and nm in wk:
        return 6
    if e.exec0 and e.exec0.lower() in wk:
        return 7
    for k in (il, cl):
        for sep in (' ', '.', '-'):
            if sep in k and aid and k.split(sep, 1)[0] in (aid, last):
                return 8
    return None


def in_scope(e, w, disp_parent):
    """Qube scope before any class comparison: a dom0 entry only takes dom0 windows; a qube
    entry only that qube's windows; a 'new disposable' entry only windows of running
    disposables made from its template."""
    if e.vm is None or w.vm is None:
        return e.vm is None and w.vm is None
    if e.launches_dispvm:
        return disp_parent.get(w.vm) == e.vm
    return e.vm == w.vm


def resolve(w, entries, disp_parent):
    """The single best entry for window w, or None (tie or no match)."""
    best, tied = None, False
    for e in entries:
        if not in_scope(e, w, disp_parent):
            continue
        s = score(e, w)
        if s is None:
            continue
        if best is None or s < best[0]:
            best, tied = (s, e), False
        elif s == best[0] and best[1].key != e.key:
            tied = True
    return best[1] if best and not tied else None


def group(windows, entries, disp_parent=None):
    """{entry key: [windows]} and the list of windows no entry took.
    Transient windows (dialogs) follow their leader."""
    disp_parent = disp_parent or {}
    by_wid = {w.wid: w for w in windows}
    res = {}
    for w in windows:
        lead, hops = w, 0
        while lead.transient_for in by_wid and hops < 8:
            lead, hops = by_wid[lead.transient_for], hops + 1
        res[w.wid] = resolve(lead, entries, disp_parent)
    out, other = {}, []
    for w in windows:
        e = res[w.wid]
        if e is None:
            other.append(w)
        else:
            out.setdefault(e.key, []).append(w)
    return out, other


def sort_windows(ws):
    """Visible first, by workspace, then minimized."""
    return sorted(ws, key=lambda w: (w.hidden, w.desk if w.desk is not None else 99, w.title.lower()))


def where(w):
    if w.desk == STICKY:
        s = 'all'
    elif w.desk is None:
        s = ''
    else:
        s = 'WS %d' % (w.desk + 1)
    return (s + ' · min') if w.hidden else s


# ------------------------------------------------------------------ shared, cached data
APP_DIRS = [os.path.expanduser('~/.local/share/applications'), '/usr/share/applications']
_entries_cache = (None, [])
_disp_cache = (0.0, {})


def all_entries():
    """Entries for every .desktop file in the application dirs; re-read only when a
    directory changed."""
    global _entries_cache
    stamp = []
    for d in APP_DIRS:
        try:
            stamp.append(os.stat(d).st_mtime_ns)
        except OSError:
            stamp.append(None)
    if _entries_cache[0] == stamp:
        return _entries_cache[1]
    seen, ents = set(), []
    for d in APP_DIRS:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if not n.endswith('.desktop') or n in seen:
                continue
            seen.add(n)
            if n.startswith('org.qubes-os.qubes-vm-settings.'):
                continue
            e = entry_from_desktop(os.path.join(d, n))
            if e is not None:
                ents.append(e)
    _entries_cache = (stamp, ents)
    return ents


def disposable_parents(max_age=30.0):
    """{running disposable: its template} via qubesadmin (cached; {} without it)."""
    global _disp_cache
    t, m = _disp_cache
    if time.monotonic() - t < max_age:
        return m
    m = {}
    fake = os.environ.get('QUBESMENU_FAKE')
    try:
        if fake:
            import json
            for q in json.load(open(fake)):
                if q.get('parent'):
                    m[q['name']] = q['parent']
        else:
            import qubesadmin
            app = qubesadmin.Qubes()
            try:
                app.cache_enabled = True
            except Exception:
                pass
            for vm in app.domains:
                try:
                    if vm.klass == 'DispVM' and getattr(vm, 'auto_cleanup', False):
                        m[vm.name] = str(vm.template)
                except Exception:
                    continue
    except Exception:
        m = {}
    _disp_cache = (time.monotonic(), m)
    return m


def windows_for_entry(path, wins=None):
    """Windows whose best match among all application entries is the .desktop file `path`."""
    e = entry_from_desktop(path)
    if e is None:
        return []
    wins = snapshot() if wins is None else wins
    disp = disposable_parents() if e.launches_dispvm else {}
    by_wid = {w.wid: w for w in wins}

    def lead(w):
        hops = 0
        while w.transient_for in by_wid and hops < 8:
            w, hops = by_wid[w.transient_for], hops + 1
        return w
    cand = [w for w in wins if in_scope(e, lead(w), disp)]
    if not cand:
        return []
    ents = [x for x in all_entries() if x.key != e.key] + [e]
    return sort_windows([w for w in cand if resolve(lead(w), ents, disp) is e])


# ------------------------------------------------------------------ Qt menu rows
def row_icon(w, size=16):
    """Qube label colour bar + the window's icon (or a small window glyph)."""
    pm = QtGui.QPixmap(size + 6, size)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    col = w.color or QtGui.QColor('#808080')
    p.fillRect(0, 0, 4, size, col)
    img = w.icon(size)
    if img is not None:
        p.drawImage(QtCore.QRect(6, 0, size, size), img)
    else:
        p.fillRect(7, 3, size - 2, size - 6, col.lighter(150))
        p.setPen(QtGui.QColor('#000000'))
        p.drawRect(7, 3, size - 3, size - 7)
    p.end()
    return QtGui.QIcon(pm)


def add_window_action(menu, w, home_vm=None, width=360):
    """A menu row for window w: colour+icon, title, and its workspace on the right.
    The qube prefix is shown only when the window is not of `home_vm`."""
    from PyQt5 import QtWidgets  # noqa: F401  (menu is a QMenu)
    fm = QtGui.QFontMetrics(menu.font())
    title = fm.elidedText(w.label(with_vm=(w.vm != home_vm)), QtCore.Qt.ElideRight, width)
    a = menu.addAction(row_icon(w), title.replace('&', '&&') + '\t' + where(w))
    a.setProperty('x11win', int(w.wid))
    a.setProperty('x11hidden', bool(w.hidden))
    a.setProperty('x11max', bool(w.maximized))
    a.setToolTip(plain_tooltip(elide_px(w.label(), 600, menu.font())))
    if w.hidden:
        f = QtGui.QFont(menu.font())
        f.setItalic(True)
        a.setFont(f)
    return a


def window_action_chosen(act):
    """If `act` is a window row: activate that window (after the menu grab is gone) and
    return True."""
    wid = act.property('x11win') if act is not None else None
    if not wid:
        return False
    QtCore.QTimer.singleShot(0, lambda: activate(int(wid)))
    return True


def window_context_menu(parent_menu, act, pos):
    """Right-click on a window row: Restore/Minimize, Maximize/Unmaximize, Close."""
    from PyQt5 import QtWidgets
    wid = int(act.property('x11win'))
    hidden, maxed = bool(act.property('x11hidden')), bool(act.property('x11max'))
    cm = QtWidgets.QMenu(parent_menu)
    cm.setStyle(parent_menu.style()); cm.setPalette(parent_menu.palette()); cm.setFont(parent_menu.font())
    a_show = cm.addAction('Restore' if hidden else 'Show')
    a_min = cm.addAction('Minimize')
    a_min.setEnabled(not hidden)
    a_max = cm.addAction('Unmaximize' if maxed else 'Maximize')
    cm.addSeparator()
    a_close = cm.addAction('Close')
    chosen = cm.exec_(pos)
    if chosen is None:
        return False
    if chosen is a_show:
        QtCore.QTimer.singleShot(0, lambda: activate(wid))
    elif chosen is a_min:
        minimize(wid)
    elif chosen is a_max:
        toggle_maximize(wid, not maxed)
    elif chosen is a_close:
        close(wid)
    return True
