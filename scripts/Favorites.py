#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Favorite qubes of a workspace (WorkspaceMenu.py keeps the lists, in tick order).

The first favorite of a workspace is its primary qube. On that workspace the panel's
file manager, terminal, web browser, email client and calendar buttons start that qube's app for
the job instead of their own; the drawers of those buttons list the app of every
favorite qube, primary first, above their own (global) entries. On a workspace without
favorites the web browser button starts the browser in a new disposable of the default
disposable template (default_dispvm; DVM_ROLES) unless the button is pinned to a qube's
own app; the email client button (NO_DOM0_ROLES: dom0 has none) starts nothing; the
other buttons keep their own apps. On a workspace with favorites the button never
falls back to its own app: if the primary qube has no app for it (or its details are
not known), the click starts nothing and says so (fail closed).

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

Qube details (template chain, label, disposable setting) and default_dispvm come from
the Admin API in load(): at startup, when favorites change and every minute (cdepanel);
default_dispvm is read again at a click on its browser. Never on a workspace switch.
SPDX-License-Identifier: MIT
"""
import hashlib
import os
import re
import shlex
import time

DATA_HOME = os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share')
APPMENUS = os.path.join(DATA_HOME, 'qubes-appmenus')        # qubesappmenus.basedir
APPS = os.path.join(DATA_HOME, 'applications')
FAV_DIR = os.path.join(DATA_HOME, 'cde-qubes', 'favorites')

#: role -> desktop Category of the apps for it (freedesktop menu spec)
ROLE_CATEGORY = {'files': 'FileManager', 'terminal': 'TerminalEmulator',
                 'browser': 'WebBrowser', 'mail': 'Email', 'calendar': 'Calendar'}
ROLE_NAME = {'files': 'File manager', 'terminal': 'Terminal',
             'browser': 'Web browser', 'mail': 'Email client', 'calendar': 'Calendar'}
#: Qubes' generic entries (qubes-core-agent-linux app-menu/, in every template)
GENERIC = {'terminal': 'qubes-run-terminal.desktop', 'files': 'qubes-open-file-manager.desktop'}
#: drawer file names of the default layout (GenDefaultDrawersAndLayout.py) -> role
DRAWER_ROLE = {'FileManager': 'files', 'TerminalEmulator': 'terminal', 'Internet': 'browser'}
#: the panel's own entries for the five buttons (CdePanel/applications; offered in Choose
#: Application > CDE Apps): a launcher with one of them has its role whatever its drawer
CDE_ROLE_ENTRY = {'cdemotif-web-browser.desktop': 'browser', 'cdemotif-mail.desktop': 'mail',
                  'cdemotif-file-manager.desktop': 'files', 'cdemotif-terminal.desktop': 'terminal',
                  'cdemotif-calendar.desktop': 'calendar'}
#: Qubes label colours (qubes-core-admin defaults), for the sandbox test hook
LABELS = {'red': '#cc0000', 'orange': '#f57900', 'yellow': '#edd400', 'green': '#73d216',
          'gray': '#555753', 'blue': '#3465a4', 'purple': '#75507b', 'black': '#000000'}

_info = {}          # qube name -> details dict, or None (no such qube)
_loaded = False
_default_dvm = None  # dom0's default_dispvm (qubesd): the browser on workspaces without favorites
_dvm_read = False    # default_dispvm was read at least once

#: bounds on what a qube controls (number and size of its app templates and icons)
MAX_SCAN = 2000             # app templates parsed when looking for an app by category
MAX_NAME = 64               # characters of an app name shown in the panel
ICON_PX = 128               # tinted icons are made at most this size
ICON_MAX_PX = 2048          # qubesimgconverter.ICON_MAXSIZE: bigger sources are refused
ICON_MAX_BYTES = 4 << 20    # and so are source files bigger than this
#: a template file name as receive.py writes it (line_rx, plus .desktop)
_APP_RE = re.compile(r'\A[a-zA-Z0-9._-]+\.desktop\Z')
#: .desktop names Qubes generates for a qube (qubesappmenus _is_old_path, without the
#: <= R4.1 directory names) and the ones this panel writes into FAV_DIR
QUBE_PREFIXES = ('org.qubes-os.vm._', 'org.qubes-os.dispvm._', 'org.qubes-os.qubes-vm-settings._',
                 'cde-qubes-fav.')

_avail_cache = {}   # (qube name, dispvm) -> (key, {template file name: path})
_pick_cache = {}    # (qube name, dispvm, role, like) -> (key, template file name or None)


def is_qube_entry(path):
    """True for a .desktop file that belongs to a qube (starts something in a qube, or
    its name and contents come from one): a Qubes menu entry, a favorites entry (FAV_DIR)
    or any entry with X-Qubes-VmName / the X-Qubes-VM category. Works on a missing file
    by its name and directory alone."""
    if not path:
        return False
    path = os.path.expanduser(path)
    base = os.path.basename(path)
    if base.startswith(QUBE_PREFIXES):
        return True
    try:
        if os.path.dirname(os.path.abspath(os.path.expanduser(path))) == os.path.abspath(FAV_DIR):
            return True
    except (OSError, ValueError):
        return True
    if os.path.isfile(path):
        e = _entry(path)
        if e.get('X-Qubes-VmName', '').strip():
            return True
        if 'X-Qubes-VM' in [c.strip() for c in e.get('Categories', '').split(';')]:
            return True
    return False


def elide(text, n=MAX_NAME):
    """A name for display, cut at n characters (the '<qube>: ' prefix comes first and
    stays)."""
    text = ' '.join(str(text or '').split())
    return text if len(text) <= n else text[:n - 1].rstrip() + '\u2026'


def shown(path, text, n=MAX_NAME):
    """text (a name, comment, ... of .desktop file path) for display: elided when it
    comes from a qube (is_qube_entry), as it is for dom0's own entries."""
    return elide(text, n) if is_qube_entry(path) else text


