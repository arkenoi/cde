#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""The CDE theme in a KDE session: colours, widget style, fonts, icons and the pointer of
the desktop's own programs, from the panel's palette and font.

The theme's files are the ones Xfce uses (ThemeXfce writes them). Different is only where
the desktop is told about them: Qt and KDE programs read ~/.config/kdeglobals, GTK programs
settings.ini, GSettings or Plasma's own GTK service. Running programs follow at once.

Before the first change the old values are saved; `python3 ThemeKde.py back` restores them.
`ThemeKde.py frame on` and `frame off` do the same for KWin's settings of the CDE window frame alone.
SPDX-License-Identifier: MIT
"""
import filecmp
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

CONFIG = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
SAVED = os.path.expanduser('~/.local/share/cde-qubes/backup/kde-settings.json')
KDEGLOBALS = os.path.join(CONFIG, 'kdeglobals')
KWINRC = os.path.join(CONFIG, 'kwinrc')
KCMINPUTRC = os.path.join(CONFIG, 'kcminputrc')
GTK_INI = [os.path.join(CONFIG, d, 'settings.ini') for d in ('gtk-3.0', 'gtk-4.0')]
GNOME = 'org.gnome.desktop.interface'
# KDE writes these anew when the colours, the font or the GTK theme change, so they are kept as whole files.
# In kdeglobals it writes whole groups anew.
DERIVED = [os.path.join(CONFIG, f) for f in (
    'gtk-3.0/settings.ini', 'gtk-3.0/gtk.css', 'gtk-3.0/colors.css', 'gtk-3.0/window_decorations.css',
    'gtk-4.0/settings.ini', 'gtk-4.0/gtk.css', 'gtk-4.0/colors.css', 'gtk-4.0/window_decorations.css',
    'gtkrc', 'gtkrc-2.0', 'xsettingsd/xsettingsd.conf', 'Trolltech.conf', 'kdedefaults/kdeglobals')]
DERIVED_GROUPS = re.compile(r'\[(Colors:|ColorEffects:|WM\])')
# dom0's own window frames: CDE's blue-grey with black text in every palette, so that they can't
# take the colour of a qube's label
FRAME = '174,178,195', '0,0,0'
KWIN_FRAME = {('org.kde.kdecoration2', k): v for k, v in (
    ('library', 'org.kde.cdeframe'), ('theme', ''), ('ButtonsOnLeft', 'M'), ('ButtonsOnRight', 'IA'),
    ('CloseOnDoubleClickOnMenu', 'true'))}


# ------------------------------------------------------------- settings files
def change_ini(path, values):
    """values: (group, key) -> text, or None to take the key out. Everything else in the file
    stays as it is. Returns the old values."""
    from PyQt5 import QtCore
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lock = QtCore.QLockFile(path + '.lock')         # the lock that KDE's programs use
    lock.tryLock(2000)
    try:
        try:
            with open(path, encoding='utf-8') as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            lines = []
        old, todo, out, group, end = {k: None for k in values}, dict(values), [], '', {}
        for line in lines:
            m = re.fullmatch(r'\[(.*)\]\s*', line)
            if m:
                group = m.group(1)
            elif '=' in line and not line.startswith('#'):
                key = (group, line.split('=', 1)[0].strip())
                if key in values:
                    old[key] = line.split('=', 1)[1]
                    new = todo.pop(key, None)
                    if new is None:
                        continue
                    line = '%s=%s' % (key[1], new)
            out.append(line)
            if line.strip():
                end[group] = len(out)
        new = {}
        for (group, key), text in todo.items():
            if text is not None:
                new.setdefault(group, []).append('%s=%s' % (key, text))
        for group in sorted((g for g in new if g in end), key=end.get, reverse=True):
            out[end[group]:end[group]] = new.pop(group)
        for group, added in new.items():
            out += ([''] if out and out[-1] else []) + ['[%s]' % group] + added
        if None in values.values():     # leave no empty group where there was none
            gone = {g for g, k in values}
            text = '\n'.join(out)
            for g in gone:
                text = re.sub(r'(?m)^\[%s\]\n\s*(?=\[|\Z)' % re.escape(g), '', text + '\n').rstrip('\n')
            out = text.split('\n') if text else []
        text = '\n'.join(out) + '\n' if out else ''
        if out != lines:
            target = os.path.realpath(path)
            with open(target + '.cde-new', 'w', encoding='utf-8') as f:
                f.write(text)
            if os.path.exists(target):
                os.chmod(target + '.cde-new', os.stat(target).st_mode & 0o777)
            os.replace(target + '.cde-new', target)
        return old
    finally:
        lock.unlock()


def derived():
    return DERIVED + glob.glob(os.path.join(CONFIG, 'gtk-[34].0', 'assets', '*.svg'))


def keep_files():
    """Before the first change of all: whole copies of the files that KDE writes by itself."""
    folder = os.path.join(os.path.dirname(SAVED), 'files')
    if os.path.exists(SAVED):
        return
    os.makedirs(folder, exist_ok=True)
    for path in derived() + [KDEGLOBALS]:
        kept = os.path.join(folder, os.path.relpath(path, CONFIG).replace('/', '%'))
        if os.path.exists(path):
            shutil.copy2(path, kept)
        elif os.path.exists(kept):
            os.remove(kept)
    # KDE's GTK service changes these too, as soon as it hears of a change
    save(GNOME, {key: old for key in ('gtk-theme', 'icon-theme', 'cursor-theme', 'font-name')
                 for old in [gsettings_now(key)] if old is not None} or {'': ''})


def files_back():
    """True if a file was not as it should be"""
    changed = False
    folder = os.path.join(os.path.dirname(SAVED), 'files')
    if not os.path.isdir(folder):
        return False
    for path in {os.path.join(CONFIG, f.replace('%', '/')) for f in os.listdir(folder)}.union(derived()) - {KDEGLOBALS}:
        kept = os.path.join(folder, os.path.relpath(path, CONFIG).replace('/', '%'))
        if os.path.exists(kept):
            if not os.path.exists(path) or not filecmp.cmp(kept, path, shallow=False):
                shutil.copy2(kept, path)
                changed = True
        elif os.path.exists(path):
            os.remove(path)
            changed = True
    if not os.path.exists(KDEGLOBALS) or not os.path.exists(os.path.join(folder, 'kdeglobals')):
        return changed

    def groups(path):
        out = [['', []]]
        with open(path, encoding='utf-8') as f:
            for line in f.read().splitlines():
                if line.startswith('['):
                    out.append([line, []])
                elif line.strip():
                    out[-1][1].append(line)
        return out
    now, before = groups(KDEGLOBALS), groups(os.path.join(folder, 'kdeglobals'))
    # a login with another colour scheme leaves its mark here
    mark = [line for g, lines in before if g == '[General]' for line in lines if line.startswith('ColorSchemeHash=')]
    for g in now:
        if g[0] == '[General]' and mark != [line for line in g[1] if line.startswith('ColorSchemeHash=')]:
            g[1] = sorted([line for line in g[1] if not line.startswith('ColorSchemeHash=')] + mark)
    now = [g for g in now if not DERIVED_GROUPS.match(g[0])] + [g for g in before if DERIVED_GROUPS.match(g[0])]
    place = {g[0]: i for i, g in enumerate(before)}
    now.sort(key=lambda g: place.get(g[0], len(before)))
    text = '\n\n'.join('\n'.join(([g[0]] if g[0] else []) + g[1]) for g in now if g[0] or g[1]) + '\n'
    with open(KDEGLOBALS, encoding='utf-8') as f:
        if f.read() == text:
            return changed
    with open(KDEGLOBALS + '.cde-new', 'w', encoding='utf-8') as f:
        f.write(text)
    os.chmod(KDEGLOBALS + '.cde-new', os.stat(KDEGLOBALS).st_mode & 0o777)
    os.replace(KDEGLOBALS + '.cde-new', KDEGLOBALS)
    return True


def run(*cmd):
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=10, universal_newlines=True)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def gsettings_now(key):
    """The user's value, '' if it was never set, None if there are no GSettings."""
    return run('python3', '-c', 'import sys; from gi.repository import Gio; v = Gio.Settings.new(sys.argv[1])'
              '.get_user_value(sys.argv[2]); print(v.print_(False) if v else "")', GNOME, key)


