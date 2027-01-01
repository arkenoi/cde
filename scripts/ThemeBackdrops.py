#!/usr/bin/python3
# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Arthur Clark (netrunner01)
# Based on the CDE/Motif theme by Jos van Riswick, used with permission.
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
#import signal
#signal.signal(signal.SIGINT, signal.SIG_DFL)
import re
import os
import sys
import shutil
import glob
import subprocess
from PyQt5 import QtCore, QtGui, QtWidgets
import MotifColors
import Globals
from MotifColors import colorize_bg
from MiscFun import *

import time

#XFCE image-style values for xfconf-query
XFCE_STYLE_NONE=0
XFCE_STYLE_CENTERED=1
XFCE_STYLE_TILED=2
XFCE_STYLE_STRETCHED=3
XFCE_STYLE_SCALED=4
XFCE_STYLE_ZOOMED=5

screenHeight=600
#a workspace's wallpaper is one of
#  'Gradient'          ordered-dither ramp in its colour set, made at screen size
#  '<name>'            backdrops/<name>.pm, a CDE pixmap recoloured to its colour set (tiled)
#  '/path/file.pm|xpm' the same for a CDE pixmap elsewhere
#  '/path/image'       any other image file, zoomed to fill the screen, not recoloured
#and, unless turned off per workspace, the Qubes logo over it (QubesWallpaper.py)
_made={}          # workspace -> recipe of the BACKDROP{i}.png on disk
_fullscreen=set() # workspaces whose BACKDROP{i}.png is screen-sized (not a tile)
_applied={}       # workspace -> (recipe, file) given to xfdesktop

def _screenSize():
    scr=QtWidgets.QApplication.primaryScreen()
    dpr=scr.devicePixelRatio()
    return int(scr.geometry().width()*dpr),int(scr.geometry().height()*dpr)

def isImageFile(backdropsrc):
    return os.path.isabs(os.path.expanduser(backdropsrc)) and \
        not backdropsrc.lower().endswith(('.pm','.xpm'))

def _sourceFile(backdropsrc):
    if backdropsrc=='Gradient':return None
    f=os.path.expanduser(backdropsrc)
    if os.path.isabs(f):return f
    return os.path.normpath(os.path.join(Globals.backdropdir,backdropsrc+'.pm'))

def _colorset(opts,n):
    palettefile=os.path.normpath(os.path.join(Globals.palettedir,opts.currentpalettefile))
    c=MotifColors.readMotifColors2(opts.ncolors,palettefile)
    return {k:c['%s_color_%d' % (k,n)] for k in ('bg','fg','ts','bs','sel')}

def _wscolors(opts,i):
    """Workspace i's colours, as its button has them (WorkspaceColors: its colour set,
    toned toward its favorite qube's label colour)."""
    try:
        import WorkspaceColors
        return WorkspaceColors.colorset(opts,i)
    except Exception as e:
        print('workspace colours: %r' % (e,))
        wc=opts.workspacecolors
        return _colorset(opts,wc[i] if i<len(wc) else getattr(opts,'defaultworkspacecolor',2))

def _recipe(opts,i,w,h):
    src=opts.workspacebackdrops[i] if i<len(opts.workspacebackdrops) else 'Gradient'
    f=_sourceFile(src)
    if f is not None and not os.path.exists(f):
        print('backdrop %s not found, using Gradient' % f)
        src,f='Gradient',None
    mtime=os.path.getmtime(f) if f else 0
    cs=_wscolors(opts,i)
    return (4,src,mtime,tuple(sorted(cs.items())),w,h,logoOn(opts,i),opts.ncolors)

def prepareBackDrops(opts):
    global screenHeight
    w,h=_screenSize()
    screenHeight=QtWidgets.QApplication.primaryScreen().geometry().height()
    #Pixmap backdrops: each an independent ImageMagick 'convert' writing a distinct
    #BACKDROP{i}.png, run concurrently and waited for below. A workspace whose recipe
    #(backdrop, colours, screen size, logo) is unchanged is left as it is.
    procs=[];todo=[]
    for i in range(1,opts.nworkspaces+1):
        png=os.path.normpath(os.path.join(Globals.backdropdir,'BACKDROP%d.png' % i))
        r=_recipe(opts,i,w,h)
        if _made.get(i)==r and os.path.exists(png):continue
        _made.pop(i,None);_fullscreen.discard(i)
        todo.append((i,r))
        try:
            p=prepareBackdrop(opts,i,r[1],opts.workspacecolors[i],w,h)
            if p:procs.append(p)
        except Exception as e:
            print('backdrop for workspace %d failed: %s' % (i,e))
    for p in procs:
        try:p.communicate()
        except Exception as e:print('backdrop convert wait failed: '+str(e))
    #then the Qubes logo over the ones that have it
    for i,r in todo:
        try:
            if logoOn(opts,i):
                import QubesWallpaper
                png=os.path.normpath(os.path.join(Globals.backdropdir,'BACKDROP%d.png' % i))
                cs=_wscolors(opts,i)
                if QubesWallpaper.compose(png,png,cs,w,h):_fullscreen.add(i)
            _made[i]=r
        except Exception as e:
            print('Qubes wallpaper for workspace %d failed: %s' % (i,e))

