#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""What goes away together with Plasma's own panel and the desktop needs: notifications
(org.freedesktop.Notifications, used by the Qubes widgets) and the battery's tray icon.

A program of its own beside the panel, so that neither can stop the other. Text from others
is shown as plain text, never as markup; a picture is taken from the icon theme only.
Notifications from a qube come through Qubes' notification proxy in dom0, which names the qube and its icon;
they have a line in the label's colour all round, as a qube's other windows without a title bar.

    python3 KdeServices.py [PALETTE-CSS]
SPDX-License-Identifier: MIT
"""
import configparser
import os
import re
import signal
import sys
import time

os.environ['GDK_BACKEND'] = 'x11'       # tray icons and windows at a fixed place need X11
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango     # noqa: E402

NAME, PATH = 'org.freedesktop.Notifications', '/org/freedesktop/Notifications'
XML = """<node><interface name="org.freedesktop.Notifications">
<method name="Notify"><arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
<arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/><arg type="a{sv}" direction="in"/>
<arg type="i" direction="in"/><arg type="u" direction="out"/></method>
<method name="CloseNotification"><arg type="u" direction="in"/></method>
<method name="GetCapabilities"><arg type="as" direction="out"/></method>
<method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/>
<arg type="s" direction="out"/><arg type="s" direction="out"/></method>
<signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
<signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
</interface></node>"""
WIDTH, MOST, SECONDS = 340, 6, 8        # pixels; notifications on the screen at once; how long one stays
EXPIRED, DISMISSED, CLOSED = 1, 2, 3    # reasons, from the specification

LABELS = dict(red='#cc0000', orange='#f57900', yellow='#edd400', green='#73d216', gray='#555753', blue='#3465a4', purple='#75507b', black='#000000')
OUTSIDE = 2 * 10                        # the line and the space beside the text
LINES, LINES_QUBE = 20, 8               # of a text at most; the rest is left out

CSS = """
.cde-note, .cde-note button {{ background-image: none; background-color: {bg}; color: {fg};
  border: 2px solid; border-radius: 0; border-color: {ts} {bs} {bs} {ts}; box-shadow: none; text-shadow: none; }}