def escape(name):
    """qubesappmenus.vm_name_escape: a qube name inside a .desktop file name."""
    return '_' + name.replace('_', '_u').replace('-', '_d').replace('.', '_p')


def favorites(opts, nr):
    favs = getattr(opts, 'workspacefavorites', None) or {}
    return list(favs.get(nr, favs.get(str(nr), [])))


# ---------------------------------------------------------------- qube details
def load(names):
    """Read the details of these qubes (Admin API). True when the API answered."""
    global _loaded, _default_dvm, _dvm_read
    names = list(dict.fromkeys(list(names) + _entry_qubes()))
    before = {n: _info.get(n, _UNREAD) for n in names}
    before[_DVM_KEY] = _default_dvm
    fake = os.environ.get('QUBESMENU_FAKE')          # sandbox test hook (QubesMenu.py)
    if fake:
        import json
        qs = {q['name']: q for q in json.load(open(fake))}
        _default_dvm = next((q['name'] for q in qs.values() if q.get('default_dispvm')), None)
        _dvm_read = True
        if _default_dvm and _default_dvm not in names:
            names.append(_default_dvm)
            before.setdefault(_default_dvm, _info.get(_default_dvm, _UNREAD))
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
                        'dispvm': bool(q.get('dvm_template') and q.get('appmenus_dispvm')),
                        'dvm_template': bool(q.get('dvm_template'))}
        _loaded = True
        _after_load(before)
        return True
    try:
        import qubesadmin
        app = qubesadmin.Qubes()
        domains = app.domains
    except Exception as e:                  # qubesd not up yet (login) or not reachable
        print('favorite qubes: cannot read qube details: ' + repr(e))
        return False
    dvm_ok = True
    try:
        _default_dvm = _read_default_dvm(app)
        _dvm_read = True
    except Exception as e:                  # qubesd not up yet (Qubes() connects lazily)
        print('favorite qubes: cannot read default_dispvm: %r' % e)
        dvm_ok = False                      # keep the last value; load() returns False
    if _default_dvm and _default_dvm not in names:
        names.append(_default_dvm)
        before.setdefault(_default_dvm, _info.get(_default_dvm, _UNREAD))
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
                dvm_template = bool(vm.template_for_dispvms)
            except AttributeError:
                dvm_template = False
            try:
                dispvm = dvm_template and bool(vm.features.get('appmenus-dispvm', False))
            except AttributeError:
                dispvm = False
            _info[n] = {'name': n, 'label': str(vm.label.name),
                        'color': '#' + str(vm.label.color)[-6:], 'icon': str(vm.icon),
                        'chain': chain, 'dispvm': dispvm, 'dvm_template': dvm_template}
        except Exception as e:              # this qube only; the others still work
            print('favorite qubes: cannot read %s: %r' % (n, e))
            ok = False
    _loaded = True
    _after_load(before)
    return ok and dvm_ok