def logoOn(opts,i):
    """Whether workspace i's wallpaper carries the Qubes logo (default: yes)."""
    l=getattr(opts,'workspacelogos',None)
    if not isinstance(l,list) or i>=len(l) or l[i] is None:return True
    return bool(l[i])

SHADES=['ts','bg','sel','bs']      # light -> dark, as Motif derives them from bg
def colorizeSynced(infile,outfile,cs):
    """Recolour a CDE pixmap (symbolic ts/bg/sel/bs colours) to colour set cs so that
    its main colour is the workspace's own colour (bg, what the workspace button and
    the colour menu show): CDE draws e.g. Paver in bottom-shadow, a shade or two darker.
    Every role moves by the same number of steps along SHADES, so the pattern keeps its
    contrast; plain named colours stay."""
    with open(infile,'r',encoding='utf-8',errors='replace') as f:lines=f.read().splitlines()
    hdr=None
    for i,l in enumerate(lines):
        m=re.match(r'^\s*"\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)',l)
        if m:hdr=i;w,h,n,cpp=map(int,m.groups());break
    if hdr is None:raise ValueError('not an XPM: %s' % infile)
    colorlines=[];j=hdr+1
    while len(colorlines)<n and j<len(lines):
        if lines[j].lstrip().startswith('"'):colorlines.append(j)
        j+=1
    roles={}
    for j in colorlines:
        l=lines[j].lstrip()[1:]
        m=re.search(r'\b(ts|bg|sel|bs)_color\b',l)
        if m:roles[l[:cpp]]=m.group(1)
    count={}
    k=0;j=colorlines[-1]+1 if colorlines else hdr+1
    while k<h and j<len(lines):
        l=lines[j].strip()
        if l.startswith('"'):
            row=l[1:].split('"')[0]
            for q in range(0,len(row),cpp):
                r=roles.get(row[q:q+cpp])
                if r:count[r]=count.get(r,0)+1
            k+=1
        j+=1
    main=max(count,key=count.get) if count else 'bg'
    shift=SHADES.index('bg')-SHADES.index(main)
    def to(m):
        return cs[SHADES[max(0,min(len(SHADES)-1,SHADES.index(m.group(1))+shift))]]
    for j in colorlines:
        lines[j]=re.sub(r'\b(ts|bg|sel|bs)_color\b',to,lines[j])
    with open(outfile,'w',encoding='utf-8') as f:f.write('\n'.join(lines)+'\n')

def styleForWorkspace(opts,i):
    """xfdesktop image style for workspace i's BACKDROP{i}.png."""
    if i in _fullscreen:return XFCE_STYLE_STRETCHED      # already screen-sized
    return imageStyleForBackdrop(opts.workspacebackdrops[i])

def prepareBackdrop(opts,i,backdropsrc,wscol,w,h):
    """Write BACKDROP{i}.png for workspace i; returns a convert Popen to wait for, or None."""
    import QubesWallpaper
    backdropoutpng=os.path.normpath(os.path.join(Globals.backdropdir,'BACKDROP%d.png' % i))
    if backdropsrc=='Gradient':
        cs=_wscolors(opts,i)
        QubesWallpaper.dither_gradient(w,h,[cs['bg'],cs['sel'],cs['bs']]).save(backdropoutpng,'PNG')
        _fullscreen.add(i)
        return None
    if isImageFile(backdropsrc):
        img=QubesWallpaper.cover(os.path.expanduser(backdropsrc),w,h)
        if img is None:raise ValueError('cannot read image %s' % backdropsrc)
        img.save(backdropoutpng,'PNG')
        _fullscreen.add(i)
        return None
    #colorize the CDE pixmap to the workspace's motif colorset. produces xpm
    palettefile=os.path.normpath(os.path.join(Globals.palettedir,opts.currentpalettefile))
    backdropin=_sourceFile(backdropsrc)
    backdropoutxpm=os.path.normpath(os.path.join(Globals.backdropdir,'BACKDROP%d.xpm' % i))
    if not os.path.exists(backdropin):raise ValueError('no backdrop %s' % backdropin)
    colorizeSynced(backdropin,backdropoutxpm,_wscolors(opts,i))
    #'-limit thread 1': convert self-parallelizes across every core by default, so
    #6 running at once just thrash each other; pinning each to one thread lets the
    #6 concurrent jobs fill the cores properly.
    if Globals.convertversion>0:
        return run_bg(['convert', '-limit', 'thread', '1', backdropoutxpm, backdropoutpng])
    #no ImageMagick: Qt reads the XPM as well, only slower
    QtGui.QPixmap(backdropoutxpm).save(backdropoutpng,'PNG')
    return None

