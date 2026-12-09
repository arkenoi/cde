#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK -- Qubes CPU meter
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
"""Qubes CPU performance meter for the CDE front panel (dom0).

Every ~2 s run ``xentop`` (two batch
iterations one second apart), take the second iteration, and per domain
compute load = CPU(%) / VCPUS.  ``Domain-0`` is shown as ``dom0``; an HVM's
stubdomain ``<qube>-dm`` is added to ``<qube>``.  The busiest qube is drawn in
its Qubes label colour in one of three styles: "graph" (history bars),
"dial" (needle) or "leds" (10-LED bar).

Panel wiring (cdepanel.py), like insertClock:
    b = PerfMeter('launcher', 'launcherpressed', opts, self.vbox,
                  launch_cmd=['qubes-top'])
    b.on_style_changed = lambda style: <save opts>   # opts.perfmeterStyle is already set
    b.on_context_menu = lambda menu: <append panel items after the separator>

Environment (tests):
    CDE_PERFMETER_CMD     command line (shlex-split) replacing DEFAULT_CMD
    CDE_PERFMETER_LABELS  JSON file {"qube": "#rrggbb" | "0xrrggbb" | "<label name>"}
"""
import json
import math
import os
import re
import shlex
import subprocess
import threading
import time
from collections import deque

from PyQt5 import QtCore, QtGui, QtWidgets

import Globals
from PicButton import PicButton

# -f: full domain names.  Without it xentop prints "%10.10s", so sys-firewall
# arrives as "sys-firewa" and labels / "-dm" stubdomains cannot be matched.
DEFAULT_CMD = ['xentop', '-b', '-f', '-i', '2', '-d', '1']
INTERVAL_MS = 2000       # one sample every ~2 s (xentop itself takes ~1 s)
RETRY_MS = 10000         # after a failure
WATCHDOG_MS = 8000       # kill a hung xentop
LABEL_PERIOD_S = 60      # qubesadmin label refresh
LABEL_WAKE_MIN_S = 15    # earliest re-read when an unknown qube shows up
HISTORY = 16
STYLES = ('graph', 'dial', 'leds')
STYLE_TITLES = (('graph', 'Graph'), ('dial', 'Dial'), ('leds', 'LEDs'))

# Qubes default labels (Tango values)
LABEL_COLORS = {
    'red': '#cc0000', 'orange': '#f57900', 'yellow': '#edd400', 'green': '#73d216',
    'gray': '#555753', 'blue': '#3465a4', 'purple': '#75507b', 'black': '#000000',
}
GRAY = '#555753'
DIAL_GREEN, DIAL_YELLOW, DIAL_RED = '#a2e5c6', '#edd400', '#e04040'
NEEDLE_SHADOW = '#101820'

# logical design: 62x58 drawn at (1,1) inside the 64x61 launcher background
BTN_W, BTN_H = 64.0, 61.0
W, H = 62, 58


# ---------------------------------------------------------------------------
# xentop parsing (pure functions, unit-tested)
# ---------------------------------------------------------------------------
_HEADER_RE = re.compile(r'^\s*NAME\s+STATE\b')
# NAME STATE CPU(sec) CPU(%) MEM(k) MEM(%) MAXMEM(k) MAXMEM(%) VCPUS ...
# MAXMEM(k) may be the two words "no limit" (dom0), MAXMEM(%) then is "n/a".
_ROW_RE = re.compile(r'^\s*(?P<name>\S+)\s+(?P<state>\S+)\s+(?P<cpusec>\S+)\s+(?P<cpupct>\S+)'
                     r'\s+(?P<memk>\S+)\s+(?P<mempct>\S+)\s+(?P<maxmemk>no\s+limit|\S+)'
                     r'\s+(?P<maxmempct>\S+)\s+(?P<vcpus>\S+)(?:\s|$)')
_VCPUS_FROM_RIGHT = 11   # VCPUS NETS NETTX NETRX VBDS VBD_OO VBD_RD VBD_WR VBD_RSECT VBD_WSECT SSID


def _float(s):
    return float(s.replace(',', '.'))


