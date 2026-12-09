#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Favorite qubes of a workspace (WorkspaceMenu.py keeps the lists, in tick order).

The first favorite of a workspace is its primary qube. On that workspace the panel's
file manager, terminal, web browser and calendar buttons start that qube's app for
the job instead of their own; the drawers of those buttons list the app of every
favorite qube, primary first, above their own (global) entries. A workspace without
favorites, or whose primary qube has no app for a button, keeps the button as it is.

Which app a qube has comes from Qubes' own data in dom0 (qubes-desktop-linux-common,
qubesappmenus): every app a qube offers is a template in
~/.local/share/qubes-appmenus/<qube>/apps.templates/ or in its template's (and so on up),
with the app's Categories kept (receive.py). For a button the app is, in this order:
the same app as the button's own (by file name), Qubes' generic one where it has one
("Run Terminal", "Open File Manager": every Qubes template ships them, they start
whatever the template has), else an app of the button's category, the ones in the
qube's menu first. Entries are the Qubes menu's own .desktop files when Qubes made one;
otherwise they are written like qvm-appmenus writes them into FAV_DIR. Disposable
templates with the appmenus-dispvm feature start a new disposable, as in the Qubes menu.

Qube details (template chain, label, disposable setting) come from the Admin API once
(load(), at startup and when favorites change), never on a workspace switch.
SPDX-License-Identifier: MIT
"""
import os
import re
import shlex

DATA_HOME = os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share')
APPMENUS = os.path.join(DATA_HOME, 'qubes-appmenus')        # qubesappmenus.basedir
APPS = os.path.join(DATA_HOME, 'applications')
FAV_DIR = os.path.join(DATA_HOME, 'cde-qubes', 'favorites')

#: role -> desktop Category of the apps for it (freedesktop menu spec)
ROLE_CATEGORY = {'files': 'FileManager', 'terminal': 'TerminalEmulator',
                 'browser': 'WebBrowser', 'calendar': 'Calendar'}
ROLE_NAME = {'files': 'File manager', 'terminal': 'Terminal',
             'browser': 'Web browser', 'calendar': 'Calendar'}
#: Qubes' generic entries (qubes-core-agent-linux app-menu/, in every template)
GENERIC = {'terminal': 'qubes-run-terminal.desktop', 'files': 'qubes-open-file-manager.desktop'}
#: drawer file names of the default layout (GenDefaultDrawersAndLayout.py) -> role
DRAWER_ROLE = {'FileManager': 'files', 'TerminalEmulator': 'terminal', 'Internet': 'browser'}
#: Qubes label colours (qubes-core-admin defaults), for the sandbox test hook
LABELS = {'red': '#cc0000', 'orange': '#f57900', 'yellow': '#edd400', 'green': '#73d216',
          'gray': '#555753', 'blue': '#3465a4', 'purple': '#75507b', 'black': '#000000'}

_info = {}          # qube name -> details dict, or None (no such qube)
_loaded = False


def escape(name):
    """qubesappmenus.vm_name_escape: a qube name inside a .desktop file name."""
    return '_' + name.replace('_', '_u').replace('-', '_d').replace('.', '_p')


def favorites(opts, nr):
    favs = getattr(opts, 'workspacefavorites', None) or {}
    return list(favs.get(nr, favs.get(str(nr), [])))


# ---------------------------------------------------------------- qube details
def load(names):
    """Read the details of these qubes (Admin API). True when the API answered."""
    global _loaded
    fake = os.environ.get('QUBESMENU_FAKE')          # sandbox test hook (QubesMenu.py)
    if fake:
        import json
        qs = {q['name']: q for q in json.load(open(fake))}
        for n in names:
            q = qs.get(n)
            if q is None:
                _info[n] = None
                continue
            label = q.get('label') or (q.get('icon') or '').rsplit('-', 1)[-1]
            chain, t = [n], q.get('template')
            while t and t not in chain:
                chain.append(t)
                t = (qs.get(t) or {}).get('template')
            _info[n] = {'name': n, 'label': label, 'color': LABELS.get(label, '#808080'),
                        'icon': q.get('icon') or 'appvm-' + label, 'chain': chain,
                        'dispvm': bool(q.get('dvm_template') and q.get('appmenus_dispvm'))}
        _loaded = True
        return True
    try:
        import qubesadmin
        app = qubesadmin.Qubes()
        domains = app.domains
    except Exception as e:                  # qubesd not up yet (login) or not reachable
        print('favorite qubes: cannot read qube details: ' + repr(e))
        return False
    ok = True
    for n in names:
        try:
            try:
                vm = domains[n]
            except KeyError:
                _info[n] = None             # no such qube (any more)
                continue
            chain, v = [], vm
            while v is not None and str(v) not in chain:
                chain.append(str(v))
                try:
                    v = v.template
                except AttributeError:      # no template property (TemplateVM, Standalone)
                    v = None
            try:
                dispvm = bool(vm.template_for_dispvms) and bool(vm.features.get('appmenus-dispvm', False))
            except AttributeError:
                dispvm = False
            _info[n] = {'name': n, 'label': str(vm.label.name),
                        'color': '#' + str(vm.label.color)[-6:], 'icon': str(vm.icon),
                        'chain': chain, 'dispvm': dispvm}
        except Exception as e:              # this qube only; the others still work
            print('favorite qubes: cannot read %s: %r' % (n, e))
            ok = False
    _loaded = True
    return ok


def current_workspace():
    """The workspace shown (1-based), or None if it cannot be read: then the buttons
    keep their own apps rather than guess a workspace."""
    try:
        import WorkspaceFuncs
        return WorkspaceFuncs.ewmh.getCurrentDesktop() + 1
    except Exception:
        return None


def info(name):
    return _info.get(name)


def all_favorite_names(opts):
    favs = getattr(opts, 'workspacefavorites', None) or {}
    out = []
    for lst in favs.values():
        for n in lst or []:
            if n not in out:
                out.append(n)
    return out


# ---------------------------------------------------------------- apps of a qube
def _entry(path):
    """The [Desktop Entry] keys of a .desktop file (as qubesappmenus reads them)."""
    out, main = {}, False
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.rstrip('\n')
                if line.startswith('['):
                    main = line == '[Desktop Entry]'
                    continue
                if main and '=' in line:
                    k, v = line.split('=', 1)
                    out.setdefault(k.strip(), v.strip())
    except OSError:
        pass
    return out


def available(qi):
    """{template file name: path} of every app the qube offers (get_available_filenames)."""
    out = {}
    for name in qi['chain']:
        d = os.path.join(APPMENUS, name, 'apps.templates')
        try:
            files = sorted(os.listdir(d))
        except OSError:
            continue
        for f in files:
            if f.endswith('.desktop') and f not in out:
                out[f] = os.path.join(d, f)
    return out


def _in_menu(qi):
    prefix = ('org.qubes-os.dispvm.' if qi['dispvm'] else 'org.qubes-os.vm.') + escape(qi['name']) + '.'
    try:
        return {f[len(prefix):] for f in os.listdir(APPS) if f.startswith(prefix)}
    except OSError:
        return set()


def like_name(desktop_path):
    """The app file name to look for in a qube: a qube app's own name (X-Qubes-AppName),
    else the .desktop file's name (a dom0 app may exist in the qube too)."""
    if not desktop_path:
        return None
    e = _entry(desktop_path)
    app = e.get('X-Qubes-AppName')
    return (app + '.desktop') if app else os.path.basename(desktop_path)


