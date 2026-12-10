#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
#
"""A stand-in X display for the window-list tests (WinTasks, WorkspacePreview,
WindowList): windows with typed properties, a root window, and the client messages
the code sends, recorded (with their destination window and event mask) instead of
sent. No X server is opened.

Properties are given in props as
  - a list: 32-bit, of type ATOM, WINDOW or CARDINAL depending on the property name
    (str items are interned as atoms);
  - bytes: 8-bit text (STRING for WM_NAME/WM_CLIENT_MACHINE, else UTF8_STRING);
  - Prop(type, format, value): anything else, e.g. an atom list stored as bytes;
  - an exception instance: raised when the property is read.
Reads with a requested type other than the stored one come back as X does: with the
stored type and format and no value. Atom ids start above 255, as on a real server.

install(monkeypatch) puts a FakeDisplay behind WinTasks and makes any attempt to
open a real display fail the test.
"""
import array
import collections
import types

from Xlib import X, Xatom, error as xerror

Prop = collections.namedtuple('Prop', 'type format value')

PREDEFINED = {'ATOM': Xatom.ATOM, 'CARDINAL': Xatom.CARDINAL, 'WINDOW': Xatom.WINDOW,
              'STRING': Xatom.STRING}
ATOM_PROPS = {'_NET_WM_STATE', '_NET_WM_WINDOW_TYPE'}
WINDOW_PROPS = {'_NET_CLIENT_LIST', '_NET_CLIENT_LIST_STACKING', '_NET_ACTIVE_WINDOW',
                '_NET_SUPPORTING_WM_CHECK'}


class Gone(xerror.XError):
    """The window was destroyed (what python-xlib raises as BadWindow)."""
    def __init__(self):
        Exception.__init__(self, 'window gone')
        self._data = {}

    def __str__(self):
        return 'window gone'


class FakeWin(int):
    """A window: an int (its id, what python-xlib packs into events) with properties."""

    def __new__(cls, disp, wid, **kw):
        return int.__new__(cls, wid)

    def __init__(self, disp, wid, props=None, wm_class=None, geom=(0, 0, 100, 100), gone=False,
                 vanish_after=None):
        self.disp, self.id = disp, wid
        self.props = dict(props or {})
        self.wm_class = wm_class
        self.geom, self.gone = geom, gone
        self.vanish_after = vanish_after    # the window is destroyed after this many requests
        self.requests = 0
        self.reads = []                     # (name, offset, length) of get_property calls

    def _check(self):
        self.requests += 1
        if self.vanish_after is not None and self.requests > self.vanish_after:
            self.gone = True
        if self.gone:
            raise Gone()

    def _stored(self, name):
        v = self.props.get(name)
        if v is None:
            return None
        if isinstance(v, BaseException):
            raise v
        if isinstance(v, Prop):
            t, f, val = v
        elif isinstance(v, bytes):
            t, f, val = ('STRING' if name in ('WM_NAME', 'WM_CLIENT_MACHINE') else 'UTF8_STRING'), 8, v
        else:
            t = 'ATOM' if name in ATOM_PROPS else 'WINDOW' if name in WINDOW_PROPS else 'CARDINAL'
            f, val = 32, [self.disp.intern_atom(x) if isinstance(x, str) else x for x in v]
        return self.disp.intern_atom(t), f, val

    def _reply(self, name, typ, offset, length):
        st = self._stored(name)
        if st is None:
            return None
        t, f, val = st
        size = len(val) * (4 if f == 32 else 1)
        if typ != X.AnyPropertyType and typ != t:
            return types.SimpleNamespace(property_type=t, format=f, bytes_after=size,
                                         value=b'' if f == 8 else array.array('I'))
        if f == 32:
            part = val[offset:offset + length]
            return types.SimpleNamespace(property_type=t, format=f, value=array.array('I', part),
                                         bytes_after=4 * max(0, len(val) - offset - len(part)))
        part = bytes(val[offset * 4:(offset + length) * 4])
        return types.SimpleNamespace(property_type=t, format=f, value=part,
                                     bytes_after=max(0, len(val) - offset * 4 - len(part)))

    def get_full_property(self, atom, typ):
        self._check()
        return self._reply(self.disp.atom_name(atom), typ, 0, 1 << 30)

    def get_property(self, atom, typ, offset, length):
        self._check()
        name = self.disp.atom_name(atom)
        self.reads.append((name, offset, length))
        return self._reply(name, typ, offset, length)

    def get_wm_class(self):
        self._check()
        return self.wm_class

    def get_geometry(self):
        self._check()
        x, y, w, h = self.geom
        return types.SimpleNamespace(x=0, y=0, width=w, height=h)

    def translate_coords(self, root, x, y):
        self._check()
        return types.SimpleNamespace(x=-self.geom[0], y=-self.geom[1])

    def get_attributes(self):
        self._check()
        return types.SimpleNamespace()

    def send_event(self, ev, event_mask=0):
        self.disp.sent.append((self.disp.atom_name(ev.client_type), int(ev.window),
                               list(ev.data[1]), int(self), event_mask))


class FakeDisplay(object):
    def __init__(self, size=(1600, 900)):
        self._atoms, self._names = {}, {}
        self.sent = []
        self.wins = {}
        self.size = size
        self.root = FakeWin(self, 1)
        self.root.props['_NET_SUPPORTING_WM_CHECK'] = [2]

    def intern_atom(self, name):
        if name not in self._atoms:
            a = PREDEFINED.get(name, 300 + len(self._atoms))
            self._atoms[name], self._names[a] = a, name
        return self._atoms[name]

    def atom_name(self, atom):
        return self._names.get(atom)

    def screen(self):
        return types.SimpleNamespace(root=self.root, width_in_pixels=self.size[0],
                                     height_in_pixels=self.size[1])

    def create_resource_object(self, kind, wid):
        if wid == 1:
            return self.root
        return self.wins.get(wid) or FakeWin(self, wid, gone=True)

    def flush(self):
        pass

    def add(self, wid, **kw):
        w = FakeWin(self, wid, **kw)
        self.wins[wid] = w
        return w

    def set_clients(self, stacking=None):
        """_NET_CLIENT_LIST in creation order, _NET_CLIENT_LIST_STACKING bottom to top."""
        self.root.props['_NET_CLIENT_LIST'] = list(self.wins)
        self.root.props['_NET_CLIENT_LIST_STACKING'] = list(stacking or self.wins)


ROOT_MASK = X.SubstructureRedirectMask | X.SubstructureNotifyMask


def install(monkeypatch):
    import WinTasks
    from Xlib import display as xdisplay

    def no_display(*a, **k):
        raise AssertionError('a test tried to open a real X display')
    monkeypatch.setattr(xdisplay, 'Display', no_display)
    d = FakeDisplay()
    monkeypatch.setattr(WinTasks, '_d', d)
    monkeypatch.setattr(WinTasks, '_atoms', {})
    monkeypatch.setattr(WinTasks, '_timestamp', lambda: 4242)
    monkeypatch.setattr(WinTasks, '_host', 'testhost')
    return d