def gsettings(key, value):
    """Returns the old value."""
    old = gsettings_now(key)
    if old is None:
        return None
    if value is None:
        run('gsettings', 'reset', GNOME, key)
    else:
        run('gsettings', 'set', GNOME, key, value)
    return old


def gsettings_differ(key, old):
    return gsettings(key, old or None) not in (None, old)


def save(kind, old):
    """Only the first value of each setting is kept: what was there before the panel."""
    try:
        with open(SAVED) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    part = saved.setdefault(kind, {})
    new = False
    for key, text in old.items():
        key = '\t'.join(key) if isinstance(key, tuple) else key
        if key not in part:
            part[key], new = text, True
    if new:
        os.makedirs(os.path.dirname(SAVED), exist_ok=True)
        with open(SAVED + '.new', 'w') as f:
            json.dump(saved, f, indent=1)
        os.replace(SAVED + '.new', SAVED)


def announce(path, values):
    """What KDE's own programs send with a change, so that the running ones, KWin first, read the file again."""
    groups = {}
    for group, key in values:
        if '][' not in group:
            groups.setdefault(group, []).append(key)
    args = [str(len(groups))]
    for group, keys in groups.items():
        args += [group, str(len(keys))]
        for key in keys:
            args += [str(len(key))] + [str(b) for b in key.encode()]
    if os.path.dirname(path) == CONFIG:
        run('busctl', '--user', 'emit', '/' + os.path.basename(path), 'org.kde.kconfig.notify', 'ConfigChanged', 'a{saay}', *args)