.cde-note button {{ padding: 2px 10px; }}
.cde-note button:active {{ border-color: {bs} {ts} {ts} {bs}; }}
.cde-note.qube {{ box-shadow: inset 1px 1px {ts}, inset -1px -1px {bs}; }}
.cde-note label {{ color: {fg}; font-family: "Charis SIL", serif; font-size: 13px; }}
.cde-note label.title {{ font-weight: bold; }}
"""


def plain(text, most):
    """One string from another program: no control characters, not endless."""
    return ''.join(c if c == '\n' or c.isprintable() else ' ' for c in text)[:most]


def lines(text):
    """Without empty lines, and as one paragraph: Pango counts the lines of each paragraph by itself."""
    return '\u2028'.join(t for t in text.split('\n') if t.strip())


def label_colour(app, icon):
    """Of a notification that Qubes' proxy passes on: the colour of the qube's label. None for dom0's own.
    The proxy says both by itself ("Qube: work", "appvm-red"), the qube has no influence on them."""
    if not app.startswith('Qube: '):
        return None
    label = os.path.basename(icon).split('-', 1)[-1]        # a label's name may have a dash, the kinds of qubes have none
    c = configparser.RawConfigParser(strict=False)
    try:            # what the frames of the qube's windows have
        c.read(os.path.expanduser('~/.local/share/qubes-kde/%s.colors' % label))
        return '#%02x%02x%02x' % tuple(int(v) for v in c['WM']['activeBackground'].split(',')[:3])
    except (KeyError, ValueError, TypeError, OSError, configparser.Error):
        return LABELS.get(label, '#000000')


def colours(path):
    c = dict(bg='#c6b2a8', fg='#000000', ts='#e7deda', bs='#6b605b')
    try:
        with open(path) as f:
            c.update(re.findall(r'@define-color\s+(bg|fg|ts|bs)_color_5\s+(#[0-9a-fA-F]{6})', f.read()))
    except (OSError, TypeError):
        pass
    return c


class Notifications(object):
    def __init__(self):
        self.open, self.next, self.bus = {}, 1, None
        # KWin gives windows without a title bar a frame too when its frames are changed, and keeps it until they come anew
        self.again = 0
        self.kwinrc = Gio.File.new_for_path(os.path.join(GLib.get_user_config_dir(), 'kwinrc')).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.kwinrc.connect('changed', self.frames_changed)
        info = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.register_object(PATH, info, self.call, None, None)
        self.bus = bus
        # not replacing: a server that somebody else runs keeps its place
        Gio.bus_own_name_on_connection(bus, NAME, Gio.BusNameOwnerFlags.NONE, lambda *a: print('notifications: on', flush=True),
                                       lambda *a: print('notifications: another program has them', flush=True))

    def call(self, bus, sender, path, iface, method, args, invocation):
        try:
            a = args.unpack()
            if method == 'Notify':
                r = GLib.Variant('(u)', (self.notify(*a),))
            elif method == 'CloseNotification':
                self.close(a[0], CLOSED)
                r = None
            elif method == 'GetCapabilities':
                r = GLib.Variant('(as)', (['body', 'actions', 'persistence'],))
            else:
                r = GLib.Variant('(ssss)', ('CDE', 'cde', '1', '1.2'))
            invocation.return_value(r)
        except Exception as e:
            invocation.return_dbus_error('org.freedesktop.DBus.Error.Failed', str(e))

    def notify(self, app, replaces, icon, title, body, actions, hints, timeout):
        nr = replaces if replaces in self.open else self.next
        if nr == self.next:
            self.next = self.next % 0xfffffffe + 1
        else:
            self.drop(nr)
        urgent = hints.get('urgency') == 2
        w = Gtk.Window(type=Gtk.WindowType.POPUP, type_hint=Gdk.WindowTypeHint.NOTIFICATION)
        w.set_default_size(WIDTH, -1)
        frame = Gtk.EventBox()
        frame.get_style_context().add_class('cde-note')
        qube = label_colour(app, icon)
        if qube:
            line = Gtk.CssProvider()
            line.load_from_data(('.cde-note { border-color: %s; }' % qube).encode())
            frame.get_style_context().add_provider(line, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
            frame.get_style_context().add_class('qube')
        # urgent ones have a sign, not a colour: colours are for labels
        sign = self.picture('dialog-warning') if urgent and icon != 'dialog-error' else None
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        top = Gtk.Box(spacing=10)
        image = self.picture(icon or hints.get('image-path') or hints.get('image_path') or '')
        if image is not None:
            image.set_valign(Gtk.Align.START)
            top.pack_start(image, False, False, 0)
        if sign is not None:
            sign.set_valign(Gtk.Align.START)
            top.pack_end(sign, False, False, 0)
        room = WIDTH - OUTSIDE - sum(42 for i in (image, sign) if i is not None)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for text, style, most in ((plain(title, 200).replace('\n', ' '), 'title', 1 if qube else 3), (lines(plain(body, 1000)), 'text', LINES_QUBE if qube else LINES)):
            if text.strip():
                label = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=1, lines=most, ellipsize=Pango.EllipsizeMode.END)
                label.set_size_request(room, -1)        # else the height is that of a narrower one
                label.get_style_context().add_class(style)
                texts.pack_start(label, False, False, 0)
        top.pack_start(texts, True, True, 0)
        rows.pack_start(top, True, True, 0)
        buttons = Gtk.Box(spacing=6, halign=Gtk.Align.END)
        for key, text in list(zip(actions[::2], actions[1::2]))[:4]:
            if key != 'default':
                b = Gtk.Button(label=plain(text, 40).replace('\n', ' '), can_focus=False)
                b.get_child().set_ellipsize(Pango.EllipsizeMode.END)
                b.connect('clicked', lambda _, k: self.invoke(nr, k), key)
                buttons.pack_start(b, False, False, 0)
        if buttons.get_children():
            rows.pack_start(buttons, False, False, 0)
        frame.add(rows)
        w.add(frame)
        default = 'default' in actions[::2]
        frame.connect('button-release-event', lambda _, e: self.invoke(nr, 'default') if default and e.button == 1
                      else self.close(nr, DISMISSED))
        # urgent ones, and those that ask for it, stay until they are clicked
        seconds = 0 if urgent or timeout == 0 else min(max(timeout / 1000, 3), 60) if timeout > 0 else SECONDS
        timer = GLib.timeout_add(int(seconds * 1000), self.expire, nr) if seconds else 0
        self.open[nr] = (w, timer, time.monotonic(), app if qube else '')
        if len(self.open) > MOST:
            self.close(self.surplus(), EXPIRED)
            if nr not in self.open:
                return nr
        frame.show_all()
        w.connect('size-allocate', lambda *a: GLib.idle_add(self.place))
        w.show()
        self.place()
        return nr

    @staticmethod
    def picture(name):
        name = name[7:] if name.startswith('file://') else name
        theme = Gtk.IconTheme.get_default()
        name = os.path.splitext(os.path.basename(name))[0] if '/' in name else name
        if not name or not theme.has_icon(name):
            return None
        return Gtk.Image.new_from_pixbuf(theme.load_icon(name, 32, Gtk.IconLookupFlags.FORCE_SIZE))

    def surplus(self):
        """The one that goes when there are too many: the oldest of the qube that has most; dom0's own only when no qube has any."""
        qubes = [n[3] for n in self.open.values()]
        return min(self.open, key=lambda n: (not self.open[n][3], -qubes.count(self.open[n][3]), self.open[n][2]))

    def place(self):
        """In the upper right corner of the main screen: dom0's own first, then the qubes', the newest at the bottom. All of them fit on the screen."""
        d = Gdk.Display.get_default()
        area = (d.get_primary_monitor() or d.get_monitor(0)).get_workarea()
        sizes = {nr: n[0].get_size() for nr, n in self.open.items()}
        while len(self.open) > 1 and 12 + sum(sizes[nr][1] + 6 for nr in self.open) > area.height:
            nr = self.surplus()
            self.drop(nr)
            self.closed(nr, EXPIRED)
        y = area.y + 12
        for nr in sorted(self.open, key=lambda n: (bool(self.open[n][3]), self.open[n][2])):
            width, height = sizes[nr]
            self.open[nr][0].move(area.x + area.width - width - 12, y)
            y += height + 6
        return False

    def frames_changed(self, *_):
        if self.again:
            GLib.source_remove(self.again)
        self.again = GLib.timeout_add(1500, self.anew)      # KWin reads its settings a moment later

    def anew(self):
        self.again = 0
        for w in [n[0] for n in self.open.values()]:
            w.hide()
            w.show()
        self.place()
        return False

    def invoke(self, nr, key):
        self.bus.emit_signal(None, PATH, NAME, 'ActionInvoked', GLib.Variant('(us)', (nr, key)))
        self.close(nr, DISMISSED)

    def expire(self, nr):
        if nr in self.open:
            w, _, when, qube = self.open[nr]
            self.open[nr] = (w, 0, when, qube)
            self.close(nr, EXPIRED)
        return False

    def drop(self, nr):
        w, timer = self.open.pop(nr)[:2]
        if timer:
            GLib.source_remove(timer)
        w.destroy()

    def close(self, nr, reason):
        if nr in self.open:
            self.drop(nr)
            self.closed(nr, reason)
            self.place()

    def closed(self, nr, reason):
        self.bus.emit_signal(None, PATH, NAME, 'NotificationClosed', GLib.Variant('(uu)', (nr, reason)))