def pick(qi, role, like=None):
    """The template file name of the qube's app for this role, or None."""
    apps = available(qi)
    if like and like in apps:
        return like
    g = GENERIC.get(role)
    if g in apps:
        return g
    cat = ROLE_CATEGORY[role]
    menu = _in_menu(qi)
    cands = []
    for f, p in apps.items():
        e = _entry(p)
        if e.get('NoDisplay', '').lower() == 'true':
            continue
        if cat in [c.strip() for c in e.get('Categories', '').split(';')]:
            cands.append(f)
    cands.sort(key=lambda f: (f not in menu, f.lower()))
    return cands[0] if cands else None


def _tinted_icon(qi, icon_file):
    """A label-tinted icon for an app Qubes made none for (it tints only menu apps,
    appicons_create): Qubes' own tint (qubesimgconverter) of the template icon."""
    for name in qi['chain']:
        src = os.path.join(APPMENUS, name, 'apps.tempicons', icon_file)
        if os.path.isfile(src):
            break
    else:
        return None
    dst_dir = os.path.join(FAV_DIR, 'icons', qi['name'])
    dst = os.path.join(dst_dir, icon_file)
    try:
        if not os.path.isfile(dst) or os.path.getmtime(src) > os.path.getmtime(dst):
            import qubesimgconverter
            os.makedirs(dst_dir, exist_ok=True)
            qubesimgconverter.tint(src, dst, qi['color'])
        return dst
    except Exception as e:
        print('favorite qubes: no tinted icon for %s: %r' % (icon_file, e))
        return None