def put(path, values):
    keep_files()
    save(path, change_ini(path, values))
    announce(path, values)


def put_gnome(key, value):
    old = gsettings(key, value)
    if old is not None:
        save(GNOME, {key: old})


# ------------------------------------------------------------- tell programs
def tell(*changes):
    """KDE's own signals: palette 0, font 1, style 2, icons 4, pointer 5."""
    for change in changes:
        if change == 4:
            for group in range(6):
                run('busctl', '--user', 'emit', '/KIconLoader', 'org.kde.KIconLoader', 'iconChanged', 'i', str(group))
        run('busctl', '--user', 'emit', '/KGlobalSettings', 'org.kde.KGlobalSettings', 'notifyChange', 'ii',
            str(change), '0')
    run('busctl', '--user', '--auto-start=no', 'call', 'org.kde.KWin', '/KWin', 'org.kde.KWin', 'reconfigure')


# --------------------------------------------------------------- the settings
def rgb(h):
    return ','.join(str(int(h[i:i + 2], 16)) for i in (1, 3, 5))


def mix(a, b, part):
    return '#' + ''.join('%02x' % round(int(a[i:i + 2], 16) * (1 - part) + int(b[i:i + 2], 16) * part) for i in (1, 3, 5))


def luminance(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a, b):
    a, b = sorted((luminance(a), luminance(b)))
    return (b + 0.05) / (a + 0.05)


def readable(colour, back, text, least=4.5):
    """colour, moved towards the text colour until it can be read on back"""
    for i in range(11):
        c = mix(colour, text, i / 10)
        if contrast(c, back) >= least:
            return c
    return text


def link(colour, backs, text):
    """Qt has one link colour for text fields and windows alike: the first of these that can be read on
    both, else the one that comes nearest to it"""
    shades = [mix(colour, end, i / 10) for end in (text, '#000000', '#ffffff') for i in range(11)]
    least = [min(contrast(c, b) for b in backs) for c in shades]
    for c, x in zip(shades, least):
        if x >= 4.5:
            return c
    return shades[least.index(max(least))]