def _read_default_dvm(app):
    """dom0's default_dispvm (what dom0 itself starts disposables from; it defaults to the
    global one), else the global default_dispvm; None when unset. Raises if qubesd fails."""
    try:
        d = app.domains['dom0'].default_dispvm
    except (AttributeError, KeyError):
        d = app.default_dispvm
    return str(d) if d else None


def refresh_default_dvm():
    """Read default_dispvm again (one Admin API call, at a click); True if it changed (the
    caller then reloads). False also when it cannot be read."""
    if os.environ.get('QUBESMENU_FAKE'):
        return False
    try:
        import qubesadmin
        new = _read_default_dvm(qubesadmin.Qubes())
    except Exception as e:
        print('favorite qubes: cannot read default_dispvm: %r' % e)
        return False
    return new != _default_dvm


def _entry_qubes():
    """Qubes that generated entries in FAV_DIR belong to (also ones no longer among the
    favorites: a copy of their entry may sit on a panel button or in a drawer)."""
    out = []
    try:
        names = os.listdir(FAV_DIR)
    except OSError:
        return out
    for f in names:
        if f.startswith('cde-qubes-fav.') and f.endswith('.desktop'):
            vm = _entry(os.path.join(FAV_DIR, f)).get('X-Qubes-VmName', '')
            if vm and vm not in out:
                out.append(vm)
    return out


_UNREAD = object()
_DVM_KEY = object()     # key of the default_dispvm name in load()'s "before" snapshot


def _after_load(before):
    """New qube details: when any of them changed (or were read for the first time),
    forget cached scans, bring generated entries up to date (label colour) and remove
    the ones that can no longer start anything. Unchanged details (the periodic
    re-read) keep the caches."""
    try:
        trim()
    except Exception as e:
        print('favorite qubes: trimming %s: %r' % (FAV_DIR, e))
    if all((_default_dvm if n is _DVM_KEY else _info.get(n, _UNREAD)) == v
           for n, v in before.items()):
        return
    _avail_cache.clear()
    _pick_cache.clear()
    try:
        prune()
    except Exception as e:
        print('favorite qubes: cleaning %s: %r' % (FAV_DIR, e))


MAX_ENTRIES_PER_QUBE = 16


def trim():
    """At most MAX_ENTRIES_PER_QUBE generated entries per qube, the most recently used
    kept: a qube that changes which app has a role on every re-sync would otherwise add
    one file per change. Cheap (names and mtimes, and the dropped entries' icons)."""
    try:
        names = os.listdir(FAV_DIR)
    except OSError:
        return
    per = {}
    for f in names:
        if f.startswith('cde-qubes-fav.') and f.endswith('.desktop'):
            vm = f[len('cde-qubes-fav.'):].split('.', 1)[0]     # d/v + escaped name
            p = os.path.join(FAV_DIR, f)
            try:
                per.setdefault(vm, []).append((os.path.getmtime(p), p))
            except OSError:
                pass
    for vm, files in per.items():
        for _, p in sorted(files, reverse=True)[MAX_ENTRIES_PER_QUBE:]:
            icon = _entry(p).get('Icon', '')
            _unlink(p)
            if icon.startswith(os.path.join(FAV_DIR, 'icons') + os.sep):
                _unlink(icon)               # its tinted icon (one per app file name)


