#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Native Wayland windows for the panel's window lists, in a KDE session.

The panel reads the X server's window list. Windows that are no X11 windows aren't in
it: dom0's own KDE programs, and qubes' windows with virtio-gpu. KWin knows them, but
tells only its scripts. So for each look a few lines of script are handed to KWin, which
send the list back over D-Bus; activating, minimizing and closing go the same way.
Nothing stays loaded in KWin. Such a window has a number below 0 here.

Whose window it is: qubes' windows get their colour scheme and "qube:" before their class
in dom0 (label-frame.py), never from the qube. Any other window counts as dom0's only if its
process is known to be; else it is shown as one of the qube "?".
SPDX-License-Identifier: MIT
"""
import json
import os
import tempfile
import time

from PyQt5 import QtCore, QtGui

try:
    from PyQt5 import QtDBus
except ImportError:
    QtDBus = None

import KdeSession

KWIN, SCRIPTING = 'org.kde.KWin', 'org.kde.kwin.Scripting'
LIST = '''
let x11 = 0, out = [];
for (const w of workspace.stackingOrder) {
    if (String(w).startsWith("KWin::X11Window")) { if (w.normalWindow || w.dialog) x11++; continue; }
    if (!w.normalWindow && !w.dialog) continue;
    const g = w.frameGeometry;
    out.push({id: String(w.internalId), title: w.caption, cls: w.resourceClass, file: w.desktopFileName, name: w.resourceName, scheme: w.colorScheme, pid: w.pid,
        desk: w.onAllDesktops || !w.desktops.length ? -1 : w.desktops[0].x11DesktopNumber - 1, hidden: w.minimized, max: w.maximizeMode == 3, active: w == workspace.activeWindow,
        leader: w.transientFor ? String(w.transientFor.internalId) : "", skip: w.skipTaskbar, pager: w.skipPager, below: x11, at: [g.x, g.y, g.width, g.height].map(Math.round)});
}
const answer = JSON.stringify(out);
'''
BACK = '\ncallDBus("%s", "/CdeWindows", "org.cde.Windows", "list", answer);\n'
ACTIONS = {
    'activate': 'if (!w.onAllDesktops && w.desktops.length && !w.desktops.includes(workspace.currentDesktop)) workspace.currentDesktop = w.desktops[0]; w.minimized = false; workspace.activeWindow = w;',
    'minimize': 'w.minimized = true;',
    'maximize': 'w.setMaximize(true, true);',
    'unmaximize': 'w.setMaximize(false, false);',
    'close': 'w.closeWindow();',
}
_numbers, _ids = {}, {}         # KWin's id -> our number, and back
_answer = None
_last = (0.0, [])


def _call(path, interface, method, *args):
    m = QtDBus.QDBusMessage.createMethodCall(KWIN, path, interface, method)
    m.setArguments(list(args))
    r = QtDBus.QDBusConnection.sessionBus().call(m, QtDBus.QDBus.Block, 2000)
    return r.arguments()[0] if r.type() == QtDBus.QDBusMessage.ReplyMessage and r.arguments() else None


class _Answer(QtCore.QObject):
    """takes KWin's answer"""
    QtCore.Q_CLASSINFO('D-Bus Interface', 'org.cde.Windows')
    came = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__()
        self.text = None
        self.works = QtDBus.QDBusConnection.sessionBus().registerObject('/CdeWindows', self, QtDBus.QDBusConnection.ExportAllSlots)

    @QtCore.pyqtSlot(str)
    def list(self, text):
        self.text = text
        self.came.emit()


def _ask(script):
    """Hands KWin a script and waits for its answer; None if none comes. KWin reads the file when it
    runs the script, and counts its scripts: one that is taken away while another waits lets
    that one's number be given twice. So each is taken away before the next one comes, and if a
    script of somebody else got in between, it is tried once more."""
    global _answer
    if _answer is None:
        _answer = _Answer()
    if not _answer.works:
        return None
    for _ in range(2):
        _answer.text = None
        loop = QtCore.QEventLoop()
        _answer.came.connect(loop.quit)
        name = 'cde-%d-%d' % (os.getpid(), time.monotonic_ns())
        with tempfile.NamedTemporaryFile('w', suffix='.js', encoding='utf-8') as f:
            f.write(script + BACK % QtDBus.QDBusConnection.sessionBus().baseService())
            f.flush()
            n = _call('/Scripting', SCRIPTING, 'loadScript', f.name, name)
            if n is not None and n >= 0:
                _call('/Scripting/Script%d' % n, 'org.kde.kwin.Script', 'run')
                if _answer.text is None:
                    QtCore.QTimer.singleShot(400, loop.quit)
                    loop.exec_(QtCore.QEventLoop.ExcludeUserInputEvents)
                _call('/Scripting', SCRIPTING, 'unloadScript', name)
        _answer.came.disconnect(loop.quit)
        if _answer.text is not None:
            return _answer.text
    print('KWin does not say which windows there are')
    return None