def colour_settings(c):
    """kdeglobals' groups from the panel's colour sets, with the roles of the GTK theme: chrome is
    set 5, lists and text fields 4 and selection 6."""
    out, backs = {}, {}
    for group, nr in (('Window', 5), ('Button', 5), ('Tooltip', 5), ('View', 4), ('Selection', 6),
                      ('Complementary', 6)):
        bg, fg, sel = (c['%s_color_%d' % (k, nr)] for k in ('bg', 'fg', 'sel'))
        if group == 'View' and contrast(fg, c['bg_color_5']) < 4.5:
            # Qt writes a drop-down list's text on a button in the text colour of fields, and links
            # too: when that can't be read on the chrome, fields take the chrome's light shade
            bg, fg = c['ts_color_5'], '#000000'
        if contrast(fg, bg) < 4.5:      # many of CDE's palettes have white on a middle tone
            fg = max('#000000', '#ffffff', key=lambda x: contrast(x, bg))
        backs[group] = bg
        v = {'BackgroundNormal': bg, 'BackgroundAlternate': bg if group == 'View' else sel, 'ForegroundNormal': fg,
             'ForegroundInactive': readable(mix(fg, bg, 0.4), bg, fg, 3), 'ForegroundActive': fg,
             'ForegroundLink': link('#1a4a8a', [bg, backs['Window']] if group == 'View' else [bg], fg),
             'ForegroundVisited': link('#6a3a7a', [bg, backs['Window']] if group == 'View' else [bg], fg),
             'ForegroundNegative': readable('#b01818', bg, fg), 'ForegroundNeutral': readable('#a05a00', bg, fg),
             'ForegroundPositive': readable('#1a7030', bg, fg),
             'DecorationFocus': c['bg_color_6'], 'DecorationHover': c['bg_color_6']}
        for k, h in v.items():
            out['Colors:' + group, k] = rgb(h)
    out['WM', 'activeBackground'], out['WM', 'activeForeground'] = FRAME
    # where a colour scheme has header colours, KWin takes the frame's colours from there
    bg, fg = ('#%02x%02x%02x' % tuple(int(x) for x in f.split(',')) for f in FRAME)
    for group, back in (('Colors:Header', bg), ('Colors:Header][Inactive', mix(bg, '#ffffff', 0.2))):
        out[group, 'BackgroundNormal'], out[group, 'ForegroundNormal'] = rgb(back), rgb(fg)
    # Breeze's own; KDE writes empty values when a scheme has none
    for group, text in (('Disabled', 'Color=56,56,56 ColorAmount=0 ColorEffect=0 ContrastAmount=0.65 ContrastEffect=1 IntensityAmount=0.1 IntensityEffect=2'),
                        ('Inactive', 'ChangeSelectionColor=true Color=112,111,110 ColorAmount=0.025 ColorEffect=2 ContrastAmount=0.1 ContrastEffect=2 Enable=false IntensityAmount=0 IntensityEffect=0')):
        for pair in text.split():
            key, value = pair.split('=')
            out['ColorEffects:' + group, key] = value
    out['General', 'ColorScheme'] = 'CDE'
    out['KDE', 'widgetStyle'] = 'Windows'           # Qt's own bevelled style, the nearest to Motif
    return out


