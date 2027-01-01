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
#Picbuttonwith a system command
import sys
from PyQt5 import QtCore, QtGui, QtWidgets
from PicButton import PicButton
from JosQPainter import JosQPainter
from ColorFun import *
from WorkspaceFuncs import Run,RunDesktopEntry
import os
import re
import Globals
import KdeSession
from xdg import DesktopEntry
import datetime
from math import sqrt
import DefaultApps
import Favorites
import WorkspaceFuncs

#: Qubes' label-coloured class icons (appvm-blue, templatevm-black, ...)
QUBES_LABEL_ICON = re.compile(r'^(appvm|dispvm|templatevm|standalonevm|servicevm|netvm|adminvm)-'
                              r'(red|orange|yellow|green|gray|grey|blue|purple|black)$')


def keepsColour(entry, iconfile):
    """True for anything whose icon carries a qube's label colour, which must stay
    recognisable (so the panel never greys it): a qube's app (.desktop with
    X-Qubes-VmName, also set on disposable launchers), an icon from the Qubes app
    menus, or one of Qubes' label-coloured class icons."""
    try:
        if (entry.get('X-Qubes-VmName') or '').strip():
            return True
        icon = (entry.getIcon() or '').strip()
    except Exception:
        icon = ''
    f = (iconfile or '').replace('\\', '/')
    if '/qubes-appmenus/' in f:
        return True
    for n in (icon, os.path.splitext(os.path.basename(f))[0]):
        if n and QUBES_LABEL_ICON.match(os.path.splitext(os.path.basename(n))[0]):
            return True
    return False

def resolve_calendar_button_desktop_entry(path):
    # a qube's entry stays as it is, even when missing: never a dom0 calendar instead
    if path and Favorites.is_qube_entry(path):
        return os.path.expanduser(path)
    resolved_path = PicButtonCommandLauncher1.resolve_desktop_entry(path) if path else path
    legacy_basenames = {
        '',
        'xfcalendar.desktop',
        'orage.desktop',
        'org.xfce.orage.desktop',
    }
    search_dirs = [
        os.path.expanduser('~/.local/share/applications'),
        '/usr/share/applications',
        '/usr/local/share/applications',
        '/var/lib/snapd/desktop/applications',
        '/var/lib/flatpak/exports/share/applications',
        os.path.expanduser('~/.local/share/flatpak/exports/share/applications'),
    ]
    preferred_basenames = [
        'cdemotif-calendar.desktop',
        'gsimplecal.desktop',
        'org.gnome.Calendar.desktop',
        'gnome-calendar.desktop',
    ]

    def has_exec(desktop_path):
        if not desktop_path or not os.path.isfile(desktop_path):
            return False
        if Favorites.is_qube_entry(desktop_path):     # a dom0 button never gets a qube's app
            return False
        try:
            return bool((DesktopEntry.DesktopEntry(desktop_path).getExec() or '').strip())
        except Exception:
            return False

    resolved_basename = os.path.basename(resolved_path).lower() if resolved_path else ''
    if has_exec(resolved_path) and resolved_basename not in legacy_basenames:
        return resolved_path

    for basename in preferred_basenames:
        for search_dir in search_dirs:
            candidate = os.path.join(search_dir, basename)
            if has_exec(candidate):
                return candidate

    if has_exec(resolved_path):
        return resolved_path

    # Final fallback: use DefaultApps to find any installed calendar
    fallback = DefaultApps.get_default_calendar()
    if fallback and not Favorites.is_qube_entry(fallback):
        print(f"Calendar: DefaultApps fallback -> {fallback}")
        return fallback

    return resolved_path or ''

def missingToolTip(path):
    """Tooltip of a button whose .desktop file is missing (kept as it is: see
    resolve_desktop_entry)."""
    return 'Application not found:\n' + Favorites.elide(path or '', 120)

class PicButtonCommand(PicButton):
    def __init__(self, filebgtag, filebgpressedtag, fileicon, command, htop, parent):
      super(PicButtonCommand, self).__init__(filebgtag, filebgpressedtag, fileicon, htop, parent)
      self.clicked.connect(self.runApp)
      self.command=command
      self.setToolTip(command)
    def runApp(self):
        Run(self.command)

