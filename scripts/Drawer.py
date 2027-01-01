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
import sys
from PyQt5 import QtCore, QtGui, QtWidgets
import Globals
from functools import partial
import WorkspaceFuncs
import process_launch
import os
from xdg import DesktopEntry
from ColorFun import *
from JosQPainter import draw_crisp
import re
from math import sqrt
import tempfile
import shutil

#: the "Install Icon" drop slot (CDE's subpanel control: opens the app finder and keeps the
#: drawer open, to drag apps in). A drawer has one only when its drawer file lists it,
#: added and removed from the right-click menus; a drawer with no entries shows it as a
#: placeholder (not saved), so it stays a visible drop target.
INSTALL_ICON=os.path.expanduser('~/.local/share/applications/cdemotif-install-icon.desktop')
_boxes = []    # message boxes of drawer entries kept open while no panel owns them

def isInstallIcon(path):
    return os.path.basename(path or '')=='cdemotif-install-icon.desktop'

class Drawer(QtWidgets.QWidget):
    instancelist = []
    #def __init__(self, drawerfile,  opts, parent=None):
    #need reference to mainwindow/cdepanel.. maybe do different later
    def __init__(self, drawerfile,  opts, mainwindow=None, parent=None, favRole=None, favLike=None, favOwn=None): #hm yes yes
        super(Drawer, self).__init__(parent)
        self.opts=opts
        self.drawerfile=drawerfile
        self.favRole=favRole        # file manager / terminal / browser / calendar drawer
        self.favLike=favLike
        self.favOwn=favOwn          # the button's own entry (a pinned qube app keeps it)
        #set in cdepanel, change later
        if mainwindow:self.mainwindow=mainwindow
        #set drawer sticky  on all desktops #entry only appears in window list after some time so use timer :
        self.timer1=QtCore.QTimer()
        self.timer1.setSingleShot(True)
        #this window is listed in x11 window list same, executablemain ------------v
        self.timer1.timeout.connect(partial(WorkspaceFuncs.setWindowSticky,Globals.EXECUTABLE))
        self.timer1.start(500)
        self.setWindowFlags(QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.activateWindow() #raise?
        self.setAcceptDrops(True)
        #add this window to the instancelist. For looping over all drawer instances for use esc=close all drawers
        #TODO: IF DRAWERFILE IS ALREADY USED, COPY IT TO A NEW ONE
        #AND OPEN DRAWER FOR THAT ONE. TO PREVENT DUPLICATE DRAWERS
        Drawer.instancelist.append(self)
        #READ DRAWER ENTRIES FROM DRAWER FILE AND PUT WIDGETS IN DRAWER
        d=DrawerEntryHBorderSpacer(9,'top',self)
        self.addFavoriteEntries()
        self.addEntriesFromDrawerFile()
        self.placeholder()
        d=DrawerEntryHBorderSpacer(9,'bottom',self)
        self.positionEntriesAndResizeDrawer()
        self.updateStyleSheets()
    def addFavoriteEntries(self):
        """The app of each favorite qube of the workspace shown (Favorites.py), primary
        first and starred, above the drawer's own entries. Never saved: they follow the
        workspace and its favorites (right-click a workspace button)."""
        self.favPaths=set()
        if not self.favRole:
            return
        try:
            import Favorites
            entries=Favorites.drawer_entries(self.opts, Favorites.current_workspace(), self.favRole, self.favLike,
                                             self.favOwn)
        except Exception as e:
            print('favorite qubes: drawer: %r' % (e,))
            return
        for path, qi, primary in entries:
            before=set(map(id,self.findChildren(DrawerEntry1)))
            try:
                ex=DrawerEntry1(path,self.opts,self,primary=primary)
            except Exception as e:
                print('favorite qubes: drawer entry %s: %r' % (path, e))
                for c in self.findChildren(DrawerEntry1):     # no half-built entry left to be saved
                    if id(c) not in before:
                        c.setParent(None)
                continue
            ex.noSave=True
            ex.favorite=True
            ex.defaultDvm=bool(qi.get('default_dvm'))
            if qi.get('default_dvm'):
                ex.setToolTip('In a new disposable of '+qi['name']+', the default disposable template'
                              +'\n(this workspace has no favorite qubes)')
            else:
                ex.setToolTip(('Primary favorite qube' if primary else 'Favorite qube')
                              +' of this workspace: '+qi['name']+'\n(set in the workspace button\'s right-click menu)')
            self.favPaths.add(path)
    #add drawerentries from drawer file to the drawer. Each line contains a freedesktop desktopentry path
    def addEntriesFromDrawerFile(self):
        with open(self.drawerfile, 'r', encoding='utf-8') as f:lines=f.read().splitlines() 
        #lines whose .desktop file is missing right now (app removed for a while, a qube's
        #menu being regenerated) are kept in the file, so the entry comes back with it
        self.missingLines=[]
        for l in lines:
            l=l.strip() #strip newlines and whitespaces (space/tab)
            if l: # (if '') => skip emtpy lines
                if os.path.isfile(l): #the desktopentrypath exists
                    ex=self.newEntry(l)
                    # the same app as a favorite entry above: kept (and saved) but not shown twice
                    if ex is not None and ex.desktopentrypath in getattr(self,'favPaths',()):
                        ex.dupHidden=True
                        ex.hide()
                else:
                    print('ERROR in drawer file '+self.drawerfile+', '+l+' not found (kept)')
                    if l not in self.missingLines: self.missingLines.append(l)
                    continue
    def placeholder(self):
        """An empty drawer shows the Install Icon (not saved), so it can be seen,
        dropped on and right-clicked; it goes as soon as the drawer has entries."""
        real=[e for e in self.findChildren(DrawerEntry1) if not e.noSave or e.favorite]
        ph=[e for e in self.findChildren(DrawerEntry1) if e.noSave and not e.favorite]
        if real:
            for e in ph: e.setParent(None)
        elif not ph and os.path.isfile(INSTALL_ICON):
            ex=self.newEntry(INSTALL_ICON)
            if ex:
                ex.noSave=True
                ex.show()
    def newEntry(self, path):
        """A DrawerEntry1 for path, or None (logged) if it isn't a readable .desktop
        file -- without leaving a half-built entry behind to be saved."""
        before=set(map(id,self.findChildren(DrawerEntry1)))
        try:
            if not path.endswith('.desktop'):
                raise ValueError('not a .desktop file')
            return DrawerEntry1(path,self.opts,self)
        except Exception as e:
            print('drawer '+self.drawerfile+': skipping '+path+': '+str(e))
            for c in self.findChildren(DrawerEntry1):
                if id(c) not in before:
                    c.setParent(None)
            return None
    def hasInstallIcon(self):
        return any(e.isInstallIcon and not e.noSave for e in self.findChildren(DrawerEntry1))
    def setInstallIcon(self, on):
        """Add or remove this drawer's Install Icon slot (saved in the drawer file)."""
        if on:
            if os.path.isfile(INSTALL_ICON) and not self.hasInstallIcon():
                self.addEntries([INSTALL_ICON])
        else:
            for e in self.findChildren(DrawerEntry1):
                if e.isInstallIcon and not e.noSave:
                    e.setParent(None)
            self.missingLines=[l for l in getattr(self,'missingLines',[]) if not isInstallIcon(l)]
            self.changed()
    def changed(self):
        """Entries were added or removed: placeholder, layout, save, position."""
        self.placeholder()
        self.positionEntriesAndResizeDrawer()
        self.saveDrawerFile()
        if hasattr(self,'mainwindow'):
            self.mainwindow.positionDrawers()
    def saveDrawerFile(self):
        print('SAVING DRAWER FILE '+self.drawerfile)
        with open(self.drawerfile, 'w', encoding='utf-8') as f:
            for e in self.findChildren(DrawerEntry1):
                if not e.noSave:
                    f.write(e.desktopentrypath+'\n')
            for l in getattr(self,'missingLines',[]):
                f.write(l+'\n')
    @classmethod 
    def updateStyleSheets(cls):
        for i in Drawer.instancelist:
            i.updateStyleSheet()
    def updateStyleSheet(self):
        background=Globals.colorshash['bg_color_2']
        border=Globals.colorshash['sel_color_2']
        foreground=Globals.colorshash['fg_color_2']
        ########the double {{ is 'escaping' for literal {
        ########these stylesheets... it would surprise me if this looks the same on all systems
        self.setStyleSheet("""
            QToolTip {{ background-color:{background}; color:{foreground}; border:{border} 2px}}
        """.format(**locals()))
            #Drawer {{ background-color:{background}; border:5px {background}}}
            #DrawerEntry1         {{ background-color:{background}; border:5px {border}}}
            #DrawerEntry1:pressed {{ background-color:{backgroundpressed}; border:1px solid {borderpressed}; margin:6px;}}
    def positionEntriesAndResizeDrawer(self):
    #todo here call resize drawer #or inresizeevent of drawer
        #get width of widest child:
        largestWidth=0
        for w in [w for w in self.findChildren(DrawerEntryBase) if not getattr(w,'dupHidden',False)]:
        #for w in self.children(): #again, someoneis adding more children to my box
                #need to init all children again here to be able to determine the width of the largest
                #drawerentry.  Alternative: store the largest unscaled width at init and then later just resize to scale or whatever
            w.setGeom(False) 
            w=w.width()
            if w>largestWidth:
                largestWidth=w
        #y position to stack on top of each other and set each child width to width of largest child in drawer
        # order: top border, entries, the Install Icon slot, bottom border --
        # so entries added later (drop, paste) still go above "Install Icon"
        def rank(w):
            where=getattr(w,'where',None)
            if where=='top': return 0
            if where=='bottom': return 3
            return 2 if getattr(w,'isInstallIcon',False) else 1
        Y=0
        for w in sorted([w for w in self.findChildren(DrawerEntryBase) if not getattr(w,'dupHidden',False)],key=rank):
            h=w.height()
            w.move(0,Y)
            Y+=h
            #reconfigure the drawerentries and included stuff to have desired width
            w.setGeom(largestWidth)
        #resize enclosing Drawer to fit children drawer entries
        self.setFixedHeight(Y)
        #for some reason the drawer was 1 pixel too wide
        #-------------------------------V
        self.setFixedWidth(largestWidth-1)
    def resizeEvent(self, e):
        print('resize...')
        #self.positionEntriesAndResizeDrawer()
    #is called 2 times for some reason maybe qpushbut and parent or somehting?
    #so test if it is still there before deleting:
    def deleteEntry(self,entry):
        #hmm closeis the same, make invisible so entry realy still there
        #hmm this is too much 'Later' because the self.height is still  old height from 
        #before deleting then. And we rely on positioning on the self.height. So :
        #entry.deleteLater() #          v-------------------------------------/
        entry.setParent(None) #delete NOW instead
        self.changed()   # saved now: a drawer closed by launching an app doesn't save
    def clipboardEntries(self):
        """.desktop files on the clipboard (Copy in a drawer or in a Qubes menu)."""
        md = QtWidgets.QApplication.clipboard().mimeData()
        paths = [u.toLocalFile() for u in md.urls()] if md is not None and md.hasUrls() else []
        if not paths and md is not None and md.hasText():
            paths = md.text().split('\n')
        return [p.strip() for p in paths if p.strip().endswith('.desktop') and os.path.isfile(p.strip())]
    def addEntries(self, paths):
        existing = [e.desktopentrypath for e in self.findChildren(DrawerEntry1) if not e.noSave]
        added = False
        for path in paths:
            if path in existing or not os.path.isfile(path): continue
            ex = self.newEntry(path)
            if ex is None: continue
            ex.show()
            existing.append(ex.desktopentrypath)
            added = True
        if added:
            self.changed()
        return added
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls(): 
            event.acceptProposedAction()
        else:
            #also call original handler for... whatever . what ever it wants to do by itself
            super(Drawer, self).dragEnterEvent(event)
    # ability to drag over / in put drawer desktopentries in freedesktop style
    #see /usr/share/applications and drag icons here
    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            # the whole drawer is the drop target (with or without an Install Icon slot);
            # addEntries skips duplicates, saves, and lets the main window re-place it
            self.addEntries([str(u.toLocalFile() or u.path()) for u in event.mimeData().urls()])
            event.acceptProposedAction()
        else:
            super(Drawer,self).dropEvent(event)

    def contextMenuEvent(self, event):
        """Right-click on the drawer itself (its top/bottom border)."""
        self.contextMenu(self.mapToGlobal(event.pos()))
    def addContextItems(self, menu):
        """Install Icon add/remove (shared by the drawer's and its entries' menus)."""
        if self.hasInstallIcon():
            return menu.addAction("Remove Install Icon")
        a = menu.addAction("Add Install Icon")
        a.setEnabled(os.path.isfile(INSTALL_ICON))
        return a
    def addAppMenu(self, menu):
        """An 'Add Application' submenu, filled when first opened: the panel's chooser
        (CDE Apps, Apps, Templates, Service qubes, System tools, as Choose Application).
        Returns the list keeping its submenus; a picked action has a 'desktop' property."""
        chooser = []
        sub = menu.addMenu("Add Application")
        def fill():
            if not chooser:
                import QubesMenu
                chooser.extend(QubesMenu.chooser_menus(sub))
        sub.aboutToShow.connect(fill)
        return chooser
    def addPicked(self, chooser, action):
        """Add the entry picked in addAppMenu's submenu, if one was. True if so."""
        picked = action.property('desktop') if (chooser and action is not None) else None
        if picked:
            self.addEntries([picked])
            return True
        return False
    def contextMenu(self, pos):
        menu = QtWidgets.QMenu(self)
        chooser = self.addAppMenu(menu)
        paste = menu.addAction("Paste")
        paste.setEnabled(bool(self.clipboardEntries()))
        menu.addSeparator()
        slot = self.addContextItems(menu)
        menu.addSeparator()
        close = menu.addAction("Close Drawer")
        closeall = menu.addAction("Close All Drawers")
        action = menu.exec_(pos)
        menu.deleteLater()      # with it the Add Application tree (a menu per qube)
        if self.addPicked(chooser, action):
            pass
        elif action == paste:
            self.addEntries(self.clipboardEntries())
        elif action == slot:
            self.setInstallIcon(not self.hasInstallIcon())
        elif action == close:
            self.mainwindow.closeDrawer(self)
        elif action == closeall:
            self.mainwindow.closeAllDrawers()

    def keyPressEvent(self, event):
        #test this for a while: same keybindings, mainwindow
        self.mainwindow.keyPressEvent(event)
        return

    #hierx niet meer nodig
        #if type(event) == QtCore.QKeyEvent:
        if type(event) == QtGui.QKeyEvent:  # QKeyEvent stays in QtGui
            modifiers = QtWidgets.QApplication.keyboardModifiers()
            if event.key()==61:#=
                self.mainwindow.growWindow()
            if event.key()==45:#-
                self.mainwindow.shrinkWindow()
            if event.key() == QtCore.Qt.Key_Escape:
                self.closeDrawer()
            if modifiers == QtCore.Qt.ControlModifier:
                if event.key()==67:#ctrl-c
                    process_launch.exitProgram()
            event.accept()
        else:
            event.ignore()


    #hmm should the function be here instead of calll to mainwindow? todo
    def closeDrawer(self):
        self.mainwindow.closeDrawer(self)
        #hierx


#todo dit in ext bestand
#margin toegevoegd
class JosQPainter1 (QtGui.QPainter):
   def __init__(self, parent=None):
      super(JosQPainter1, self).__init__(parent)
   def drawPixmapCenter(self, rect, marginfac, pixmap):
        w=rect.width()
        h=rect.height()
        wp=pixmap.size().width()
        hp=pixmap.size().height()
        if hp==0:
            print('PIXMAP HEIGHT 0')
            return
        hpn=h*marginfac #new h for the pixmap, frac portion of rect height
        wpn=float(wp)/hp*hpn #new w for pixmap perserve aspect
        dxn=(w-wpn)/2.0 #offsets for centering
        dyn=(h-hpn)/2.0
        draw_crisp(self, dxn, dyn, wpn, hpn, pixmap)
   def drawPixmapLeft(self, rect, marginfac, xoffsetfrac, pixmap):
        w=rect.width()
        h=rect.height()
        wp=pixmap.size().width()
        hp=pixmap.size().height()
        if hp==0:
            print('PIXMAP HEIGHT 0')
            return
        hpn=h*marginfac #new h for the pixmap, frac portion of rect height
        wpn=float(wp)/hp*hpn #new w for pixmap perserve aspect
        dxn=float(h)*xoffsetfrac#widths differ so left marginfrac must be frac of height for straight margin
        dyn=(h-hpn)/2.0
        draw_crisp(self, dxn, dyn, wpn, hpn, pixmap)

#icon label for inside button, adapts to state of button:
#will look 'pressed' if the button if pressed
#to put icon and textlabel inside button and have both look up or pressed at the same time
class ButtonLabel(QtWidgets.QLabel):
    def __init__(self,iconfile,marginfac,align,pmup,pmdown,parent=None):
        super(ButtonLabel,self).__init__(parent)
        self.pmup=pmup
        self.pmdown=pmdown
        self.button=self.parent()
        self.iconfile=iconfile
        self.marginfac=marginfac
        self.align=align
        self.filebgtag=pmup
        self.filebgpressedtag=pmdown
        self.currentPixmap=Globals.IMG[self.filebgtag].img
        self.setPixmap(self.currentPixmap)
        #to distinguishchche (why write all these letters you dont rponoune anhyway)
        #distingwishsdcheigheiwwkd between buttonlabels: need to grab the icon for
        #making a shot for drag operation:
        self.isIcon=False
        self.isdown=False
        if self.iconfile:
            self.img=QtGui.QPixmap(iconfile)
    #these are called by the parent button to let the buttonlabel reflect the state of the button:
    def pmDown(self):
            self.isdown=True 
            self.currentPixmap=Globals.IMG[self.filebgpressedtag].img
            self.setPixmap(self.currentPixmap)
    def pmUp(self):
            self.isdown=False
            self.currentPixmap=Globals.IMG[self.filebgtag].img
            self.setPixmap(self.currentPixmap)
    def paintEvent(self, event):
        super(ButtonLabel, self).paintEvent(event)
        if self.isdown:
            if self.currentPixmap!=Globals.IMG[self.filebgpressedtag].img:
                self.setPixmap(Globals.IMG[self.filebgpressedtag].img)
        else:
            if self.currentPixmap!=Globals.IMG[self.filebgtag].img:
                self.setPixmap(Globals.IMG[self.filebgtag].img)
        if self.iconfile:
            painter = JosQPainter1(self)
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform);
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            if self.align=='left': 
                painter.drawPixmapLeft(event.rect(),self.marginfac,0.25, self.img)
            else: painter.drawPixmapCenter(event.rect(),self.marginfac, self.img)
            painter.end()