def _int(s):
    return int(s)


def parse_row(line, vcpus_from_right=_VCPUS_FROM_RIGHT):
    """One xentop domain row -> (name, load) with load = CPU(%)/VCPUS, or None."""
    r = parse_row_raw(line, vcpus_from_right)
    if r is None:
        return None
    name, cpupct, vcpus = r
    return name, (max(0.0, cpupct / vcpus) if vcpus else 0.0)


def parse_row_raw(line, vcpus_from_right=_VCPUS_FROM_RIGHT):
    """One xentop domain row -> (name, CPU(%), VCPUS or 0), or None."""
    toks = line.split()
    if len(toks) < 4:
        return None
    name = toks[0]
    try:
        cpupct = _float(toks[3])
    except ValueError:
        return None
    if not math.isfinite(cpupct):
        return None
    vcpus = None
    m = _ROW_RE.match(line)
    if m:
        try:
            vcpus = _int(m.group('vcpus'))
        except ValueError:
            vcpus = None
    if vcpus is None and len(toks) >= vcpus_from_right + 4:
        try:
            vcpus = _int(toks[-vcpus_from_right])
        except ValueError:
            vcpus = None
    if not vcpus or vcpus <= 0:      # 0 / unknown vcpus: no load
        vcpus = 0
    if name == 'Domain-0':
        name = 'dom0'
    return name, max(0.0, cpupct), vcpus


def parse_xentop(text):
    """xentop batch output -> {qube: load} for the LAST iteration.

    load = CPU(%) / VCPUS, capped at 100.  A stubdomain "<qube>-dm"'s CPU(%) is
    added to <qube>'s before dividing by <qube>'s VCPUS when <qube> is in the same
    iteration (otherwise "<x>-dm" is a qube of its own).  Raises ValueError when
    there is no header or no parsable row.
    """
    blocks = []
    rows = None
    for line in text.splitlines():
        if _HEADER_RE.match(line):
            rows = []
            blocks.append((line, rows))
        elif rows is not None and line.strip():
            rows.append(line)
    if not blocks:
        raise ValueError('no xentop header in output')
    header, rows = blocks[-1]
    htoks = header.split()
    from_right = len(htoks) - htoks.index('VCPUS') if 'VCPUS' in htoks else _VCPUS_FROM_RIGHT
    raw = {}
    for line in rows:
        r = parse_row_raw(line, from_right)
        if r is None:
            continue
        cpu, vc = raw.get(r[0], (0.0, 0))
        raw[r[0]] = (cpu + r[1], vc + r[2])        # duplicate names (truncated) add up
    if not raw:
        raise ValueError('no domain rows in xentop output')
    loads = {}
    for name, (cpu, vc) in raw.items():
        if name.endswith('-dm') and name[:-3] in raw:
            continue
        cpu += raw.get(name + '-dm', (0.0, 0))[0]
        loads[name] = min(100.0, cpu / vc) if vc else 0.0
    return loads


