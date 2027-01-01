#!/usr/bin/env python3
"""Qubes app menu as a cascading CDE-style popup, for the CDE panel drawers (dom0).

  QubesMenu.py apps|templates|service|system

Same grouping as the Qubes menu (qubes-desktop-linux-menu):
  apps       qubes that show in "Apps": not internal, not service, not templates,
             DVM templates only with the appmenus-dispvm feature (their apps then
             start in a new disposable); running disposables get their parent's apps
  templates  TemplateVMs and disposable templates
  service    qubes with the servicevm feature (sys-net, sys-usb, ...)
  system     dom0 entries: Qubes Tools / System Settings / Other
With Qubes' menu setting "Show running qubes at the top" (Menu Settings; the
menu-sort-running feature of dom0) running qubes come first, as in the Qubes menu.
Each qube submenu lists its apps from ~/.local/share/applications plus "Qube Settings".
The menu opens at the mouse pointer; the chosen entry is started detached.
SPDX-License-Identifier: MIT
"""
import os
import re
import shlex
import subprocess
import sys

try:
    from PyQt5 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover
    from PyQt6 import QtCore, QtGui, QtWidgets
from xdg import DesktopEntry

DRAGGED = False   # an entry was dragged out of the menu (see main)
APP_DIRS = [os.path.expanduser("~/.local/share/applications"), "/usr/share/applications"]
HERE = os.path.dirname(os.path.abspath(__file__))
SECTIONS = {"apps": "Apps", "templates": "Templates", "service": "Service qubes", "system": "System tools"}
SORT_RUNNING_FEATURE = "menu-sort-running"   # qubes-desktop-linux-menu's constants.py


# ------------------------------------------------------------------ data
def exec_parse(entry):
    out = []
    for s in shlex.split(entry.getExec()):
        if s in ("%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%v", "%m", "%k"):
            continue
        if s == "%i":
            if entry.getIcon():
                out += ["--icon", entry.getIcon()]
            continue
        if s == "%c":
            out.append(entry.getName())
            continue
        out.append(s)
    return out


def eligible(e):
    if e.getHidden() or e.getNoDisplay() or e.get("X-AppStream-Ignore"):
        return False
    envs = set(os.environ.get("XDG_CURRENT_DESKTOP", "XFCE").split(":"))
    if e.getOnlyShowIn() and not envs.intersection(e.getOnlyShowIn()):
        return False
    if e.getNotShowIn() and envs.intersection(e.getNotShowIn()):
        return False
    return True


def load_desktop_files():
    seen, apps = set(), []
    for d in APP_DIRS:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if not n.endswith(".desktop") or n in seen:
                continue
            seen.add(n)
            path = os.path.join(d, n)
            try:
                e = DesktopEntry.DesktopEntry(path)
            except Exception:
                continue
            # qube-settings entries may be hidden from normal menus; we still want them
            if not eligible(e) and not n.startswith("org.qubes-os.qubes-vm-settings."):
                continue
            vm = e.get("X-Qubes-VmName") or None
            name = e.getName() or n
            if vm:
                name = name.split(": ", 1)[-1]
            apps.append({
                "file": n, "path": path, "vm": vm, "name": name, "icon": e.getIcon(),
                "exec": exec_parse(e), "disposable": bool(e.get("X-Qubes-NonDispvmExec")),
                "nondisp_exec": shlex.split(e.get("X-Qubes-NonDispvmExec")) if e.get("X-Qubes-NonDispvmExec") else None,
                "categories": e.getCategories(), "qubes_specific": "X-Qubes-VM" in e.getCategories(),
            })
    return apps