class Battery(object):
    """UPower's summary of all batteries as a tray icon; no battery, no icon."""

    def __init__(self):
        self.icon = None
        try:
            self.p = Gio.DBusProxy.new_for_bus_sync(Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None, 'org.freedesktop.UPower',
                                                    '/org/freedesktop/UPower/devices/DisplayDevice',
                                                    'org.freedesktop.UPower.Device', None)
        except GLib.Error as e:
            print('battery:', e.message, flush=True)
            return
        self.p.connect('g-properties-changed', lambda *a: self.show())
        GLib.idle_add(lambda: self.show())      # from the main loop: whatever goes wrong here leaves the notifications alone

    def get(self, name, default):
        v = self.p.get_cached_property(name)
        return default if v is None else v.unpack()

    def show(self):
        if not self.get('IsPresent', False):
            if self.icon:
                self.icon.set_visible(False)
            return
        percent, state = self.get('Percentage', 0.0), self.get('State', 0)
        charging = state in (1, 4, 5)       # charging, full, waiting to charge: the cable is in
        if self.icon is None:
            self.icon = Gtk.StatusIcon(title='Battery')
            self.icon.connect('activate', lambda *a: self.settings())
        self.icon.set_from_pixbuf(battery_picture(percent, charging))
        seconds = self.get('TimeToFull' if state == 1 else 'TimeToEmpty', 0)
        text = 'Battery %d%%' % round(percent) + (', charging' if state == 1 else ', full' if state == 4 else
                                                  ', cable connected' if charging else '')
        if seconds:
            text += '\n%d:%02d hours %s' % (seconds // 3600, seconds % 3600 // 60, 'until full' if state == 1 else 'left')
        self.icon.set_tooltip_text(text)
        self.icon.set_visible(True)

    @staticmethod
    def settings():
        try:
            Gio.Subprocess.new(['systemsettings', 'kcm_powerdevilprofilesconfig'], Gio.SubprocessFlags.NONE)
        except GLib.Error as e:
            print('battery:', e.message, flush=True)


def battery_picture(percent, cable):
    """22x22, drawn like the other CDE tray icons: black outline, flat colours, a light edge."""
    fill = '#c83c3c' if percent <= 15 and not cable else '#e0c040' if percent <= 35 and not cable else '#58b858'
    light = {'#c83c3c': '#f09090', '#e0c040': '#f8ec98', '#58b858': '#a8e8a8'}[fill]
    rows = [[' '] * 22 for _ in range(22)]

    def box(x0, y0, x1, y1, c):
        for y in range(y0, y1):
            for x in range(x0, x1):
                rows[y][x] = c
    box(9, 1, 14, 3, '.')
    box(5, 3, 18, 21, '.')
    box(6, 4, 17, 20, 'g')
    full = round(16 * min(max(percent, 0), 100) / 100)
    if full:
        box(6, 20 - full, 17, 20, 'f')
        box(6, 20 - full, 8, 20, 'l')
    if cable:
        for y, row in enumerate(('    ww', '   ww ', '  ww  ', ' wwwww', '   ww ', '  ww  ', ' ww   ', ' w    ')):
            for x, c in enumerate(row):
                if c == 'w':
                    rows[8 + y][8 + x] = 'w'
    # not as XPM: Fedora's GdkPixbuf can't read it
    table = {'.': '#000000', 'g': '#d8d8d8', 'f': fill, 'l': light, 'w': '#ffffff'}
    rgba = {c: bytes.fromhex(v[1:]) + b'\xff' for c, v in table.items()}
    data = b''.join(rgba.get(c, bytes(4)) for row in rows for c in row)
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, True, 8, 22, 22, 22 * 4)


def main():
    css = Gtk.CssProvider()
    css.load_from_data(CSS.format(**colours(sys.argv[1] if len(sys.argv) > 1 else None)).encode())
    # above the user's own stylesheet, which the theme may have left there
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
    keep = Notifications(), Battery()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)
    Gtk.main()
    del keep


if __name__ == '__main__':
    main()