class ExitButton(PicButtonCommand):
    """EXIT, with the label position known to the keyboard flag above it (KbdLayout.py)
    and adjustable (SHIFT) to stay level with the push-pin left of the pager. Drawn as
    the empty button plus the label rows of the EXIT sprite."""
    SPRITE_H = 39
    LABEL = (9, 26)      # rows of the label in the 33x39 exitbutton sprites
    LABEL_X = (4, 28)    # and its columns
    SHIFT = 0            # px (sprite scale) to lower the label; at 0 it is level with the pin
    SHIFT_X = -2         # label centre column 16 -> 14, the column's (and busy light's) centre
    def scale(self):
        return self.height()/float(self.SPRITE_H) if self.height()>0 else 1.0
    def label_top(self):
        """y of the top of the (lowered) label, in this widget."""
        return (self.LABEL[0]+self.SHIFT)*self.scale()
    def paintEvent(self, event):
        down=self.isDown() or self.isChecked()
        lab=Globals.IMG['exitbuttonpressed' if down else 'exitbutton'].img
        empty=Globals.IMG['exitbuttonemptypressed' if down else 'exitbuttonempty'].img
        painter=QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        r=self.rect()
        painter.drawPixmap(r, empty)
        k=lab.height()/float(self.SPRITE_H)
        y0,y1=self.LABEL
        x0,x1=self.LABEL_X
        src=QtCore.QRectF(x0*k, y0*k, (x1-x0)*k, (y1-y0)*k)
        f=self.scale()
        dst=QtCore.QRectF(int((x0+self.SHIFT_X)*f+0.5), int((y0+self.SHIFT)*f+0.5), (x1-x0)*f, (y1-y0)*f)
        painter.drawPixmap(dst, lab, src)
        painter.end()