def load_qubes():
    """List of dicts describing each qube, via the Qubes Admin API."""
    fake = os.environ.get("QUBESMENU_FAKE")       # test hook: JSON file
    if fake:
        import json
        return json.load(open(fake))
    import qubesadmin
    app = qubesadmin.Qubes()
    try:
        app.cache_enabled = True
    except Exception:
        pass
    out = []
    for vm in app.domains:
        try:
            klass = vm.klass
            if klass == "AdminVM":
                continue
            q = {"name": vm.name, "klass": klass, "icon": getattr(vm, "icon", None)}
            q["internal"] = bool(vm.features.check_with_template("internal", False))
            q["servicevm"] = bool(vm.features.get("servicevm", False))
            q["dvm_template"] = bool(getattr(vm, "template_for_dispvms", False))
            q["appmenus_dispvm"] = bool(vm.features.get("appmenus-dispvm", False))
            q["parent"] = None
            if klass == "DispVM" and getattr(vm, "auto_cleanup", False):
                q["parent"] = str(vm.template)
            try:   # what vm.is_running() reads; kept for "running qubes at the top"
                q["power_state"] = vm.get_power_state()
            except Exception:
                q["power_state"] = "NA"
            q["running"] = q["power_state"] not in ("Halted", "NA")   # = vm.is_running()
            out.append(q)
        except Exception:   # a qube we may not query: skip it
            continue
    return out


def sort_running():
    """Qubes' menu setting "Show running qubes at the top": the menu-sort-running feature
    of the GUI qube (dom0), read the way the Qubes menu reads it (any non-empty value)."""
    if os.environ.get("QUBESMENU_FAKE"):          # test hook
        return bool(os.environ.get("QUBESMENU_FAKE_SORT_RUNNING"))
    try:
        import qubesadmin
        app = qubesadmin.Qubes()
        return bool(app.domains[app.local_name].features.get(SORT_RUNNING_FEATURE, False))
    except Exception:   # not readable: the default order
        return False


def escaped(name):
    return name.replace("_", "_u").replace("-", "_d").replace(".", "_p")


def section_qubes(section, qubes, running_first=False):
    if section == "apps":
        sel = [q for q in qubes if not q["internal"] and not q["servicevm"] and q["klass"] != "TemplateVM"
               and (not q["dvm_template"] or q["appmenus_dispvm"])]
    elif section == "templates":
        sel = [q for q in qubes if q["klass"] == "TemplateVM" or q["dvm_template"]]
    elif section == "service":
        sel = [q for q in qubes if q["servicevm"]]
    else:
        sel = []
    return sorted(sel, key=lambda q: (running_first and not _state_running(q), q["name"].lower()))


def _state_running(q):
    """Running in the sense of the Qubes menu's "running qubes at the top": power state
    exactly Running, so paused, suspended and starting/stopping qubes are not moved."""
    return q.get("power_state", "Running" if q.get("running") else "Halted") == "Running"


def qube_apps(section, q, apps):
    """(label, icon, command) for one qube, following the Qubes menu's rules."""
    items = []
    for a in apps:
        if a["file"].startswith("org.qubes-os.qubes-vm-settings.") or a["file"].endswith(".qubes-start.desktop"):
            continue
        if a["vm"] == q["name"]:
            if q["dvm_template"]:
                if section == "apps" and a["disposable"]:
                    items.append((a["name"], a["icon"], a["exec"], a["path"], a["path"]))   # new disposable
                elif section == "templates" and not a["disposable"]:
                    items.append((a["name"], a["icon"], a["exec"], a["path"], a["path"]))
                elif section == "templates" and a["disposable"] and a["nondisp_exec"] \
                        and not any(b["vm"] == q["name"] and not b["disposable"] and b["name"] == a["name"] for b in apps):
                    items.append((a["name"], a["icon"], a["nondisp_exec"], None, a["path"]))   # run in the template itself
            else:
                items.append((a["name"], a["icon"], a["exec"], a["path"], a["path"]))
        elif q["parent"] and a["vm"] == q["parent"]:
            cmd = a["nondisp_exec"] if a["disposable"] else a["exec"]
            if a["disposable"] and any(b["vm"] == q["parent"] and not b["disposable"] and b["name"] == a["name"] for b in apps):
                continue
            run = for_running_dispvm(cmd, q["parent"], q["name"])
            if run:
                items.append((a["name"], a["icon"], run, None, a["path"]))
    items.sort(key=lambda i: i[0].lower())
    settings = next((a for a in apps if a["file"] == "org.qubes-os.qubes-vm-settings._" + escaped(q["name"]) + ".desktop"), None)
    if settings:
        items.append(None)
        items.append(("Qube Settings", "qubes-customize", settings["exec"], settings["path"]))
    return items


