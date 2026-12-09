#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Right-click menu of a workspace button: rename the workspace, pick its colour set
and wallpaper (a CDE backdrop, with or without the Qubes logo), and keep a list of
favorite qubes for it.

The name and colour live in the panel config (workspacelabels / workspacecolors, the
same lists the Style Manager edits); favorites in workspacefavorites, as
{workspace number: [qube names]} in the order they were ticked. The first is the
workspace's primary qube: the panel's file manager, terminal, web browser and calendar
buttons use it on that workspace, and their drawers list every favorite (Favorites.py).
SPDX-License-Identifier: MIT
"""
import os
import subprocess

from PyQt5 import QtCore, QtGui, QtWidgets
import Globals

MAX_NAME = 16          # what fits on a workspace button at the usual font size

#: Qubes label name -> colour (qubes-core-admin defaults), for the fallback path
LABELS = {'red': '#cc0000', 'orange': '#f57900', 'yellow': '#edd400', 'green': '#73d216',
          'gray': '#555753', 'blue': '#3465a4', 'purple': '#75507b', 'black': '#000000'}


def _pad(lst, n, fill):
    while len(lst) <= n:
        lst.append(fill(len(lst)))


def workspace_name(opts, nr):
    wl = opts.workspacelabels
    return wl[nr] if nr < len(wl) else str(nr)


def favorites(opts, nr):
    favs = getattr(opts, 'workspacefavorites', None) or {}
    return list(favs.get(nr, favs.get(str(nr), [])))


def _swatch(color, w=28, h=14):
    pm = QtGui.QPixmap(w, h)
    pm.fill(QtGui.QColor(color))
    p = QtGui.QPainter(pm)
    p.setPen(QtGui.QColor('#000000'))
    p.drawRect(0, 0, w - 1, h - 1)
    p.end()
    return QtGui.QIcon(pm)


# ------------------------------------------------------------------ actions
def rename(panel, nr):
    opts = panel.opts
    old = workspace_name(opts, nr)
    dlg = QtWidgets.QInputDialog(panel)
    dlg.setWindowTitle('Rename workspace')
    dlg.setLabelText('Name of workspace %d:' % nr)
    dlg.setTextValue(old)
    dlg.resize(max(300, dlg.sizeHint().width()), dlg.sizeHint().height())
    dlg.setWindowFlags(dlg.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
    le = dlg.findChild(QtWidgets.QLineEdit)
    if le is not None:
        le.setMaxLength(MAX_NAME)
        le.selectAll()
    if not dlg.exec_():
        return
    name = ' '.join(dlg.textValue().split())[:MAX_NAME]
    if not name or name == old:
        return
    _pad(opts.workspacelabels, nr, str)
    opts.workspacelabels[nr] = name
    _refresh_buttons(panel)
    _push_wm_names(opts)
    panel.saveAll()


def set_color(panel, nr, colorset):
    opts = panel.opts
    _pad(opts.workspacecolors, nr, lambda i: getattr(opts, 'defaultworkspacecolor', 2))
    if opts.workspacecolors[nr] == colorset:
        return
    opts.workspacecolors[nr] = colorset
    _refresh_buttons(panel)
    try:
        panel.theme.updateTheme()            # the workspace's backdrop takes the colour set
    except Exception as ex:
        print('workspace colour: theme update failed: ' + repr(ex))
    panel.saveAll()


def edit_favorites(panel, nr):
    dlg = FavoritesDialog(panel, nr)
    if dlg.exec_():
        favs = getattr(panel.opts, 'workspacefavorites', None)
        if not isinstance(favs, dict):
            favs = {}
        favs.pop(str(nr), None)
        chosen = dlg.chosen()
        if chosen:
            favs[nr] = chosen
        else:
            favs.pop(nr, None)
        panel.opts.workspacefavorites = favs
        panel.saveAll()
        if hasattr(panel, 'favoritesChanged'):
            panel.favoritesChanged()


def _refresh_buttons(panel):
    panel.initUpdateResourceImgs()           # re-renders the coloured, labelled button images
    for b in getattr(panel, 'workspaceButtonList', []):
        b.update()


def _push_wm_names(opts):
    """Give xfwm4 the same names (its window menu's "Move to workspace" list)."""
    n = int(getattr(opts, 'nworkspaces', 0) or 0)
    if n <= 0:
        return
    names = [workspace_name(opts, i) for i in range(1, n + 1)]
    argv = ['xfconf-query', '-c', 'xfwm4', '-p', '/general/workspace_names', '-n', '-a']
    for s in names:
        argv += ['-t', 'string', '-s', s]
    try:
        subprocess.run(argv, timeout=5, capture_output=True)
    except Exception as ex:
        print('workspace names -> xfwm4: ' + repr(ex))


# ------------------------------------------------------------------ menu
def add_items(menu, panel, nr):
    """Workspace entries at the top of the panel's right-click menu for button `nr`."""
    opts = panel.opts
    name = workspace_name(opts, nr)
    title = menu.addAction('Workspace %d: %s' % (nr, name))
    title.setEnabled(False)
    menu.addSeparator()
    menu.addAction('Rename...').triggered.connect(lambda: rename(panel, nr))

    sub = menu.addMenu('Color')
    cur = opts.workspacecolors[nr] if nr < len(opts.workspacecolors) else None
    ncol = 4 if getattr(opts, 'ncolors', 8) == 4 else 8
    group = QtWidgets.QActionGroup(sub)
    for cs in range(1, ncol + 1):
        col = Globals.colorshash.get('bg_color_%d' % cs, '#808080')
        a = sub.addAction(_swatch(col, 16, 16), 'Color set %d' % cs + ('   (current)' if cs == cur else ''))
        a.setCheckable(True)
        a.setChecked(cs == cur)
        if cs == cur:
            f = a.font(); f.setBold(True); a.setFont(f)
        group.addAction(a)
        a.triggered.connect(lambda checked=False, c=cs: set_color(panel, nr, c))

    _wallpaper_menu(menu.addMenu('Wallpaper'), panel, nr)

    favs = favorites(opts, nr)
    label = 'Favorite qubes...' if not favs else 'Favorite qubes (%d, primary: %s)...' % (len(favs), favs[0])
    fa = menu.addAction(label)
    if favs:
        fa.setToolTip(', '.join(favs))
    fa.triggered.connect(lambda: edit_favorites(panel, nr))
    try:
        menu.setToolTipsVisible(True)
    except AttributeError:
        pass
    menu.addSeparator()


#: backdrops offered in the menu (all of backdrops/*.pm stay in the Style Manager)
WALLPAPERS = ['Gradient', 'Flat', 'Paver', 'Lattice', 'LatticeBig', 'WaterDrops']


def _wallpaper_menu(sub, panel, nr):
    opts = panel.opts
    if getattr(opts, 'themeBackdrops', '') != 'xfce':
        sub.setEnabled(False)
        sub.setToolTip('The panel does not manage wallpapers (installed with --no-wallpaper)')
        return
    cur = opts.workspacebackdrops[nr] if nr < len(opts.workspacebackdrops) else None
    group = QtWidgets.QActionGroup(sub)
    for name in WALLPAPERS:
        if not os.path.exists(os.path.join(Globals.backdropdir, name + '.pm')):
            continue
        a = sub.addAction(name + ('   (current)' if name == cur else ''))
        a.setCheckable(True)
        a.setChecked(name == cur)
        group.addAction(a)
        a.triggered.connect(lambda checked=False, b=name: set_wallpaper(panel, nr, b))
    custom = cur if cur and os.path.isabs(os.path.expanduser(cur)) else None
    if custom:
        a = sub.addAction(os.path.basename(custom) + '   (current)')
        a.setCheckable(True)
        a.setChecked(True)
        a.setToolTip(custom)
        group.addAction(a)
    sub.addAction('Image file...').triggered.connect(lambda: pick_wallpaper(panel, nr))
    sub.addSeparator()
    import ThemeBackdrops
    logo = sub.addAction('Qubes logo')
    logo.setCheckable(True)
    logo.setChecked(ThemeBackdrops.logoOn(opts, nr))
    logo.triggered.connect(lambda checked: set_logo(panel, nr, checked))


def set_wallpaper(panel, nr, backdrop):
    opts = panel.opts
    _pad(opts.workspacebackdrops, nr, lambda i: 'Gradient')
    if opts.workspacebackdrops[nr] == backdrop:
        return
    opts.workspacebackdrops[nr] = backdrop
    panel.theme.updateTheme()
    panel.saveAll()


#: where "Image file..." starts: dom0's stock wallpapers
WALLPAPER_DIRS = ['/usr/share/backgrounds', '/usr/share/wallpapers']


def pick_wallpaper(panel, nr):
    """Any image file in dom0 (zoomed to fill the screen), or a CDE pixmap (.pm/.xpm,
    recoloured like the built-in backdrops)."""
    opts = panel.opts
    cur = opts.workspacebackdrops[nr] if nr < len(opts.workspacebackdrops) else ''
    start = os.path.dirname(os.path.expanduser(cur)) if cur and os.path.isabs(os.path.expanduser(cur)) else \
        next((d for d in WALLPAPER_DIRS if os.path.isdir(d)), os.path.expanduser('~'))
    dlg = QtWidgets.QFileDialog(panel, 'Wallpaper for workspace %d (%s)' % (nr, workspace_name(opts, nr)), start,
                                'Images (*.png *.jpg *.jpeg *.svg *.webp *.bmp *.gif *.pm *.xpm);;All files (*)')
    dlg.setFileMode(QtWidgets.QFileDialog.ExistingFile)
    dlg.setWindowFlags(dlg.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
    if not dlg.exec_() or not dlg.selectedFiles():
        return
    path = os.path.abspath(dlg.selectedFiles()[0])
    if not path.lower().endswith(('.pm', '.xpm')) and QtGui.QImage(path).isNull():
        QtWidgets.QMessageBox.warning(panel, 'Wallpaper', 'Cannot read %s as an image.' % path)
        return
    set_wallpaper(panel, nr, path)


def set_logo(panel, nr, on):
    opts = panel.opts
    l = getattr(opts, 'workspacelogos', None)
    if not isinstance(l, list):
        l = []
    _pad(l, nr, lambda i: True)
    l[nr] = bool(on)
    opts.workspacelogos = l
    panel.theme.updateTheme()
    panel.saveAll()


# ------------------------------------------------------------------ favorites
def list_qubes():
    """[(name, klass, '#rrggbb')] of qubes one would start apps in: no dom0, no
    internal qubes, no running disposables (they come and go)."""
    out = []
    fake = os.environ.get('QUBESMENU_FAKE')           # sandbox test hook (QubesMenu.py)
    if fake:
        import json
        for q in json.load(open(fake)):
            if q.get('klass') == 'AdminVM' or q.get('internal') or q.get('parent'):
                continue
            label = (q.get('icon') or '').rsplit('-', 1)[-1]
            out.append((q['name'], q.get('klass', ''), LABELS.get(label, '#808080')))
        return sorted(out)
    import qubesadmin
    app = qubesadmin.Qubes()
    try:
        app.cache_enabled = True
    except Exception:
        pass
    for vm in app.domains:
        try:
            klass = vm.klass
            if klass == 'AdminVM':
                continue
            if vm.features.check_with_template('internal', False):
                continue
            if klass == 'DispVM' and getattr(vm, 'auto_cleanup', False):
                continue
            try:
                color = '#' + str(vm.label.color)[-6:]
            except Exception:
                color = '#808080'
            out.append((vm.name, klass, color))
        except Exception:                             # a qube we may not query
            continue
    return sorted(out)


class FavoritesDialog(QtWidgets.QDialog):
    """Tick the workspace's favorite qubes. They are kept in the order they were ticked;
    the first is the primary qube (marked, bold, at the top), which the panel's file
    manager, terminal, web browser and calendar buttons use on this workspace.
    "Make primary" moves a ticked qube to the front."""
    PRIMARY = '\u2605 '            # black star

    def __init__(self, panel, nr):
        super().__init__(panel)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
        self.setWindowTitle('Favorite qubes: %s' % workspace_name(panel.opts, nr))
        lay = QtWidgets.QVBoxLayout(self)
        lab = QtWidgets.QLabel('Qubes preferred on workspace %d (%s).\n'
                               'The primary one (\u2605) is used by the file manager, terminal,\n'
                               'web browser and calendar buttons on this workspace.'
                               % (nr, workspace_name(panel.opts, nr)))
        lay.addWidget(lab)
        self.list = QtWidgets.QListWidget(self)
        self.list.setMinimumSize(320, 320)
        lay.addWidget(self.list)
        self.order = favorites(panel.opts, nr)
        try:
            qubes = list_qubes()
            err = None
        except Exception as ex:
            qubes, err = [], str(ex)
        known = {q[0] for q in qubes}
        rows = [(n, k, c) for n, k, c in qubes]
        rows += [(n, 'not found', '#808080') for n in self.order if n not in known]
        for name, klass, color in rows:
            it = QtWidgets.QListWidgetItem(_swatch(color, 12, 12), '')
            it.setData(QtCore.Qt.UserRole, name)
            it.setData(QtCore.Qt.UserRole + 1, '%s   (%s)' % (name, klass) if klass else name)
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(QtCore.Qt.Checked if name in self.order else QtCore.Qt.Unchecked)
            self.list.addItem(it)
        self._relabel()
        if err:
            lay.addWidget(QtWidgets.QLabel('Could not list qubes: ' + err))
        self.list.itemChanged.connect(self._ticked)
        self.list.itemActivated.connect(lambda it: it.setCheckState(
            QtCore.Qt.Unchecked if it.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked))
        self.list.currentItemChanged.connect(lambda *a: self._buttons())
        row = QtWidgets.QHBoxLayout()
        self.primaryButton = QtWidgets.QPushButton('Make primary', self)
        self.primaryButton.clicked.connect(self._make_primary)
        row.addWidget(self.primaryButton)
        row.addStretch(1)
        lay.addLayout(row)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, parent=self)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._buttons()

    def _ticked(self, it):
        name = it.data(QtCore.Qt.UserRole)
        if it.checkState() == QtCore.Qt.Checked and name not in self.order:
            self.order.append(name)
        elif it.checkState() != QtCore.Qt.Checked and name in self.order:
            self.order.remove(name)
        self._relabel()

    def _make_primary(self):
        it = self.list.currentItem()
        if it is None:
            return
        name = it.data(QtCore.Qt.UserRole)
        if name in self.order:
            self.order.remove(name)
            self.order.insert(0, name)
            self._relabel()

    def _relabel(self):
        """Favorites first in their order (primary on top, starred and bold), then the
        other qubes by name."""
        self.list.blockSignals(True)
        items = [self.list.takeItem(0) for _ in range(self.list.count())]
        pos = {n: i for i, n in enumerate(self.order)}
        items.sort(key=lambda it: (0, pos[it.data(QtCore.Qt.UserRole)]) if it.data(QtCore.Qt.UserRole) in pos
                   else (1, it.data(QtCore.Qt.UserRole)))
        for it in items:
            name = it.data(QtCore.Qt.UserRole)
            primary = bool(self.order) and name == self.order[0]
            it.setText((self.PRIMARY if primary else '    ') + it.data(QtCore.Qt.UserRole + 1)
                       + ('   \u2014 primary' if primary else ''))
            f = it.font()
            f.setBold(primary)
            it.setFont(f)
            self.list.addItem(it)
        self.list.blockSignals(False)
        self._buttons()

    def _buttons(self):
        if not hasattr(self, 'primaryButton'):
            return
        it = self.list.currentItem()
        name = it.data(QtCore.Qt.UserRole) if it is not None else None
        self.primaryButton.setEnabled(name in self.order[1:])

    def chosen(self):
        return list(self.order)