def _gone(qi, app, p):
    """A generated entry that can no longer start what it says: the qube or its app is
    gone, or the disposable setting flipped (the entry has the other file name)."""
    return qi is None or not _template(qi, app) or _fav_path(qi, app) != p


def _stale(qi, p, e):
    """A generated entry whose icon is of an old label colour."""
    icon = e.get('Icon', '')
    tinted = os.path.join(FAV_DIR, 'icons', qi['name']) + os.sep
    if icon.startswith(tinted):
        return not icon.startswith(tinted + qi['color'].lstrip('#').lower() + os.sep)
    if icon and os.sep not in icon:         # a class icon name (appvm-red, dispvm-red)
        return icon not in (qi['icon'], 'dispvm-' + qi['label'])
    return False                            # Qubes' own icon file: Qubes re-tints it


def prune():
    """Clean FAV_DIR without slow work (no tinting here: it runs on the panel's GUI
    thread). A generated entry of a qube whose details were just read is removed when it
    can no longer start its app (_gone), and rewritten with the qube's class icon when
    its icon is of an old label (_stale); entry_path() tints it again when the panel
    next shows or starts that app. Entries of qubes not read are kept: a copy may sit on
    a panel button or in a drawer. Tinted icons no remaining entry names are removed."""
    try:
        names = os.listdir(FAV_DIR)
    except OSError:
        return
    for f in names:
        p = os.path.join(FAV_DIR, f)
        if f.endswith('.tmp'):
            _unlink(p)
            continue
        if not (f.startswith('cde-qubes-fav.') and f.endswith('.desktop')):
            continue
        e = _entry(p)
        vm, app = e.get('X-Qubes-VmName', ''), e.get('X-Qubes-AppName', '') + '.desktop'
        if vm not in _info:
            continue                        # not a qube whose details we have
        qi = _info[vm]
        d = dvm_info() if vm == _default_dvm else None
        if qi and d and _fav_path(d, app) == p:
            qi = d                          # the browser in a new disposable (see target)
        if _gone(qi, app, p):
            _unlink(p)
        elif _stale(qi, p, e):
            try:
                _write_entry(qi, app, tint=False)
            except Exception as ex:
                print('favorite qubes: cannot refresh %s: %r' % (f, ex))
    keep = set()
    for f in os.listdir(FAV_DIR):
        if f.endswith('.desktop'):
            icon = _entry(os.path.join(FAV_DIR, f)).get('Icon', '')
            if icon:
                keep.add(os.path.abspath(icon))
    top = os.path.join(FAV_DIR, 'icons')
    for d, dirs, files in os.walk(top, topdown=False):
        for f in files:
            p = os.path.join(d, f)
            if os.path.abspath(p) not in keep:
                _unlink(p)
        if d != top:
            try:
                os.rmdir(d)                 # only if empty
            except OSError:
                pass


def _unlink(p):
    try:
        os.unlink(p)
    except OSError:
        pass


def current_workspace():
    """The workspace shown (1-based), or None if it cannot be read: then a button that
    could be redirected starts nothing rather than guess a workspace (redirects())."""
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
        with open(path, encoding='utf-8', errors='replace') as f:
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


def _dirs_key(qi):
    """What a scan of the qube's apps depends on: the mtimes of its template chain's
    apps.templates directories and of the applications directory (Qubes menu entries).
    None while one of them changed in the last 2 s (a change in the same clock tick
    would not show in the mtime): then nothing is cached."""
    key, now = [], time.time_ns()
    for d in [os.path.join(APPMENUS, n, 'apps.templates') for n in qi['chain']] + [APPS]:
        try:
            st = os.stat(d)
        except OSError:
            key.append((d, None))
            continue
        if now - st.st_mtime_ns < 2 * 10**9:
            return None
        key.append((d, st.st_mtime_ns, st.st_ino))
    return (qi['name'], tuple(qi['chain']), qi['dispvm'], tuple(key))