class TextLabel(ButtonLabel):
    """Drawer entry label: background like ButtonLabel, text painted directly at the
    label's real height in the panel font, black on light / white on dark drawers."""
    def __init__(self,text,opts,pmup,pmdown,parent=None):
        super(TextLabel,self).__init__('',1,None,pmup,pmdown,parent)
        self.text=text
        self.opts=opts
    def paintEvent(self, event):
        super(TextLabel, self).paintEvent(event)
        import ColorFun
        h=self.height()
        font=QtGui.QFont(Globals.font)
        font.setPixelSize(max(int(Globals.fontSize*Globals.scalefactor),int(h*0.36)))
        font.setStyleStrategy(QtGui.QFont.PreferAntialias)
        painter=QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
        painter.setFont(font)
        painter.setPen(QtGui.QColor('#000000') if ColorFun._panel_is_light(self.opts) else QtGui.QColor('#ffffff'))
        x=int(h*0.25)
        painter.drawText(QtCore.QRect(x,0,self.width()-x,h),QtCore.Qt.AlignVCenter|QtCore.Qt.AlignLeft,self.text)
        painter.end()

class DrawerEntryBase(QtWidgets.QPushButton):
    def __init__(self,h0,fac,parent=None):
        super(DrawerEntryBase,self).__init__(parent)
        self.fac=Globals.scalefactor
        self.h0=h0 #original unscaled height
        #reparent spacer to self in the right spot when adding the other items:
        self.spacer= QtWidgets.QLabel()
        self.spacer.w0=0#initial
        self.spacer.h0=h0
        self.spacer.setScaledContents(True)
        #for initing, setGeom(False) is called in the child classes
    #setgeom(None): 
        #for init:
        #scale children of drawerentry according  to globals.scalefactor 
        #move them to align left
        #resize the drawerentry to fit around the children
    #setgeom(desiredtotalwidth): 
        #scale children of drawerentry according  to globals.scalefactor 
        #resize drawerentry to given width
        #grow spacer to fill the empty space between (icon,label) and right border
    def setGeom(self,desiredtotalwidtha): #desired total scaled width
        self.fac=Globals.scalefactor
        #UNSCALED positions x0 for spacer 0
        self.spacer.w0=0
        X=0
        for w in self.findChildren(QtWidgets.QLabel):
            w.x0=X
            #these are not necessary to actually set,but useful for debugging
            #w.move(w.x0,0)
            #w.setFixedWidth(w.w0)
            #w.setFixedHeight(w.h0)
            X+=w.w0
        self.W0=X #total unscaled width with spacer set to 0
        #insert spacer to make equal width if required. Dont do if called, setgeom(False), for init
        if desiredtotalwidtha: 
            desiredtotalwidth0=float(desiredtotalwidtha)/Globals.scalefactor
            self.spacer.w0=desiredtotalwidth0-self.W0
        #UNSCALED positions x0 for set spacer (amounts to same if spacer 0)
        X=0
        for w in self.findChildren(QtWidgets.QLabel):
            w.x0=X
            #w.move(w.x0,0)
            #w.setFixedWidth(w.w0)
            #w.setFixedHeight(w.h0)
            X+=w.w0
        self.W0=X #total unscaled width with spacer when set
        #SCALED positions. xa
        if True:
            X=0
            for w in self.findChildren(QtWidgets.QLabel):
                w.xa=w.x0*self.fac
                w.wa=w.w0*self.fac
                w.ha=w.h0*self.fac
                w.setFixedWidth(int(w.wa))
                w.setFixedHeight(int(w.ha))
                w.move(int(w.xa),0)
                X+=w.wa
        #total scaled size
        self.Wa=X
        self.Ha=self.h0*self.fac
        self.setFixedWidth(int(self.Wa))
        self.setFixedHeight(int(self.Ha))
        #Mathematically scaled positions are truncated/rounded when positions are
        #actually set. So pixelgaps appear. Fill here by widening the children if necessary
        #loop through and if next starts further away than position + width, increase width
        B=self.findChildren(QtWidgets.QLabel)
        last=len(B)
        for i in range(0,last-1):
            x=B[i].x()
            w=B[i].width()
            x1=B[i+1].x()
            if x+w != x1:
                B[i].setFixedWidth(w+1)
    def mousePressEvent(self,event):  
        for w in self.findChildren(QtWidgets.QLabel):w.pmDown()
        super(DrawerEntryBase, self).mousePressEvent(event)
    def mouseReleaseEvent(self,event):  
        for w in self.findChildren(QtWidgets.QLabel):w.pmUp()
        super(DrawerEntryBase, self).mouseReleaseEvent(event)