class FavoriteRedirect:
    """The file manager, terminal, web browser and calendar buttons on a workspace with
    favorite qubes start the primary favorite's app (Favorites.py); without favorites the
    web browser starts in a new disposable of the default disposable template. The target is worked
    out again at the click, from the workspace shown then; refreshFavorite() only keeps
    the mark (a corner in the qube's label colour) and the tooltip up to date. The
    button's own desktop entry (desktopentrypath: layout, drag, copy) never changes."""
    favKind = None      # 'launcher', 'date' or 'clock' (set by the panel)
    favColor = None

    @property
    def favRole(self):
        """'files', 'terminal', 'browser', 'mail', 'calendar' or None, from the button's current
        entry and drawer (so it follows a new app chosen for the button)."""
        if not self.favKind:
            return None
        return Favorites.role_of(self.desktopentrypath, getattr(self.parent(), 'drawerfile', ''), self.favKind)

    def favTarget(self, ws=None):
        if not self.favRole:
            return None
        if ws is None:
            ws = Favorites.current_workspace()
        try:
            return Favorites.target(self.opts, ws, self.favRole, Favorites.like_name(self.desktopentrypath),
                                    own=self.desktopentrypath)
        except Exception as e:
            print('favorite qubes: %s button: %r' % (self.favRole, e))
            return None

    def favRedirects(self, ws):
        """True if this button must not start its own app on workspace ws: it has a role
        and the workspace has a primary favorite qube, or it is the web browser (a new
        disposable of the default disposable template without favorites), or the
        workspace cannot be read while favorites are set up at all (fail closed)."""
        return Favorites.redirects(self.opts, ws, self.favRole, own=self.desktopentrypath)

    def baseToolTip(self):
        """The tooltip the button has without a redirect (its own entry's name, as set
        at creation), read again each time: the button's app may have been changed."""
        if self.desktopentrypath and not os.path.isfile(self.desktopentrypath):
            return missingToolTip(self.desktopentrypath)
        try:
            return Favorites.shown(self.desktopentrypath, DesktopEntry.DesktopEntry(self.desktopentrypath).getName() or 'No name')
        except Exception:
            return self.toolTip()

    def showFavorite(self, ws, t):
        """Mark and tooltip from a computed target t (None: no app for the role)."""
        if t:
            path, qi = t
            try:
                name = DesktopEntry.DesktopEntry(path).getName()
            except Exception:
                name = path
            self.favColor = qi['color']
            if qi.get('default_dvm'):
                self.setToolTip('%s\n(in a new disposable of %s, the default disposable template)'
                                % (Favorites.elide(name), qi['name']))
            else:
                self.setToolTip('%s\n(primary favorite qube of this workspace: %s)' % (Favorites.elide(name), qi['name']))
        elif self.favRedirects(ws):
            self.favColor = None
            self.setToolTip('%s\n%s\nOn this workspace this button starts nothing.'
                            % (self.baseToolTip(), Favorites.no_target_reason(self.opts, ws, self.favRole,
                                                                              own=self.desktopentrypath)))
        else:
            self.favColor = None
            self.setToolTip(self.baseToolTip())
        self.update()

    def refreshFavorite(self, ws):
        self.showFavorite(ws, self.favTarget(ws))

    def runFavorite(self):
        """Start the primary favorite's app if this workspace redirects. True if the
        click is dealt with: the app started, or nothing started because the workspace
        redirects but there is no app to start (never the button's own app then)."""
        ws = Favorites.current_workspace()
        if not self.favRedirects(ws):
            return False
        t = self.favTarget(ws)
        if ((t is None or t[1].get('default_dvm'))
                and Favorites._dvm_applies(self.opts, ws, self.favRole, self.desktopentrypath)
                and Favorites.recheck_default_dvm(self.opts)):
            # default_dispvm changed since the last read: start from the new one, and bring
            # the other buttons' marks and the role drawers up to date
            t = self.favTarget(ws)
            panel = getattr(Globals, 'cdepanel', None)
            if panel is not None:
                panel.closeFavoriteDrawers()
                panel.applyFavorites(ws)
        self.showFavorite(ws, t)        # mark and tooltip from what this click does
        if t and Favorites.launch(t[0]):
            return True
        reason = (Favorites.no_target_reason(self.opts, ws, self.favRole, own=self.desktopentrypath) if not t
                  else 'The app of qube %s could not be started.' % t[1]['name'])
        print('favorite qubes: %s button: nothing started: %s' % (self.favRole, reason))
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, Favorites.ROLE_NAME.get(self.favRole, 'Favorite qube'),
                                    reason + '\nThis button starts nothing on this workspace.',
                                    QtWidgets.QMessageBox.Ok, self)
        box.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        box.setModal(False)
        box.show()
        return True

    def paintFavMark(self, painter):
        """A corner in the qube's exact label colour, outlined in the panel's light and
        dark shadow colours so every label (black, yellow, ...) shows on the button."""
        if not self.favColor:
            return
        r = self.rect()
        k = r.height() / 61.0
        inset, size = 6 * k, 16 * k
        x1, y1 = r.right() - inset, r.bottom() - inset
        tri = QtGui.QPolygonF([QtCore.QPointF(x1, y1 - size), QtCore.QPointF(x1, y1), QtCore.QPointF(x1 - size, y1)])
        painter.save()
        painter.setOpacity(1)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        pc = int(getattr(self.opts, 'panelcolor', 8))
        painter.setPen(QtGui.QPen(QtGui.QColor(Globals.colorshash.get('bs_color_%d' % pc, '#000000')), max(1.0, 1.5 * k)))
        painter.setBrush(QtGui.QColor(self.favColor))
        painter.drawPolygon(tri)
        painter.restore()


