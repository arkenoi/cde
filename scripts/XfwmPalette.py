#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK -- Qubes dom0 window decorations
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
"""Recolour the stock xfwm4 decoration theme (normally "Mofit") in the CDE
palette, for dom0's own windows.

xfwm4 resolves the XPM colour symbols (``c #0A5E89 s active_color_1``) from
the GTK theme and then from the theme's ``themerc``, which wins.  Qubes'
patched xfwm4 leaves dom0 windows (no _QUBES_LABEL_COLOR) untinted, so they
show exactly these symbol colours; qube windows are tinted from their label
colour and keep it.  So the generated theme is the base theme's images,
symlinked unchanged, plus the base themerc with the frame colours appended.

Qube frames must stay exactly as they are: Qubes paints them from the theme
colour's Oklab lightness and the label's hue/chroma.  So each frame colour keeps
the lightness xfwm4 would take from the GTK theme (read by XfwmGtkColors.py,
which mirrors xfwm4's ui_style.c) and only takes its hue/chroma from the panel
palette (active = colour set 1, inactive = set 2, as the panel's CDE frames).
Only dom0's own frames change.  If the GTK colours can't be read, the stock
base theme is selected again.

A running xfwm4 keeps the colours of the ~/.config/gtk-3.0/gtk.css it started
with (GTK3 reads that file once, and the panel's palette colours defined there
win over the theme).  So a copy of that file is kept for each xfwm4 instance
(note_wm_css(), called before the panel rewrites gtk.css) and the helper is run
against the copy.  If gtk.css had already changed when the copy could first be
taken (e.g. installing in a running session), the live file is used and qube
frames are exact from the next login on.

A window theme the user picked by hand (anything but the base theme and its two
outputs) is left alone.

xfwm4 only reloads a theme when /general/theme CHANGES, so the output
alternates between two themes, "<base>-cde" and "<base>-cde1": each update is
written into the one that is NOT currently selected, then selected.

Standard library only: the installer runs the CLI before the panel exists.

    python3 XfwmPalette.py apply <cdecolors.css> [base]
    python3 XfwmPalette.py remove [base]
"""
import os
import re
import shutil
import subprocess
import sys

DEFAULT_BASE = "Mofit"
SUFFIXES = ("-cde1", "-cde")      # longest first, so "-cde1" is not cut to "1"
XFCONF_TIMEOUT = 3                # seconds per xfconf-query call

# themerc key -> colorshash key (same sets as XfceDecor.genXfwmThemerc)
#: themerc colour symbol -> palette colour whose HUE it takes (sets 1/2 = the
#: panel's own CDE window frames: active = set 1, inactive = set 2).  The
#: title text colours are left alone.
COLOR_KEYS = (
    ("active_color_1", "bg_color_1"),
    ("active_hilight_1", "ts_color_1"),
    ("active_shadow_1", "bs_color_1"),
    ("inactive_color_1", "bg_color_2"),
    ("inactive_hilight_1", "ts_color_2"),
    ("inactive_shadow_1", "bs_color_2"),
)

_HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{9}|[0-9a-fA-F]{12})")
_DEFINE_RE = re.compile(r"@define-color\s+([A-Za-z0-9_]+)\s+(#[0-9a-fA-F]+)\s*;")


def _log(msg):
    sys.stderr.write("XfwmPalette: %s\n" % msg)


def _env():
    # as MiscFun.pip_env: external commands must use the system libraries
    env = os.environ.copy()
    env.pop("LD_LIBRARY_PATH", None)
    return env


def _home():
    return os.path.expanduser("~")


def _themes_dir():
    return os.path.join(_home(), ".themes")


def strip_suffix(name):
    """'Mofit-cde1' / 'Mofit-cde' -> 'Mofit'."""
    for suf in SUFFIXES:
        if name.endswith(suf) and len(name) > len(suf):
            return name[:-len(suf)]
    return name


def _valid_name(name):
    return bool(name) and "/" not in name and name not in (".", "..") \
        and "\0" not in name and "\n" not in name


def output_names(base=DEFAULT_BASE):
    base = strip_suffix(base)
    return (base + "-cde", base + "-cde1")


def find_theme_dir(name):
    """First existing xfwm4 dir of theme <name> (user dirs before system)."""
    if not _valid_name(name):
        return None
    for root in (_themes_dir(),
                 os.path.join(_home(), ".local", "share", "themes"),
                 "/usr/share/themes"):
        d = os.path.join(root, name, "xfwm4")
        if os.path.isdir(d):
            return d
    return None