#todo this can be based on non-pressable button later
class DrawerEntryHBorderSpacer(DrawerEntryBase):
    def __init__(self,h0,topmiddlebottom,parent=None):
        super(DrawerEntryHBorderSpacer,self).__init__(h0,1.2,parent)
        self.where=topmiddlebottom
        if topmiddlebottom=='top':
            self.imgs=['drawerbordertopleft','drawerbordertop','drawerbordertopright']
        elif topmiddlebottom=='bottom':
            self.imgs=['drawerborderbottomleft','drawerborderbottom','drawerborderbottomright']
        else:
            self.imgs=['drawerborderleft','drawerborderleft','drawerborderright']

        self.borderleft = ButtonLabel('',1,None,self.imgs[0],self.imgs[0],self)
        self.borderleft.w0=9
        self.borderleft.h0=9
        self.borderleft.setScaledContents(True)

        self.spacer=ButtonLabel('',1,None,self.imgs[1],self.imgs[1],self)
        self.spacer.w0=0#initial
        self.spacer.h0=h0
        self.spacer.setScaledContents(True)

        self.borderright = ButtonLabel('',1,None,self.imgs[2],self.imgs[2],self)
        self.borderright.w0=9
        self.borderright.h0=h0
        self.borderright.setScaledContents(True)
        self.setGeom(None)