def rank(loads, n=3):
    """{name: load} -> [(name, load), ...] busiest first (ties by name)."""
    return sorted(loads.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def resolve_name(name, known):
    """Map a 10-char truncated xentop name to the unique known full name.
    Only for commands without -f (DEFAULT_CMD's names are never truncated)."""
    if name in known or len(name) != 10:
        return name
    hits = [k for k in known if k.startswith(name)]
    return hits[0] if len(hits) == 1 else name


def pct_text(load):
    return '%d%%' % int(min(100.0, max(0.0, load)) + 0.5)


# ---------------------------------------------------------------------------
# label colours (background thread)
# ---------------------------------------------------------------------------
_HEX_RE = re.compile(r'\A(?:#|0[xX])([0-9a-fA-F]{6})\Z')


def norm_color(value):
    """'#rrggbb' / '0xrrggbb' / label name -> '#rrggbb', else None."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    m = _HEX_RE.match(v)
    if m:
        return '#' + m.group(1).lower()
    return LABEL_COLORS.get(v.lower())


def read_label_colors():
    """-> (map {qube: '#rrggbb'}, source, error).  May block (qubesd RPCs)."""
    path = os.environ.get('CDE_PERFMETER_LABELS')
    if path:
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            return ({str(k): c for k, c in ((k, norm_color(v)) for k, v in data.items()) if c},
                    'json', None)
        except Exception as e:
            return None, 'json', 'labels file %s: %s' % (path, e)
    try:
        import qubesadmin
    except Exception as e:
        return {}, 'fallback', 'qubesadmin unavailable: %s' % e
    try:
        app = qubesadmin.Qubes()
        domains = list(app.domains)
    except Exception as e:
        return None, 'qubesadmin', 'qubesadmin: %s' % e
    out, by_label = {}, {}
    for vm in domains:
        try:
            name = vm.name
            label = vm.label
            if label is None:
                continue
            lname = label.name
        except Exception:
            continue
        if lname not in by_label:
            color = None
            try:
                color = norm_color(label.color)       # "0xcc0000"
            except Exception:
                pass
            by_label[lname] = color or LABEL_COLORS.get(str(lname).lower())
        if by_label[lname]:
            out[name] = by_label[lname]
    return out, 'qubesadmin', None


class LabelStore(object):
    """Thread-shared qube->colour map; written by the label thread only."""
    def __init__(self):
        self.lock = threading.Lock()
        self.colors = {}
        self.source = 'none'
        self.error = None
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.last_wake = 0.0

    def get(self):
        with self.lock:
            return self.colors

    def run(self):
        while not self.stop.is_set():
            try:
                colors, source, error = read_label_colors()
            except Exception as e:                    # never let the thread die
                colors, source, error = None, 'error', str(e)
            with self.lock:
                if colors is not None:                # a failed read keeps the old map
                    self.colors = colors
                self.source, self.error = source, error
            self.wake.wait(LABEL_PERIOD_S)
            self.wake.clear()

    def start(self):
        self.thread = threading.Thread(target=self.run, name='perfmeter-labels', daemon=True)
        self.thread.start()

    def request_refresh(self):
        now = time.monotonic()
        if now - self.last_wake >= LABEL_WAKE_MIN_S:
            self.last_wake = now
            self.wake.set()

    def shutdown(self):
        self.stop.set()
        self.wake.set()


def _bright(color, k):
    """mock5 bright(): lighten unless already light."""
    return color.lighter(k) if color.lightness() < 200 else color


def _qube_color(colors, name):
    c = colors.get(name) or GRAY
    q = QtGui.QColor(c)
    if not q.isValid() or q.lightness() < 40:
        q = QtGui.QColor(GRAY)    # black label (dom0's default) would vanish on the dark screen
    return q


# ---------------------------------------------------------------------------
# the panel button
# ---------------------------------------------------------------------------
class PerfMeter(PicButton):
    def __init__(self, filebgtag, filebgpressedtag, opts, parent=None, launch_cmd=None):
        super(PerfMeter, self).__init__(filebgtag, filebgpressedtag, '', opts, parent)
        # attributes the panel reads on launcher-ish buttons
        self.desktopentrypath = ''
        self.command = ''
        self.fileicon = ''
        self.launch_cmd = list(launch_cmd) if launch_cmd else []
        self.on_style_changed = None     # callable(style) - integrator saves opts
        self.on_context_menu = None      # callable(menu) - integrator appends items
        style = getattr(opts, 'perfmeterStyle', 'graph') if opts is not None else 'graph'
        self.meter_style = style if style in STYLES else 'graph'

        env_cmd = os.environ.get('CDE_PERFMETER_CMD')
        self.cmd = shlex.split(env_cmd) if env_cmd else list(DEFAULT_CMD)
        self.history = deque(maxlen=HISTORY)   # each: [(name, load), ...] top 3, busiest first
        self.error = None                      # text of the last failure, None when OK
        self.samples_ok = 0
        self.failures = 0
        self._children = []                    # launched Qubes Top processes (reaped later)
        self._proc = None
        self._proc_started = 0.0
        self._timed_out = False
        self._stopping = False
        self._tooltip = None

        self._next = QtCore.QTimer(self)
        self._next.setSingleShot(True)
        self._next.timeout.connect(self._run)
        self._watchdog = QtCore.QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._on_watchdog)

        self.labels = LabelStore()
        self.labels.start()

        self.clicked.connect(self.launch)
        self._update_tooltip()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)
        # Qt deletes the widget (panel rebuild): kill xentop, stop the label thread
        holder = self._holder = {'proc': None, 'labels': self.labels}
        self.destroyed.connect(lambda *_a, h=holder: PerfMeter._cleanup(h))
        self._next.start(0)

    # -- sampling -------------------------------------------------------------
    def _run(self):
        if self._stopping or self._proc is not None:
            return
        self._reap_children()
        proc = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert('LC_ALL', 'C')
        proc.setProcessEnvironment(env)
        proc.finished.connect(lambda code, status, p=proc: self._on_finished(p, code, status))
        proc.errorOccurred.connect(lambda err, p=proc: self._on_error(p, err))
        self._proc = proc
        self._holder['proc'] = proc
        self._timed_out = False
        self._proc_started = time.monotonic()
        self._watchdog.start(WATCHDOG_MS)
        if not self.cmd:
            self._fail(proc, 'empty CDE_PERFMETER_CMD')
            return
        proc.start(self.cmd[0], self.cmd[1:])

    def _on_error(self, proc, err):
        # FailedToStart never emits finished(); crashes/timeouts arrive via finished()
        if proc is self._proc and err == QtCore.QProcess.FailedToStart:
            self._fail(proc, '%s: cannot start (%s)' % (self.cmd[0], proc.errorString()))

    def _on_watchdog(self):
        if self._proc is not None:
            self._timed_out = True
            self._proc.kill()

    def _on_finished(self, proc, code, status):
        if proc is not self._proc:
            return
        out = bytes(proc.readAllStandardOutput()).decode('utf-8', 'replace')
        err = bytes(proc.readAllStandardError()).decode('utf-8', 'replace').strip()
        name = os.path.basename(self.cmd[0])
        if self._timed_out:
            return self._fail(proc, '%s: no answer in %d s, killed' % (name, WATCHDOG_MS // 1000))
        if status != QtCore.QProcess.NormalExit:
            return self._fail(proc, '%s crashed' % name)
        if code != 0:
            first = err.splitlines()[0][:200] if err else ''
            return self._fail(proc, '%s exited with status %d%s' % (name, code, (': ' + first) if first else ''))
        try:
            loads = parse_xentop(out)
        except ValueError as e:
            return self._fail(proc, '%s: %s' % (name, e))
        self._done(proc)
        colors = self.labels.get()
        merged = {}
        truncated = not any(a in ('-f', '--full-name') for a in self.cmd[1:])
        for n, l in loads.items():
            full = resolve_name(n, colors) if truncated else n
            merged[full] = min(100.0, merged.get(full, 0.0) + l)
        if (self.labels.source == 'qubesadmin' and self.labels.error is None
                and any(n not in colors for n in merged)):
            self.labels.request_refresh()     # a qube started since the last label pass
            # (not after a failed read: a refused Admin API call would else repeat every 15 s)
        self.history.append(rank(merged, 3))
        self.error = None
        self.samples_ok += 1
        elapsed = int((time.monotonic() - self._proc_started) * 1000)
        self._schedule(max(200, INTERVAL_MS - elapsed))
        self._update_tooltip()
        self.update()

    def _done(self, proc):
        self._watchdog.stop()
        self._proc = None
        self._holder['proc'] = None
        try:
            proc.finished.disconnect()
            proc.errorOccurred.disconnect()
        except (TypeError, RuntimeError):
            pass
        proc.deleteLater()

    def _fail(self, proc, msg):
        self._done(proc)
        self.error = msg
        self.failures += 1
        self.history.clear()
        self._schedule(RETRY_MS)
        self._update_tooltip()
        self.update()

    def _schedule(self, ms):
        if not self._stopping:
            self._next.start(ms)

    def _reap_children(self):
        self._children = [c for c in self._children if c.poll() is None]

    @staticmethod
    def _cleanup(holder):
        holder['labels'].shutdown()
        proc = holder.get('proc')
        holder['proc'] = None
        if proc is None:
            return
        try:
            proc.finished.disconnect()
            proc.errorOccurred.disconnect()
        except (TypeError, RuntimeError):
            pass
        try:
            if proc.state() != QtCore.QProcess.NotRunning:
                proc.kill()
                proc.waitForFinished(500)
        except RuntimeError:          # already deleted together with the widget
            pass

    def shutdown(self):
        """Stop sampling, kill a running xentop, stop the label thread."""
        if self._stopping:
            return
        self._stopping = True
        try:
            self._next.stop()
            self._watchdog.stop()
        except RuntimeError:
            pass
        self._proc = None
        PerfMeter._cleanup(self._holder)

    # -- data for painting ----------------------------------------------------
    def current(self):
        """(name, load) of the busiest qube now, or None."""
        if self.error or not self.history or not self.history[-1]:
            return None
        return self.history[-1][0]

    def _update_tooltip(self):
        if self.error:
            tip = 'CPU meter: n/a\n%s\n(retrying every %d s)' % (self.error, RETRY_MS // 1000)
        elif not self.history:
            tip = 'CPU meter: waiting for xentop...'
        else:
            tip = '\n'.join('%s  %d%%' % (n, int(l + 0.5)) for n, l in self.history[-1])
        tip += '\nClick: Qubes Top - right-click: style'
        if tip != self._tooltip:
            self._tooltip = tip
            self.setToolTip(tip)

    # -- actions ----------------------------------------------------------------
    def launch(self):
        if not self.launch_cmd:
            return
        try:
            self._children.append(subprocess.Popen(
                list(self.launch_cmd), start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True))
        except OSError as e:
            print('PerfMeter: cannot run %s: %s' % (self.launch_cmd, e))

    def set_style(self, style):
        if style not in STYLES:
            return
        self.meter_style = style
        if self.opts is not None:
            self.opts.perfmeterStyle = style
        if callable(self.on_style_changed):
            self.on_style_changed(style)
        self.update()

    def build_context_menu(self):
        menu = QtWidgets.QMenu(self)
        sub = menu.addMenu('Style')
        group = QtWidgets.QActionGroup(menu)
        group.setExclusive(True)
        for key, title in STYLE_TITLES:
            a = sub.addAction(title)
            a.setCheckable(True)
            a.setChecked(key == self.meter_style)
            a.setData(key)
            group.addAction(a)
            a.triggered.connect(lambda _checked=False, k=key: self.set_style(k))
        top = menu.addAction('Open Qubes Top')
        top.setEnabled(bool(self.launch_cmd))
        top.triggered.connect(self.launch)
        menu.addSeparator()
        if callable(self.on_context_menu):
            self.on_context_menu(menu)
        return menu

    def contextMenuEvent(self, event):
        event.accept()                 # keep the panel's own launcher menu away
        try:
            import Globals
            panel = getattr(Globals, 'cdepanel', None)
        except ImportError:
            panel = None
        if panel is not None and getattr(panel, 'moveComboButtonInProgress', False):
            return                     # a launcher is being moved: right-click means nothing here
        menu = self.build_context_menu()
        menu.exec_(event.globalPos())
        menu.deleteLater()

    def mouseMoveEvent(self, e):
        pass                           # no dragging the meter

    # -- painting -----------------------------------------------------------------
    def _colors(self):
        ch = getattr(Globals, 'colorshash', None) or {}
        try:
            n = int(getattr(self.opts, 'panelcolor', 8))
        except (TypeError, ValueError):
            n = 8

        def get(kind, idx, default):
            v = ch.get('%s_color_%d' % (kind, idx))
            return QtGui.QColor(v if v else default)
        c = {
            'BG': get('bg', n, '#616d8e'), 'TS': get('ts', n, '#b7bdcc'), 'BS': get('bs', n, '#2f3545'),
            # a small grey CDE device like the icons around it (not a coloured slab):
            # the CDE icon greys, screen dark grey so the qube colours read on it
            'SCR': QtGui.QColor('#424242'),
        }
        c['SCR_LINE'] = QtGui.QColor('#535353')
        c['SCR_OFF'] = QtGui.QColor('#2a2a2a')
        return c

    def paintEvent(self, event):
        if self.isDown() or self.isChecked():
            pix = Globals.IMG[self.filebgpressedtag].img
        else:
            pix = Globals.IMG[self.filebgtag].img
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), pix)
        p.save()
        p.setOpacity(0.2 if self.displayArrows else 1.0)
        p.scale(self.width() / BTN_W, self.height() / BTN_H)
        p.translate(1, 1)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing)
        try:
            self.paint_meter(p)
        finally:
            p.restore()
        if self.displayArrows and not self.arrowspng.isNull():
            from JosQPainter import JosQPainter
            p.end()
            jp = JosQPainter(self)
            jp.drawPixmapCenter(self.rect(), 1, self.arrowspng)
            jp.end()
        else:
            p.end()

    def paint_meter(self, p):
        """Draw the 62x58 design at the painter's origin (logical px)."""
        c = self._colors()
        colors = self.labels.get()
        now = self.current()
        if self.meter_style == 'dial':
            self._paint_dial(p, c, colors, now)
        elif self.meter_style == 'leds':
            self._paint_leds(p, c, colors, now)
        else:
            self._paint_graph(p, c, colors, now)

    @staticmethod
    def _font(px, bold=False):
        f = QtGui.QFont(getattr(Globals, 'font', None) or 'Charis SIL')
        f.setPixelSize(px)
        f.setBold(bold)
        f.setStyleStrategy(QtGui.QFont.PreferAntialias)
        return f

    def _text(self, p, rect, s, px, color, align=QtCore.Qt.AlignCenter, bold=False):
        f = self._font(px, bold)
        fm = QtGui.QFontMetrics(f)
        p.setFont(f)
        p.setPen(color)
        p.drawText(rect, align, fm.elidedText(s, QtCore.Qt.ElideRight, rect.width()))

    @staticmethod
    def _device(p, scr):
        """The meter's casing around screen rect `scr`, drawn like the CDE front-panel
        icons: soft drop shadow down-left, black outline, grey face lit from the top
        left; the screen sunken into it."""
        case = scr.adjusted(-3, -2, 3, 2)
        p.fillRect(case.translated(-2, 2), QtGui.QColor(0, 0, 0, 84))
        p.fillRect(case, QtGui.QColor('#bdbdbd'))
        p.setPen(QtGui.QColor('#000000'))
        p.drawRect(case.adjusted(0, 0, -1, -1))
        p.setPen(QtGui.QColor('#ffffff'))
        p.drawLine(case.left() + 1, case.top() + 1, case.right() - 2, case.top() + 1)
        p.drawLine(case.left() + 1, case.top() + 1, case.left() + 1, case.bottom() - 2)
        p.setPen(QtGui.QColor('#737373'))
        p.drawLine(case.left() + 1, case.bottom() - 1, case.right() - 1, case.bottom() - 1)
        p.drawLine(case.right() - 1, case.top() + 1, case.right() - 1, case.bottom() - 1)
        for i, (tl, br) in enumerate((('#737373', '#ffffff'), ('#212121', '#dedede'))):
            rr = scr.adjusted(i, i, -i - 1, -i - 1)
            p.setPen(QtGui.QColor(tl))
            p.drawLine(rr.topLeft(), rr.topRight())
            p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(QtGui.QColor(br))
            p.drawLine(rr.bottomLeft(), rr.bottomRight())
            p.drawLine(rr.topRight(), rr.bottomRight())

    @staticmethod
    def _bevel(p, r, c, up=True, n=2):
        for i in range(n):
            rr = r.adjusted(i, i, -i, -i)
            p.setPen(c['TS'] if up else c['BS'])
            p.drawLine(rr.topLeft(), rr.topRight())
            p.drawLine(rr.topLeft(), rr.bottomLeft())
            p.setPen(c['BS'] if up else c['TS'])
            p.drawLine(rr.bottomLeft(), rr.bottomRight())
            p.drawLine(rr.topRight(), rr.bottomRight())

    def _idle_text(self):
        return 'n/a' if self.error else '…'

    def _fit_px(self, text, width, sizes=(12, 11, 10, 9)):
        """Largest of `sizes` at which `text` fits `width`, else the smallest."""
        for s in sizes:     # 2 px of slack: drawn text can come out a pixel wider than measured
            if QtGui.QFontMetrics(self._font(s)).horizontalAdvance(text) <= width - 2:
                return s
        return sizes[-1]

    def _caption_layout(self, now):
        """(name_px, pct_px) when name and load share the caption line, else None."""
        pct = pct_text(now[1])
        for pct_px, sizes in ((11, (12, 11, 10)), (10, (11, 10))):
            room = 52 - QtGui.QFontMetrics(self._font(pct_px)).horizontalAdvance(pct) - 3
            for px in sizes:
                if QtGui.QFontMetrics(self._font(px)).horizontalAdvance(now[0]) <= room - 2:
                    return px, pct_px
        return None

    def _caption(self, p, c, now, screen=None, plate=True):
        """qube name left, load right, on one line under the screen. A name too long to
        share the line gets the whole line, and the load moves into the screen (a small
        plate in the graph's top-right corner; the dial draws its own readout), so
        neither is cut down to a few letters."""
        if now is None:
            self._text(p, QtCore.QRect(5, 43, 52, 14), self._idle_text(), 12, c['TS'],
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
            return
        pct = pct_text(now[1])
        lay = self._caption_layout(now)
        if lay is not None or screen is None:
            px, pct_px = lay or (10, 10)
            room = 52 - QtGui.QFontMetrics(self._font(pct_px)).horizontalAdvance(pct) - 3
            self._text(p, QtCore.QRect(5, 43, room, 14), now[0], px, QtGui.QColor('#ffffff'),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
            self._text(p, QtCore.QRect(5, 43, 52, 14), pct, pct_px, c['TS'],
                       QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            return
        self._text(p, QtCore.QRect(1, 43, 60, 14), now[0], self._fit_px(now[0], 60),
                   QtGui.QColor('#ffffff'), QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter)
        if not plate:
            return
        fw = QtGui.QFontMetrics(self._font(10)).horizontalAdvance(pct) + 4
        box = QtCore.QRect(screen.right() + 1 - fw, screen.y(), fw, 11)
        p.fillRect(box, c['SCR'])
        p.fillRect(box.x(), box.bottom() + 1, box.width(), 1, c['SCR_LINE'])
        p.fillRect(box.x() - 1, box.y(), 1, box.height() + 1, c['SCR_LINE'])
        self._text(p, box, pct, 10, QtGui.QColor('#ffffff'), QtCore.Qt.AlignCenter)

    def _paint_graph(self, p, c, colors, now):
        scr = QtCore.QRect(5, 3, 52, 38)
        self._device(p, scr)
        inner = scr.adjusted(2, 2, -2, -2)
        p.fillRect(inner, c['SCR'])
        for k in (1, 2, 3):
            y = inner.y() + inner.height() * k // 4
            p.fillRect(inner.x(), y, inner.width(), 1, c['SCR_LINE'])
        if now is not None:
            data = [s[0] for s in list(self.history)[-12:] if s]
            bw, gap = 3, 1
            x = inner.right() + 1 - len(data) * (bw + gap) + gap
            for q, load in data:
                load = min(100.0, max(0.0, load))
                h = max(1, round((inner.height() - 1) * load / 100))
                col = _bright(_qube_color(colors, q), 135)
                p.fillRect(x, inner.bottom() + 1 - h, bw, h, col)
                p.fillRect(x, inner.bottom() + 1 - h, bw, 1, col.lighter(140))
                x += bw + gap
        self._caption(p, c, now, inner)

    def _paint_dial(self, p, c, colors, now):
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        scr = QtCore.QRect(5, 3, 52, 38)
        self._device(p, scr)
        inner = scr.adjusted(2, 2, -2, -2)
        p.fillRect(inner, c['SCR'])
        cx, cy, r = inner.center().x() + 0.5, inner.bottom() - 4.5, 21.0

        def arc(a0, a1, col, w=3):
            p.setPen(QtGui.QPen(QtGui.QColor(col), w, cap=QtCore.Qt.FlatCap))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawArc(QtCore.QRectF(cx - r, cy - r, 2 * r, 2 * r),
                      int((180 - a1 * 1.8) * 16), int((a1 - a0) * 1.8 * 16))
        arc(0, 60, DIAL_GREEN)
        arc(60, 85, DIAL_YELLOW)
        arc(85, 100, DIAL_RED)
        p.setPen(QtGui.QPen(QtGui.QColor('#ffffff'), 1))
        for k in range(0, 101, 25):
            a = math.pi * (1 - k / 100)
            r0, r1 = r - 7, r - 3
            p.drawLine(QtCore.QPointF(cx + r0 * math.cos(a), cy - r0 * math.sin(a)),
                       QtCore.QPointF(cx + r1 * math.cos(a), cy - r1 * math.sin(a)))
        load = min(100.0, max(0.0, now[1])) if now is not None else 0.0
        needle = _bright(_qube_color(colors, now[0]), 150) if now is not None else c['TS']
        readout = now is not None and self._caption_layout(now) is None
        if readout:     # long name: the load as a readout inside the arc, under the needle
            self._text(p, QtCore.QRectF(cx - 14, cy - 17, 28, 11).toRect(), pct_text(now[1]), 10,
                       QtGui.QColor('#ffffff'), QtCore.Qt.AlignCenter)
        a = math.pi * (1 - load / 100)
        tip = QtCore.QPointF(cx + (r - 2) * math.cos(a), cy - (r - 2) * math.sin(a))
        p.setPen(QtGui.QPen(QtGui.QColor(NEEDLE_SHADOW), 3.2, cap=QtCore.Qt.RoundCap))
        p.drawLine(QtCore.QPointF(cx, cy), tip)
        p.setPen(QtGui.QPen(needle, 1.8, cap=QtCore.Qt.RoundCap))
        p.drawLine(QtCore.QPointF(cx, cy), tip)
        p.setPen(QtGui.QPen(c['BS'], 1))
        p.setBrush(c['TS'])
        p.drawEllipse(QtCore.QPointF(cx, cy), 2.6, 2.6)
        self._caption(p, c, now, inner, plate=False)
        p.restore()

    def _paint_leds(self, p, c, colors, now):
        if now is None:
            self._text(p, QtCore.QRect(2, 3, W - 4, 14), self._idle_text(), 12, c['TS'])
            on, col = 0, None
        else:
            self._text(p, QtCore.QRect(2, 3, W - 4, 14), now[0], self._fit_px(now[0], W - 4),
                       QtGui.QColor('#ffffff'))
            self._text(p, QtCore.QRect(2, 17, W - 4, 13), pct_text(now[1]), 11, c['TS'])
            on = round(min(100.0, max(0.0, now[1])) / 10)
            col = _bright(_qube_color(colors, now[0]), 140)
        bar = QtCore.QRect(5, 33, 52, 16)
        self._device(p, bar)
        inner = bar.adjusted(2, 2, -2, -2)
        p.fillRect(inner, c['SCR'])
        n = 10
        sw = (inner.width() - 1 - (n - 1)) / n
        for i in range(n):
            x0 = int(round(inner.x() + 1 + i * (sw + 1)))
            x1 = int(round(inner.x() + 1 + (i + 1) * (sw + 1))) - 1
            r = QtCore.QRect(x0, inner.y() + 1, x1 - x0, inner.height() - 2)
            if i < on:
                p.fillRect(r, col)
                p.fillRect(r.x(), r.y(), r.width(), 1, col.lighter(145))
                p.fillRect(r.x(), r.bottom(), r.width(), 1, col.darker(130))
            else:
                p.fillRect(r, c['SCR_OFF'])