def for_running_dispvm(cmd, parent, name):
    """The argv of a disposable template's app command (as receive.py writes it) with the
    qube replaced by the running disposable `name`, or None if it is not one of those:
      qvm-run -q -a --service -- <parent> qubes.StartApp+<app>   (qube at index 5)
      qvm-run -q -a <parent> -- <command>                        (appmenus-legacy, index 3)"""
    if not cmd:
        return None
    if (len(cmd) == 7 and cmd[:5] == ["qvm-run", "-q", "-a", "--service", "--"]
            and cmd[5] == parent and cmd[6].startswith("qubes.StartApp+")):
        return cmd[:5] + [name] + cmd[6:]
    if len(cmd) == 6 and cmd[:3] == ["qvm-run", "-q", "-a"] and cmd[3] == parent and cmd[4] == "--":
        return cmd[:3] + [name] + cmd[4:]
    return None


def system_groups(apps):
    tools, settings, other = [], [], []
    for a in apps:
        if a["vm"] or a["qubes_specific"] or a["file"].startswith("org.qubes-os.qubes-vm-settings.") \
                or a["file"].endswith(".qubes-start.desktop"):
            continue
        cats = a["categories"]
        item = (a["name"], a["icon"], a["exec"], a["path"])
        if "X-XFCE-SettingsDialog" in cats and "qubes" in a["file"]:
            tools.append(item)
        elif ("X-XFCE-SettingsDialog" in cats) or "Settings" in cats:
            settings.append(item)
        else:
            other.append(item)
    key = lambda i: i[0].lower()
    return [("Qubes Tools", sorted(tools, key=key)), ("System Settings", sorted(settings, key=key)),
            ("Other", sorted(other, key=key))]


# ------------------------------------------------------------------ UI
def cde_palette():
    """Palette from the CDE theme colours (same roles as the GTK theme)."""
    css = os.path.expanduser("~/.themes/cdetheme/gtk-3.20/cdecolors.css")
    sets = {}
    try:
        for name, n, val in re.findall(r"@define-color\s+(bg|fg|ts|bs|sel)_color_(\d)\s+(#[0-9a-fA-F]{6})", open(css).read()):
            sets.setdefault(int(n), {})[name] = val
        c, s = sets[5], sets[6]
    except Exception:
        return None, None
    P = QtGui.QPalette
    def R(n):   # PyQt5 and PyQt6 enum spellings
        return getattr(P, n) if hasattr(P, n) else getattr(P.ColorRole, n)
    disabled = P.Disabled if hasattr(P, "Disabled") else P.ColorGroup.Disabled
    p = QtGui.QPalette()
    for role, col in (("Window", c["bg"]), ("Button", c["bg"]), ("WindowText", c["fg"]), ("ButtonText", c["fg"]),
                      ("Text", c["fg"]), ("Base", c["bg"]), ("Light", c["ts"]), ("Midlight", c["ts"]),
                      ("Dark", c["bs"]), ("Shadow", c["bs"]), ("Mid", c["sel"]),
                      ("Highlight", s["bg"]), ("HighlightedText", s["fg"])):
        p.setColor(R(role), QtGui.QColor(col))
    p.setColor(disabled, R("WindowText"), QtGui.QColor(c["bs"]))
    p.setColor(disabled, R("Text"), QtGui.QColor(c["bs"]))
    return p, c


def panel_font():
    font, size = "Charis SIL", 13
    try:
        for line in open(os.path.expanduser("~/.config/CdePanel/config")):
            if line.startswith("font:"):
                font = line.split(":", 1)[1].strip()
            elif line.startswith("fontSize:"):
                size = int(line.split(":", 1)[1].strip())
    except Exception:
        pass
    f = QtGui.QFont(font)
    f.setPixelSize(size)
    return f


def icon(name, desktop=None):
    try:
        import QubesIcons
        ov = QubesIcons.override(name, desktop)
        if ov:
            return QtGui.QIcon(ov)
    except Exception:
        pass
    if not name:
        return QtGui.QIcon()
    if os.path.isabs(name):
        return QtGui.QIcon(name)
    return QtGui.QIcon.fromTheme(name)


DRAWERS = os.path.expanduser("~/.config/CdePanel/drawers")