class PicButtonCommandLauncher1(FavoriteRedirect, PicButtonCommand):
    @staticmethod
    def resolve_desktop_entry(path):
        """Resolve a .desktop file path, searching snap/flatpak dirs if not found.
        Never across the dom0/qube boundary: a missing qube entry stays as it is (no
        dom0 app, no other qube's app instead), and a missing dom0 entry is only ever
        replaced by a dom0 entry. Unresolved, the path stays (and is saved) as it was."""
        path = os.path.expanduser(path) if path else path
        if not path or os.path.isfile(path):
            return path
        if Favorites.is_qube_entry(path):
            return path
        basename = os.path.basename(path)
        appname = re.sub(r'\.desktop$', '', basename).lower()
        search_dirs = [
            '/usr/share/applications',
            os.path.expanduser('~/.local/share/applications'),
            '/var/lib/snapd/desktop/applications',
            '/var/lib/flatpak/exports/share/applications',
            os.path.expanduser('~/.local/share/flatpak/exports/share/applications'),
            '/usr/local/share/applications',
        ]
        for d in search_dirs:
            if not os.path.isdir(d):
                continue
            #exact basename match
            candidate = os.path.join(d, basename)
            if os.path.isfile(candidate) and not Favorites.is_qube_entry(candidate):
                return candidate
            #fuzzy match for snap (firefox_firefox.desktop) and flatpak (org.mozilla.firefox.desktop)
            try:
                for f in os.listdir(d):
                    if not f.endswith('.desktop') or f.startswith(Favorites.QUBE_PREFIXES):
                        continue
                    fname = re.sub(r'\.desktop$', '', f).lower()
                    #snap: take part after last underscore
                    if '_' in fname:
                        fname_short = fname.split('_')[-1]
                    else:
                        fname_short = fname
                    #flatpak: take part after last dot
                    if '.' in fname_short:
                        fname_short = fname_short.split('.')[-1]
                    if fname_short == appname:
                        resolved = os.path.join(d, f)
                        if Favorites.is_qube_entry(resolved):
                            continue
                        return resolved
            except OSError:
                continue
        # DefaultApps fallback: infer category from the .desktop name
        fallback = DefaultApps.resolve_or_fallback(path)
        if (fallback and fallback != path and os.path.isfile(fallback)
                and not Favorites.is_qube_entry(fallback)):
            print(f"resolve_desktop_entry: DefaultApps fallback '{path}' -> '{fallback}'")
            return fallback
        return path

    def __init__(self, filebgtag, filebgpressedtag, desktopentrypath, htop, parent):
        desktopentrypath = self.resolve_desktop_entry(desktopentrypath)
        self.desktopentrypath = desktopentrypath
        self.default_icon = Globals.emptyxpm
        
        try:
            # Load desktop entry with error handling
            d = DesktopEntry.DesktopEntry(desktopentrypath)
            
            # Get icon name with fallback
            iconnamenoext = d.getIcon() or ''
            
            # Find icon with multiple fallbacks (Qubes tools/qube classes: our CDE icons)
            import QubesIcons
            fileicon = (QubesIcons.override(iconnamenoext, desktopentrypath)
                        or findIconFromName1(iconnamenoext, self.default_icon))
            
            # Get command with fallback
            command = d.getExec() or ''
            
            # Initialize parent class with safe values
            super(PicButtonCommandLauncher1, self).__init__(
                filebgtag or 'launcher',
                filebgpressedtag or 'launcherpressed',
                fileicon or self.default_icon,
                command,
                htop,
                parent
            )
            
            # Set tooltip with fallback (a missing file reads as an empty entry)
            if desktopentrypath and not os.path.isfile(desktopentrypath):
                self.setToolTip(missingToolTip(desktopentrypath))
            else:
                self.setToolTip(Favorites.shown(desktopentrypath, d.getName() or 'No name'))
            
            # Load icon with error handling
            self.imgicon = QtGui.QPixmap()
            if fileicon and os.path.isfile(fileicon):
                if not self.imgicon.load(fileicon):
                    print(f"Failed to load icon: {fileicon}")
                    self.imgicon.load(self.default_icon)
            
            # Apply grey filter if needed (never to a qube's icon: its colour is the
            # qube's label, which must stay recognisable)
            try:
                if (hasattr(Globals, 'greyicons') and Globals.greyicons and 
                    not re.search(r'cdemotif-', fileicon or '') and
                    not keepsColour(d, fileicon)):
                    self.imgicon = convertPixmap(self.imgicon, 1.1, 1, 0, 1.1)
            except Exception as e:
                print(f"Error applying grey filter: {e}")
                
        except Exception as e:
            print(f"Error initializing launcher for {desktopentrypath}: {e}")
            # Initialize with safe defaults if desktop entry fails
            super(PicButtonCommandLauncher1, self).__init__(
                'launcher',
                'launcherpressed',
                self.default_icon,
                '',
                htop,
                parent
            )
            self.imgicon = QtGui.QPixmap(self.default_icon)
            self.setToolTip(missingToolTip(desktopentrypath) if desktopentrypath and not os.path.isfile(desktopentrypath)
                            else 'Error loading application')
        
        # Common setup
        self.setAcceptDrops(True)
        self.mousePressPos = None
        self.dragThreshold = 30

    
    def wheelEvent(self,event):
        if re.match('.*pavucontrol.*',self.desktopentrypath):
            if event.angleDelta().y()<=0:dv="-5"
            else:dv="+5"
            run_capture(['pactl', '--', 'set-sink-volume', '0', dv + '%'])
            run_capture(['pactl', '--', 'set-sink-volume', '1', dv + '%'])
        else:
            Globals.cdepanel.wheelEvent(event)



    #override for grey icons
    def paintEvent(self, event):
        #draw background or (pressed-background when button is pressed)
        #images are retrieved from global resource
        #draw icon on top
        if self.isDown() and (not self.displayAlwaysUp): 
            pixbgcur=Globals.IMG[self.filebgpressedtag].img
        else: pixbgcur=Globals.IMG[self.filebgtag].img
        painter = JosQPainter(self)
        #painter.setRenderHint(QPainter.Antialiasing)
        #draw the icon
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.drawPixmap(event.rect(), pixbgcur)
        #if move arrow left right is shown, display icon dimly, otherwise normal
        if self.displayArrows: painter.setOpacity(0.2)
        else: painter.setOpacity(self.opts.paneliconopacity)
        painter.drawPixmapCenter(event.rect(), Globals.paneliconsize/61.0, self.imgicon)
        self.paintFavMark(painter)
        #when moving the button, draw leftright arrow on top
        if self.displayArrows:
            painter.setOpacity(1)
            painter.drawPixmapCenter(event.rect(), 1, self.arrowspng)
    #todo in need of cleaning see WorkspaceFuncs.Run() needs to be reconfigured to only use desktopentry
    def runApp(self):
        if self.runFavorite():
            return
        RunDesktopEntry(self.desktopentrypath)
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls(): 
            event.acceptProposedAction()
        else:
            super(PicButtonCommandLauncher1, self).dragEnterEvent(event)
    def dropEvent(self, event):
        if not event.mimeData().hasUrls():
            super(PicButtonCommandLauncher1, self).dropEvent(event)
            return
        try:
            for url in event.mimeData().urls():
                filename = str(url.toLocalFile() or url.path())
                if not os.path.isfile(filename):
                    print(f"Dropped file not found: {filename}")
                    continue
                self.setDesktopEntry(filename)
            event.acceptProposedAction()
        except Exception as e:
            print(f"Error in dropEvent: {e}")
            event.ignore()

    def setDesktopEntry(self, filename):
        """Make this button launch the app of .desktop file `filename` (a drop, or the
        panel's Choose Application) and save the panel layout."""
        self.desktopentrypath = filename
        try:
            # Load desktop entry
            x = DesktopEntry.DesktopEntry(filename)

            # Get icon with fallback
            icon = x.getIcon() or ''
            import QubesIcons
            iconfile = (QubesIcons.override(icon, filename)
                        or findIconFromName1(icon, self.default_icon))

            # Get command with fallback
            cmd = x.getExec() or ''

            # Load icon with error handling
            if os.path.isfile(iconfile):
                self.imgicon = QtGui.QPixmap(iconfile)
                if self.imgicon.isNull():
                    self.imgicon = QtGui.QPixmap(self.default_icon)
            else:
                self.imgicon = QtGui.QPixmap(self.default_icon)

            # Apply grey filter if needed
            try:
                if (hasattr(Globals, 'greyicons') and Globals.greyicons and
                    not re.search(r'cdemotif-', iconfile or '') and
                    not keepsColour(x, iconfile)):
                    self.imgicon = convertPixmap(self.imgicon, 1.1, 1, 0, 1.1)
            except Exception as e:
                print(f"Error applying grey filter: {e}")

            # Update properties
            self.command = cmd
            self.fileicon = iconfile

            # Update tooltip
            self.setToolTip(Favorites.shown(filename, (x.getName() or 'No name').strip()))

        except Exception as e:
            print(f"Error processing desktop file {filename}: {e}")
            # Set default values on error
            self.imgicon = QtGui.QPixmap(self.default_icon)
            self.command = ''
            self.fileicon = self.default_icon
            self.setToolTip('Error loading application')
        self.update()
        # Save layout
        try:
            self.parent().parent().parent().saveLayout()
        except Exception as e:
            print(f"Error saving layout: {e}")

    def mouseReleaseEvent(self, event):
        super(PicButtonCommandLauncher1, self).mouseReleaseEvent(event)
    def mousePressEvent(self,e):
        self.displayAlwaysUp=False
        #used for measuring if dragThreshold has been pastthinglargerthanned why cant we speak dutch
        self.mousePressPos=e.pos()
        super(PicButtonCommandLauncher1, self).mousePressEvent(e)
    #distance between two QPos
    def distance(self,p1,p2):
        x=p2.x()-p1.x()
        y=p2.y()-p1.y()
        return sqrt(x*x+y*y)
    def mouseMoveEvent(self, e):
        #if the main window is moving around a combobutton for placement, we dont want the drag event
        #for dragging around the app inside the buttont to be initiated. So exit function, if not here:
        if self.parent().parent().parent().moveComboButtonInProgress:
            super(PicButtonCommandLauncher1, self).mouseMoveEvent(e)
            return
        #dragevent starts to quickly! introduce threshold
        if self.distance(e.pos(),self.mousePressPos)<self.dragThreshold:return
        #mousemoveevent on a button lets the button stay in the 'pressed down' state,
        #even after the mousemoveevent. So it is stuck there, and it refuses to come up again. Even when
        #manually calling butt.mouseReleaseEvent(e) on it after the move. So this is hack: Let the but
        #display the 'up' image, even when it is pressed down. And then the next time it is pressed
         #in 'mousepressevent', set but.displayAlwaysUp=False again. (is flag inside paintevent of the but)
        #dont know how else to get this to work
        self.displayAlwaysUp=True
        self.update()
        if e.buttons() == QtCore.Qt.RightButton:
            return
        #convert freedesktop entry to url for mimedata
        url=QtCore.QUrl.fromLocalFile(self.desktopentrypath)
        urls=[url]
        mimeData = QtCore.QMimeData()
        mimeData.setUrls(urls) 
        #grab image from widget and set translucent for display during drag
        pixmap = self.grab()
        painter = QtGui.QPainter(pixmap)
        painter.setCompositionMode(painter.CompositionMode_DestinationIn)
        painter.fillRect(pixmap.rect(), QtGui.QColor(0, 0, 0, 180))
        painter.end()
        drag = QtGui.QDrag(self)
        drag.setMimeData(mimeData)
        drag.setPixmap(pixmap)
        # shift the Pixmap so that it coincides with the cursor position
        drag.setHotSpot(e.pos())
        # start the drag operation
        # exec_ will return the accepted action from dropEvent (?)
        if drag.exec_(QtCore.Qt.CopyAction | QtCore.Qt.MoveAction) == QtCore.Qt.MoveAction:
            #super(PicButtonCommandLauncher1, self).mouseReleaseEvent(e)
            self.update()
        else:
            self.update()
            #super(PicButtonCommandLauncher1, self).mouseReleaseEvent(e)