def entry_path(qi, app):
    """A .desktop file starting this app in this qube (in a new disposable for a
    disposable template with appmenus-dispvm): the Qubes menu's own file if Qubes made
    one, else one written the way qvm-appmenus writes it (write_desktop_file)."""
    dispvm = qi['dispvm']
    own = os.path.join(APPS, ('org.qubes-os.dispvm.' if dispvm else 'org.qubes-os.vm.')
                       + escape(qi['name']) + '.' + app)
    if os.path.isfile(own):
        return own
    tpl = available(qi).get(app)
    if not tpl:
        return None
    with open(tpl, encoding='utf-8') as f:
        src = f.read()
    if dispvm:
        if '\nX-Qubes-DispvmExec=' not in src:
            return None                     # this app cannot start in a disposable
        src = (src.replace('\nExec=', '\nX-Qubes-NonDispvmExec=')
                  .replace('\nX-Qubes-DispvmExec=', '\nExec=')
                  .replace('\nName=%VMNAME%', '\nName=%VMNAME% (dvm)'))
    vmdir = os.path.join(APPMENUS, qi['name'])
    icon = ('dispvm-' + qi['label']) if dispvm else qi['icon']
    data = src.replace('%VMNAME%', qi['name']).replace('%VMDIR%', vmdir).replace('%XDGICON%', icon)
    m = re.search(r'^Icon=(.*)$', data, re.M)
    if m and m.group(1).startswith(vmdir + '/') and not os.path.isfile(m.group(1)):
        tinted = _tinted_icon(qi, os.path.basename(m.group(1)))
        data = data.replace(m.group(0), 'Icon=' + (tinted or icon))
    out = os.path.join(FAV_DIR, 'cde-qubes-fav.' + ('d' if dispvm else 'v') + escape(qi['name']) + '.' + app)
    try:
        with open(out, encoding='utf-8') as f:
            if f.read() == data:
                return out
    except OSError:
        pass
    os.makedirs(FAV_DIR, exist_ok=True)
    tmp = out + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(data)
    os.replace(tmp, out)
    return out


# ---------------------------------------------------------------- what the panel asks
def role_of(desktop_path, drawerfile, kind):
    """Which of the four buttons a panel column is: 'files', 'terminal', 'browser',
    'calendar' or None. The date button is the calendar; a launcher by its drawer's
    default name, else, for a dom0 app, by its Categories. A launcher pinned to one
    qube's app (X-Qubes-VmName) without such a drawer stays that qube's: it is not one
    of the four buttons. The clock is not one of them either."""
    if kind == 'date':
        return 'calendar' if desktop_path else None
    if kind != 'launcher':
        return None
    r = DRAWER_ROLE.get(os.path.basename(drawerfile or ''))
    if r:
        return r
    if desktop_path:
        e = _entry(desktop_path)
        if e.get('X-Qubes-VmName'):
            return None
        cats = [c.strip() for c in e.get('Categories', '').split(';')]
        for role, cat in ROLE_CATEGORY.items():
            if cat in cats:
                return role
        if os.path.basename(desktop_path) == 'cdemotif-file-manager.desktop':
            return 'files'
    return None


def target(opts, ws, role, like=None):
    """(desktop path, qube details) the button starts on workspace ws, or None (the
    button's own app)."""
    if not role or ws is None:
        return None
    favs = favorites(opts, ws)
    if not favs:
        return None
    qi = _info.get(favs[0])
    if not qi:
        return None
    app = pick(qi, role, like)
    path = entry_path(qi, app) if app else None
    return (path, qi) if path else None


def drawer_entries(opts, ws, role, like=None):
    """[(desktop path, qube details, primary)] for a role drawer on workspace ws."""
    out = []
    if not role or ws is None:
        return out
    for i, n in enumerate(favorites(opts, ws)):
        qi = _info.get(n)
        if not qi:
            continue
        app = pick(qi, role, like)
        path = entry_path(qi, app) if app else None
        if path:
            out.append((path, qi, i == 0))
    return out


def launch(path):
    """Start an entry by its own Exec line (qvm-run ...): gtk-launch finds only files in
    the applications directories, and these may live in FAV_DIR."""
    from MiscFun import run_bg
    cmd = _entry(path).get('Exec', '')
    argv = [a for a in shlex.split(cmd) if not re.fullmatch(r'%[a-zA-Z]', a)]
    if not argv:
        print('favorite qubes: no Exec in ' + path)
        return None
    print('favorite qubes: running ' + ' '.join(shlex.quote(a) for a in argv))
    return run_bg(argv)