def available(qi):
    """{template file name: path} of every app the qube offers (get_available_filenames).
    Cached until a directory of the chain changes."""
    key = _dirs_key(qi)
    c = _avail_cache.get((qi['name'], qi['dispvm']))
    if key is not None and c and c[0] == key:
        return c[1]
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
    if key is not None:
        _avail_cache[(qi['name'], qi['dispvm'])] = (key, out)
    return out


def _template(qi, app):
    """Path of the qube's template file for app (first in the chain), or None. A direct
    look-up, independent of how many apps the qube has."""
    if not app or not _APP_RE.match(app):
        return None
    for name in qi['chain']:
        p = os.path.join(APPMENUS, name, 'apps.templates', app)
        if os.path.isfile(p):
            return p
    return None


def _in_menu(qi):
    kinds = ['org.qubes-os.dispvm.' if qi['dispvm'] else 'org.qubes-os.vm.']
    if qi.get('default_dvm'):               # forced disposable: its menu may be the plain one
        kinds.append('org.qubes-os.vm.')
    prefixes = tuple(k + escape(qi['name']) + '.' for k in kinds)
    try:
        return {f[len(p):] for f in os.listdir(APPS) for p in prefixes if f.startswith(p)}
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


def _fits(path, cat):
    """The template at path is a shown app of this category."""
    if not path:
        return False
    e = _entry(path)
    if e.get('NoDisplay', '').lower() == 'true':
        return False
    return cat in [c.strip() for c in e.get('Categories', '').split(';')]


def pick(qi, role, like=None):
    """The template file name of the qube's app for this role, or None. The same app
    and the generic one are looked up directly; the category scan reads at most
    MAX_SCAN templates, the qube's menu apps first, and is cached until a directory of
    the chain (or the Qubes menu) changes."""
    if like and _template(qi, like):
        return like
    g = GENERIC.get(role)
    if g and _template(qi, g):
        return g
    ck = (qi['name'], qi['dispvm'], role, like)
    key = _dirs_key(qi)
    c = _pick_cache.get(ck)
    cat = ROLE_CATEGORY[role]
    # a cached app is re-read (one small file): a re-sync can rewrite a template in place,
    # which does not move the directory's mtime. A cached "no app" stays (fails closed).
    if key is not None and c and c[0] == key and (c[1] is None or _fits(_template(qi, c[1]), cat)):
        return c[1]
    apps = available(qi)
    menu = _in_menu(qi)
    found = None
    # the first match in this order is the one the full sort would put first
    for f in sorted(apps, key=lambda f: (f not in menu, f.lower()))[:MAX_SCAN]:
        if _fits(apps[f], cat):
            found = f
            break
    if key is not None:
        _pick_cache[ck] = (key, found)
    return found


def _tinted_icon(qi, icon_file):
    """A label-tinted icon for an app Qubes made none for (it tints only menu apps,
    appicons_create): Qubes' own tint (qubesimgconverter) of the template icon."""
    for name in qi['chain']:
        src = os.path.join(APPMENUS, name, 'apps.tempicons', icon_file)
        if os.path.isfile(src):
            break
    else:
        return None
    # one directory per label colour: a qube whose label changed gets new icons
    dst_dir = os.path.join(FAV_DIR, 'icons', qi['name'], qi['color'].lstrip('#').lower())
    dst = os.path.join(dst_dir, icon_file)
    try:
        if not os.path.isfile(dst) or os.path.getmtime(src) > os.path.getmtime(dst):
            if os.path.getsize(src) > ICON_MAX_BYTES:
                raise ValueError('icon file too big')
            import PIL.Image
            import qubesimgconverter
            with PIL.Image.open(src) as img:        # reads the header only
                if max(img.size) > ICON_MAX_PX:
                    raise ValueError('icon too big: %dx%d' % img.size)
                img = img.convert('RGBA')
            img.thumbnail((ICON_PX, ICON_PX))      # drawer size, before the tint
            os.makedirs(dst_dir, exist_ok=True)
            tmp = dst + '.tmp'
            # Qubes' own tint (qubesimgconverter.tint does load + tint + save_pil)
            t = qubesimgconverter.Image(rgba=img.tobytes(), size=img.size).tint(qi['color'])
            PIL.Image.frombytes('RGBA', (t.width, t.height), t.data).save(tmp, format='PNG')
            os.replace(tmp, dst)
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
    out = _write_entry(qi, app)
    if out:
        try:
            os.utime(out)               # last use, for trim()
        except OSError:
            pass
    return out