#IN LAPTOP XUBUNTU IT IS THIS
#/backdrop/screen0/monitor0/workspace0/last-image
#/backdrop/screen0/monitor0/workspace1/last-image
#BUT IN VIRTUALBOX INSTALL OF XUBUNTU IT WAS
#/backdrop/screen0/monitorVGA-1/workspace0/last-image
#/backdrop/screen0/monitorVGA-1/workspace1/last-image
#THERE WERE ALSO OTHER MONITOR AND SCREEN ENTRIES IN SETTINGS EDITOR
#DONT KNOW WHAT THOSE ARE FOR ONLY THE ONES WITH 'WORKSPACEN' SEEM TO
#AFFECT THE ACTUAL BACKGROUND. DUNNO.
#20221030
#didnt work in virtualbox, so modified to set the backrop file in all
#'monitor' entries for xfce4-desktop property. 
def xfconfWorkspacePaths():
    """Get all workspace paths from xfconf-query with error handling and fallbacks."""
    wspaths = []
    try:
        # Query workspace paths via argv (no shell). Was:
        #   xfconf-query --list 2>/dev/null | grep workspace | grep last-image
        def _list_ws_lastimage():
            try:
                r = subprocess.run(['xfconf-query', '-c', 'xfce4-desktop', '--list'],
                                   capture_output=True, text=True, timeout=10)
            except Exception:
                return []
            return [l for l in r.stdout.splitlines()
                    if 'workspace' in l and 'last-image' in l]

        cmdout = _list_ws_lastimage()

        if not cmdout:
            # If no workspaces found, try to create default workspace entries
            print("No XFCE workspace paths found, creating defaults...")
            _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', '/backdrop/single-workspace-mode', '-t', 'bool', '-s', 'false', '--create'])
            _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', '/backdrop/screen0/monitor0/workspace0/last-image', '-t', 'string', '-s', '', '--create'])
            cmdout = _list_ws_lastimage()
        
        # Extract workspace paths
        for line in cmdout:
            line = line.strip()
            if not line:
                continue
            match = re.search(r'(^.*workspace\d+)', line)
            if match:
                wspaths.append(match.group(1).strip())
        
        if wspaths:
            # Deduplicate while preserving order
            seen = set()
            unique = []
            for p in wspaths:
                if p not in seen:
                    seen.add(p)
                    unique.append(p)
            wspaths = unique
            print(f"Found {len(wspaths)} workspace path(s): {wspaths}")
        else:
            print("No workspace paths found after query, using default")
            wspaths = ["/backdrop/screen0/monitor0/workspace"]
            
    except Exception as e:
        print(f"Error getting XFCE workspace paths: {e}")
        wspaths = ["/backdrop/screen0/monitor0/workspace"]  # Fallback value
        
    return wspaths

def imageStyleForBackdrop(backdropsrc):
    """Return the XFCE image-style value for the given backdrop type."""
    if backdropsrc=="Gradient" or isImageFile(backdropsrc):
        return XFCE_STYLE_STRETCHED
    else:
        return XFCE_STYLE_TILED

def initXfceBackdops(opts):
    """Initialize XFCE backdrops with error handling and fallbacks."""
    print("Initializing XFCE backdrops...")
    
    try:
        # Set single-workspace-mode to false if not already set
        _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', '/backdrop/single-workspace-mode', '-t', 'bool', '-s', 'false', '--create'])
        _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', '/backdrop/single-workspace-mode', '-s', 'false'])
        
        # Set xfce backdrops to BACKDROPN.png
        for i in range(1, opts.nworkspaces + 1):
            try:
                setXfBackdrop(i,styleForWorkspace(opts,i))
            except Exception as e:
                print(f"Warning: Could not set backdrop for workspace {i}: {e}")
                continue
                
    except Exception as e:
        print(f"Error initializing XFCE backdrops: {e}")
        print("Continuing without backdrop initialization...")

