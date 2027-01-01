#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""When the panel dies without a goodbye (killed, crashed), the icons in its tray must live on.

Other programs' icon windows sit inside the panel's. X's own way to save them, the save-set, is
not enough under Xwayland: some versions stop at that moment, and every X11 window goes with them.
So in a KDE session the panel asks the X server to keep its windows after its death (close-down
mode RetainTemporary). This script, run right after the panel's end and at its next start, takes
the icons out and then lets the server drop the rest. Without such leftovers it does nothing.
SPDX-License-Identifier: MIT
"""
import sys
import time

from Xlib import X, Xatom, display, error

MARK = '_CDE_PANEL_KEPT'        # on the root window: a window that dies with the panel, and one that is kept


def mark(d, mortal, kept):
    d.screen().root.change_property(d.intern_atom(MARK), Xatom.WINDOW, 32, [mortal, kept])
    d.sync()


def unmark(d):
    d.screen().root.delete_property(d.intern_atom(MARK))
    d.sync()


def rescue(wait=2.0):
    """Returns the number of icons taken out."""
    d = display.Display()
    try:
        d.set_error_handler(lambda *_: None)        # a window may go at any time
        root = d.screen().root
        p = root.get_full_property(d.intern_atom(MARK), Xatom.WINDOW)
        if p is None or len(p.value) != 2:
            return 0
        mortal, kept = p.value
        owner = ~d.display.info.resource_id_mask & 0xffffffff
        end = time.monotonic() + wait
        while True:             # the server may still be busy with the panel's end
            try:
                d.create_resource_object('window', mortal).get_geometry()
            except error.XError:
                break
            if time.monotonic() > end:
                return 0        # the panel is alive
            time.sleep(0.05)
        icons = []

        def look(w, inside):
            try:
                children = w.query_tree().children
            except error.XError:
                return
            for c in children:
                ours = c.id & owner == kept & owner
                if inside and not ours:
                    icons.append(c)
                else:
                    look(c, inside or ours)
        look(root, False)
        for w in icons:
            w.unmap()           # the next tray maps it; unmapped, no window manager grabs it
            w.reparent(root, 0, 0)
        d.sync()
        d.create_resource_object('window', 0).kill_client()     # 0 is AllTemporary: everything that was kept
        unmark(d)
        return len(icons)
    finally:
        d.close()


if __name__ == '__main__':
    try:
        n = rescue()
        if n:
            print('tray icons kept after the panel ended:', n)
    except (error.DisplayError, error.ConnectionClosedError, OSError):
        sys.exit(0)             # the X server is gone too