def panel_drawers():
    """Drawers that are on the panel (from its layout), in panel order."""
    names = []
    try:
        for line in open(os.path.join(os.path.dirname(DRAWERS), "layout")):
            f = line.split()
            if len(f) >= 3 and f[2] != "NODRAWER" and f[2] not in names \
                    and os.path.isfile(os.path.join(DRAWERS, f[2])):
                names.append(f[2])
    except OSError:
        pass
    return names


class DragMenu(QtWidgets.QMenu):
    """A menu whose app items work like drawer entries: drag one onto a drawer or a
    panel button, right-click for Run / Copy / Add to Drawer. Items carry the command
    as data() and their .desktop file as the 'desktop' property."""
    def __init__(self, title="", parent=None):
        super().__init__(title, parent)
        self._press = None
        self._pressAct = None

    def root(self):
        m = self
        while isinstance(m.parentWidget(), QtWidgets.QMenu):
            m = m.parentWidget()
        return m

    def closeAll(self):
        self.root().close()

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press, self._pressAct = e.pos(), self.actionAt(e.pos())
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None
        act = self.actionAt(e.pos())
        pressed, self._pressAct = self._pressAct, None
        if (e.button() == QtCore.Qt.MouseButton.LeftButton and act is not None and act is pressed
                and act.menu() is not None and act.data()):
            # an app item listing its running windows still launches when clicked
            self.root().triggered.emit(act)
            self.closeAll()
            return
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        act = self.activeAction()
        if (e.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter) and act is not None
                and act.menu() is not None and act.data()):
            self.root().triggered.emit(act)
            self.closeAll()
            return
        super().keyPressEvent(e)

    def mouseMoveEvent(self, e):
        act = self._pressAct
        if (self._press is not None and act is not None and act.property("desktop")
                and (e.buttons() & QtCore.Qt.MouseButton.LeftButton)
                and (e.pos() - self._press).manhattanLength() >= QtWidgets.QApplication.startDragDistance()):
            self._press = None
            drag = QtGui.QDrag(self)
            drag.setMimeData(self.mime(act))
            if not act.icon().isNull():
                drag.setPixmap(act.icon().pixmap(32, 32))
            # hide the whole open cascade, not just this submenu: a menu left over the
            # panel would be the drop target instead of the panel button beneath it
            root = self.root()
            for m in [self] + root.findChildren(QtWidgets.QMenu) + [root]:
                if m.isVisible():
                    m.hide()
            global DRAGGED
            DRAGGED = True
            drag.exec(QtCore.Qt.DropAction.CopyAction)
            self.closeAll()
            return
        super().mouseMoveEvent(e)

    @staticmethod
    def mime(act):
        md = QtCore.QMimeData()
        path = act.property("desktop")
        md.setUrls([QtCore.QUrl.fromLocalFile(path)])
        md.setText(path)
        return md

    def contextMenuEvent(self, e):
        act = self.actionAt(e.pos())
        par = self.parentWidget()
        if act is None and isinstance(par, QtWidgets.QMenu) and par.isVisible() \
                and par.geometry().contains(e.globalPos()):
            # an open cascade is the active popup and gets the right-click aimed at its parent
            par.contextMenuEvent(QtGui.QContextMenuEvent(e.reason(), par.mapFromGlobal(e.globalPos()),
                                                         e.globalPos()))
            return
        if act is not None and act.property("x11win"):
            import WinTasks
            if WinTasks.window_context_menu(self, act, e.globalPos()):
                self.closeAll()
            return
        if act is None or not act.data():
            return
        sub = act.menu()
        if sub is not None:          # the app item of a running-windows cascade
            act.setMenu(None)
            try:
                self._app_context_menu(act, e.globalPos())
            finally:
                act.setMenu(sub)
            return
        self._app_context_menu(act, e.globalPos())

    def _app_context_menu(self, act, pos):
        path = act.property("desktop")
        cm = QtWidgets.QMenu(self)
        cm.setStyle(self.style()); cm.setPalette(self.palette()); cm.setFont(self.font())
        run = cm.addAction("Run")
        copy = cm.addAction("Copy")
        copy.setEnabled(bool(path))
        add = cm.addMenu("Add to Drawer")
        add.setStyle(self.style()); add.setPalette(self.palette()); add.setFont(self.font())
        add.setEnabled(bool(path))
        names = panel_drawers()
        for n in names:
            add.addAction(n).setData(n)
        chosen = cm.exec(pos)
        if chosen is run:
            self.root().triggered.emit(act)
            self.closeAll()
        elif chosen is copy:
            QtWidgets.QApplication.clipboard().setMimeData(self.mime(act))
        elif chosen is not None and chosen.data() in names:
            f = os.path.join(DRAWERS, chosen.data())
            # in the panel with that drawer open: add it live (the open drawer rewrites
            # its file when it changes or closes, which would drop an append)
            DrawerMod = sys.modules.get("Drawer")
            for d in (DrawerMod.Drawer.instancelist if DrawerMod else []):
                if os.path.normpath(d.drawerfile) == os.path.normpath(f):
                    d.addEntries([path])
                    return
            try:
                lines = open(f).read().splitlines()
            except OSError:
                lines = []
            if path not in lines:
                with open(f, "a") as fh:
                    fh.write(path + "\n")