# ---------------------------------------------------------------- xfconf --
def _xfconf(args):
    """Run xfconf-query; return (returncode, stdout) or (None, '') on error."""
    try:
        r = subprocess.run(["xfconf-query", "-c", "xfwm4"] + args,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=XFCONF_TIMEOUT,
                           env=_env(), universal_newlines=True)
        return r.returncode, r.stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        _log("xfconf-query %s failed: %s" % (" ".join(args), e))
        return None, ""


def current_theme():
    """The xfwm4 /general/theme now set, or None if it can't be read."""
    rc, out = _xfconf(["-p", "/general/theme"])
    return out if rc == 0 and out else None


def _set_theme(name):
    rc, _ = _xfconf(["-p", "/general/theme", "-s", name])
    if rc is not None and rc != 0:
        # property missing: create it (not after a timeout / missing binary,
        # so a hung xfconfd costs at most two timeouts)
        rc, _ = _xfconf(["-p", "/general/theme", "-n", "-t", "string", "-s", name])
    return rc == 0


# ------------------------------------------------------ keep qube frames --
# Qubes' xfwm4 paints a qube's frame from the theme colour's Oklab LIGHTNESS and
# the label colour's hue/chroma (lightness averaged).  So a theme colour with the
# same lightness as the one xfwm4 would take from GTK leaves every qube frame
# exactly as it was; only dom0's own (untinted) frames change.  We therefore
# take each symbol's lightness from what xfwm4 would resolve (XfwmGtkColors.py)
# and only the hue/chroma from the palette.

def _srgb_to_lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _lin_to_srgb(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _hex_rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) == 12:                       # xfwm4's 16-bit form
        h = h[0:2] + h[4:6] + h[8:10]
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def to_oklab(hexcolor):
    r, g, b = (_srgb_to_lin(c) for c in _hex_rgb(hexcolor))
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = (x ** (1 / 3) if x > 0 else 0.0 for x in (l, m, s))
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def _oklab_to_lin(L, a, b):
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def from_oklab(L, a, b):
    """sRGB hex for Oklab (L, a, b); chroma reduced (hue and L kept) until it
    fits the sRGB gamut."""
    def fits(k):
        return all(-1e-6 <= c <= 1 + 1e-6 for c in _oklab_to_lin(L, a * k, b * k))
    k = 1.0
    if not fits(1.0):
        lo, hi = 0.0, 1.0
        for _ in range(30):
            mid = (lo + hi) / 2
            if fits(mid):
                lo = mid
            else:
                hi = mid
        k = lo
    rgb = [min(1.0, max(0.0, _lin_to_srgb(max(0.0, c)))) for c in _oklab_to_lin(L, a * k, b * k)]
    return "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in rgb)


# ------------------------------------------- the running xfwm4's gtk.css --
def _xfwm4_instance():
    """(pid, start time in epoch seconds) of this user's xfwm4 on our display, or None."""
    try:
        with open("/proc/stat") as f:
            btime = next(int(l.split()[1]) for l in f if l.startswith("btime "))
        hz = os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, StopIteration):
        return None
    uid, disp = os.getuid(), os.environ.get("DISPLAY")
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % pid) as f:
                if f.read().strip() != "xfwm4":
                    continue
            if os.stat("/proc/" + pid).st_uid != uid:
                continue
            if disp:
                with open("/proc/%s/environ" % pid, "rb") as f:
                    env = f.read().split(b"\0")
                if ("DISPLAY=" + disp).encode() not in env:
                    continue
            with open("/proc/%s/stat" % pid) as f:
                st = f.read()
            ticks = int(st[st.rindex(")") + 2:].split()[19])     # field 22: starttime
            return int(pid), btime + ticks / hz
        except (OSError, ValueError, IndexError):
            continue
    return None


def _user_css():
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config")
    return os.path.join(cfg, "gtk-3.0", "gtk.css")


def _snap_dir():
    return os.path.join(_home(), ".cache", "cde-qubes", "xfwm-gtk")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def note_wm_css():
    """Keep a copy of the gtk.css the running xfwm4 started with (once per xfwm4).
    Call it BEFORE gtk.css is rewritten.  Returns the snapshot state for this xfwm4:
    'exact', 'unknown' (gtk.css changed after xfwm4 started, before a copy was taken)
    or None (no xfwm4 found)."""
    inst = _xfwm4_instance()
    if inst is None:
        return None
    d = _snap_dir()
    tag = "%d:%d" % (inst[0], int(inst[1]))
    if _read(os.path.join(d, "wm")) == tag:
        return _read(os.path.join(d, "state")) or "unknown"
    css = _user_css()
    try:
        st = os.stat(css)
        data = open(css, "rb").read()
        state = "exact" if st.st_mtime <= inst[1] else "unknown"
    except FileNotFoundError:
        data, state = b"", "exact"
    except OSError:
        data, state = b"", "unknown"
    try:
        os.makedirs(os.path.join(d, "gtk-3.0"), exist_ok=True)
        try:
            os.unlink(os.path.join(d, "wm"))                # invalid while rewriting
        except FileNotFoundError:
            pass
        with open(os.path.join(d, "gtk-3.0", "gtk.css"), "wb") as f:
            f.write(data)
        with open(os.path.join(d, "state"), "w") as f:
            f.write(state + "\n")
        with open(os.path.join(d, "wm"), "w") as f:
            f.write(tag + "\n")
    except OSError as e:
        _log("cannot keep the xfwm4 gtk.css copy: %s" % e)
        return "unknown"
    return state


