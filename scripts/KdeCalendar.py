#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""A month in a small window, for the panel's date button in a KDE session: there the calendar belongs
to Plasma's panel, and Qubes' dom0 has no calendar program. Escape closes it.
SPDX-License-Identifier: MIT
"""
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, Gtk      # noqa: E402

w = Gtk.Window(title='Calendar', type_hint=Gdk.WindowTypeHint.DIALOG, border_width=8, resizable=False)
w.set_icon_name('cdemotif-calendar')
w.set_position(Gtk.WindowPosition.MOUSE)
w.add(Gtk.Calendar(show_week_numbers=True))
w.connect('destroy', Gtk.main_quit)
w.connect('key-press-event', lambda _, e: e.keyval == Gdk.KEY_Escape and w.destroy())
w.show_all()
Gtk.main()