# ------------------------------------------------------------------ running windows
def _undecorate(sub):
    for a in list(sub.actions()):
        if a.property("winlist_extra"):
            sub.removeAction(a)
            a.deleteLater()
            continue
        if a.isSeparator() or not a.data():
            continue
        if a.property("plain_text") is None:
            a.setProperty("plain_text", a.text())
        old = a.menu()
        if old is not None:
            a.setMenu(None)
            old.deleteLater()
        a.setText(a.property("plain_text"))


def _cascade(sub, act, wins, home_vm, dispvm):
    """Hang the running windows of `act`'s app on it as a cascade (+ New Window)."""
    import WinTasks
    cas = DragMenu("", sub)
    cas.setStyle(sub.style()); cas.setPalette(sub.palette()); cas.setFont(sub.font())
    for w in WinTasks.sort_windows(wins):
        WinTasks.add_window_action(cas, w, home_vm)
    cas.addSeparator()
    new = cas.addAction(icon("list-add"), "New Disposable" if dispvm else "New Window")
    new.setData(act.data())
    if act.property("desktop"):
        new.setProperty("desktop", act.property("desktop"))
    act.setMenu(cas)
    # the Windows style puts the shortcut column under the submenu arrow: pad the count clear
    act.setText(act.property("plain_text") + "\t%d  " % len(wins))


def decorate_qube(sub, q, qubes):
    """aboutToShow of a qube's submenu: app items with running windows get a cascade
    listing them; windows no item claims are listed under "Other windows"."""
    try:
        import WinTasks
        _undecorate(sub)
        disp_parent = {x["name"]: x["parent"] for x in qubes if x.get("parent")}
        scope = {q["name"]}
        if q.get("dvm_template"):
            scope |= {n for n, p in disp_parent.items() if p == q["name"]}
        mine = [w for w in WinTasks.snapshot() if w.vm in scope]
        if not mine:
            return
        entries, acts = [], {}
        for i, a in enumerate(sub.actions()):
            if a.isSeparator() or not a.data() or not a.property("matchpath"):
                continue
            e = WinTasks.entry_from_desktop(a.property("matchpath"))
            if e is None:
                continue
            if not a.property("desktop"):    # inherited by a running disposable / run in the template
                e.vm, e.launches_dispvm = q["name"], False
            e.key = "item%d" % i
            entries.append(e)
            acts[e.key] = (a, e)
        by_key, other = WinTasks.group(mine, entries, disp_parent)
        for key, wins in by_key.items():
            a, e = acts[key]
            _cascade(sub, a, wins, q["name"], e.launches_dispvm)
        if other:
            sep = sub.addSeparator()
            sep.setProperty("winlist_extra", True)
            h = sub.addAction("Other windows")
            h.setEnabled(False)
            h.setProperty("winlist_extra", True)
            for w in sorted(other, key=lambda w: w.title.lower()):
                WinTasks.add_window_action(sub, w, q["name"]).setProperty("winlist_extra", True)
    except Exception as ex:          # never break the menu over the window list
        print("Qubes menu: window list: %r" % (ex,), file=sys.stderr)