def gtk_colors(gtk_theme=None):
    """{symbol: '#rrggbb'} as the running xfwm4 takes them from GTK, or None.
    Runs XfwmGtkColors.py with the system python3 (PyGObject)."""
    helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "XfwmGtkColors.py")
    python = os.environ.get("CDE_XFWM_PYTHON") or "/usr/bin/python3"
    env = _env()
    if gtk_theme:
        env["GTK_THEME"] = gtk_theme
    state = note_wm_css()
    if state == "exact":
        env["XDG_CONFIG_HOME"] = _snap_dir()        # the gtk.css xfwm4 started with
    elif state == "unknown":
        _log("gtk.css changed since xfwm4 started; qube frames exact after the next login")
    try:
        r = subprocess.run([python, helper], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=15, env=env, universal_newlines=True)
        if r.returncode != 0:
            _log("XfwmGtkColors failed (%s): %s" % (r.returncode, r.stderr.strip()[-300:]))
            return None
        import json
        data = json.loads(r.stdout)
        for k, _ in COLOR_KEYS:
            if not isinstance(data.get(k), str) or not _HEX_RE.fullmatch(data[k]):
                _log("XfwmGtkColors: no usable %s" % k)
                return None
        return data
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        _log("XfwmGtkColors failed: %s" % e)
        return None


def frame_colors(colorshash, gtk):
    """{symbol: hex}: the GTK colour's lightness with the palette colour's hue."""
    out = {}
    for sym, key in COLOR_KEYS:
        L = to_oklab(gtk[sym])[0]
        _, a, b = to_oklab(colorshash[key])
        out[sym] = from_oklab(L, a, b)
    return out


# --------------------------------------------------------------- themerc --
def _themerc_text(basedir, values):
    keys = set(k for k, _ in COLOR_KEYS)
    lines = []
    try:
        with open(os.path.join(basedir, "themerc"), encoding="utf-8",
                  errors="replace") as f:
            for line in f.read().splitlines():
                k = line.split("=", 1)[0].strip()
                if "=" in line and k in keys:
                    continue      # ours are appended below; no duplicate keys
                lines.append(line)
    except OSError:
        pass                      # a theme without themerc is still usable
    while lines and not lines[-1].strip():
        lines.pop()
    lines.append("")
    lines.append("# CDE palette (generated by XfwmPalette.py; edits are overwritten):")
    lines.append("# hue of colour set 1 (active) / set 2 (inactive) at the lightness xfwm4")
    lines.append("# takes from GTK, so Qubes paints qube frames exactly as without this theme")
    for k, _ in COLOR_KEYS:
        lines.append("%s=%s" % (k, values[k]))
    return "\n".join(lines) + "\n"


def _check_colors(colorshash):
    for _, ck in COLOR_KEYS:
        v = colorshash.get(ck) if hasattr(colorshash, "get") else None
        if not isinstance(v, str) or not _HEX_RE.fullmatch(v):
            raise ValueError("palette colour %s missing or not #hex: %r" % (ck, v))


def _prepare_outdir(outtheme):
    """Return a real directory ~/.themes/<outtheme>/xfwm4 (never a symlink
    into somewhere else, so nothing outside it can be written)."""
    tdir = os.path.join(_themes_dir(), outtheme)
    if os.path.islink(tdir):
        os.unlink(tdir)
    elif os.path.exists(tdir) and not os.path.isdir(tdir):
        os.unlink(tdir)
    xdir = os.path.join(tdir, "xfwm4")
    if os.path.islink(xdir):
        os.unlink(xdir)
    elif os.path.exists(xdir) and not os.path.isdir(xdir):
        os.unlink(xdir)
    os.makedirs(xdir, exist_ok=True)
    return xdir