def _number(i):
    if i not in _numbers:
        _numbers[i] = -len(_numbers) - 1
        _ids[_numbers[i]] = i
    return _numbers[i]


_labels = {}


def _label(scheme):
    """the label's colour from the file that Qubes made for it, or None: not a qube's window"""
    if os.path.basename(os.path.dirname(scheme)) != 'qubes-kde':
        return None
    if scheme not in _labels:
        colour = '#808080'
        try:
            on = False
            for line in open(scheme, encoding='utf-8'):
                on = line.strip() == '[WM]' if line.startswith('[') else on
                if on and line.startswith('activeBackground='):
                    colour = QtGui.QColor(*map(int, line.split('=')[1].split(',')[:3])).name()
        except (OSError, ValueError, TypeError):
            pass
        _labels[scheme] = colour
    return QtGui.QColor(_labels[scheme])


def _of_dom0(pid):
    """Whether a window without a label is surely one of dom0's own: its process runs as the user, and neither it nor what
    started it shows windows of qubes. What can't be read doesn't count as dom0's."""
    try:
        if os.stat('/proc/%d' % pid).st_uid != os.getuid():
            return False
        for _ in range(64):
            if pid <= 1:
                return True
            with open('/proc/%d/stat' % pid, encoding='utf-8', errors='replace') as f:
                up = int(f.read().rpartition(')')[2].split()[1])
            with open('/proc/%d/cmdline' % pid, 'rb') as f:
                line = f.read().split(b'\0')
            try:
                line.append(os.fsencode(os.readlink('/proc/%d/exe' % pid)))
            except PermissionError:         # root's, such as what starts the session
                pass
            if any(os.path.basename(a).startswith((b'qubes-virtgpu', b'label-frame')) for a in line):
                return False
            pid = up
    except (OSError, ValueError, IndexError):
        pass
    return False


class Window(object):
    """has what WinTasks.Win has, and more for the preview"""
    def __init__(self, d, label):
        self.wid = self.id = _number(d['id'])
        self.title, self.desk = d['title'], 0xFFFFFFFF if d['desk'] < 0 else d['desk']
        self.hidden, self.maximized, self.active = d['hidden'], d['max'], d['active']
        self.transient_for = _number(d['leader']) if d['leader'] else None
        self.skip, self.skip_pager, self.below, self.at = d['skip'], d['pager'], d['below'], d['at']
        self.color, self.vm = _label(d['scheme']), None
        name = d['cls']
        if self.color is not None:
            self.vm, _, name = name.partition(':') if ':' in name else ('?', '', name)
        elif not _of_dom0(d['pid']):
            self.vm = '?'
        if self.vm and self.title.startswith('[%s] ' % self.vm):
            self.title = self.title[len(self.vm) + 3:]
        self.inst = self.cls = name or None
        self._file, self._label, self._icon = '' if self.vm else d['file'], label, {}

    def label(self, with_vm=True):
        return self._label(self, with_vm)

    def icon(self, want=16):
        """a picture of dom0's: the program's own for dom0's windows, the label's lock for a qube's"""
        if want not in self._icon:
            names = []
            if self.vm is None:
                names = [self._file]
                try:
                    from xdg.DesktopEntry import DesktopEntry
                    from xdg.BaseDirectory import xdg_data_dirs
                    for d in xdg_data_dirs:
                        p = os.path.join(d, 'applications', os.path.basename(self._file) + '.desktop')
                        if self._file and os.path.exists(p):
                            names.insert(0, DesktopEntry(p).getIcon())
                            break
                except Exception:
                    pass
            image = None
            for n in names:
                i = QtGui.QIcon(n) if n.startswith('/') else QtGui.QIcon.fromTheme(n)
                if n and not i.isNull():
                    image = i.pixmap(want, want).toImage()
                    break
            self._icon[want] = image
        return self._icon[want]


def windows(label):
    """All native Wayland windows, bottom to top; [] outside KDE. The preview and the list
    below it ask one after the other: the answer is good for a moment."""
    global _last
    if QtDBus is None or not KdeSession.active() or os.environ.get('XDG_SESSION_TYPE') == 'x11':
        return []
    if time.monotonic() - _last[0] > 0.3:
        try:
            found = json.loads(_ask(LIST) or '[]')
        except ValueError:
            found = []
        _last = (time.monotonic(), [Window(d, label) for d in found])
    return _last[1]


def act(wid, what):
    global _last
    i = _ids.get(wid)
    if i is None:
        return False
    _last = (0.0, [])
    return _ask('const w = workspace.stackingOrder.find(w => w && String(w.internalId) == %s); if (w) { %s }\nconst answer = w ? "done" : "";'
                % (json.dumps(i), ACTIONS[what])) == 'done'