def decorate_dom0(sub):
    """aboutToShow of a System tools group: dom0 apps with running windows get a cascade."""
    try:
        import WinTasks
        _undecorate(sub)
        wins = [w for w in WinTasks.snapshot() if w.vm is None]
        if not wins:
            return
        by_key, _ = WinTasks.group(wins, WinTasks.all_entries())
        for a in sub.actions():
            if a.isSeparator() or not a.data() or not a.property("matchpath"):
                continue
            ws = by_key.get(os.path.basename(a.property("matchpath")))
            if ws:
                _cascade(sub, a, ws, None, False)
    except Exception as ex:
        print("Qubes menu: window list: %r" % (ex,), file=sys.stderr)


def add_items(menu, items):
    from Favorites import elide, is_qube_entry   # a qube's app name may be ~1000 characters
    for it in items:
        if it is None:
            menu.addSeparator()
            continue
        label, ic, cmd = it[:3]
        src = (it[4] if len(it) > 4 and it[4] else None) or (it[3] if len(it) > 3 else None)
        if not src or is_qube_entry(src):
            label = elide(label)
        act = menu.addAction(icon(ic, it[3] if len(it) > 3 else None), label.replace("&", "&&"))
        act.setData(cmd)
        if len(it) > 3 and it[3]:
            act.setProperty("desktop", it[3])
        if len(it) > 4 and it[4]:
            act.setProperty("matchpath", it[4])     # whose windows this item lists (WinTasks)
        elif len(it) > 3 and it[3]:
            act.setProperty("matchpath", it[3])


def build(section, qubes, apps, running_first=False, chooser=False):
    """The menu of one section. chooser=True: plain menus for picking an app (the panel's
    Choose Application): no dragging, no running-window cascades, no running disposables,
    and only entries with a .desktop file can be picked."""
    Menu = QtWidgets.QMenu if chooser else DragMenu
    menu = Menu()
    title = menu.addAction(SECTIONS[section])
    title.setEnabled(False)
    menu.addSeparator()
    subs = []
    if section == "system":
        for group, items in system_groups(apps):
            if items:
                sub = Menu(group, menu)
                menu.addMenu(sub)
                add_items(sub, items)
                subs.append(sub)
                if not chooser:
                    sub.aboutToShow.connect(lambda sub=sub: decorate_dom0(sub))
    else:
        sel = section_qubes(section, qubes, running_first)
        if chooser:
            sel = [q for q in sel if not q.get("parent")]
        if not sel:
            menu.addAction("(none)").setEnabled(False)
        for q in sel:
            label = q["name"] + ("  \u25cf" if q.get("running") else "")
            sub = Menu(label.replace("&", "&&"), menu)
            sub.setIcon(icon(q.get("icon")))
            menu.addMenu(sub)
            items = qube_apps(section, q, apps)
            if items:
                add_items(sub, items)
            else:
                sub.addAction("(no applications)").setEnabled(False)
            subs.append(sub)
            if not chooser:
                sub.aboutToShow.connect(lambda sub=sub, q=q: decorate_qube(sub, q, qubes))
    if chooser:
        for sub in subs:
            for a in sub.actions():
                path = a.property("desktop")
                if not a.isSeparator() and not (path and os.path.isfile(path)):
                    a.setEnabled(False)
    return menu


#: Choose Application > CDE Apps: the panel's own entries (CdePanel/applications, and the
#: ones install-dom0.sh writes), dom0's files in ~/.local/share/applications. First the
#: five that follow the workspace's favorite qubes (Favorites.CDE_ROLE_ENTRY), then the rest.
CDE_FOLLOW = [("Web browser", "cdemotif-web-browser.desktop"), ("Email client", "cdemotif-mail.desktop"),
              ("File manager", "cdemotif-file-manager.desktop"), ("Terminal", "cdemotif-terminal.desktop"),
              ("Calendar", "cdemotif-calendar.desktop")]
CDE_SKIP = ("cdemotif-install-icon.desktop",)     # a drawer helper, not an app