def _populate(xdir, basedir, themerc):
    basedir = os.path.abspath(basedir)
    want = {}
    for entry in os.listdir(basedir):
        if entry == "themerc":
            continue
        want[entry] = os.path.join(basedir, entry)
    # drop stale entries: only symlinks / plain files inside our own dir
    for entry in os.listdir(xdir):
        p = os.path.join(xdir, entry)
        if entry == "themerc" or entry.startswith(".themerc."):
            if entry != "themerc":
                os.unlink(p)
            continue
        if os.path.islink(p):
            if want.get(entry) != os.readlink(p):
                os.unlink(p)
        elif os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.unlink(p)
    for entry, target in want.items():
        p = os.path.join(xdir, entry)
        if not os.path.islink(p):
            os.symlink(target, p)
    tmp = os.path.join(xdir, ".themerc.%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(themerc)
    os.replace(tmp, os.path.join(xdir, "themerc"))


def generate(colorshash, base=DEFAULT_BASE, gtk_theme=None):
    """Write the recoloured theme into whichever of <base>-cde/<base>-cde1 is
    NOT the current xfwm4 theme.  Returns the theme name written, or None if
    the base theme isn't found or the palette is incomplete."""
    base = strip_suffix(base or DEFAULT_BASE)
    if not _valid_name(base):
        _log("bad base theme name %r" % base)
        return None
    try:
        _check_colors(colorshash)
    except ValueError as e:
        _log(str(e))
        return None
    basedir = find_theme_dir(base)
    if basedir is None:
        _log("base theme %r not found" % base)
        return None
    outs = output_names(base)
    if os.path.realpath(basedir) in [os.path.realpath(os.path.join(_themes_dir(), o, "xfwm4"))
                                     for o in outs]:
        _log("base theme %r resolves to an output theme" % base)
        return None
    cur = current_theme()
    if cur is not None and cur != base and cur not in outs:
        _log("xfwm4 theme %r was chosen by hand; left alone" % cur)
        return None
    gtk = gtk_colors(gtk_theme)
    if gtk is None:
        # without the GTK colours we cannot keep qube frames unchanged: stock theme
        if cur in outs:
            _set_theme(base)
        _log("GTK colours unavailable; stock %s selected" % base)
        return None
    values = frame_colors(colorshash, gtk)
    out = outs[1] if cur == outs[0] else outs[0]
    try:
        xdir = _prepare_outdir(out)
        _populate(xdir, basedir, _themerc_text(basedir, values))
    except OSError as e:
        _log("cannot write %s: %s" % (out, e))
        return None
    return out


def apply(colorshash, base=DEFAULT_BASE, gtk_theme=None):
    """generate() then select the new theme in xfconf (xfwm4 reloads on the
    change).  Returns the theme name, or None on failure.  Never raises."""
    try:
        out = generate(colorshash, base, gtk_theme)
    except Exception as e:           # the panel's palette update must survive
        _log("generate failed: %r" % (e,))
        return None
    if out is None:
        return None
    if not _set_theme(out):
        _log("could not set xfwm4 /general/theme=%s" % out)
    return out


def remove(base=DEFAULT_BASE):
    """Delete both generated themes (uninstall).  Safe if absent.
    Does not change /general/theme: reset it to the base first."""
    for out in output_names(base or DEFAULT_BASE):
        if not _valid_name(out):
            continue
        tdir = os.path.join(_themes_dir(), out)
        try:
            if os.path.islink(tdir) or os.path.isfile(tdir):
                os.unlink(tdir)
            elif os.path.isdir(tdir):
                shutil.rmtree(tdir)
        except OSError as e:
            _log("cannot remove %s: %s" % (tdir, e))


# ------------------------------------------------------------------- CLI --
def read_cdecolors(path):
    """{'bg_color_1': '#a2e5c6', ...} from a cdecolors.css."""
    with open(path, encoding="utf-8", errors="replace") as f:
        return dict(_DEFINE_RE.findall(f.read()))


def main(argv):
    usage = ("usage: XfwmPalette.py apply <cdecolors.css> [base]\n"
             "       XfwmPalette.py remove [base]\n")
    if len(argv) >= 2 and argv[1] == "apply" and len(argv) in (3, 4):
        try:
            colors = read_cdecolors(argv[2])
        except OSError as e:
            _log("cannot read %s: %s" % (argv[2], e))
            return 1
        name = apply(colors, argv[3] if len(argv) == 4 else DEFAULT_BASE)
        if name is None:
            return 1
        print(name)
        return 0
    if len(argv) >= 2 and argv[1] == "remove" and len(argv) in (2, 3):
        remove(argv[2] if len(argv) == 3 else DEFAULT_BASE)
        return 0
    sys.stderr.write(usage)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