def _run_cmd_logged(argv):
    """Run an argv LIST (shell=False) with a timeout and log stdout/stderr.
    Phase 2: was shell=True on a command string; now takes a token list so no
    metacharacter can reach a shell. A missing executable returns False (the
    `2>/dev/null || true` the old strings carried is now just: stderr captured,
    failures reported as False)."""
    try:
        result = subprocess.run(argv, capture_output=True, text=True,
                                timeout=10, env=os.environ.copy())
        if result.stdout.strip():
            print(f"  stdout: {result.stdout.strip()}")
        if result.stderr.strip():
            print(f"  stderr: {result.stderr.strip()}")
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        print(f"  TIMEOUT: {' '.join(argv)[:80]}")
        return False
    except Exception as e:
        print(f"  ERROR: {e}")
        return False

def _try_feh_backdrop(bgfile, image_style):
    """Fallback: set backdrop using feh if available."""
    try:
        subprocess.run(['which', 'feh'], capture_output=True, check=True)
    except Exception:
        print("Backdrop fallback: feh not found")
        return False
    if image_style == XFCE_STYLE_TILED:
        feh_mode = '--bg-tile'
    elif image_style in (XFCE_STYLE_STRETCHED, XFCE_STYLE_ZOOMED):
        feh_mode = '--bg-fill'
    elif image_style == XFCE_STYLE_SCALED:
        feh_mode = '--bg-max'
    elif image_style == XFCE_STYLE_CENTERED:
        feh_mode = '--bg-center'
    else:
        feh_mode = '--bg-tile'
    argv = ['feh', feh_mode, bgfile]
    print(f"Backdrop fallback: trying feh: {' '.join(argv)}")
    return _run_cmd_logged(argv)

def _try_xsetroot_backdrop(bgfile):
    """Fallback: set backdrop using display (ImageMagick) on the X root window."""
    print(f"Backdrop fallback: trying display -window root")
    return _run_cmd_logged(['display', '-window', 'root', bgfile])

def setAllXfBackdrops(opts):
    """Point every workspace at its BACKDROP{i}.png with the right image style, then
    reload xfdesktop once (a colour change on another workspace shows there too)."""
    import KdeSession
    if KdeSession.active():
        files={i:(os.path.join(Globals.backdropdir,'BACKDROP%d.png' % i),styleForWorkspace(opts,i)==XFCE_STYLE_TILED)
               for i in range(1,opts.nworkspaces+1)}
        return KdeSession.set_wallpapers({i:f for i,f in files.items() if os.path.exists(f[0])})
    paths=xfconfWorkspacePaths() or ["/backdrop/screen0/monitor0/workspace"]
    bases=[]
    for wp in paths:
        b=re.sub(r'workspace\d+$','',wp)
        if b not in bases:bases.append(b)
    #xfdesktop 4.18+ keys by output name (monitorDP-1, ...): also the outputs we have
    #now, in case xfconf only has the generic monitor0 entries so far
    for scr in QtWidgets.QApplication.screens():
        b='/backdrop/screen0/monitor%s/' % scr.name()
        if scr.name() and re.match(r'^[\w.-]+$',scr.name()) and b not in bases:bases.append(b)
    import hashlib
    stamp='%x' % int(time.time()*1000)
    changed=False
    for i in range(1,opts.nworkspaces+1):
        src=os.path.normpath(os.path.join(Globals.backdropdir,'BACKDROP%d.png' % i))
        if not os.path.exists(src):continue
        style=styleForWorkspace(opts,i)
        #what the picture is made of (ImageMagick stamps a date into each PNG it writes)
        if i in _made:
            digest=repr(_made[i])
        else:
            with open(src,'rb') as f:digest=hashlib.sha1(f.read()).hexdigest()
        last=_applied.get(i)
        if last and last[0]==(digest,style) and os.path.exists(last[1]):continue   #unchanged
        #a new file name each time: xfdesktop caches images by path, and a reload
        #does not always notice that the file changed
        bgfile=os.path.normpath(os.path.join(Globals.backdropdir,'BACKDROP%d.v%s.png' % (i,stamp)))
        try:
            shutil.copyfile(src,bgfile)
            for old in glob.glob(os.path.join(Globals.backdropdir,'BACKDROP%d.v*.png' % i)):
                if old!=bgfile:os.remove(old)
        except OSError as e:
            print('backdrop copy failed: %s' % e); bgfile=src
        _applied[i]=((digest,style),bgfile)
        changed=True
        for b in bases:
            ws='%sworkspace%d' % (b,i-1)
            _run_cmd_logged(['xfconf-query','-c','xfce4-desktop','-p',ws+'/last-image','-n','-t','string','-s',bgfile])
            _run_cmd_logged(['xfconf-query','-c','xfce4-desktop','-p',ws+'/image-style','-n','-t','int','-s',str(style)])
    if changed:_run_cmd_logged(['xfdesktop','--reload'])