def _fav_path(qi, app):
    """Where the generated entry for app goes: a name that fits a file system (an app
    name may be up to ~250 characters long), hashed when it would not."""
    head = 'cde-qubes-fav.' + ('d' if qi['dispvm'] else 'v') + escape(qi['name']) + '.'
    name = head + app
    if len((name + '.tmp').encode('utf-8')) > 200:
        name = head + 'h' + hashlib.sha256(app.encode('utf-8')).hexdigest()[:32] + '.desktop'
    return os.path.join(FAV_DIR, name)


def _write_entry(qi, app, tint=True):
    """Write (if it changed) the generated entry starting app in this qube; its path,
    or None if the qube has no such app or it cannot start in a disposable. Without
    tint, an app icon Qubes made none for is the qube's class icon (no image work)."""
    dispvm = qi['dispvm']
    tpl = _template(qi, app)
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
        tinted = _tinted_icon(qi, os.path.basename(m.group(1))) if tint else None
        data = data.replace(m.group(0), 'Icon=' + (tinted or icon))
    out = _fav_path(qi, app)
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
def cde_role(desktop_path):
    """The role of one of the panel's own entries for the five buttons (CDE_ROLE_ENTRY),
    wherever it is (a button or a drawer), or None. Never for a qube's entry."""
    r = CDE_ROLE_ENTRY.get(os.path.basename(desktop_path or ''))
    return r if r and not is_qube_entry(desktop_path) else None


def role_hint(opts, ws, role, own):
    """What an entry with this role starts on workspace ws, as a tooltip line, or None
    when it starts its own app."""
    if not redirects(opts, ws, role, own):
        return None
    t = target(opts, ws, role, like_name(own), own)
    if t:
        if t[1].get('default_dvm'):
            return 'In a new disposable of %s, the default disposable template' % t[1]['name']
        return 'Primary favorite qube of this workspace: %s' % t[1]['name']
    return no_target_reason(opts, ws, role, own) + '\nOn this workspace it starts nothing.'


def role_of(desktop_path, drawerfile, kind):
    """Which of the five buttons a panel column is: 'files', 'terminal', 'browser',
    'mail', 'calendar' or None. The date button is the calendar; a launcher with one of the
    panel's own entries for them (CDE_ROLE_ENTRY) by that entry, else by its drawer's
    default name, else, for a dom0 app, by its Categories. A launcher pinned to one
    qube's app (X-Qubes-VmName) without such a drawer stays that qube's: it is not one
    of the five buttons. The clock is not one of them either."""
    if kind == 'date':
        return 'calendar' if desktop_path else None
    if kind != 'launcher':
        return None
    r = cde_role(desktop_path)
    if r:
        return r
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
    return None


def primary(opts, ws):
    """The primary favorite qube's name on workspace ws, or None (no favorites)."""
    if ws is None:
        return None
    favs = favorites(opts, ws)
    return favs[0] if favs else None


#: roles that, on a workspace without favorite qubes, start in a new disposable of the
#: default disposable template (dom0's default_dispvm) instead of the button's own app
DVM_ROLES = ('browser',)
#: roles dom0 has no app for (and a new disposable would not suit: an email client
#: needs its account): on a workspace without favorites the button starts nothing
NO_DOM0_ROLES = ('mail',)


def default_dvm():
    """The default disposable template's name (dom0's default_dispvm), or None."""
    return _default_dvm