#clock.py what s with the timeoffset oid???? todo
class PicButtonClock(PicButtonCommandLauncher1):
    def __init__(self, filebgtag, filebgpressedtag, desktopentrypath  , htop, parent):
        desktopentrypath = resolve_calendar_button_desktop_entry(desktopentrypath)
        super(PicButtonClock, self).__init__(filebgtag, filebgpressedtag, desktopentrypath  , htop, parent)
        self.imgclock=Globals.IMG['iconclock'].img
        #self.timeZoneOffset = 0
        self.hourColor = QtGui.QColor(Globals.colorshash['ts_color_3'])
        self.minuteColor= QtGui.QColor(Globals.colorshash['ts_color_3'])
        self.secondColor= QtGui.QColor(Globals.colorshash['ts_color_3'])
        self.hourHand = QtGui.QPolygon([
            QtCore.QPoint(7, 8),
            QtCore.QPoint(-7, 8),
            QtCore.QPoint(0, -40) ])
        self.minuteHand = QtGui.QPolygon([
            QtCore.QPoint(7, 8),
            QtCore.QPoint(-7, 8),
            QtCore.QPoint(0, -60) ])
        self.secondHand = QtGui.QPolygon([
            QtCore.QPoint(3, 19),#foot left side
            QtCore.QPoint(-3, 19),#foot right side
            QtCore.QPoint(0, -60)
            ]) #the top point
        #length,diameter
        rdot,ddot=44,7
        self.secondDot = QtGui.QPolygon([
            QtCore.QPoint(0, -(rdot+ddot)),
            QtCore.QPoint(ddot, -rdot),
            QtCore.QPoint(0, -(rdot-ddot)),
            QtCore.QPoint(-ddot,-rdot) ])
        timer = QtCore.QTimer(self)
        timer.timeout.connect(self.update)
        #'sweeping' hand ;)
        # each tick is a new picture for KWin to put on the screen, so on KDE only one a second
        self.ntickspersec=1 if KdeSession.active() else 3
        self.mspertick=int(1000/float(self.ntickspersec))
        print(self.mspertick)
        timer.start(self.mspertick)
        self.prevtime=None
        self.ms=0
    def runApp(self):
        if self.runFavorite():
            return
        self.desktopentrypath = resolve_calendar_button_desktop_entry(self.desktopentrypath)
        RunDesktopEntry(self.desktopentrypath)
    def mouseMoveEvent(self, e):
        pass
        #no dragging the clock
    def paintEvent(self, event):
        #draw background or (pressed-background when button is pressed)
        #images are retrieved from global resource
        #draw icon on top
        if self.isDown() and (not self.displayAlwaysUp): 
            pixbgcur=Globals.IMG[self.filebgpressedtag].img
        else: pixbgcur=Globals.IMG[self.filebgtag].img
        painter = JosQPainter(self)
        painter.drawPixmap(event.rect(), pixbgcur)
        if self.displayArrows: painter.setOpacity(0.2)
        else: painter.setOpacity(1)
        #hier
        #size of iconclock is 43x43 so use this VVVVVVVVVVVVVVVVVVV  frac so that no scaling when panel is original size
        painter.drawPixmapCenter(event.rect(),self.imgclock.height()/61.0,Globals.IMG['iconclock'].img)
        self.paintFavMark(painter)
        #for moving the button
        if self.displayArrows:
            painter.setOpacity(1)
            painter.drawPixmapCenter(event.rect(),1, self.arrowspng)
        time = QtCore.QTime.currentTime() #hmm this is accurate to 1 sec not sub second hmmmmmmmm
        second=time.second()
        if second==self.prevtime:
            self.ms+=self.mspertick
        else:
            self.ms=0
        self.prevtime=second
        subsecond=second+self.ms/1000.0
        #time = time.addSecs(self.timeZoneOffset * 3600)#??
        #painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        side = min(self.width(), self.height())
        painter.scale(side / 200.0, side / 200.0)
        allcolor= QtGui.QColor(Globals.colorshash['ts_color_3'])
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QBrush(allcolor))
        #hourhand
        painter.save()
        painter.rotate(30.0 * ((time.hour() + time.minute() / 60.0)))
        painter.drawConvexPolygon(self.hourHand)
        painter.restore()
        #minutehand
        painter.save()
        painter.rotate(6.0 * (time.minute() + time.second() / 60.0))
        painter.drawConvexPolygon(self.minuteHand)
        painter.restore()
        #secondshand
        painter.save()
        #only second hand gets antialias, otherwise too much moving pix
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.rotate(subsecond*360/60.0)  # Python 3 division check: use // for integer division if needed
        painter.drawConvexPolygon(self.secondHand)
        painter.drawConvexPolygon(self.secondDot)
        painter.restore()
        painter.end()

