#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""The panel in a KDE session (KWin, X11 or Wayland), where it runs as an X11 program.

Workspaces, window list, previews, menus and tray work there as they are. This module
has what the panel otherwise asks Xfce for: the wallpapers, lock, logout and the
keyboard layout. Nothing here runs outside KDE.
SPDX-License-Identifier: MIT
"""
import os
import subprocess

from PyQt5 import QtCore, QtGui, QtWidgets

try:
    from PyQt5 import QtDBus
except ImportError:
    QtDBus = None

# Plasma's locker and its logout dialog, in place of Xfce's commands from the config file.
# (Not loginctl: a panel started by Plasma's autostart belongs to no login session.)
LOCK = 'busctl --user call org.freedesktop.ScreenSaver /ScreenSaver org.freedesktop.ScreenSaver Lock'
LOGOUT = 'busctl --user call org.kde.LogoutPrompt /LogoutPrompt org.kde.LogoutPrompt promptAll'
COMMANDS = {'xfce4-screensaver-command --lock': LOCK, 'xflock4': LOCK, 'xfce4-session-logout': LOGOUT}


def active():
    return 'kde' in os.environ.get('XDG_CURRENT_DESKTOP', '').lower().split(':')


def command(cmd):
    """The KDE command for one of Xfce's; any other (the user's own) stays."""
    return COMMANDS.get(cmd, cmd) if active() else cmd


# ------------------------------------------------------------------ workspaces
def add_workspaces(n):
    """Asks KWin itself for the workspaces up to n: an X11 program's request is lost while
    Xwayland has no window manager, as after a restart of it."""
    manager = ['org.kde.KWin', '/VirtualDesktopManager']
    bus = ['busctl', '--user', '--timeout=5']
    try:
        count = int(subprocess.check_output(bus + ['get-property'] + manager + [manager[0] + '.VirtualDesktopManager', 'count'],
                                            universal_newlines=True).split()[1])
        for i in range(count, n):
            subprocess.check_call(bus + ['call'] + manager + [manager[0] + '.VirtualDesktopManager', 'createDesktop', 'us', str(i), ''],
                                  stdout=subprocess.DEVNULL)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as e:
        print('workspaces:', e)


# ------------------------------------------------------------------ wallpaper
class Wallpaper(QtWidgets.QWidget):
    """One screen's desktop window. It shows the current workspace's picture only, so the
    other ones cost no memory. Clicks do nothing."""

    def __init__(self, screen):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(QtCore.Qt.WA_X11NetWmWindowTypeDesktop)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setWindowTitle('CDE wallpaper')
        self.picture, self.tiled = QtGui.QPixmap(), False
        self.setGeometry(screen.geometry())
        screen.geometryChanged.connect(self.setGeometry)

    def set(self, picture, tiled):
        self.picture, self.tiled = picture, tiled
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        if self.picture.isNull():
            p.fillRect(e.rect(), QtGui.QColor('#4992a7'))
        elif self.tiled:
            p.drawTiledPixmap(self.rect(), self.picture)
        else:
            p.drawPixmap(self.rect(), self.picture)

    def closeEvent(self, e):
        e.ignore()


_screens = {}       # QScreen -> Wallpaper
_files = {}         # workspace -> (file, its time of change, tiled)
_shown = None


def set_wallpapers(files):
    """files: workspace -> (picture file, tiled)"""
    _files.clear()
    for nr, (path, tiled) in files.items():
        _files[nr] = (path, os.stat(path).st_mtime_ns, tiled)
    app = QtWidgets.QApplication.instance()
    if not _screens:
        app.screenAdded.connect(lambda s: show_workspace(_current(), True))
        app.screenRemoved.connect(_drop_screen)
    show_workspace(_current())


def _current():
    import WorkspaceFuncs
    return WorkspaceFuncs.getCurrentWorkspace()


def _drop_screen(screen):
    w = _screens.pop(screen, None)
    if w is not None:
        w.deleteLater()


def show_workspace(nr, again=False):
    """Called at every change of the workspace."""
    global _shown
    new = _files.get(nr)
    if new is None or (new == _shown and not again):
        return
    _shown = new
    picture = QtGui.QPixmap(new[0])
    for screen in QtWidgets.QApplication.screens():
        w = _screens.get(screen)
        if w is None:
            w = _screens[screen] = Wallpaper(screen)
        w.set(picture, new[2])
        w.show()


# ------------------------------------------------------------------ KWin's signals
class Watch(QtCore.QObject):
    """Calls back when KWin says that something changed. Then asking it all the time isn't
    needed; the timers stay, slower, in case a signal is missed."""

    def __init__(self, callback, service, path, interface, signal, parent=None):
        super().__init__(parent)
        self.callback = callback
        self.works = QtDBus is not None and QtDBus.QDBusConnection.sessionBus().connect(
            service, path, interface, signal, self.changed)

    @QtCore.pyqtSlot(QtDBus.QDBusMessage if QtDBus is not None else object)
    def changed(self, message):
        self.callback()


def watch_workspace(callback, timer, parent):
    w = Watch(callback, 'org.kde.KWin', '/VirtualDesktopManager', 'org.kde.KWin.VirtualDesktopManager', 'currentChanged', parent)
    if w.works:
        timer.start(2000)


def watch_layout(callback, timer, parent):
    w = Watch(callback, 'org.kde.keyboard', '/Layouts', 'org.kde.KeyboardLayouts', 'layoutChanged', parent)
    if w.works:
        timer.start(3000)


# ------------------------------------------------------------------ keyboard layouts
class Layouts(object):
    """KWin's keyboard layouts, with the methods of KbdLayout.Xkb. On Wayland the X server's
    own group says nothing about the other windows. KWin offers them on D-Bus only when
    there are two or more; with one, the X server's list has it."""

    def __init__(self, xkb):
        self.xkb = xkb
        self.bus = QtDBus.QDBusConnection.sessionBus() if QtDBus is not None else None

    def _call(self, method, *args):
        if self.bus is None:
            return None
        m = QtDBus.QDBusMessage.createMethodCall('org.kde.keyboard', '/Layouts', 'org.kde.KeyboardLayouts', method)
        m.setArguments(list(args))
        m.setAutoStartService(False)
        r = self.bus.call(m, QtDBus.QDBus.Block, 1000)
        if r.type() != QtDBus.QDBusMessage.ReplyMessage or not r.arguments():
            return None
        return r.arguments()[0]

    def group(self):
        g = self._call('getLayout')
        return self.xkb.group() if g is None else int(g)

    def lock_group(self, g):
        if self._call('setLayout', QtDBus.QDBusArgument(int(g), QtCore.QMetaType.UInt)) is None:
            self.xkb.lock_group(g)

    def layouts(self):
        names = self._call('getLayoutsList')
        if not isinstance(names, list) or not names:
            return self.xkb.layouts()[:1]
        own = self.xkb.layouts()            # has the variants, when it is the same list
        if not names[0][0]:                 # none chosen in KDE: the system's own, which KWin names ''
            return own[:1]
        if [l[0] for l in own] == [n[0] for n in names]:
            return own
        return [(n[0], '') for n in names]


KEYBOARD_SETTINGS = (['systemsettings', 'kcm_keyboard'],)