def cde_apps_menu(Menu=None):
    """The CDE Apps submenu of Choose Application: only dom0's own cdemotif-* entries
    (never a qube's, even if one were named so), each action with its .desktop file as
    the 'desktop' property."""
    from Favorites import is_qube_entry
    Menu = Menu or QtWidgets.QMenu
    menu = Menu("CDE Apps")
    d = APP_DIRS[0]
    def entry(path):
        if not os.path.isfile(path) or is_qube_entry(path):
            return None
        try:
            return DesktopEntry.DesktopEntry(path)
        except Exception:
            return None
    head = menu.addAction("Follow the favorite qubes:")
    head.setEnabled(False)
    follow = set()
    for label, n in CDE_FOLLOW:
        follow.add(n)
        path = os.path.join(d, n)
        e = entry(path)
        if e is None:
            continue
        add_items(menu, [(label, e.getIcon(), exec_parse(e), path)])
    rest = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        names = []
    for n in names:
        if not (n.startswith("cdemotif-") and n.endswith(".desktop")) or n in follow or n in CDE_SKIP:
            continue
        path = os.path.join(d, n)
        e = entry(path)
        if e is None or e.getHidden():
            continue
        name = (e.getName() or n[:-8]).strip()
        if name.startswith("CDE/Motif "):
            name = name[len("CDE/Motif "):]
        if e.get("X-CDE-QubesMenu"):
            name = "Qubes menu: " + name
        rest.append((name, e.getIcon(), exec_parse(e), path))
    if rest:
        menu.addSeparator()
        add_items(menu, sorted(rest, key=lambda i: i[0].lower()))
    return menu


def chooser_menus(parent):
    """Submenus CDE Apps (cde_apps_menu), then Apps / Templates / Service qubes / System
    tools as in the panel's Qubes menus, for picking an app; added to `parent`. A picked
    action has the .desktop file as its 'desktop' property."""
    menus = []
    m = cde_apps_menu()
    m.setParent(parent, m.windowFlags())       # inherits the panel's menu look (stylesheet)
    parent.addMenu(m)
    menus.append(m)
    apps = load_desktop_files()
    try:
        qubes = load_qubes()
        first = bool(qubes) and sort_running()
    except Exception as e:   # no Admin API: dom0's own tools only
        print("Choose Application: " + repr(e))
        qubes, first = [], False
    for section in ("apps", "templates", "service", "system"):
        m = build(section, qubes if section != "system" else [], apps, first, chooser=True)
        for a in m.actions()[:2]:   # title + separator: the submenu's own title says it
            m.removeAction(a)
        m.setTitle(SECTIONS[section])
        m.setParent(parent, m.windowFlags())   # inherits the panel's menu look (stylesheet)
        parent.addMenu(m)
        menus.append(m)
    return menus   # keep references: addMenu() does not take ownership


def main():
    section = sys.argv[1] if len(sys.argv) > 1 else "apps"
    if section not in SECTIONS:
        sys.exit("usage: QubesMenu.py " + "|".join(SECTIONS))
    qapp = QtWidgets.QApplication(sys.argv[:1])
    qapp.setStyle("Windows")
    import PopupKeys
    PopupKeys.install(qapp)  # Xfce shortcuts keep working while this menu is open
    pal, _ = cde_palette()
    if pal:
        qapp.setPalette(pal)
    qapp.setFont(panel_font())
    apps = load_desktop_files()
    qubes = [] if section == "system" else load_qubes()
    menu = build(section, qubes, apps, section != "system" and sort_running())
    chosen_win = []
    def launch(act):
        if act is not None and act.property("x11win"):
            chosen_win.append(int(act.property("x11win")))   # activated once the menu is gone
            return
        if act is not None and act.data():
            subprocess.Popen(list(act.data()), start_new_session=True, cwd=os.path.expanduser('~'), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    menu.triggered.connect(launch)          # clicks, and Run from the right-click menu
    menu.exec(QtGui.QCursor.pos())
    if DRAGGED:
        # the drop target (a panel button, a drawer) fetches the dragged .desktop path
        # from this process after the drop: stay alive a moment so it can
        QtCore.QTimer.singleShot(3000, qapp.quit)
        qapp.exec()
    if chosen_win:
        import WinTasks
        WinTasks.activate(chosen_win[0])


if __name__ == "__main__":
    main()