def dvm_info():
    """Details of the default disposable template, set to start apps in a new disposable
    (even without its appmenus-dispvm feature: the default for web browsing), or None."""
    qi = _info.get(_default_dvm) if _default_dvm else None
    if not qi or not qi.get('dvm_template'):
        return None                         # not (or no longer) a disposable template
    return dict(qi, dispvm=True, default_dvm=True)


def _dvm_applies(opts, ws, role, own):
    """The default disposable is this button's target on workspace ws: a DVM_ROLES button
    not pinned to a qube's own app, on a workspace without favorites (or, when the
    workspace cannot be read, when no workspace has favorites)."""
    if role not in DVM_ROLES or (own and is_qube_entry(own) and os.path.isfile(own)):
        return False
    if ws is None:
        return not all_favorite_names(opts)
    return not favorites(opts, ws)


def redirects(opts, ws, role, own=None):
    """True if a button with this role (and its own entry own) must not start its own
    app on workspace ws: the workspace has a primary favorite qube, or the default
    disposable applies (_dvm_applies), or the workspace cannot be read while favorites
    are set up (fail closed). A NO_DOM0_ROLES button always redirects (fail closed)."""
    if not role:
        return False
    if _dvm_applies(opts, ws, role, own) or role in NO_DOM0_ROLES:
        return True
    if ws is None:
        return bool(all_favorite_names(opts))
    return primary(opts, ws) is not None


def target(opts, ws, role, like=None, own=None):
    """(desktop path, qube details) the button starts on workspace ws, or None: no
    redirect when redirects() is False, else there is no app to start (the caller then
    starts nothing). With favorites: the primary favorite's app; else, where
    _dvm_applies, the app in a new disposable of the default disposable template."""
    if not role:
        return None
    if _dvm_applies(opts, ws, role, own):
        qi = dvm_info()
    elif ws is None:
        return None
    else:
        favs = favorites(opts, ws)
        if not favs:
            return None
        qi = _info.get(favs[0])
    if not qi:
        return None
    app = pick(qi, role, like)
    path = entry_path(qi, app) if app else None
    return (path, qi) if path else None


def no_target_reason(opts, ws, role, own=None):
    """Why a redirecting button has no target (for the user)."""
    what = ROLE_NAME.get(role, role or 'app').lower()
    if _dvm_applies(opts, ws, role, own):
        if not _dvm_read:
            return 'The default disposable template has not been read yet (is qubesd running?).'
        if not _default_dvm:
            return 'No default disposable template is set (qubes-prefs default_dispvm).'
        n = _default_dvm
        if n not in _info:
            return 'The details of the default disposable template %s have not been read yet (is qubesd running?).' % n
        if _info[n] is None:
            return 'The default disposable template %s does not exist.' % n
        if not _info[n].get('dvm_template'):
            return 'default_dispvm %s is not a disposable template (template_for_dispvms).' % n
        return 'The default disposable template %s has no %s app.' % (n, what)
    if ws is None:
        return 'The current workspace cannot be read.'
    n = primary(opts, ws)
    if n is None:
        return 'This workspace has no favorite qube.'
    if n not in _info:
        return 'The details of qube %s have not been read yet (is qubesd running?).' % n
    if _info[n] is None:
        return 'Qube %s does not exist.' % n
    return 'Qube %s has no %s app.' % (n, what)


def recheck_default_dvm(opts):
    """At a click that starts the default disposable: read default_dispvm again and, if it
    changed, reload (the caller then recomputes its target and refreshes the panel).
    True if it changed."""
    if not refresh_default_dvm():
        return False
    load(all_favorite_names(opts))
    return True


def drawer_entries(opts, ws, role, like=None, own=None):
    """[(desktop path, qube details, primary)] for a role drawer on workspace ws."""
    out = []
    if not role:
        return out
    if _dvm_applies(opts, ws, role, own):
        t = target(opts, ws, role, like, own)
        return [(t[0], t[1], True)] if t else []
    if ws is None:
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
