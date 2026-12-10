#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""CDE-style icons for the Qubes tools, qube classes and dom0's terminal, used by the panel, its drawers
and the Qubes menu (never installed under the system's icon names, so Qubes' own
windows keep their icons; the only system names replaced are the Qubes widgets' tray
icons, installed separately from icons/tray by install-dom0.sh).

Most Qubes tools share Icon=qubes-manager, so a tool is recognised by its .desktop
file name; qube class icons (appvm-blue, templatevm-black, ...) by their icon name.
The icons are cdemotif-*.png in the panel's icon folder (CdePanel/xpm, installed to
~/.local/share/icons/hicolor/48x48/apps); their label colours are the exact Qubes ones.
SPDX-License-Identifier: MIT
"""
import os
import re

ICON_DIRS = [os.path.expanduser('~/.local/share/icons/hicolor/48x48/apps'),
             # the panel's own icons installed with its settings (the Qubes button's
             # cdemotif-qubes, which must not be greyed: install-dom0.sh)
             os.path.expanduser('~/.config/CdePanel/xpm'),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), 'CdePanel', 'xpm')]

#: .desktop name (without org.qubes-os. and .desktop) -> icon
BY_DESKTOP = {
    'qubes-qube-manager': 'cdemotif-qubes-manager',
    'qubes-backup': 'cdemotif-qubes-backup',
    'qubes-backup-restore': 'cdemotif-qubes-restore',
    'qubes-template-manager': 'cdemotif-qubes-template-manager',
    'qubes-template-switcher': 'cdemotif-qubes-template-switcher',
    'qubes-update-gui': 'cdemotif-qubes-update',
    'qubes-global-config': 'cdemotif-qubes-global-config',
    'qubes-new-qube': 'cdemotif-qubes-new-qube',
    'qubes-policy-editor-gui': 'cdemotif-qubes-policy-editor',
    'cdemotif-qubes-top': 'cdemotif-qubes-top',
    # dom0's terminal: CDE's own terminal icon (from the bundled NsCDE theme)
    'xfce4-terminal': 'cdemotif-terminal',
    'org.xfce.terminal': 'cdemotif-terminal',
    'xfce4-terminal-emulator': 'cdemotif-terminal',
    'xterm': 'cdemotif-terminal',
}
#: icon name -> icon (when the .desktop file is not one of the above)
BY_ICON = {
    'qubes-manager': 'cdemotif-qubes-manager',
    'qubes-global-config': 'cdemotif-qubes-global-config',
    'qubes-new-qube': 'cdemotif-qubes-new-qube',
    'qubes-policy-editor': 'cdemotif-qubes-policy-editor',
    'org.xfce.terminal': 'cdemotif-terminal',
    'utilities-terminal': 'cdemotif-terminal',
    'xfce4-terminal': 'cdemotif-terminal',
    'org.xfce.terminalemulator': 'cdemotif-terminal',
}
CLASS_ICON = re.compile(r'^(appvm|dispvm|templatevm|standalonevm|servicevm|netvm)-'
                        r'(red|orange|yellow|green|gray|grey|blue|purple|black)$')


def _path(name):
    for d in ICON_DIRS:
        f = os.path.join(d, name + '.png')
        if os.path.isfile(f):
            return f
    return None


def _is_qube_entry(desktop_path):
    """A qube's app (X-Qubes-VmName): its icon and name come from the qube."""
    try:
        with open(desktop_path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if line.startswith('X-Qubes-VmName=') and line.split('=', 1)[1].strip():
                    return True
    except OSError:
        pass
    return False


def override(icon_name, desktop_path=None):
    """Path of our CDE icon for this entry, or None to keep its own icon.

    Only dom0's own entries are restyled: never an icon given as a path (a qube's app
    icon is .../qubes-appmenus/<vm>/apps.icons/<name>.png, its name chosen inside the
    qube, so it could be called 'appvm-black' or 'qubes-manager'), and never an entry
    that belongs to a qube (X-Qubes-VmName)."""
    icon_name = (icon_name or '').strip()
    if os.sep in icon_name or icon_name.lower().endswith(('.png', '.svg', '.xpm')):
        return None
    if desktop_path and _is_qube_entry(desktop_path):
        return None
    if desktop_path:
        stem = os.path.basename(desktop_path)
        if stem.endswith('.desktop'):
            stem = stem[:-len('.desktop')]
        if stem.startswith('org.qubes-os.'):
            stem = stem[len('org.qubes-os.'):]
        if stem in BY_DESKTOP:
            return _path(BY_DESKTOP[stem])
    n = icon_name
    if n in BY_ICON:
        return _path(BY_ICON[n])
    m = CLASS_ICON.match(n)
    if m:
        cls = 'servicevm' if m.group(1) == 'netvm' else m.group(1)
        lab = 'gray' if m.group(2) == 'grey' else m.group(2)
        return _path('cdemotif-%s-%s' % (cls, lab))
    # the panel's own entries name their icons cdemotif-*: found in its icon dirs, which
    # the icon theme does not search (the CDE Apps menu showed the Qubes button blank)
    if n.startswith('cdemotif-'):
        return _path(n)
    return None