class PicButtonDate(PicButtonCommandLauncher1):
    def __init__(self, filebgtag, filebgpressedtag, desktopentrypath  , htop, parent):
        desktopentrypath = resolve_calendar_button_desktop_entry(desktopentrypath)
        super(PicButtonDate, self).__init__(filebgtag, filebgpressedtag, desktopentrypath  , htop, parent)
        self.imgclock=Globals.IMG['icondate'].img
        #self.timeZoneOffset = 0
    def runApp(self):
        if self.runFavorite():
            return
        self.desktopentrypath = resolve_calendar_button_desktop_entry(self.desktopentrypath)
        RunDesktopEntry(self.desktopentrypath)
    def mouseMoveEvent(self, e):
        pass
        #no dragging the date
    def paintEvent(self, event):
        mydate = datetime.datetime.now()
        month=mydate.strftime("%b").title()
        day=mydate.day #day without zeros padded like in strftime
        datestr=month+"\n"+str(day)
        #draw background or (pressed-background when button is pressed)
        #images are retrieved from global resource
        if self.isDown() and (not self.displayAlwaysUp): 
            pixbgcur=Globals.IMG[self.filebgpressedtag].img
        else: pixbgcur=Globals.IMG[self.filebgtag].img

        datepixmap=Globals.IMG['icondate'].img.copy()
        #draw the text on the pixmap, not on the eventrect itself, so that when 
        #panel scales, text also scales. (setting larger font instead of scaling looks funny)
        pixmappainter=JosQPainter(datepixmap)
        font=QtGui.QFont(Globals.font) #werkt wel
        font.setStyleName(Globals.fontStyle) #doet niks. andere keer uitzoeken
        font.setPixelSize (12)
        pixmappainter.setFont(font)
        pixmappainter.setPen(QtGui.QColor('#111111'))
        pixmappainter.drawText(datepixmap.rect(), QtCore.Qt.AlignCenter, datestr);
        pixmappainter.end()
        #the eventrect itself (scales in size along with panel)
        painter = JosQPainter(self)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform);
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.drawPixmap(event.rect(), pixbgcur)
        #when moving around the button
        if self.displayArrows: painter.setOpacity(0.2)
        else: painter.setOpacity(1)
        #scaling such that original icon is displayed without scaling when panle eight =85
        painter.drawPixmapCenter(event.rect(),self.imgclock.height()/61.0,datepixmap)
        self.paintFavMark(painter)
        #for moving the button l/r
        if self.displayArrows:
            painter.setOpacity(1)
            painter.drawPixmapCenter(event.rect(),1, self.arrowspng)
        time = QtCore.QTime.currentTime() #hmm this is accurate to 1 sec not sub second hmmmmmmmm

        painter.end()

def main():
    print('MAIN ')
    app = QtWidgets.QApplication(sys.argv)
    window = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(window)
    layout.setSpacing(0)
    layout.setContentsMargins(0, 0, 0, 0)

    button = PicButtonCommand("launcherbg.xpm","launcherbgpressed.xpm","terminal.xpm",'echo pressed',Globals1.TESTOPTS,window)
    layout.addWidget(button)

    window.show()
    window.resize(200,200)
    sys.exit(app.exec_())

if __name__ == '__main__':
   main()