def setXfBackdrop(workspacenr,image_style=XFCE_STYLE_TILED):
    """Set backdrop for a specific workspace with error handling and fallbacks.
    image_style: XFCE image-style value (2=tiled, 3=stretched, etc.)
    
    Tries in order:
      1. xfconf-query (proper XFCE method)
      2. xfdesktop --reload (force XFCE to pick up changes)
      3. feh (direct X11 wallpaper setter)
      4. display -window root (ImageMagick fallback)
    """
    try:
        print(f"Setting backdrop for workspace {workspacenr} (image-style={image_style})")
        
        bgfile = os.path.normpath(os.path.join(Globals.backdropdir, f"BACKDROP{workspacenr}.png"))
        
        # Ensure the backdrop file exists
        if not os.path.exists(bgfile):
            print(f"Backdrop file not found: {bgfile}")
            return
        
        print(f"Backdrop file: {bgfile}")
        
        # Adjust workspace number (0-based for XFCE)
        workspace_idx = workspacenr - 1
        
        # --- Method 1: xfconf-query ---
        xfconf_success = False
        
        # Get workspace paths with fallback
        workspacepaths = xfconfWorkspacePaths()
        if not workspacepaths:
            print("No workspace paths found, using default")
            workspacepaths = ["/backdrop/screen0/monitor0/workspace"]
        
        print(f"Workspace paths: {workspacepaths}")
        
        for workspace_path in workspacepaths:
            try:
                # Remove any existing workspace number
                base_path = re.sub(r'workspace\d+$', '', workspace_path)
                # Add the target workspace number
                ws_path = f"{base_path}workspace{workspace_idx}"
                
                # Set the backdrop image (try --create first, then without)
                print(f"xfconf-query: setting {ws_path}/last-image")
                ok = _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', f'{ws_path}/last-image', '-t', 'string', '-s', bgfile, '--create'])
                if not ok:
                    ok = _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', f'{ws_path}/last-image', '-s', bgfile])
                if ok:
                    xfconf_success = True

                # Set the image style (tiled vs stretched etc.)
                print(f"xfconf-query: setting {ws_path}/image-style = {image_style}")
                ok2 = _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', f'{ws_path}/image-style', '-t', 'int', '-s', str(image_style), '--create'])
                if not ok2:
                    _run_cmd_logged(['xfconf-query', '-c', 'xfce4-desktop', '-p', f'{ws_path}/image-style', '-s', str(image_style)])
                
            except Exception as e:
                print(f"Warning: Could not set backdrop for {workspace_path}: {e}")
                continue
        
        # --- Method 2: Force xfdesktop to reload ---
        # Even if xfconf-query succeeds, xfdesktop may not pick up changes
        # immediately (especially in proot where D-Bus signaling can be unreliable)
        print("Triggering xfdesktop reload...")
        _run_cmd_logged(['xfdesktop', '--reload'])
        # Also try sending SIGUSR1 to xfdesktop (older XFCE versions)
        _run_cmd_logged(['pkill', '-USR1', 'xfdesktop'])
        
        if xfconf_success:
            print("Backdrop set via xfconf-query")
            return
        
        # --- Method 3: feh fallback ---
        print("xfconf-query failed, trying fallback methods...")
        if _try_feh_backdrop(bgfile, image_style):
            print("Backdrop set via feh")
            return
        
        # --- Method 4: ImageMagick display fallback ---
        if _try_xsetroot_backdrop(bgfile):
            print("Backdrop set via display -window root")
            return
        
        print("WARNING: All backdrop methods failed. Background was not changed.")
                
    except Exception as e:
        print(f"Error in setXfBackdrop: {e}")
        import traceback
        traceback.print_exc()