def scheme_file(values):
    """The same as a colour scheme, so that System Settings shows a name for it."""
    path = os.path.join(os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share'), 'color-schemes', 'CDE.colors')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    groups = {'General': ['Name=CDE', 'ColorScheme=CDE']}
    for (group, key), text in values.items():
        if group == 'WM' or group.startswith('Color'):
            groups.setdefault(group, []).append('%s=%s' % (key, text))
    with open(path, 'w') as f:
        f.write('\n\n'.join('\n'.join(['[%s]' % g] + lines) for g, lines in groups.items()) + '\n')


def set_colours(colours):
    values = colour_settings(colours)
    scheme_file(values)
    put(KDEGLOBALS, values)
    tell(0, 2)


def set_font(family, points):
    def font(pt, weight=400):
        return '%s,%d,-1,5,%d,0,0,0,0,0,0,0,0,0,0,1' % (family, pt, weight)
    put(KDEGLOBALS, {('General', 'font'): font(points), ('General', 'menuFont'): font(points),
                     ('General', 'toolBarFont'): font(points), ('General', 'smallestReadableFont'): font(max(6, points - 2)),
                     ('WM', 'activeFont'): font(points, 700)})
    gtk('font-name', 'gtk-font-name', '%s %d' % (family, points))
    tell(1)


def set_icons(theme):
    put(KDEGLOBALS, {('Icons', 'Theme'): theme})
    gtk('icon-theme', 'gtk-icon-theme-name', theme)
    tell(4)


def set_gtk_theme(theme):
    gtk('gtk-theme', 'gtk-theme-name', theme)
    # with Plasma's GTK module this also reaches GTK programs that run through XWayland
    run('busctl', '--user', '--auto-start=no', 'call', 'org.kde.GtkConfig', '/GtkConfig', 'org.kde.GtkConfig',
        'setGtkTheme', 's', theme)


def set_pointer(theme):
    """"cde" is an empty theme on Xfce, which there means the X server's own pointers. A Wayland session
    has none, so it takes part only where cde-qubes has put them in place as a real theme."""
    data = os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share')
    if not os.path.exists(os.path.join(data, 'icons', theme, 'cursors', 'left_ptr')):
        return
    put(KCMINPUTRC, {('Mouse', 'cursorTheme'): theme})
    gtk('cursor-theme', 'gtk-cursor-theme-name', theme)
    tell(5)


def frame(on):
    """KWin's window frame: ours, or what was set before. The other saved settings stay as they are."""
    if on:
        put(KWINRC, KWIN_FRAME)
    else:
        try:
            with open(SAVED) as f:
                old = json.load(f).get(KWINRC, {})
        except OSError:
            old = {}
        old = {tuple(k.split('\t')): text for k, text in old.items()}
        change_ini(KWINRC, old)
        announce(KWINRC, old)
    tell()


def gtk(gnome_key, ini_key, value):
    for path in GTK_INI:
        put(path, {('Settings', ini_key): value})
    put_gnome(gnome_key, value)


def back():
    try:
        with open(SAVED) as f:
            saved = json.load(f)
    except OSError:
        sys.exit('nothing saved: ' + SAVED)
    for path, values in saved.items():
        if path != GNOME:
            old = {tuple(k.split('\t')): text for k, text in values.items()}
            change_ini(path, old)
            announce(path, old)
    theme = saved.get(GTK_INI[0], {}).get('Settings\tgtk-theme-name')
    if theme:
        run('busctl', '--user', '--auto-start=no', 'call', 'org.kde.GtkConfig', '/GtkConfig', 'org.kde.GtkConfig',
            'setGtkTheme', 's', theme)
    tell(0, 1, 2, 4, 5)
    # KDE's GTK service answers in its own time, and writes files and GNOME's settings: until nothing comes any more
    for again in range(15):
        time.sleep(1)
        done = [not gsettings_differ(key, old) for key, old in saved.get(GNOME, {}).items() if key] + [not files_back()]
        if not again:       # it has to hear of the last change too, and may answer with the old font
            announce(KDEGLOBALS, [('WM', 'activeBackground'), ('General', 'ColorScheme')])
        elif again > 2 and all(done):
            break
    os.remove(SAVED)


# --------------------------------------------------------- the panel's theme
if __name__ != '__main__':
    import Globals
    from ThemeXfce import XfceTheme

    class KdeTheme(XfceTheme):
        """Xfce's theme, with the settings sent to KDE."""

        def update_theme(self):
            if self.opts.themeGtk:
                keep_files()
            if not super().update_theme():
                return False
            if self.opts.themeGtk:
                set_colours(Globals.colorshash)
            return True

        def run_command(self, cmd, cwd=None):
            if cmd[0] != 'xfconf-query':
                return super().run_command(cmd, cwd)
            value = cmd[cmd.index('-s') + 1]
            what = cmd[cmd.index('-p') + 1]
            try:
                if what == '/Net/ThemeName':
                    set_gtk_theme(value)
                elif what == '/Net/IconThemeName':
                    set_icons(value)
                elif what == '/Gtk/CursorThemeName':
                    set_pointer(value)
                elif what == '/Gtk/FontName':
                    family, points = value.rsplit(' ', 1)
                    set_font(family, int(points))
            except Exception as e:
                self.logger.error(f"KDE setting for {what}: {e}")
                return False, str(e)
            return True, ''

        def _update_window_decorations(self):       # frames are KWin's
            return True

        def _update_palette_frames(self, gtk_theme='current'):
            pass
elif sys.argv[1:] == ['back']:
    back()
elif sys.argv[1:] == ['keep']:
    keep_files()
elif sys.argv[1:] in (['frame', 'on'], ['frame', 'off']):
    frame(sys.argv[2] == 'on')
else:
    sys.exit('usage: ThemeKde.py keep | back | frame on | frame off')