class DrawerEntry1(DrawerEntryBase):
    def __init__(self,desktopentrypath,opts,parent=None,primary=False):
    #def __init__(self,labeltext,iconfile,command,desktopentrypath,opts,parent=None):
        #fontmetrix vor this
        H0=42
        super(DrawerEntry1,self).__init__(H0,1.2,parent)
        self.opts=opts
        #resolve snap/flatpak .desktop paths
        from PicButtonCommand import PicButtonCommandLauncher1
        desktopentrypath=PicButtonCommandLauncher1.resolve_desktop_entry(desktopentrypath)
        self.desktopentrypath=desktopentrypath

        #the placeholder Install Icon of an empty drawer is not saved
        self.noSave=False
        self.favorite=False     # a favorite qube's app (Favorites.py), not saved either
        self.dupHidden=False
        self.isInstallIcon=isInstallIcon(desktopentrypath)

        d=DesktopEntry.DesktopEntry(desktopentrypath)
        import Favorites
        # a qube's app name is up to ~1000 characters: cut it, the drawer is as wide as its
        # widest label ('<qube>: ' comes first and stays)
        self.labeltext=Favorites.shown(desktopentrypath, d.getName())
        if primary: self.labeltext='\u2605 '+self.labeltext   # the workspace's primary qube
        self.command=d.getExec()
        icon=d.getIcon()#'desktopentry' icon without path and extension
        import QubesIcons
        self.iconfile=QubesIcons.override(icon,desktopentrypath) or findIconFromName1(icon)
        # Qubes menu sections (X-CDE-QubesMenu=apps|templates|service|system) open as a
        # cascading menu straight out of the drawer instead of starting a command
        self.qubesmenu=d.get('X-CDE-QubesMenu') or None
        self._qmenu=None
        # tooltip: the entry's description; the command only if there is none
        self.setToolTip(Favorites.shown(desktopentrypath, d.getComment() or self.command, 120))
        # the panel's own Web browser, Email client, ... entries follow the favorite qubes
        # here as on a button (runRoleEntry); say where this one goes on this workspace
        # (worked out when the tooltip is shown: drawers stay open across workspaces)
        self.cdeRole=Favorites.cde_role(desktopentrypath)
        self.baseTip=self.toolTip()
        if self.qubesmenu: self.labeltext+='  \u25b8'
        self.hoverTimer=QtCore.QTimer(self); self.hoverTimer.setSingleShot(True)
        self.hoverTimer.timeout.connect(self.openQubesMenu)
        # an app with running windows lists them on hover (WinTasks; qube-aware)
        self.winTimer=QtCore.QTimer(self); self.winTimer.setSingleShot(True)
        self.winTimer.timeout.connect(self.openWindowsMenu)

        #children labels of drawerentry must have w0/h0
        self.borderleft = ButtonLabel('',1,None,'drawerentryleft','drawerentryleftpressed',self)
        self.borderleft.w0=9
        self.borderleft.h0=H0
        self.borderleft.setScaledContents(True)

        self.iconimgheight=self.height()*0.7
        self.iconimgwidth=self.iconimgheight
        #self.iconboxwidth=self.H
        #self.iconboxheight=self.H
        self.setFocusPolicy(0)
        #                                    Vdrawericonsizefrac
        self.icon=ButtonLabel(self.iconfile,.95,'center','drawerentry','drawerentrypressed',self)
        self.icon.isIcon=True
        self.icon.w0=H0
        self.icon.h0=H0
        self.icon.setScaledContents(True)
        self.icon.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)

        tmpdir=tempfile.mkdtemp('','cdemotif')
        tempiconfile=os.path.normpath(os.path.join(tmpdir,'CDEpanel-iconlabel.png'))
        #self.labelwidth=createTextIcon(tempiconfile,labeltext)+20
        #20221106 GLOBAL FONTSIZE SEEMS TO HAVE NO EFFECT: BECAUSE ICON SIZE IS SCALED TO DRAWERITEM HEIGHT
        #self.labelwidth=createTextIcon(self.labeltext,Globals.fontSize,tempiconfile,self.opts)+20
        self.labelwidth=createTextIcon(self.labeltext,20,tempiconfile,self.opts)

        #20221109
        #todo use fontmetrics for this--------v
        # the label text is drawn crisply at its final size (it used to be rendered at
        # 20px into a picture and scaled down to ~10px, which blurred it)
        self.label= TextLabel(self.labeltext,self.opts,'drawerentry','drawerentrypressed',self)
        self.label.w0=self.labelwidth
        self.label.h0=H0
        self.label.setScaledContents(True)
        self.label.setFixedHeight(self.label.h0)

        self.spacer=ButtonLabel('',1,None,'drawerentry','drawerentrypressed',self)
        self.spacer.w0=0#initial
        self.spacer.h0=H0
        self.spacer.setScaledContents(True)

        self.borderright=ButtonLabel('',1,None,'drawerentryright','drawerentryrightpressed',self)
        self.borderright.w0=9
        self.borderright.h0=H0
        self.borderright.setScaledContents(True)
        
        self.mousePressPos=None
        self.dragThreshold=30

        self.clicked.connect(self.runApp)

        self.setGeom(None)

        shutil.rmtree(tmpdir)

    def contextMenuEvent(self, event):
        print('context')
        menu = QtWidgets.QMenu(self)
        chooser = self.parent().addAppMenu(menu)
        copy = menu.addAction("Copy")
        paste = menu.addAction("Paste")
        paste.setEnabled(bool(self.parent().clipboardEntries()))
        menu.addSeparator()
        slot = self.parent().addContextItems(menu)
        remove = menu.addAction("Remove Entry")
        remove.setEnabled(not self.noSave)
        close= menu.addAction("Close Drawer")
        closeall= menu.addAction("Close All Drawers")
        action = menu.exec_(self.mapToGlobal(event.pos()))
        menu.deleteLater()      # with it the Add Application tree (a menu per qube)
        if action is None:
            return
        if self.parent().addPicked(chooser, action):
            return
        if action == copy:
            md = QtCore.QMimeData()
            md.setUrls([QtCore.QUrl.fromLocalFile(self.desktopentrypath)])
            md.setText(self.desktopentrypath)
            QtWidgets.QApplication.clipboard().setMimeData(md)
        if action == paste:
            self.parent().addEntries(self.parent().clipboardEntries())
        if action == slot:
            self.parent().setInstallIcon(not self.parent().hasInstallIcon())
        if action == remove:
            self.parent().deleteEntry(self)
        if action == close:
            self.parent().mainwindow.closeDrawer(self.parent())
        if action == closeall:
            self.parent().mainwindow.closeAllDrawers()
    def mouseReleaseEvent(self,event):  
        self.parent().setAcceptDrops(True)
        print('release')
        #if event.button()==QtCore.Qt.RightButton:
            #self.parent().deleteEntry(self)
        super(DrawerEntry1,self).mouseReleaseEvent(event)
    #distance between two QPos
    def distance(self,p1,p2):
        x=p2.x()-p1.x()
        y=p2.y()-p1.y()
        return sqrt(x*x+y*y)
    def mousePressEvent(self,e):  
        #remember to be able to calculate drag threshold
        self.mousePressPos=e.pos()
        super(DrawerEntry1, self).mousePressEvent(e)
    #drag desktopentry from drawer to other drawer or combobutton
    def mouseMoveEvent(self, e):
        #initiate drag event only until threshold has been superpassed, to prevent
        #drag thing when just clicking to start an app
        if self.distance(e.pos(),self.mousePressPos)<self.dragThreshold:return
        #what was this for
        if e.buttons() == QtCore.Qt.RightButton:
            return
        #prevent the dragged app from being dropped in the drawer itself
        self.parent().setAcceptDrops(False)
        for w in self.findChildren(QtWidgets.QLabel):w.pmUp()
        super(DrawerEntryBase, self).mouseReleaseEvent(e)
        #convert freedesktop entry to url for mimedata
        url=QtCore.QUrl.fromLocalFile(self.desktopentrypath)
        urls=[url]
        mimeData = QtCore.QMimeData()
        mimeData.setUrls(urls) 
        #find the child with the icon inside, grab and set translucent for display during drag
        for c in self.children():   
            if c.isIcon: break
        pixmap = c.grab()
        painter = QtGui.QPainter(pixmap)
        painter.setCompositionMode(painter.CompositionMode_DestinationIn)
        painter.fillRect(pixmap.rect(), QtGui.QColor(0, 0, 0, 180))
        painter.end()
        drag = QtGui.QDrag(self)
        drag.setMimeData(mimeData)
        drag.setPixmap(pixmap)
        #set 'hot spot' in the center of the dragged pixmap
        drag.setHotSpot(QtCore.QPoint(pixmap.width()//2,pixmap.height()//2))
        # start the drag operation
        # exec_ will return the accepted action from dropEvent (?)
        if drag.exec_(QtCore.Qt.CopyAction | QtCore.Qt.MoveAction) == QtCore.Qt.MoveAction:
            print('moved')
            #accept drops again after dragging operation 
            self.parent().setAcceptDrops(True)
        else:
            print('copied')
            self.parent().setAcceptDrops(True)
    def enterEvent(self,e):
        import PopupKeys
        if PopupKeys.recently_closed(): return   # just closed for a shortcut: not again
        if self.qubesmenu: self.hoverTimer.start(300)
        else: self.winTimer.start(500)
        super(DrawerEntry1,self).enterEvent(e)
    def leaveEvent(self,e):
        self.hoverTimer.stop(); self.winTimer.stop()
        super(DrawerEntry1,self).leaveEvent(e)
    def _qmenus(self):
        if self._qmenu is None: return []
        return [self._qmenu]+self._qmenu.findChildren(QtWidgets.QMenu)
    def openQubesMenu(self):
        if self._qmenu is not None and self._qmenu.isVisible(): return
        import QubesMenu as QM
        try:
            apps=QM.load_desktop_files()
            qubes=[] if self.qubesmenu=='system' else QM.load_qubes()
        except Exception as e:
            print('Qubes menu: '+repr(e)); apps,qubes=[],[]
        first=bool(qubes) and QM.sort_running()   # Qubes' "Show running qubes at the top"
        menu=QM.build(self.qubesmenu,qubes,apps,first)
        for a in menu.actions()[:2]: menu.removeAction(a)   # title + separator: the drawer entry is the title
        pal,_=QM.cde_palette(); font=QM.panel_font()
        self._style=QtWidgets.QStyleFactory.create('Windows')
        self._qmenu=menu
        for m in self._qmenus():
            m.setStyle(self._style); m.setFont(font)
            if pal: m.setPalette(pal)
            m.installEventFilter(self)
        menu.triggered.connect(self.qubesMenuChosen)
        menu.popup(self.mapToGlobal(QtCore.QPoint(self.width(),0)))
    def _styleMenu(self,menu):
        import QubesMenu as QM
        pal,_=QM.cde_palette(); font=QM.panel_font()
        self._style=QtWidgets.QStyleFactory.create('Windows')
        for m in [menu]+menu.findChildren(QtWidgets.QMenu):
            m.setStyle(self._style); m.setFont(font)
            if pal: m.setPalette(pal)
            m.installEventFilter(self)
    def event(self, ev):
        if (ev.type() == QtCore.QEvent.ToolTip and getattr(self, 'cdeRole', None) and not self.favorite):
            import Favorites
            try:
                hint = Favorites.role_hint(self.opts, Favorites.current_workspace(), self.cdeRole, self.desktopentrypath)
            except Exception as e:
                print('favorite qubes: drawer entry %s: %r' % (self.desktopentrypath, e)); hint = None
            self.setToolTip(self.baseTip + ('\n' + hint if hint else ''))
        return super(DrawerEntry1, self).event(ev)
    def openWindowsMenu(self):
        """The app's running windows (any qube) to the right of the entry, + New Window."""
        if self.qubesmenu or (self._qmenu is not None and self._qmenu.isVisible()): return
        if not self.isVisible(): return
        if getattr(self, 'cdeRole', None) and not self.favorite:
            # a role entry that starts a favorite qube's app (or nothing) here: dom0's
            # windows of its own app and "New Window" would not be what a click does
            try:
                import Favorites
                if Favorites.redirects(self.opts, Favorites.current_workspace(), self.cdeRole, own=self.desktopentrypath):
                    return
            except Exception:
                return
        try:
            import WinTasks as WT
            wins=WT.windows_for_entry(self.desktopentrypath)
            e=WT.entry_from_desktop(self.desktopentrypath)
        except Exception as ex:
            print('window list: '+repr(ex)); return
        if not wins: return
        import QubesMenu as QM
        menu=QM.DragMenu()
        for w in wins: WT.add_window_action(menu,w,e.vm if e is not None else None)
        menu.addSeparator()
        new=menu.addAction(QM.icon('list-add'),'New Disposable' if (e is not None and e.launches_dispvm) else 'New Window')
        new.setProperty('drawer_launch',True)
        self._qmenu=menu
        self._styleMenu(menu)
        menu.triggered.connect(self.qubesMenuChosen)
        menu.popup(self.mapToGlobal(QtCore.QPoint(self.width(),0)))
    def eventFilter(self,obj,ev):
        # an open menu holds the mouse: moving onto another entry of this drawer
        # switches to that entry's menu (like a menu bar); an entry without one
        # just closes it
        if ev.type()==QtCore.QEvent.MouseMove and obj in self._qmenus():
            w=QtWidgets.QApplication.widgetAt(ev.globalPos())
            while w is not None and not isinstance(w,DrawerEntry1): w=w.parentWidget()
            if w is not None and w is not self and w.parent() is self.parent():
                for m in reversed(self._qmenus()): m.close()
                QtCore.QTimer.singleShot(0,w.openQubesMenu if w.qubesmenu else w.openWindowsMenu)
        elif ev.type()==QtCore.QEvent.MouseButtonPress and obj in self._qmenus() \
                and ev.button()==QtCore.Qt.LeftButton and not obj.rect().contains(ev.pos()):
            # the open menu grabs the mouse: a click on an app entry of this drawer
            # (this one included) still starts that app instead of only closing the menu
            if any(m.isVisible() and m.geometry().contains(ev.globalPos()) for m in self._qmenus()):
                return False
            w=QtWidgets.QApplication.widgetAt(ev.globalPos())
            while w is not None and not isinstance(w,DrawerEntry1): w=w.parentWidget()
            if w is not None and not w.qubesmenu and w.parent() is self.parent():
                for m in reversed(self._qmenus()): m.close()
                w.winTimer.stop()
                QtCore.QTimer.singleShot(0,w.runApp)
                return True
        return False
    def qubesMenuChosen(self,act):
        if act.property('drawer_launch'):
            QtCore.QTimer.singleShot(0,self.runApp); return
        import WinTasks
        if WinTasks.window_action_chosen(act):
            drawer=self.parent()
            drawer.mainwindow.closeDrawer(drawer)
            return
        cmd=act.data()
        if not cmd: return
        import subprocess
        try:
            subprocess.Popen(list(cmd),start_new_session=True,cwd=os.path.expanduser('~'), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except OSError as e:
            print('Qubes menu: cannot start '+repr(cmd)+': '+str(e))
        drawer=self.parent()
        drawer.mainwindow.closeDrawer(drawer)
    def runApp(self):
        if self.qubesmenu:
            self.openQubesMenu(); return
        if QtWidgets.qApp.mouseButtons() & QtCore.Qt.RightButton:pass
        #self.parent() is the drawer dialog 
        drawer=self.parent()
        if True:


            #keep drawer open if app manager is started; then we want to drag in apps
            if not re.match('.*cdemotif-install-icon.*',self.desktopentrypath):
                #uncheck the drawerbutton and close drawer 
                b=drawer.originatingbutton
                b.setChecked(False)
                drawer.close()
                if drawer in Drawer.instancelist: Drawer.instancelist.remove(drawer)
                #reconnect the drawerbutton for open again
                try: b.clicked.disconnect() 
                except Exception: pass
                b.clicked.connect(b.openfun)
        if getattr(self, 'cdeRole', None) and not self.favorite:
            self.runRoleEntry(self.cdeRole)
            return
        if self.favorite:
            import Favorites
            path = self.desktopentrypath
            if getattr(self, 'defaultDvm', False):
                # the default disposable's browser: start from the current default_dispvm
                d = drawer
                if Favorites.recheck_default_dvm(d.opts):
                    t = Favorites.target(d.opts, Favorites.current_workspace(), d.favRole, d.favLike, d.favOwn)
                    panel = getattr(Globals, 'cdepanel', None)
                    if panel is not None:
                        QtCore.QTimer.singleShot(0, panel.closeFavoriteDrawers)
                        panel.applyFavorites()
                    if not t:
                        print('favorite qubes: default disposable browser: nothing started')
                        return
                    path = t[0]
            Favorites.launch(path)
            return
        WorkspaceFuncs.RunDesktopEntry(self.desktopentrypath)
    def runRoleEntry(self, role):
        """One of the panel's own entries for the five buttons (Web browser, Email client,
        File manager, Terminal, Calendar): it starts what such a button starts on this
        workspace: the primary favorite qube's app, the browser in a new disposable of
        the default disposable template, or its own app where the button would. When the
        button would start nothing, so does the entry, and it says why (fail closed)."""
        import Favorites
        own = self.desktopentrypath
        opts = self.opts
        try:
            ws = Favorites.current_workspace()
            if not Favorites.redirects(opts, ws, role, own=own):
                WorkspaceFuncs.RunDesktopEntry(own)
                return
            like = Favorites.like_name(own)
            t = Favorites.target(opts, ws, role, like, own=own)
            if ((t is None or t[1].get('default_dvm')) and Favorites._dvm_applies(opts, ws, role, own)
                    and Favorites.recheck_default_dvm(opts)):
                # default_dispvm changed since the last read: start from the new one, and
                # bring the buttons' marks and the role drawers up to date
                t = Favorites.target(opts, ws, role, like, own=own)
                panel = getattr(Globals, 'cdepanel', None)
                if panel is not None:
                    QtCore.QTimer.singleShot(0, panel.closeFavoriteDrawers)
                    panel.applyFavorites(ws)
            if t and Favorites.launch(t[0]):
                return
            reason = (Favorites.no_target_reason(opts, ws, role, own=own) if not t
                      else 'The app of qube %s could not be started.' % t[1]['name'])
        except Exception as e:
            reason = 'Could not work out what to start: %r' % (e,)
        print('favorite qubes: %s drawer entry: nothing started: %s' % (role, reason))
        panel = getattr(Globals, 'cdepanel', None)
        # the drawer is closing: the panel owns the box (without one, it is kept here)
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, Favorites.ROLE_NAME.get(role, 'Favorite qube'),
                                    reason + '\nThis entry starts nothing on this workspace.',
                                    QtWidgets.QMessageBox.Ok, panel)
        box.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        box.setModal(False)
        if panel is None:
            _boxes.append(box)
            box.finished.connect(lambda _r, box=box: _boxes.remove(box) if box in _boxes else None)
        box.show()

def main():
    
    app = QtWidgets.QApplication(sys.argv)
    #app.setStyle("motif")

    d=Drawer('drawers/Firefox', Globals.TESTOPTS)
    d.show()
    
    
    #ex=DrawerEntry('mozilla.xpm', 'Firefox Explorer')
    #ex.show()

    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
