#!/usr/bin/env python3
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
#VER 1.5.3

import signal
import sys
import os
import atexit
import logging
import platform_utils
import traceback


def _log_unhandled(exc_type, exc, tb):
    # PyQt5 (5.5+) aborts the whole process when an exception escapes a slot or
    # timer and no excepthook is set. Log it and keep the panel running.
    traceback.print_exception(exc_type, exc, tb)
    sys.stderr.flush()


sys.excepthook = _log_unhandled
from PyQt5 import QtCore

# Set up basic logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger('CDEPanel')

# Handle system signals
signal.signal(signal.SIGINT, signal.SIG_DFL)
signal.signal(signal.SIGTERM, signal.SIG_DFL)  # For systemd and other process managers

# Platform-specific imports
try:
    if sys.platform == 'win32':
        import win32api
        import win32con
    elif sys.platform.startswith('linux'):
        import systemd.daemon
except ImportError:
    pass  # Optional imports, not critical

class ShutdownHandler:
    """Handle system shutdown/restart events"""
    def __init__(self, cleanup_func):
        self.cleanup_func = cleanup_func
        self.setup_shutdown_hooks()
    
    def setup_shutdown_hooks(self):
        """Set up platform-specific shutdown hooks"""
        # Register cleanup with atexit, a fallback
        atexit.register(self.cleanup_func)
        
        # Set up signal handlers
        signal.signal(signal.SIGTERM, self.handle_signal)
        if hasattr(signal, 'SIGHUP'):
            signal.signal(signal.SIGHUP, self.handle_signal)
        
        # Platform-specific setup
        if sys.platform == 'win32':
            self.setup_windows_hooks()
        elif sys.platform.startswith('linux'):
            self.setup_linux_hooks()
    
    def setup_windows_hooks(self):
        """Set up Windows-specific shutdown hooks"""
        try:
            def console_handler(dwCtrlType):
                if dwCtrlType in [win32con.CTRL_SHUTDOWN_EVENT, 
                                win32con.CTRL_LOGOFF_EVENT, 
                                win32con.CTRL_CLOSE_EVENT]:
                    self.cleanup_func()
                    return True
                return False
                
            win32api.SetConsoleCtrlHandler(console_handler, True)
        except Exception as e:
            logger.warning(f"Could not set up Windows shutdown hooks: {e}")
    
    def setup_linux_hooks(self):
        """Set up Linux-specific shutdown hooks"""
        try:
            # Notify systemd that we're ready'
            if 'NOTIFY_SOCKET' in os.environ:
                systemd.daemon.notify('READY=1')
        except Exception as e:
            logger.warning(f"Could not set up Linux systemd hooks: {e}")
    
    def handle_signal(self, signum, frame):
        """Handle termination signals"""
        logger.info(f"Received signal {signum}, cleaning up...")
        self.cleanup_func()
        sys.exit(0)

# Global reference to the shutdown handler
_shutdown_handler = None

def init_shutdown_handler(cleanup_func):
    """Initialize the shutdown handler with a cleanup function"""
    global _shutdown_handler
    if _shutdown_handler is None:
        _shutdown_handler = ShutdownHandler(cleanup_func)
    return _shutdown_handler

# Import all required modules
from PyQt5 import QtCore, QtGui, QtWidgets
from JosQPainter import JosQPainter
from ColorFun import *
import Globals
from Opts import Opts
from PicButton import PicButton, PicButtonBlink
from PicButtonCommand import *
from PicButtonToggle import PicButtonToggle, PicButtonWorkspace
import WorkspaceFuncs
from functools import partial
try:
    from ewmh import EWMH
    ewmh = EWMH()
except Exception as e:
    print(f"WARNING: Could not connect to X11 display: {e}")
    print("Make sure an X server is running and DISPLAY is set (e.g. export DISPLAY=:0)")
    ewmh = None
import copy
import time
from VBox import VBox
from Drawer import Drawer
import Drawer as DrawerMod
try:
    import sip
except ImportError:
    from PyQt5 import sip
import os.path
import re
import glob
import shutil
from xdg import DesktopEntry
import subprocess
from pprint import pprint
from ColorDialog import ColorDialog
from HelpDialog import HelpDialog
from MotifColors import readMotifColors2, colorize_bg
from MiscFun import *
import shutil
from SpritesResourcex import spriteLWHXY
import ThemeGtk
from Theme import Theme
import GenDefaultDrawersAndLayout
from config_discovery import findConfigDir, findConfigFile1
from imaging import colorMap, replaceColorsInPixmap
from process_launch import restartPanel, exitProgram, findAppBrowser



#positioning of contained vboxes
class HBox(QtWidgets.QWidget):
    def __init__(self, opts, parent=None):
        super(HBox, self).__init__(parent)
        #opts passed for initing height
        self.opts=opts
        self.setFixedHeight(self.opts.initialheight)
        self.setFixedWidth(self.opts.initialheight) #arbitrary value, is changed in reSizeWidth
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        #resize event is propagated to children AFTER for self so they always lag behind in height->pixel
        #problems. So for now just set it. Then resize event for them is triggered and they set their own
        #width.  then position them to left align and stack horizontally
    def calcSetLayout(self):
        #all is based on height of hbox
        H=self.height()
        X=0
        #loop over contained vboxes and position/resize. Sometimes other children can appear (tooltips in qboxes or somehting,
        #or 'animation' object ???
        vboxes = self.findChildren(VBox)
        for w in vboxes:
            #triggers resizeevent in vbox, which lets it set its own width. So after this, the width of the children is known
            #and they can be put in a row next to eachother
            w.setFixedHeight(H)
            w.move(X,0)
            X=X+w.width()
        self.setFixedWidth(X)
        return X
    def initAfterFilling(self):
        self.calcSetLayout()
    def resizeEvent(self, e):
        self.calcSetLayout()

#for storing global resourcePng
class josImg():
    pass

# MAIN PANEL WIDGET #######################################################################

class CdePanel(QtWidgets.QWidget):
    def cleanup_resources(self):
        """Clean up resources before shutdown"""
        logger.info("Cleaning up resources before shutdown...")
        try:
            # Add any cleanup code here
            # For example, saving state, closing files, etc.
            self.saveAll()
            # hand tray icons back unmapped, so the next tray gets them cleanly
            if getattr(self,'trayArea',None) is not None and self.trayArea.tray is not None:
                self.trayArea.tray.release()
            logger.info("Cleanup completed successfully")
        except Exception as e:
            logger.error(f"Error during cleanup: {e}", exc_info=True)

    def __init__(self, opts, parent=None):
        super(CdePanel, self).__init__()
        
        # Initialize shutdown handler
        init_shutdown_handler(self.cleanup_resources)
        #default *necessary* options 
        defaultopts=Opts()
        defaultopts.currentpalettefile='Broica.dp'
        defaultopts.defaultworkspacecolor=2
        defaultopts.workspacetint=0.25      # share of the favorite qube's label colour (WorkspaceColors)
        defaultopts.workspacespread=True    # workspaces without a favorite kept apart
        defaultopts.initialheight=85 
        defaultopts.environment='xfce'
        defaultopts.saturation=100
        defaultopts.sharp=2
        defaultopts.ncolors=8
        defaultopts.nworkspaces=6
        defaultopts.systray=False
        defaultopts.panelsticky=False
        defaultopts.perfmeterStyle='graph'
        defaultopts.perfmeterCommand='~/.local/share/cde-qubes/qubes-top/cde-qubes-top'
        defaultopts.panelcolor=5
        defaultopts.workspacecolors=[0, 8, 5, 6, 7, 2, 2, 2, 2, 2, 2]
        defaultopts.workspacelabels=['Zero', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven']
        defaultopts.workspacefavorites={}   # {workspace nr: [qube names]}, WorkspaceMenu.py
        defaultopts.internalborderwidth=3
        defaultopts.internaltitleheight=22
        defaultopts.lockbuttoncommand='xfce4-screensaver-command --lock'   # xflock4 does not lock in Qubes dom0
        defaultopts.exitbuttoncommand='xfce4-session-logout'
        #the backdrops are only used in ThemeXfce.py. But leave here for now, to have all settings in one place
        defaultopts.workspacebackdrops=['Gradient']*11
        defaultopts.themeGtk=True
        defaultopts.themeBackdrops='xfce'
        defaultopts.workspacelogos=[True]*11   # Qubes logo on each workspace's wallpaper (QubesWallpaper.py)
        defaultopts.themeWindecs='xfce'
        defaultopts.font='Charis SIL'
        defaultopts.fontStyle='Regular'
        defaultopts.fontSize=13
        defaultopts.workspacebuttonfontsize=12
        defaultopts.titlefontfactor=.65
        defaultopts.fontantialias=True
        defaultopts.greyicons=True
        defaultopts.nitemsindrawers=8
        defaultopts.paneliconopacity=1

        #add defaults to given opts in 'config' file  if missing in 'config' file, else leave unchanged
        opts.addMissing(defaultopts)
        #store reference. Note: all classes/instances should only store a reference, not create new
        #copy of Opts() so that when opts are changed during run, chages are effected everywhere
        self.opts=opts

        self.theme=Theme(self.opts)
        self.theme.initTheme()

        Globals.paneliconsize=48

        Globals.helptxt=Globals.configdir+"/helptxt"
        #init some globals from opts. How to organize this.... todo
        #go for 1 panel (or more than one with smae cols) and save not the colros but only settings
        #todo move this fun out of opts
        Globals.palettes=opts.loadPaletteDir(Globals.palettedir)
        #Globals.currentpaletteix=Opts.paletteFile2Ix(opts.currentpalettefile)
        Globals.colorshash=readMotifColors2(self.opts.ncolors,Globals.palettedir+'/'+self.opts.currentpalettefile)
        #scale fac is calcualted from initialheight!
        Globals.scalefactor=float(self.opts.initialheight)/85
        #OVERSCHRIJVEN ELKAAR DUS KAN NIET APART
        #self.setWindowFlags(QtCore.Qt.WindowStaysOnBottomHint)
        #self.setWindowFlags(QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnBottomHint)
        #make normale window for now`
        #see also for raising/lowering: #trackMouseAndRaiseLower:
        self.setWindowFlags(QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint)

        #RESOURCE IMAGE MANAGEMENT
        Globals.IMG={}
        #substitutions to map colors in resourcex.png to motif colorpalette colors. Not sure
        #if more are necessary (there are also some icons the the resource file) Done manually
        #by comparing the colors in the resource (listed by imagemagick identify) and the output
        #of the motifcolors script (screenshots were taken with palette 'Broica' in place)
        print('LOAD RESOURCE INFO ')
        #Load coordinates of sprites in resourcePng file (are produced by a gimp script jos-sprites.py)
        Globals.IMG={}
        for l in spriteLWHXY:
            i=josImg()
            label=l[0]
            i.rect=QtCore.QRect(l[3],l[4],l[1],l[2]) #qrect=xywh i prefer WxH+x+y
            Globals.IMG[label]=i
        #Load single resource file containing all sprites
        resourcepath=os.path.normpath(os.path.join(Globals.configdir,'resourcex.png'))
        self.resourcePng=QtGui.QPixmap(checkFile(resourcepath))
        self.initUpdateResourceImgs()
        self.updateStyleSheet()

        self.theme.updateThemeNow()
            #store reference to workspace buttons here for looping in updateWorkspaceButtons
        self.workspaceButtonList=[]
        self.workspaceButtonList=[]
        self.previousWorkspace=None
            #(note from earlier version:)
            #Pass self, parent to constructor of h otherwise not shown. note that if an unparented widget is added
            #to a LAYOUT, it set its parent is set automatically by calling setLayout afterwards
            #self.h = DynHBox() no worke , self.h = DynHBox(parent=self) #or: #self.h.setParent(self) #or:

            #THE CENTRAL HORIZONTAL WIDGET ROW:
        self.hbox = HBox(self.opts, self) 
            #Fill up the main widget
            #These put buttons into a vbox and put the vbox into the hbox. References to the buttons are not stored for now 
        self.insertLeftBorder(self.opts)
        self.insertLeftHandle(self.opts)
        #reat layout from file cdepanel/layout, inserting combobuttons and workspacebuttons if requested
        self.insertFromLayoutFile()
        self.insertRightHandle(self.opts)
        #self.insertRightHandle(self)
        self.insertRightBorder(self.opts)
            #post-init hbox and adjust main window to hbox
        self.hbox.initAfterFilling()
        self.adjustWidthToMainWidget()


        self.iconCacheMessageBox=None
        self.configDialog=None
        self.helpDialog=None
        self.movingComboButton=None
        self.moveComboButtonInProgress=False
            #init workspacebutton states (up/pressed) to reflect current workspace and poll every N ms 
            #to keep updated.  #Darn, timer has to be 'self' or else it will be thrown away 
        self.updateWorkspaceButtons()
        self.workspaceButtonTimer=QtCore.QTimer()
        self.workspaceButtonTimer.timeout.connect(self.updateWorkspaceButtons)
        self.workspaceButtonTimer.start(100)
        # favorite qubes (Favorites.py): qube details once qubesd answers, then the
        # file manager / terminal / browser / calendar buttons follow the workspace
        self.favLoadTries=0
        QtCore.QTimer.singleShot(1000, self.loadFavorites)
        #STORE EXECUTABLE NAME IN GLOBALS  TO BE ABLE TO SET ALL WINDOWS STICKY
        #NOTE: by default pyinstaller removes the .py when making the executable, but __file__ still has the .py
        #so ..: so... um...yes... hack  I set 'cdepanel' manually in 'make_pyinstaller'
        #or make a function of this
        Globals.EXECUTABLE='cdepanel'
        print('>'+Globals.EXECUTABLE+'<')

        #set window sticky (appear on all workspaces)
        self.callWindowStickyUntilExists(Globals.EXECUTABLE)

        #???hdd light will blink if app is started but window hasnt appeared yet (or at least try)
        self.blinkerListTimer=QtCore.QTimer()
        self.blinkerListTimer.timeout.connect(self.updateBlinkerList)
        self.blinkerListTimer.start(1000)


        #cde-ize and cache all icons in the drawers in advance
        icon_cache_thread = threading.Thread(target=cacheIcons, name="cdeiconcacher")
        icon_cache_thread.start()

        #poll the mouse postion on entire screen to see if it is at bottom to raise the panel etc
        #DISABLED: trackMouseAndRaiseLower pushes panel below other windows via setWindowBelow
        #self.saveTimer=QtCore.QTimer()
        #self.saveTimer.setSingleShot(False)
        #self.saveTimer.timeout.connect(self.trackMouseAndRaiseLower)
        #self.saveTimer.start(500)

        #show iconCacheMessageBox for first run
        #should be in iconcache but that is in a different thread, so how to show gui?..
        #maybe make separate app
        notfirstrunfile=Globals.configdir+'/notfirstrun'
        if not os.path.isfile(notfirstrunfile):
            with open(notfirstrunfile, "w", encoding="utf-8") as f:
                f.write('notfirstrun')
            self.iconCacheMessageTimer=QtCore.QTimer()
            self.iconCacheMessageTimer.setSingleShot(True)
            self.iconCacheMessageTimer.timeout.connect(self.showIconCacheMessageBox)
            self.iconCacheMessageTimer.start(1)


    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################
    # METHODS ############################################################################


    def callWindowStickyUntilExists(self,executable):
        #try a number of times because process doesnt appear in windwolist until  after some time
        if not WorkspaceFuncs.setWindowSticky1(executable):
            try:
                self.setStickyTimer.start(50)
            except: 
                self.setStickyTimer=QtCore.QTimer.singleShot(50,partial(self.callWindowStickyUntilExists,executable))
                
    #see also trackMouseAndRaiseLower:
    #raise panel if mouse is above it
    def enterEvent(self,rect):
        WorkspaceFuncs.setWindowAbove(Globals.EXECUTABLE)

    def dialogsOrDrawersVisible(self):
        anyvisible=False
        #any drawers open?
        if len(Drawer.instancelist)>0:
            anyvisible=True
        #try if dialogs exist and visible
        try:
            if self.configDialog.isVisible():
                anyvisible=True
        except: pass
        try:
            if self.helpDialog.isVisible():
                anyvisible=True
        except: pass
        #this one not: is shown before starting cdepanel
        #try:
            #if Globals.errorMessageBox.isVisible():
                #anyvisible=True
        #except: pass
        try:
            if self.iconCacheMessageBox.isVisible():
                anyvisible=True
        except: pass
        return anyvisible

    #raise/lower panel and drawers according to mouse position on screen
    def trackMouseAndRaiseLower (self):
        p=QtGui.QCursor.pos();
        screen = QtWidgets.QApplication.primaryScreen().geometry()
        #if mouse hits bottom of screen: raise panel
        if ( (screen.height()-p.y())<=1 or self.dialogsOrDrawersVisible() ):
            #these funcs from ewmh are handier that qt's set window hints '
            #they work on panel and all drawers and there was some issues with keeping 
            #windows sticky
            #/need to use this for use in pyinstaller (different executable name)
            # -------------------------------------V
            WorkspaceFuncs.setWindowAbove(Globals.EXECUTABLE)
        else:
            if (screen.height()-p.y())>(self.height()+5):
                if not self.dialogsOrDrawersVisible():
                    WorkspaceFuncs.setWindowBelow(Globals.EXECUTABLE)

    def showIconCacheMessageBox (self):
        self.iconCacheMessageBox = QtWidgets.QMessageBox()
        self.iconCacheMessageBox.setIcon(QtWidgets.QMessageBox.Information)
        self.iconCacheMessageBox.setText("Caching icons and converting to CDE style if ImageMagick is present. May slow down opening the drawers for a couple of minutes...")
        #self.iconCacheMessageBox.setInformativeText("This is additional information")
        self.iconCacheMessageBox.setStandardButtons(QtWidgets.QMessageBox.Ok)
        self.iconCacheMessageBox.exec_()
        self.updateStyleSheet()
        #self.iconCacheMessageBox.show()
        return

    def setEnvironment(self,environment):
        if environment=='xfce':
            self.opts.environment='xfce'
        else:
            self.opts.environment=''

        
    # RESOURCE IMAGES AND COLORS ###########################################################

    # colorMap / replaceColorsInPixmap moved to imaging.py (Phase 4);
    # imported at top. initUpdateResourceImgs (below) stays on the widget.

    #all buttons and backround sit in single resourcePng. A copy of this is colored and sharpened/contrastmodified here
    #to use, actual buttons and backgrounds.  Used both for initialization and update
    def initUpdateResourceImgs(self):
        #HASH motifcolors[bg_color_6] => #882733 etc for lookup of cde color palette values
        motifcolors=Globals.colorshash
        #copy of resourcePng to modify and crop sprites from
        tmppixmap=QtGui.QPixmap(self.resourcePng)
            #replace colors with cde/motif color palette Note: color mapping has to be done first because sharpening etc
            #changes the color palette so no 1-1 correspondence to motif color theme can be made anymore
        colormap=colorMap(self.opts.panelcolor)
        for i in range(len(colormap)):
            fromcolor=colormap[i][0] #['#464D54','bs_color_3']
            tocolor=motifcolors[colormap[i][1]]#motifcolors[ts_color_4]=#72ab84
            replaceColorsInPixmap(tmppixmap,fromcolor,tocolor)
        # apply sharpening etc to resource img
        tmppixmap=convertPixmap(tmppixmap,1,1,self.opts.saturation,self.opts.sharp)
            #finally crop out the individual sprites and store in IMG[key] = IMG[pager-button-1] etc for global usage by
            #all buttons.  Only loop over initial sprites, not over the workspacebuttons that are added below:
        #for key in Globals.IMG: ####NO
        for key in [col[0] for col in spriteLWHXY]:
            gi=Globals.IMG[key]
            gi.img=tmppixmap.copy(gi.rect)
        #NOW ADDTOIMG A NUMBER OF COLORED WORKSPACEBUTTONS FOR DIFFERENT WORKSPACES CORRESPONDING TO DIFFERENT COLORSETS
        #START FROM SINGLE ONE IN RESOURCE #FIGURE OUT WHICH COLOR SETS ARE PRESENT IN WORKSPACE 1-N:
        nw=self.opts.nworkspaces
        wc=self.opts.workspacecolors
        wl=self.opts.workspacelabels
            #copy out the original one (single present in resourcex called 'pagerbutton and pagerbuttonpressed')
        pbsrc={}
        for key in ['pagerbutton','pagerbuttonpressed']:
            gi=Globals.IMG[key]
            pbsrc[key] = self.resourcePng.copy(gi.rect)
        # each workspace's colours: its colour set with its favorite qube's tone (WorkspaceColors)
        import WorkspaceColors
        try:
            wscs=WorkspaceColors.compute(self.opts)
            self._wsColourSig=WorkspaceColors.signature(self.opts)
        except Exception as e:
            print('workspace colours: %r' % (e,)); wscs={}
        for n in range(1,nw+1):
            for key in ['pagerbutton','pagerbuttonpressed']:
                cs=wscs.get(n) or WorkspaceColors.palette_set(WorkspaceColors._set_nr(self.opts,n),self.opts)
                #make copy for each button and replace the colors in that
                tmppixmap=QtGui.QPixmap(pbsrc[key])
                #(this is the area surrounding the actual button:)
                #self.replaceColorsInPixmap(tmppixmap,'#C5B3A8',motifcolors['bg_color_5'])
                replaceColorsInPixmap(tmppixmap,'#C5B3A8',motifcolors['bg_color_'+str(self.opts.panelcolor)])
                #(here button itself:
                replaceColorsInPixmap(tmppixmap,'#8998AB',cs['bg'])
                replaceColorsInPixmap(tmppixmap,'#464D54',cs['bs'])
                replaceColorsInPixmap(tmppixmap,'#C9D1DA',cs['ts'])
                #label must be inserted here so it will also sharpen/soften workspace label font size workspace font size fontsize
                #same because size of panel is constant sharpen etc.  uses PIL. can of worms see above 
                drawTextOnPixmap(wl[n],self.opts.workspacebuttonfontsize,.1,0.05,tmppixmap,self.opts)
                tmppixmap=convertPixmap(tmppixmap,1,1,self.opts.saturation,self.opts.sharp)
                i=josImg()
                drawTextOnPixmap(wl[n],self.opts.workspacebuttonfontsize,.1,0.05,tmppixmap,self.opts)
                label=key+str(n)#eg pagerbutton3 and pagerbuttonpressed3:
                i.rect=gi.rect
                i.img=tmppixmap
                Globals.IMG[label]=i
        self.update()
        for i in Drawer.instancelist:
            i.repaint()
                #i.x=x# are read only from now on, xy are only for cutting out of resource
                #i.y=y
                    #PROBLEMS HERE WITH GARBLED IMAGES. THIS WORKED BOTH WITH AND WITHOUT CONVERTPIXMAP:
                #i.img=tmppixmap.copy(QtCore.QRect(0, 0, width,height))
                    #WORKS ONLY WITHOUT THE CONVERTPIXMAP:
                    #BUT IF CONVERTPIXMAP DOES SAVELOAD BEFORE RETURNING, IT DOES WOERK:
                    #OR IF IT DOES A .COPY... SEE THE FUNC ABOVE. Maybe PIL results are not memory managed by qt or something
                #i.img=tmppixmap
        #needed for 'toggleNColors': (and for...)

    # SAVING AND LOADING AND SUCH #######################################################################

    #LAYOUT FILE CAN CONTAIN LINES:
    #workspacebuttons                                           #insert the pager
    #~/myapp.desktop Mydrawerfile                               #app .desktop file and drawerfile in configdir/drawers
    #NOAPP Mydrawerfile
    #~/myapp.desktop  NODRAWER
    #NOAPP NODRAWER
    #Mydrawerfile                                               #drawer file in configdir/drawers containing desktopentypaths

    #TYPE               APP             DRAWER
    #clock              bla.desktop     Utilities
    #date               orage.desktop   NODRAWER
    #workspacebuttons
    #launcher           firefox.deskto  Internet
    #launcher           NOAPP           NODRAWER
    #clock              NOAPP           NODRAWER


    #readlayout loadlayout insertlayout
    def insertFromLayoutFile(self):
        filename=checkFile(os.path.normpath(os.path.join(Globals.configdir,'layout')))
        with open(filename, 'r', encoding='utf-8') as f:lines=f.read().splitlines() 
        for l in lines:
            try:
                #desktopentrypath=''
                #drawerfile=''
                #split words separated by empty spaces into list
                x=l.split() 
                #if empty line: skip
                if len(x)==0:
                    continue
                if x[0]==b'workspacebuttons' or x[0]=='workspacebuttons':
                    if getattr(self.opts,'systray',False): self.insertSysTray(self.opts)
                    self.insertLeftPagerSpacer(self.opts)
                    self.insertLockButton(self.opts)
                    self.insertWorkspaceButtons(self.opts)
                    self.insertExitButton(self.opts)
                    self.insertRightPagerSpacer(self.opts)
                    continue
                if x[0]=='perfmeter':
                    self.insertPerfMeter(self.opts)
                    continue
                if len(x) < 3:
                    print('WARNING: layout line has fewer than 3 fields: '+repr(l))
                    continue
                #launcher/clock/date can have desktopentry and drawer
                #desktopentry
                if x[1]=='NOAPP': desktopentrypath=""
                else: desktopentrypath=os.path.expanduser(x[1])
                #drawerfile
                if x[2]=='NODRAWER': drawerfile=""
                else: 
                    drawerfile=os.path.normpath(os.path.join(Globals.drawerdir,x[2]))
                    if not os.path.isfile(drawerfile):
                        print('WARNING: Drawer file not found '+drawerfile)
                        drawerfile=''
                #now insert with associated desktopentry/drawerfile if present
                if x[0]=='clock':
                    desktopentrypath=resolve_calendar_button_desktop_entry(desktopentrypath)
                    self.insertClock(self.opts,desktopentrypath,drawerfile)
                    continue
                if x[0]=='date':
                    desktopentrypath=resolve_calendar_button_desktop_entry(desktopentrypath)
                    self.insertDate(self.opts,desktopentrypath,drawerfile)
                    continue
                if x[0]=='launcher':
                    self.insertComboButton(self.opts,desktopentrypath,drawerfile)
                    continue
            except Exception as e:
                print('ERROR processing layout line '+repr(l)+': '+str(e))
                import traceback
                traceback.print_exc()
        return

    def readPaletteFile(self):
        print('def readPaletteFile(self):')
        #self.opts.currentpalettefile deternines current palette #eg Broica.dp:
        #this one is still used by drawers
        Globals.colorshash=readMotifColors2(self.opts.ncolors,Globals.palettedir+'/'+self.opts.currentpalettefile)
        print('exit def readPaletteFile(self):')

    def saveAll(self,delay=3000):
        #auto saving files when eg changing the window size makes things slow because
        #the save is called too often quickly in a row. So put on timer. If timer is called
        #again before it has fired, it will be replaced by a new one. So func will be called only
        #once after X ms
        #hmm this format creates different timers, not overwrite !:
        #self.savetimer=QtCore.QTimer.singleShot(1000,self.doSave)
        #so use this, here the timer gets overwritten if called again
        #20221201: bug, savetimer already existed in other func,
        #  made panel stay aboveall elsewhere so savetimer->savealltimer
        self.saveAllTimer=QtCore.QTimer()
        self.saveAllTimer.setSingleShot(True)
        self.saveAllTimer.timeout.connect(self.doSave)
        self.saveAllTimer.start(delay)
    def doSave(self):
        self.saveLayout()
        self.saveOpts()
        return
    def savePalette(self):
        currentpalettefilefullpath=os.path.normpath(os.path.join(Globals.palettedir,self.opts.currentpalettefile))
        #if ncolors is 4 (cde reduced palette) Globals.colorshash is only 4 col. But saving the palette
        #after possible modifying, we dont want to loose cols 4-7 so :
        #first load old ones
        colorshashtmp=readMotifColors2(Globals.ncolorsmax,currentpalettefilefullpath)
        #then if n=4: replace the first 4 colors with the new (maybe modified) ones.
         #if n=8 overwrite all. Thus preserve old 4-7:
        if self.opts.ncolors==4:N=4
        else: N=Globals.ncolorsmax
        for i in range(1,N+1):
            colorshashtmp['bg_color_'+str(i)]=Globals.colorshash['bg_color_'+str(i)]
        #save them all
        with open(currentpalettefilefullpath, "w", encoding="utf-8") as f:
            for i in range(1,Globals.ncolorsmax+1):
                f.write(colorshashtmp['bg_color_'+str(i)]+'\n')
    def saveOpts(self):
        self.opts.save(Globals.configfile)
        #saveconfig writeconfig
    #BUTTONTYPE               APP             DRAWER
    #clock              bla.desktop     Utilities
    #date               orage.desktop   NODRAWER
    #workspacebuttons
    #launcher           firefox.deskto  Internet
    #launcher           NOAPP           NODRAWER
    #clock              NOAPP           NODRAWER
    def saveLayout(self):
        layoutfile=os.path.normpath(os.path.join(Globals.configdir,'layout'))
        backup=layoutfile+'.backup'
        print('Copying old layout file to '+backup)
        if os.path.isfile(layoutfile):
            shutil.copyfile(layoutfile, backup)
        print('SAVING LAYOUT TO FILE '+layoutfile)
        buttontype=''
        app='NOAPP'
        drawer='NODRAWER'
        with open(layoutfile, "w", encoding="utf-8") as f:
            for c in self.findChildren(VBox):
                # each button on its own: don't carry the previous button's app/drawer
                # (a clock after a launcher with a drawer used to inherit that drawer)
                app='NOAPP'
                drawer='NODRAWER'
                #workspacebut
                if c.isLeftPagerSpacer: 
                    buttontype='workspacebuttons'
                elif getattr(c,'isPerfMeter',False):
                    buttontype='perfmeter'
                #launcher/clock/date
                elif c.findChildren(PicButtonCommandLauncher1):
                    if c.isComboButton: buttontype='launcher'
                    elif c.isClock: buttontype='clock'
                    elif c.isDate: buttontype='date'
                                     #find children of type PicButtonCommandLauncher1
                    b=c.findChildren(PicButtonCommandLauncher1)[0]
                    #drawerfile is property of VBox
                    if c.drawerfile:
                        drawer=os.path.basename(c.drawerfile)
                    if b.desktopentrypath:
                        app=b.desktopentrypath
                #only save clock/date/button and first workspacething
                if buttontype:
                    f.write( (buttontype+' '+app+' '+drawer).strip() +'\n')
                    buttontype=''
            

        return

    # WORKSPACE SWITCHING AND SUCH ##################################################################

    #Set the toggeled state (in/out) of the workspacebuttons to reflect the actual current workspace
    #called by timer, every N ms, only from mainpanel
    #only change state and update screenshot when currentworkspace has changed,
    def updateWorkspaceButtons(self):
        currentworkspace=WorkspaceFuncs.getCurrentWorkspace()
        if (currentworkspace != self.previousWorkspace): 
            print('WORKSPACE CHANGED TO '+str(currentworkspace))
            self.previousWorkspace=currentworkspace
            for i in self.workspaceButtonList:
                if currentworkspace==i.workspacenr: i.setChecked(True)
                else: i.setChecked(False)
            self.closeFavoriteDrawers()     # they listed the previous workspace's qubes
            self.applyFavorites(currentworkspace)

    # FAVORITE QUBES (Favorites.py, WorkspaceMenu.py) ###################################
    def loadFavorites(self):
        import Favorites
        if getattr(self,'favRefreshTimer',None) is None:
            # a qube's label, template or disposable setting can change at any time:
            # read them again every minute so marks, drawers and entries follow (this
            # also keeps retrying if qubesd never answered at login)
            self.favRefreshTimer=QtCore.QTimer(self)
            self.favRefreshTimer.timeout.connect(self.refreshFavoriteQubes)
            self.favRefreshTimer.start(60000)
        names=Favorites.all_favorite_names(self.opts)
        ok = Favorites.load(names)  # also reads default_dispvm (the browser without favorites)
        self.applyFavorites()       # also after a partial read: unread qubes fail closed
        self.updateWorkspaceColours()
        if not ok:
            self.favLoadTries+=1
            if self.favLoadTries<=30:          # qubesd may still be starting (login)
                QtCore.QTimer.singleShot(10000, self.loadFavorites)
    def refreshFavoriteQubes(self):
        import Favorites
        names=Favorites.all_favorite_names(self.opts)
        before=({n: Favorites.info(n) for n in names}, Favorites.dvm_info())
        Favorites.load(names)
        if ({n: Favorites.info(n) for n in names}, Favorites.dvm_info())!=before:
            self.closeFavoriteDrawers()
            self.applyFavorites()
            self.updateWorkspaceColours()       # a label may have changed
    def favoritesChanged(self):
        """The workspace menu changed a workspace's favorites."""
        import Favorites
        Favorites.load(Favorites.all_favorite_names(self.opts))
        self.closeFavoriteDrawers()
        self.applyFavorites()
        self.updateWorkspaceColours()
    def updateWorkspaceColours(self):
        """Workspace buttons and wallpapers again when a workspace's colours changed (its
        favorite qube, that qube's label: WorkspaceColors); nothing when they did not. The
        labels are remembered for the next start (workspacelabelcache), so the workspaces
        come up in their colours before qubesd answers."""
        try:
            import WorkspaceColors
            seen=WorkspaceColors.labels_now(self.opts)
            cache=getattr(self.opts,'workspacelabelcache',None)
            if not isinstance(cache,dict): cache={}
            if seen and any(cache.get(k)!=v for k,v in seen.items()):
                cache.update(seen); self.opts.workspacelabelcache=cache
                self.saveAll()
            sig=WorkspaceColors.signature(self.opts)
        except Exception as e:
            print('workspace colours: %r' % (e,)); return
        if sig==getattr(self,'_wsColourSig',None): return
        self.initUpdateResourceImgs()           # sets _wsColourSig
        for b in getattr(self,'workspaceButtonList',[]): b.update()
        # only the wallpapers (not the whole theme: GTK, frames, icons): a single pass after
        # the last change; prepareBackDrops makes again only those whose colours changed
        if getattr(self.opts,'themeBackdrops','')=='xfce':
            if not hasattr(self,'_wsBackdropTimer'):
                self._wsBackdropTimer=QtCore.QTimer(self)
                self._wsBackdropTimer.setSingleShot(True)
                self._wsBackdropTimer.timeout.connect(self._redoWorkspaceBackdrops)
            self._wsBackdropTimer.start(300)
    def _redoWorkspaceBackdrops(self):
        try:
            import ThemeBackdrops
            ThemeBackdrops.prepareBackDrops(self.opts)
            ThemeBackdrops.setAllXfBackdrops(self.opts)
        except Exception as e:
            print('workspace wallpapers: %r' % (e,))
    def applyFavorites(self, ws=None):
        """Mark and tooltip of the buttons that follow the workspace's primary qube."""
        if ws is None:
            ws=WorkspaceFuncs.getCurrentWorkspace()
        for b in self.findChildren(PicButtonCommandLauncher1):
            if getattr(b,'favKind',None):
                b.refreshFavorite(ws)
    def closeFavoriteDrawers(self):
        for d in Drawer.instancelist[:]:
            if getattr(d,'favRole',None):
                self.closeDrawer(d)

    #display cdepanel on all virtual workspaces.(sticky)  called by timer, only from main panel
    #need to call this from timer, because program doesnt appear in windowlist until ... x sec after start
    #todo is this still true when using the new module??
    def setPanelSticky(self):
        print('def setPanelSticky(self):')
        panelExecutableName=os.path.basename(__file__)
        WorkspaceFuncs.setWindowSticky1(panelExecutableName)

    #backdrops are handled in ThemeXfce.py but setting is kept here for now (to keep all settings in one place)
    def setBackdropForWorkspaceNr(self, N, backdrop):
        self.opts.workspacebackdrops[N] = backdrop
        # Trigger theme update to apply the backdrop change
        if hasattr(self, 'theme') and self.theme is not None:
            self.theme.updateTheme(delay=100)
    
    def getBackdropForWorkspaceNr(self, N):
        return self.opts.workspacebackdrops[N]

    # DRAWING/RENDERING FUNCTIONS ############################################################

    def updateStyleSheet(self): #(all colors are pixmap, but necessary for readable tooltips !)
        tooltipbackground=Globals.colorshash['bg_color_2']
        tooltipforeground=Globals.colorshash['fg_color_2']
        tooltipborder=Globals.colorshash['ts_color_2']
        #(hide pixelgap at bottom of panel by giving it the same color, the bottom shadow
        # maybe try and remove it later in another way, shouldnt be there):
        cdepanelbackground=Globals.colorshash['bs_color_2']
        #20221114 
        #define qt4 styles relevant for cdepanel and dialogs, because they are
        #not present on qt5 systems. see
        #https://het.as.utexas.edu/HET/Software/html/stylesheet-examples.html
        bg_menu=Globals.colorshash['bg_color_6']
        ts_menu=Globals.colorshash['ts_color_6']
        bs_menu=Globals.colorshash['bs_color_6']
        sel_menu=Globals.colorshash['sel_color_6']
        fg_menu=Globals.colorshash['fg_color_6']
        ts_gen=Globals.colorshash['ts_color_5']
        bs_gen=Globals.colorshash['bs_color_5']
        background6=Globals.colorshash['bg_color_6']
        foreground6=Globals.colorshash['fg_color_6']
        background4=Globals.colorshash['bg_color_4']
        foreground4=Globals.colorshash['fg_color_4']
        font=Globals.font
        fontStyle=Globals.fontStyle
        fontSize=Globals.fontSize
        #oh oh oh oh oh the font-size cant have quotes so 10px instead of "10px". 3hours...
        style="""
            * {{
            background-color:{background6}; color:{foreground6};
            font-family:"{font}"; font-size:{fontSize}px;
            }}

            CdePanel {{ background-color:{cdepanelbackground}; }}
            QToolTip {{ background-color:{tooltipbackground}; color:{tooltipforeground}; border-color:{tooltipborder}; border-width: 1px; border-style:solid;}}

            QtGui.QWidget {{ background-color:{background6}; color:{foreground6};}}
            QObject {{ background-color:{background6}; color:{foreground6};}}
            QGridLayout {{ background-color:{background6}; color:{foreground6};}}
            QTabWidget {{ background-color:{background6}; color:{foreground6};}}
            QScrollBar {{ background-color:{background6}; color:{foreground6};}}
            QSlider {{ background-color:{background6}; color:{foreground6};}}
            QWidget {{ background-color:{background6}; color:{foreground6};}}
            QListWidget {{ background-color:{background4}; color:{foreground4};}}
            QListWidgetItem {{ background-color:{background4}; color:{foreground4};}}

         QMenu {{
        border-top-color:   {ts_menu};
        border-left-color:  {ts_menu};
        border-right-color: {bs_menu};
        border-bottom-color:    {bs_menu};
        background-color:   {bs_menu};
        border-style:       solid;
        border-width:       2px;
        padding:        0px;
        }}

        QMenu::item {{
    border-top-color:   {bg_menu};
    border-left-color:  {bg_menu};
    border-right-color: {bg_menu};
    border-bottom-color:    {bg_menu};
    background-color:   {bg_menu};
    border-style:       solid;
    padding:        2px;
    padding-right:  18px;
    color:          {fg_menu};
    border-width:       1px;
        }}

        QMenu::item::selected {{
    border-top-color:   {bs_menu};
    border-left-color:  {bs_menu};
    border-right-color: {ts_menu};
    border-bottom-color:    {ts_menu};
    background-color:   {sel_menu};
    color:          {fg_menu};
    border-style:       solid;
    padding:        2px;
    padding-right:  18px;
    border-width:       1px;
        }}

        QMenu::separator {{
        height: 1px;
        background: {bs_menu};
        margin-left: 1px;
        margin-right: 1px;
        }}

            
        """.format(**locals())
        #this is a qtgui function, not mine:
        self.setStyleSheet(style)


    def updateAfterSettingChange(self):
        self.updateStyleSheet()
        self.initUpdateResourceImgs()
        self.theme.updateTheme(delay=300)
        self.saveAll(delay=5000)

    #for readable tooltips:
    #fit main window around toplevel hbox (same size). 
    def adjustWidthToMainWidget(self):
        c=self.hbox #the central widget
        self.setFixedWidth(c.width())
        self.setFixedHeight(c.height())
    def positionBottomCenter(self):    
        screen = QtWidgets.QApplication.primaryScreen().geometry()
        widget = self.geometry()
        x = int((screen.width() - widget.width())/2)
        y = int(screen.height() - widget.height())
        self.move(x, y)
    def changeBlinker(delta):
        Globals.blinker+=delta
        #print(Globals.blinker)

    # SWITCHING PANEL SETTINGS ###################################################################

    #keyboard input key bindings keybindings hotkeys
    def keyPressEvent(self, event):
        if type(event) == QtGui.QKeyEvent:
            modifiers = QtWidgets.QApplication.keyboardModifiers()
            M=QtWidgets.QApplication.keyboardModifiers()
            K=event.key()
            S=QtCore.Qt.ShiftModifier
            C=QtCore.Qt.ControlModifier
            #for debugging
            if event.key()==67:#c
                self.openConfigDialog()
            if event.key()==82:#r
                self.saveLayout()
            if event.key()==84:#t
                self.saveLayout1()
            if event.key()==80 and modifiers==QtCore.Qt.ShiftModifier:#P
                self.switchPalette(0)
            elif event.key()==80:#p
                self.switchPalette(1)
            elif K==72:
                if M==S: self.sharpLess()#H
                else: self.sharpMore()#h
            elif K==83:
                if M==S: self.saturationLess()#S
                elif M==C: self.saveAll() 
                else: self.saturationMore()#s
            elif event.key()==61:#=
                self.growWindow()
            elif event.key()==48:#0
                self.scalingTo1()
            elif event.key()==45:#-
                self.shrinkWindow()
            elif event.key()==78:#n
                self.toggleNColors()
            elif event.key() == QtCore.Qt.Key_Escape:
                self.closeAllDrawers()
            #control key pressed
            elif modifiers == QtCore.Qt.ControlModifier:
                if event.key()==67:#ctrl-c
                    exitProgram()
                if event.key()==82:#ctrl-c
                    restartPanel()
            event.accept()
        else:
            event.ignore()

    # mouse intput
    def wheelEvent(self,event):
        if QtWidgets.QApplication.keyboardModifiers()==QtCore.Qt.ControlModifier:
            if event.angleDelta().y()<=0:self.changeWindowHeight(-2)
            else:self.changeWindowHeight(+2) 
        elif QtWidgets.QApplication.keyboardModifiers()==QtCore.Qt.ShiftModifier:
            if event.angleDelta().y()<=0:self.reSharp(-0.2)
            else: self.reSharp(+0.2)
        else: 
            if event.angleDelta().y()<0: WorkspaceFuncs.switchToNextWorkspace()
            else: WorkspaceFuncs.switchToPrevWorkspace()
    
    def setPanelColor(self,N):
        self.opts.panelcolor=N
        self.readPaletteFile()
        Drawer.updateStyleSheets()# for tooltips
        self.updateAfterSettingChange()
    #switch between 4 and 8 color palette
    def setNColors(self,N):
        if not (N==4 or N==8): N=8
        self.opts.ncolors=N
        self.readPaletteFile()
        Drawer.updateStyleSheets()# for tooltips
        self.updateAfterSettingChange()
    def toggleNColors(self):
        if self.opts.ncolors==8:self.opts.ncolors=4
        else: self.opts.ncolors=8
        self.readPaletteFile()
        Drawer.updateStyleSheets()# for tooltips
        self.updateAfterSettingChange()
    #traverse palette list, up or down currentpaletteix and currentpalettefile
    def switchPalette(self,direction):
        currentpaletteix=Opts.paletteFile2Ix(self.opts.currentpalettefile)
        if direction==0:#back
            P=currentpaletteix-1
            if P<0:P=len(Globals.palettes)-1
        else:#forward
            P=currentpaletteix+1
            if P>len(Globals.palettes)-1:P=0
        currentpaletteix=P
        self.opts.currentpalettefile=Opts.ix2PaletteFile(currentpaletteix)
        self.readPaletteFile()
        Drawer.updateStyleSheets()# for tooltips
        self.updateAfterSettingChange()

    #mainwindow, not hbox. This does not trigger resizeevent for 
    #hbox so set hbox height manually in resizeevent.
    def changeWindowHeight(self,delta):
        self.opts.initialheight+=delta
        #Globals.scalefactor=float(self.opts.initialheight)/85
        Globals.scalefactor=float(self.opts.initialheight)/85
        self.setFixedHeight(self.opts.initialheight) 
        #this triggers resizeevent in hbox:
        self.hbox.setFixedHeight(self.height()) 
        self.adjustWidthToMainWidget()
        self.positionBottomCenter()
        #rescale before positioning , because the correct positioning of the drawers depends on their size
        #as the bottom must be placed on top of the main window so we need to know their hight
        self.rescaleDrawers()
        self.positionDrawers()
        self.saveAll()
    def scalingTo1(self):
        self.opts.initialheight=85.0
        #Globals.scalefactor=float(self.opts.initialheight)/85
        Globals.scalefactor=float(self.opts.initialheight)/85
        self.setFixedHeight(self.opts.initialheight) 
        #this triggers resizeevent in hbox:
        self.hbox.setFixedHeight(self.height()) 
        self.adjustWidthToMainWidget()
        self.positionBottomCenter()
        #rescale before positioning , because the correct positioning of the drawers depends on their size
        #as the bottom must be placed on top of the main window so we need to know their hight
        self.rescaleDrawers()
        self.positionDrawers()
        self.saveAll()

    def saturationMore(self):
        self.opts.saturation*=1.1
        print('SATURATION '+str(self.opts.saturation))
        self.initUpdateResourceImgs()
        self.saveAll()
    def saturationLess(self):
        print('here')
        self.opts.saturation*=0.9
        print('SATURATION '+str(self.opts.saturation))
        self.initUpdateResourceImgs()
        self.saveAll()
    def growWindow(self):
        self.changeWindowHeight(+1)
    def shrinkWindow(self):
        self.changeWindowHeight(-1)
    def reSharp(self,delta):
        self.opts.sharp+=delta
        if self.opts.sharp>4:
            self.opts.sharp=4
            print('MAX ALLOWED SHARPNESS, YOU ARE AT RISK OF DAMAGING YOUR SCREEN !!!!')
        if self.opts.sharp<0:
            self.opts.sharp=0
            print('MAX SOFTNESS/ANTIALIAS, NO FURTHER POSSIBLE')
        print('SHARPNESS '+str(self.opts.sharp)     )
        self.initUpdateResourceImgs()       
        self.saveAll()
    def sharpMore(self):
        self.reSharp(+0.1)
        self.saveAll()
    def sharpLess(self):
        self.reSharp(-0.1)
        self.saveAll()


    # PANEL MENU / EDITING FUNCTIONS #####################################################################

    #right click menus
    def contextMenuEvent(self, event):
        #dont display contextmenu while moving combobutton. Click should then
        #stop the moving operation instead (in mouseReleaseEvent):
        if self.moveComboButtonInProgress:return
        #display different menus for different buttons, always display 'configure panel'
        b=self.childAt(event.pos())#these are picbuttons of various kinds
        quitpanel=restartpanel=pickdrawerfile=deletebutton=insertbutton=0
        reposition=helpme=clearbutton=movebutton=deletedrawer=newdrawer=minimize=installicon=0
        chooser=[]
        menu = QtWidgets.QMenu(self)
        # a button's menu has that button's items; Restart/Quit only on the panel itself
        # (its handles, borders and background, and the handle's panel menu)
        #self.positionBottomCenter()
        if getattr(b,'isWorkspaceButton',False):
            # workspace button: its name, colour and favorite qubes (WorkspaceMenu.py)
            import WorkspaceMenu
            WorkspaceMenu.add_items(menu,self,b.workspacenr)
            menu.addSeparator()
            configure = menu.addAction('Settings')
            helpme = menu.addAction('Help')
        elif getattr(b,'isLockButton',False):
            b.menuItems(menu)       # Lock now, Inhibit screensaver (LockButton.py)
            menu.addSeparator()
            configure = menu.addAction('Settings')
            helpme = menu.addAction('Help')
        elif getattr(b,'isLauncher',False):
            vbox=b.parent()
            if hasattr(b,'setDesktopEntry'):
                # pick this button's app from the Qubes menus (filled when first opened)
                choose = menu.addMenu('Choose Application')
                def fill(choose=choose):
                    if not chooser:
                        import QubesMenu
                        chooser.extend(QubesMenu.chooser_menus(choose))
                choose.aboutToShow.connect(fill)
                menu.addSeparator()
            insertbutton= menu.addAction('New')
            movebutton = menu.addAction('Move')
            clearbutton = menu.addAction('Show empty')
            deletebutton = menu.addAction('Delete button')
            menu.addSeparator()
            configure = menu.addAction('Settings')
            helpme = menu.addAction('Help')
        elif getattr(b,'isDrawer',False):
            deletedrawer= menu.addAction('Hide drawer')
            pickdrawerfile = menu.addAction('Pick drawer file')
            newdrawer = menu.addAction('New drawer')
            dfile=getattr(b,'drawerfile',None)     # empty arrows have none
            if dfile and os.path.isfile(dfile):
                menu.addSeparator()
                hasslot=self.drawerHasInstallIcon(dfile)
                installicon=menu.addAction('Remove Install Icon' if hasslot else 'Add Install Icon')
                installicon.setEnabled(hasslot or os.path.isfile(DrawerMod.INSTALL_ICON))
            menu.addSeparator()
            configure = menu.addAction('Settings')
            helpme = menu.addAction('Help')
        else:
            restartpanel = menu.addAction('Restart')
            quitpanel = menu.addAction('Quit')
            menu.addSeparator()
            minimize = menu.addAction('Minimize')
            reposition = menu.addAction('Re-position')
            menu.addSeparator()
            configure = menu.addAction('Settings')
            helpme = menu.addAction('Help')
        action = menu.exec_(self.mapToGlobal(event.pos()))
        picked = action.property('desktop') if (chooser and action is not None) else None
        menu.deleteLater()   # with it the Choose Application tree (a menu per qube)
        if picked:
            # only the Choose Application entries carry a .desktop file
            b.setDesktopEntry(picked)
            if getattr(b,'favKind',None):
                # the new app may give the button a role (CDE Apps: web browser, ...) or
                # take it away: its mark and tooltip now, not at the next refresh
                try:
                    import Favorites
                    b.refreshFavorite(Favorites.current_workspace())
                except Exception as e:
                    print('favorite qubes: '+repr(e))
            return
        if action == minimize:
            self.minimizePanel()
        if action == reposition:
            self.positionBottomCenter()
        if action == restartpanel:
            self._releaseTray(); restartPanel()
        if action == quitpanel:
            self._releaseTray(); exitProgram()
        if action == helpme:
            self.openHelpDialog()
        if action == configure:
            self.openConfigDialog()
        if action == deletebutton:
            self.deleteComboButton(vbox)
        if action == clearbutton :
            self.clearComboButtonLauncher(b)
        if action == insertbutton:
            self.insertComboButtonAfter(vbox)
        if action == movebutton:
            self.moveComboButton(vbox)
        if action == deletedrawer:
            self.deleteDrawerButton(b)
        if action == installicon:
            self.setDrawerInstallIcon(b.drawerfile, not self.drawerHasInstallIcon(b.drawerfile))
        if action == newdrawer:
            self.newDrawerButton(b,self.newDrawerFile())
            #self.newDrawerButton(b)
        if action == pickdrawerfile:
            picked=self.pickDrawerFile()
            if picked:
                self.newDrawerButton(b,picked)

    # top-right button: collapse to a thin strip at the bottom edge with the tray as a
    # one-row bump in the middle (PanelStrip.py); its right end restores the panel
    def minimizePanel(self):
        if getattr(self,'_folding',False): return
        self._peek=False
        self.closeAllDrawers()
        from PanelStrip import PanelStrip, FoldOverlay
        if getattr(self,'strip',None) is None:
            self.strip=PanelStrip(self)
            tray=self.trayArea.tray if getattr(self,'trayArea',None) is not None else None
            if tray is not None:
                tray.changed.connect(lambda: self.strip.isVisible() and not getattr(self,'_folding',False) and self.strip.relayout())
        # fold: the panel (a snapshot with its frame intact) folds down into the strip,
        # then the tray bump slides up out of it
        self._foldpm=self._grabPanel()
        ov=self._overlay()
        ov.setup(self._foldpm,self._topBorder(),self.x(),self.y()+self.height())
        ov.setH(self.height()); ov.show()
        self.hide()
        self._foldAnim(ov.setH,self.height(),PanelStrip.STRIP,self._finishFold,180)

    def _overlay(self):
        from PanelStrip import FoldOverlay
        if getattr(self,'_foldov',None) is None:
            self._foldov=FoldOverlay()
        return self._foldov

    def _topBorder(self):
        try: return max(1,int(Globals.IMG['bordertopsquareunfocussed'].img.height()*Globals.scalefactor))
        except Exception: return 4

    def _grabPanel(self):
        # from the screen, so the tray icons (other programs' windows) are in it
        pm=QtWidgets.QApplication.primaryScreen().grabWindow(int(self.winId()))
        if pm.isNull() or pm.width()!=self.width() or pm.height()!=self.height():
            pm=self.grab()
        return pm

    def _foldAnim(self,stepfn,start,end,done,ms):
        self._folding=True
        anim=QtCore.QVariantAnimation(self)
        anim.setStartValue(float(start)); anim.setEndValue(float(end)); anim.setDuration(ms)
        anim.setEasingCurve(QtCore.QEasingCurve.InOutQuad)
        anim.valueChanged.connect(lambda v: stepfn(v))
        def fin():
            self._folding=False
            done()
        anim.finished.connect(fin)
        self._foldanim=anim
        anim.start()

    def _finishFold(self):
        tray=self.trayArea.tray if getattr(self,'trayArea',None) is not None else None
        self.strip.relayout()
        if tray is not None:
            tray.move_to(self.strip)
            self.strip.relayout()
        h=self.strip.bumpHeight()
        if h: self.strip.setRise(0)
        self.strip.show()
        self._overlay().hide()
        QtCore.QTimer.singleShot(500,partial(WorkspaceFuncs.setWindowSticky,Globals.EXECUTABLE))
        if h:
            self._foldAnim(self.strip.setRise,0,h,self.strip.relayout,120)

    def restoreFromStrip(self,peek=False):
        if getattr(self,'_folding',False): return
        if getattr(self,'strip',None) is None or not self.strip.isVisible(): return
        # peek (hover): fold back on its own once the pointer has left the panel
        self._peek=peek
        strip=getattr(self,'strip',None)
        h=strip.bumpHeight() if strip is not None and strip.isVisible() else 0
        # unfold: the bump slides down into the strip, then the panel unfolds out of it
        if h:
            self._foldAnim(strip.setRise,h,0,self._finishUnfold,120)
        else:
            self._finishUnfold()

    def _finishUnfold(self):
        from PanelStrip import PanelStrip
        tray=self.trayArea.tray if getattr(self,'trayArea',None) is not None else None
        if tray is not None:
            tray.move_to(self.trayArea)
            self.trayArea.relayout()
        self.hbox.calcSetLayout()
        self.adjustWidthToMainWidget()
        self.positionBottomCenter()
        pm=getattr(self,'_foldpm',None)
        if pm is None or pm.width()!=self.width() or pm.height()!=self.height():
            pm=self.grab()          # panel changed size meanwhile: Qt's own rendering
        ov=self._overlay()
        ov.setup(pm,self._topBorder(),self.x(),self.y()+self.height())
        ov.setH(PanelStrip.STRIP); ov.show()
        if getattr(self,'strip',None) is not None:
            self.strip.hide()
        def done():
            self.restorePanel()
            if getattr(self,'_peek',False) and not getattr(self.opts,'panelsticky',False):
                self._peekOut=0
                if getattr(self,'_peekTimer',None) is None:
                    self._peekTimer=QtCore.QTimer(self)
                    self._peekTimer.timeout.connect(self._peekCheck)
                self._peekTimer.start(300)
            if tray is not None:
                self.trayArea.relayout()
            QtCore.QTimer.singleShot(50,ov.hide)
            QtCore.QTimer.singleShot(500,partial(WorkspaceFuncs.setWindowSticky,Globals.EXECUTABLE))
        self._foldAnim(ov.setH,PanelStrip.STRIP,self.height(),done,180)

    def _peekCheck(self):
        """While peeking: fold back after ~10 s with the pointer outside the panel and its
        drawers, and no menu open."""
        if not getattr(self,'_peek',False) or not self.isVisible() or getattr(self.opts,'panelsticky',False):
            self._peek=False
            self._peekTimer.stop(); return
        if getattr(self,'_folding',False) or QtWidgets.QApplication.activePopupWidget() is not None:
            self._peekOut=0; return
        pos=QtGui.QCursor.pos()
        inside=self.frameGeometry().adjusted(0,-6,0,0).contains(pos) or \
            any(d.isVisible() and d.frameGeometry().contains(pos) for d in Drawer.instancelist)
        self._peekOut=0 if inside else self._peekOut+1
        if self._peekOut>=34:        # ~10 s outside
            self._peekTimer.stop()
            self.minimizePanel()

    def _releaseTray(self):
        if getattr(self,'trayArea',None) is not None and self.trayArea.tray is not None:
            self.trayArea.tray.release()

    # top-left button (and the strip's left end): the panel's window menu, CDE style
    def showPanelMenu(self,pos=None,above=False):
        menu=QtWidgets.QMenu(self)
        minimized=getattr(self,'strip',None) is not None and self.strip.isVisible()
        toggle=menu.addAction('Restore' if minimized else 'Minimize')
        windows=menu.addAction('Window List...')
        menu.addSeparator()
        configure=menu.addAction('Settings...')
        helpme=menu.addAction('Help')
        menu.addSeparator()
        restart=menu.addAction('Restart Panel')
        quitp=menu.addAction('Quit Panel')
        if pos is None:
            pos=QtGui.QCursor.pos()
        if above:
            pos=QtCore.QPoint(pos.x(),pos.y()-menu.sizeHint().height())
        action=menu.exec_(pos)
        menu.deleteLater()
        if action==toggle:
            self.restoreFromStrip() if minimized else self.minimizePanel()
        elif action==windows:
            self.showWindowList()
        elif action==configure:
            self.openConfigDialog()
        elif action==helpme:
            self.openHelpDialog()
        elif action==restart:
            self._releaseTray(); restartPanel()
        elif action==quitp:
            self._releaseTray(); exitProgram()

    def restorePanel(self):
        self.showNormal()
        self.hbox.calcSetLayout()
        self.adjustWidthToMainWidget()
        self.positionBottomCenter()
        self.activateWindow()
        self.raise_()

    # restartPanel moved to process_launch.py (Phase 4); imported at top.


    def openHelpDialog(self):
        try: 
            self.helpDialog.close()
            self.helpDialog.setParent(None)
        except: pass
        self.helpDialog=HelpDialog(self)
        self.helpDialog.show()

    def openConfigDialog(self):
        try: 
            self.configDialog.close()
            self.configDialog.setParent(None)
        except: pass
        self.configDialog=ColorDialog(self)
        self.configDialog.show()

    def test(self):
        #necessary for cProfile
        QtCore.QCoreApplication.quit()
        

    def clearComboButtonLauncher(self,b):
        b.imgicon = QtGui.QPixmap(Globals.emptyxpm)
        b.desktopentrypath=''
        b.command=''
        b.fileicon=''
        b.update()
        b.setToolTip('')
        self.saveAll()
    def deleteDrawerButton(self,b):
        bnew = PicButtonToggle('drawerbuttonempty','drawerbuttonempty','empty',self.opts,b.parent())
        bnew.isDrawer=True
        bnew.show()
        #the enclosing vbox also carries reference to the drawerfile
    #hier
        bnew.parent().drawerfile='NODRAWER'
        self.stackWidgetAfter(b,bnew)
        b.setParent(None)
        bnew.parent().initAfterFilling()
        self.postMutateComboButtons()
        self.saveLayout()
    def moveComboButton(self,vbox): 
        self.moveComboButtonInProgress=True
        self.movingComboButton=vbox
        self.setMouseTracking(True)
        self.setAllEnabled(False)
        b=vbox.findChildren(PicButtonCommandLauncher1)[0]
        #display picbutton icon faded and leftright arrows on top
        b.displayArrows=True
        b.update()
    #move the movingComboButton to position after vboxto
    #todo use 'stackBefore' (didnt know it existed) 
        #no: not availble for 'picbutton'
    def moveComboButtonAfter(self,vboxto):
        C=self.hbox.children()
        vbox=self.movingComboButton
        vbox.raise_()
        self.postMutateComboButtons()
        C=self.hbox.children()
        ixto=C.index(vboxto)
        for i in range(ixto+1,len(C)-1):
            C[i].raise_()
        self.postMutateComboButtons()
    def moveComboButtonBefore(self,vboxto):
        C=self.hbox.children()
        vbox=self.movingComboButton
        vbox.raise_()
        self.postMutateComboButtons()
        C=self.hbox.children()
        ixto=C.index(vboxto)
        for i in range(ixto,len(C)-1):
            C[i].raise_()
        self.postMutateComboButtons()
    #0 1 2 3 (4) 5 ... N-1
    #<-lower()   raise_()->
    #insert new combobutton after given vbox
    #todo use same here, in reading from file to make dynamic read possible
    def insertComboButtonAfter(self,vbox):
        self.insertComboButton(self.opts,'','')
        C=self.hbox.children()
        #new combobutton was pasted at end (N-1)
        cn=C[len(C)-1]
        # the panel's buttons are native X windows (the tray makes them so). A new one
        # must get the same format as its neighbours: a translucent one created now gets
        # a 32-bit window among 24-bit ones, which shows stale pixels, not its contents
        wh=vbox.windowHandle()
        if wh is not None:
            cn.setAttribute(QtCore.Qt.WA_TranslucentBackground,wh.format().hasAlpha())
        cn.show()
        #index after of the vbox that was right clicked on
        ix=C.index(vbox)+1
        #move the new one by 'raising' the ones that should be to the right of it
        for i in range(ix,len(C)-1):
            C[i].raise_()
        self.postMutateComboButtons()
    def deleteComboButton(self,vbox):
        vbox.setParent(None) #delete NOW 
        self.postMutateComboButtons()
    #recalculate positions etc after insert/remove/move combobuttons
    def postMutateComboButtons(self):
        self.closeAllDrawers()#the easy way out
        self.hbox.initAfterFilling()
        self.adjustWidthToMainWidget()
        self.positionBottomCenter()
        self.rescaleDrawers()
        self.positionDrawers()
        self.saveAll()   # New / Delete / Move (debounced; Restart/Quit flush it)

    def mouseMoveEvent(self, event):
        #moveComboButton has started
        if self.moveComboButtonInProgress:
            curChild=self.childAt(event.pos())
            if curChild==None:return
            #offset of mousepointer in current child coordinates
            dx=event.pos().x()-curChild.parent().x()
            ccw=curChild.parent().width()
            if dx<ccw/2.0: putBefore=True
            else: putBefore=False
            #make sure curChild.parent is vbox
            curvbox=curChild.parent()
            if isinstance(curvbox,VBox):
                #if mouse ends up on the moving child itself after move, do nothing
                if curvbox==self.movingComboButton:return
                if curvbox.isComboButton:
                    if putBefore: self.moveComboButtonBefore(curvbox)
                    else: self.moveComboButtonAfter(curvbox)
                #dont move the movingComboButton into the pager
                elif curvbox.isLeftPagerSpacer:
                    if putBefore: self.moveComboButtonBefore(curvbox)
                elif curvbox.isRightPagerSpacer:
                    if not putBefore: self.moveComboButtonAfter(curvbox)
            
    #end the move combobutton operation by left click
    def mouseReleaseEvent(self,event):  
        if self.moveComboButtonInProgress:
            self.setMouseTracking(False)
            self.setAllEnabled(True)
            #this doesnt work if the mouse is released on a neighbouring combubut:
            #b=self.childAt(event.pos())#these are picbuttons of various kinds
            #so use the stored movingComboButton instead
            b=self.movingComboButton.findChildren(PicButtonCommandLauncher1)[0]
            b.displayArrows=False
            b.update()
            #because things are getting mixed up a bit this placement is pretty critical: (last)
            self.moveComboButtonInProgress=False
            #for w in self.findChildren(QtGui.QLabel):w.pmUp()
        else:
            super(CdePanel, self).mouseReleaseEvent(event)

    def pickDrawerFile(self):
    #def pickDrawerFile(self,b):
        drawerdir=Globals.drawerdir
        # PyQt5 returns (filename, filter); an empty filename means the dialog was cancelled
        fname = QtWidgets.QFileDialog.getOpenFileName(self, 'Open file', drawerdir,"Drawers (*)")[0]
        if not fname or not os.path.isfile(fname):
            return None
        drawerfile=os.path.normpath(os.path.join(drawerdir,fname))
        #drawertitle=os.path.basename(drawerfile)
        return drawerfile
        #b.setToolTip(drawertitle)
        #b.drawerfile=drawerfile
        #b.parent().drawerfile=drawerfile
        #self.saveLayout()
    #hiery debug this
    # the drawer's "Install Icon" drop slot (Drawer.INSTALL_ICON), on or off; an open
    # drawer is changed live (it rewrites its file when it closes), a closed one in its file
    def drawerHasInstallIcon(self,drawerfile):
        for d in Drawer.instancelist:
            if d.drawerfile==drawerfile:
                return d.hasInstallIcon()
        try:
            with open(drawerfile,encoding='utf-8') as f:
                return any(DrawerMod.isInstallIcon(l.strip()) for l in f)
        except OSError:
            return False
    def setDrawerInstallIcon(self,drawerfile,on):
        for d in Drawer.instancelist:
            if d.drawerfile==drawerfile:
                d.setInstallIcon(on)
                return
        try:
            with open(drawerfile,encoding='utf-8') as f:
                lines=[l.strip() for l in f if l.strip() and not DrawerMod.isInstallIcon(l.strip())]
            if on:
                lines.append(DrawerMod.INSTALL_ICON)
            with open(drawerfile,'w',encoding='utf-8') as f:
                f.write(''.join(l+'\n' for l in lines))
        except OSError as e:
            print('drawer file '+drawerfile+': '+str(e))
    def newDrawerFile(self):
        drawerdir=Globals.drawerdir
        #was: ls -v {drawerdir}/Drawer*  then touch the next number. Now pure
        #Python: highest existing DrawerN + 1 (also fixes the crash when none exist).
        existing=glob.glob(os.path.join(drawerdir,'Drawer*'))
        nums=[int(m.group(1)) for f in existing
              for m in [re.search(r'Drawer(\d+)$', os.path.basename(f))] if m]
        N=(max(nums)+1) if nums else 1
        newdrawerfile=os.path.join(drawerdir,'Drawer'+str(N))
        print(newdrawerfile)
        open(newdrawerfile,'a',encoding='utf-8').close()   # touch
        return newdrawerfile
    def newDrawerButton(self,b,drawerfile):
    #def newDrawerButton(self,b):
        #drawerfile=self.newDrawerFile()
        #todo maybe better store this in thebutton but is used in savelayout
        #initially set in insertComboButton
        #this doesnt replace the original but just adds one
        bnew = PicButtonToggle('drawerbuttonclosed','drawerbuttonpressed','empty',self.opts,b.parent())
        bnew.isDrawer=True
        drawertitle=os.path.basename(drawerfile)
        bnew.setToolTip('Drawer: '+drawertitle)
        bnew.drawerfile=drawerfile
        bnew.openfun=partial(self.openDrawer,bnew)
        bnew.clicked.connect(bnew.openfun)
        bnew.show()
        self.stackWidgetAfter(b,bnew)
        b.setParent(None)
        bnew.parent().initAfterFilling()
        #the enclosing vbox also carries reference to the drawerfile
        bnew.parent().drawerfile=drawerfile
        #for some reason this provides the magick prevent some drawing artefacts
        #   aha: the button with drawer arrow on it is a bit wider than the empty one
        #   so the total width of the hbox changes/has to be re-inited
        self.postMutateComboButtons()
        self.saveAll()
        self.openDrawer(bnew)
        bnew.setChecked(True)
        print(bnew.drawerfile)
    #move widget 'wmove' to  place after 'w' in stacking order
    #first put wmove on top, then move the other ones on top until wmove ends up at the right position
    def stackWidgetAfter(self,w,wmove):
        C=w.parent().children()
        wmove.raise_()
        C=w.parent().children()
        ix=C.index(w)
        for i in range(ix+1,len(C)-1): C[i].raise_()
        

    # THE WIDGLETS WIDGETS ###########################################################################

    #maybe pmut in classes later or something
    #just use this, shorthand for now Create a vbox parented to hbox, then create buttons parented
    #to the vbox Afterwards set the summed sizes and such by calling initAfterFilling Note that each
    #picbutton and receive entire initing from the parent this way but for now it suffices
    def insertRightHandle(self,opts):
       self.vbox = VBox(self.hbox)
       self.vbox.setToolTip('Try ctrl- and shift-mousewheel')
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       b = PicButton('handlerightbutton','handlerightbutton','empty',opts,self.vbox)
       b.setToolTip('Minimize the panel to a strip')
       b.clicked.connect(self.minimizePanel)
       b = PicButton('handlerightmiddle','handlerightmiddle','empty',opts,self.vbox)
       b.clicked.connect(self.showWindowList)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    # system tray matrix left of the workspace buttons (opts.systray)
    def insertSysTray(self,opts):
       from SysTray import TrayArea
       self.vbox = VBox(self.hbox)
       self.vbox.isSysTray=True
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       self.trayArea = TrayArea(opts,self,self.vbox)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
       QtCore.QTimer.singleShot(500,self.trayArea.start)
    def trayResized(self):
       self.trayArea.parent().reScaleAndPosition()
       self.hbox.initAfterFilling()
       self.adjustWidthToMainWidget()
       self.positionBottomCenter()
       self.positionDrawers()
       self.trayArea.relayout()
    def insertLeftPagerSpacer(self,opts):
       self.vbox = VBox(self.hbox)
       self.vbox.isLeftPagerSpacer=True
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       b = PicButton('pagerspacerleftdrawer','pagerspacerleftdrawer','empty',opts,self.vbox)
       b = PicButton('pagerspacerleftlauncher','pagerspacerleftlauncher','empty',opts,self.vbox)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    def insertRightPagerSpacer(self,opts):
       self.vbox = VBox(self.hbox)
       self.vbox.isRightPagerSpacer=True
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       b = PicButton('pagerspacerrightdrawer','pagerspacerrightdrawer','empty',opts,self.vbox)
       b = PicButton('pagerspacerrightlauncher','pagerspacerrightlauncher','empty',opts,self.vbox)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    def insertLeftHandle(self,opts):
       self.vbox = VBox(self.hbox)
       self.vbox.setToolTip('Ctrl-Mousewheel:resize, Shift-Mousewheel: sharpen ')
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       b = PicButton('handleleftbutton','handleleftbutton','empty',opts,self.vbox)
       b.setToolTip('Panel menu')
       b.clicked.connect(lambda _=False, btn=b: self.showPanelMenu(btn.mapToGlobal(QtCore.QPoint(0,0)),above=True))
       b = PicButton('handleleftmiddle','handleleftmiddle','empty',opts,self.vbox)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    def insertLeftBorder(self,opts):
       self.vbox = VBox(self.hbox)
       b = PicButton('borderlefttopunfocussed','borderleftunfocussed','empty',opts,self.vbox)
       b = PicButton('borderleftunfocussed','borderleftunfocussed','empty',opts,self.vbox)
       b = PicButton('borderleftbottomfocussed','borderleftbottomfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    def insertRightBorder(self,opts):
       self.vbox = VBox(self.hbox)
       b = PicButton('borderrighttopunfocussed','borderrighttopunfocussed','empty',opts,self.vbox)
       b = PicButton('borderrightunfocussed','borderrightunfocussed','empty',opts,self.vbox)
       b = PicButton('borderrightbottomunfocussed','borderrightbottomunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    def insertLockButton(self,opts):
       self.vbox = VBox(self.hbox)
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       from LockButton import LockButton    # right click: lock now / inhibit screensaver
       b = LockButton('lockwithbg','lockwithbgpressed',self.opts.lockbuttoncommand,opts,self.vbox)
       from PanelStrip import PinButton
       self.pinButton = PinButton(self,opts,self.vbox)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
    def insertExitButton(self,opts):
       self.vbox = VBox(self.hbox)
       b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
       #b = PicButtonCommand('hddlight','hddlight','empty','',opts,self.vbox)
       # mirrors the lock/pin column left of the pager (PagerColumn.py): keyboard flag
       # level with the lock, EXIT with the pin, the busy light just above EXIT
       import PagerColumn
       busy = PagerColumn.BusyCell(Globals.blinkerList,'hddlightempty','hddlightempty',opts,self.vbox)
       exitb = ExitButton('exitbutton','exitbuttonpressed','',self.opts.exitbuttoncommand,opts,self.vbox)
       b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
       self.vbox.initAfterFilling()
       flag = None
       if getattr(self.opts,'kbdflag',True):
           try:
               import KbdLayout
               flag = self.kbdFlag = KbdLayout.KbdFlag(self,self.vbox)
           except Exception as ex:
               print('keyboard flag: '+repr(ex))
       self.pagerColumn = PagerColumn.Column(self.vbox,busy,exitb,flag)

    def insertComboButton(self,opts,desktopentrypath,drawerfile):
        #b = PicButtonToggle('drawerbuttonempty','drawerbuttonempty','empty',opts,self.vbox)
        self.vbox = VBox(self.hbox)
        self.vbox.desktopentrypath=desktopentrypath
        self.vbox.drawerfile=drawerfile
        self.vbox.isComboButton=True
        #top edge:
        b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
        #IF DRAWERFILE GIVEN AND IT EXISTS, ADD A DRAWER BUTTON
        #drawer:
        if os.path.isfile(drawerfile):
            b = PicButtonToggle('drawerbuttonclosed','drawerbuttonpressed','empty',opts,self.vbox)
            b.isDrawer=True
            drawertitle=os.path.basename(drawerfile)
            b.setToolTip('Drawer: '+drawertitle)
            b.drawerfile=drawerfile
            b.openfun=partial(self.openDrawer,b)
            b.clicked.connect(b.openfun)
        else:
            #else add en empty drawer button
            b = PicButtonToggle('drawerbuttonempty','drawerbuttonempty','empty',opts,self.vbox)
            b.isDrawer=True
        #LAUNCHER WITH ICON:
        b = PicButtonCommandLauncher1('launcher','launcherpressed',desktopentrypath,opts,self.vbox)
        b.isLauncher=True
        b.favKind='launcher'      # file manager / terminal / browser follow favorite qubes
        #bottom edge:
        b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
        self.vbox.initAfterFilling()
        #sizes are fixed by size of resource image (1st/2nd arg) see Sprites.py

    def insertDate(self,opts,desktopentrypath,drawerfile):
        self.vbox = VBox(self.hbox)
        self.vbox.desktopentrypath=desktopentrypath
        self.vbox.drawerfile=drawerfile
        self.vbox.isDate=True
        b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
        #IF DRAWERFILE GIVEN AND IT EXISTS, ADD A DRAWER BUTTON
        if os.path.isfile(drawerfile):
            b = PicButtonToggle('drawerbuttonclosed','drawerbuttonpressed','empty',opts,self.vbox)
            b.isDrawer=True
            drawertitle=os.path.basename(drawerfile)
            b.setToolTip('Drawer: '+drawertitle)
            b.drawerfile=drawerfile
            b.openfun=partial(self.openDrawer,b)
            b.clicked.connect(b.openfun)
        else:
            #else add en empty drawer button
            b = PicButtonToggle('drawerbuttonempty','drawerbuttonempty','empty',opts,self.vbox)
            b.isDrawer=True
        #IF DESKTOPENTRYPATH GIVEN AND IT EXISTS:
        if os.path.isfile(desktopentrypath):
            d=DesktopEntry.DesktopEntry(desktopentrypath)
            iconnamenoext=d.getIcon()
            icon=findIconFromName1(iconnamenoext)
            command=d.getExec()
        else:
            icon=''
            command=''

        b = PicButtonDate('launcher','launcherpressed',desktopentrypath,opts,self.vbox)

        b.isLauncher=True
        b.favKind='date'
        b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
        self.vbox.initAfterFilling()

    def insertClock(self,opts,desktopentrypath,drawerfile):
        #b = PicButtonToggle('drawerbuttonempty','drawerbuttonempty','empty',opts,self.vbox)
        self.vbox = VBox(self.hbox)
        self.vbox.desktopentrypath=desktopentrypath
        self.vbox.drawerfile=drawerfile
        #self.vbox.isComboButton=True
        self.vbox.isClock=True
        b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
        #IF DRAWERFILE GIVEN AND IT EXISTS, ADD A DRAWER BUTTON
        if os.path.isfile(drawerfile):
            b = PicButtonToggle('drawerbuttonclosed','drawerbuttonpressed','empty',opts,self.vbox)
            b.isDrawer=True
            drawertitle=os.path.basename(drawerfile)
            b.setToolTip('Drawer: '+drawertitle)
            b.drawerfile=drawerfile
            b.openfun=partial(self.openDrawer,b)
            b.clicked.connect(b.openfun)
        else:
            #else add en empty drawer button
            b = PicButtonToggle('drawerbuttonempty','drawerbuttonempty','empty',opts,self.vbox)
            b.isDrawer=True
        #IF DESKTOPENTRYPATH GIVEN AND IT EXISTS:
        if os.path.isfile(desktopentrypath):
            d=DesktopEntry.DesktopEntry(desktopentrypath)
            #hierx niet meer nodig
            iconnamenoext=d.getIcon()
            icon=findIconFromName1(iconnamenoext)
            command=d.getExec()
        else:
            icon=''
            command=''

        b = PicButtonClock('launcher','launcherpressed',desktopentrypath,opts,self.vbox)

        b.isLauncher=True
        b.favKind='clock'
        b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
        self.vbox.initAfterFilling()

    # CPU meter: the busiest qube right now (xentop), click opens Qubes Top (PerfMeter.py)
    def insertPerfMeter(self,opts):
        from PerfMeter import PerfMeter
        self.vbox = VBox(self.hbox)
        self.vbox.isPerfMeter=True
        vbox=self.vbox
        b = PicButton('bordertopsquareunfocussed','bordertopsquareunfocussed','empty',opts,self.vbox)
        # inert slot above the meter: the layout keeps no drawer for it ('perfmeter NOAPP NODRAWER')
        b = PicButton('drawerbuttonempty','drawerbuttonempty','empty',opts,self.vbox)
        cmd=os.path.expanduser(getattr(opts,'perfmeterCommand','') or '')
        meter = PerfMeter('launcher','launcherpressed',opts,self.vbox,
                          launch_cmd=[cmd] if cmd and os.path.isfile(cmd) else [])
        meter.on_style_changed = lambda style: self.saveAll()
        def more(menu, vbox=vbox):
            remove=menu.addAction('Remove from Panel')
            remove.triggered.connect(lambda: (meter.shutdown(), self.deleteComboButton(vbox),
                                              vbox.deleteLater(), self.saveAll()))
            menu.addAction('Panel Settings...').triggered.connect(self.openConfigDialog)
        meter.on_context_menu = more
        self.perfMeter = meter
        b = PicButton('borderbottomsquareunfocussed','borderbottomsquareunfocussed','empty',opts,self.vbox)
        self.vbox.initAfterFilling()

    def insertWorkspaceButtons(self,opts):
            #if i do 'import WorkspaceFuncs' the funcs inside can be accessed, globals like WorkspaceFuncs.setNumberOfWorkspaces etc
        WorkspaceFuncs.setNumberOfWorkspaces(opts.nworkspaces)
            #to be sure that correct number is set, get actual number of workspaces. (hmm)
            #that doesnt work for some reason so.. yes. 
            #nworkspaces=WorkspaceFuncs.getLastWorkspace()
        nworkspaces=self.opts.nworkspaces
        currentworkspace=WorkspaceFuncs.getCurrentWorkspace()
        workspacenr=0
            #workspacebuttons are inserted an columns of picbuttons stacked on top of eachother but they number, eg (n=6):
               #1  2  3
               #4  5  6
            #etc so calculate the workspace number per row
            #python style range 0,4 -> 0 1 2 3
        for column in range(0,nworkspaces//2):
                #TOP BUTTON #######################
            workspacenr=column+1
            workspacecolor=self.getWorkspaceColor(workspacenr)
            self.vbox = VBox(self.hbox)
            self.vbox.setToolTip('Mousewheel = switch workspace')
            b = PicButton("bordertopsquareunfocussed","bordertopsquareunfocussed","empty",opts,self.vbox)
            b = PicButton("pagerspacertop","pagerspacertop","empty",opts,self.vbox)
            #self.createWorkspaceIcon(workspacenr)
            #workspacebuttons in different cols are generated in 
            b = PicButtonWorkspace('pagerbutton'+str(workspacenr),'pagerbuttonpressed'+str(workspacenr),'',opts,self.vbox)
            b.isWorkspaceButton=True
                #buttons are bound to call to function to switch to specific number, but each button
                #needs to also know to which workspace it belongs, for updateWorkspaceButtons to be able to check if
                #a given button belongs to a given workspacenr and put it in up or down state
            b.setWorkspaceNr(workspacenr)
            b.clicked.connect(lambda checked=False, nr=workspacenr: WorkspaceFuncs.setCurrentWorkspace(nr))
            self.workspaceButtonList.append(b)
                #BOTTOM BUTTON ###################
            workspacenr=column+1+nworkspaces//2
            workspacecolor=self.getWorkspaceColor(workspacenr)
            #self.createWorkspaceIcon(workspacenr)
            b = PicButtonWorkspace('pagerbutton'+str(workspacenr),'pagerbuttonpressed'+str(workspacenr),'',opts,self.vbox)
            b.isWorkspaceButton=True
            b.setWorkspaceNr(workspacenr)
            b.clicked.connect(lambda checked=False, nr=workspacenr: WorkspaceFuncs.setCurrentWorkspace(nr))
            self.workspaceButtonList.append(b)
            b = PicButton("pagerspacerbottom","pagerspacerbottom","empty",opts,self.vbox)
            b = PicButton("borderbottomsquareunfocussed","borderbottomsquareunfocussed","empty",opts,self.vbox)
            self.vbox.initAfterFilling()

    # DRAWERS ##########################################################################

    #hmmm should this be in Drawer.py? todo
    def openDrawer(self,b): # b is the drawer button that opened drawer 
        X=self.x()#location of mainpanel on screen
        Y=self.y()
        #self.drawer = Drawer(b.drawerfile,self.opts) #b remembers the drawerfile corresponding to drawer that it opened
        #NOTE: ADDED 'SELF' HERE NOT FOR PARENTING, BUT BECAUSE DRAWER NEEDS REFERENCE TO MAIN WINDOW
        #'SELF' HERE IS NOT PASSED TO INIT OF QT SUPERCLASS
        # the drawer of a file manager / terminal / browser / calendar button lists the
        # workspace's favorite qubes' apps on top (Favorites.py)
        role=like=own=None
        for l in b.parent().findChildren(PicButtonCommandLauncher1):
            role=l.favRole
            if role:
                import Favorites
                like=Favorites.like_name(l.desktopentrypath)
                own=l.desktopentrypath
                break
        self.drawer = Drawer(b.drawerfile,self.opts,self,favRole=role,favLike=like,favOwn=own) #b remembers the drawerfile corresponding to drawer that it opened
        #self.drawer = Drawer(b.drawerfile,self.opts,self) #dit kan niet dan gaat ie hem parenten
        #store reference to button that was pressed into the drawer object for later reference 
        self.drawer.originatingbutton=b
        #store reference to main window to be able to for when drawer closes using keybinding, the 
        #drawerbutton state changes (can butt do this by itslelf?)todo
        self.drawer.mainwindow=self
        #must show before placing the drawer in the right location (otherwise move() doesnt work) 
        self.drawer.show()   
        #make drawerdialog line up with drawer button in main window and get screenlocation
        x0,y0=self.positionDrawer(self.drawer)
        #store thes positions for if drawer gets new items dropped into them, it moves. Positioin needs to
        #be restored be able to later. Remember these are TOP LEFT of original drawer position. 
        #Better also store y of bottom of the drawer. This is where it needs to be fixed after size change later
        self.drawer.x0=x0
        self.drawer.y0=y0
        self.drawer.y0bottom=y0+self.drawer.height()
        #disconnect button and reconnect to now close drawer
        try: b.clicked.disconnect() 
        except Exception: pass
        #also store in button the function needed for closing, for later use
        b.closefun=partial(self.closeDrawer, self.drawer)
        b.clicked.connect(b.closefun)
    #drawer must be placed next to drawerbutton on main window that opened it. 
    #do this and return also position in screen coordinates
    def positionDrawer(self, drawer):
        b=drawer.originatingbutton
        p=b.parent()#a vbox (combobutton and such)
        x=p.x()#vbox location wrt main window (top left =0,0)
        X=self.x()#location of mainpanel on screen
        Y=self.y()
        x0=X+x#location of drawer on screen to line up with pressed drawer button b
        y0=Y-drawer.height()+3#location of drawer on screen
        drawer.move(x0,y0)
        drawer.activateWindow() #raise above main panel during move to sit on top of border
        return x0,y0
    def rescaleDrawers(self):
        alldrawers=Drawer.instancelist[:] 
        for drawer in alldrawers:
            drawer.positionEntriesAndResizeDrawer()
    def positionDrawers(self):
        alldrawers=Drawer.instancelist[:] 
        for drawer in alldrawers:
            self.positionDrawer(drawer)
    #maybe this should be in Drawer.py should close itself
    def closeDrawer(self,drawer):
        b=drawer.originatingbutton
        #save drawerfile in case new entries were dropped in
        drawer.saveDrawerFile()
        #close drawer window. should be cleaned up by python because no ref exists
        drawer.close() 
        #todo use .children() for this built in
        #remove from instancelist of drawers (used for updating all colors when changing palette)
        if drawer in Drawer.instancelist: Drawer.instancelist.remove(drawer)
        #set up drawer button for opening again
        #(why use 'try' again?>..... in case called twice?)
        try: b.clicked.disconnect() 
        except Exception: pass
        b.clicked.connect(b.openfun)
        #if closeDrawer is called from keyboard shortcut key, button doesnt go up by itself
        #so do explicitly. 
        b.setChecked(False)

    # HELPER FUNCTIONS #################################################################

    # exitProgram moved to process_launch.py (Phase 4); imported at top.

    #is this focus?
    def activateAllWindows(self):
        alldrawers=Drawer.instancelist[:] 
        for i in alldrawers:
            i.activateWindow()

    def showWindowList(self):
        if ewmh is None:
            return
        try:
            import WinTasks as WT
            currentws = WorkspaceFuncs.getCurrentWorkspace() - 1
            menu = QtWidgets.QMenu(self)
            window_actions = []
            # WT.snapshot: client windows minus docks/desktops/skip-taskbar and the panel's
            # own (dom0) windows, with the qube from _QUBES_VMNAME (set by the GUI daemon)
            for w in WT.snapshot():
                if w.desk is None or (w.desk != currentws and w.desk != WT.STICKY):
                    continue
                # the title is the qube's own text: clean it, and start every row with the
                # trusted qube name ([dom0] for dom0's windows) and its label colour
                title = WT.clean_title(w.title or w.cls or '')
                if len(title) > 60:
                    title = title[:57] + '...'
                label = '[%s] %s' % (w.vm or 'dom0', title)
                label = WT.elide_px(label, 360, menu.font())    # wide glyphs: bound pixels too
                label = ('\u25a1 ' if w.hidden else '\u25a0 ') + label.replace('&', '&&')
                action = menu.addAction(WT.row_icon(w), label)
                action.setProperty('x11win', int(w.wid))
                window_actions.append(action)
            if not window_actions:
                action = menu.addAction('(no windows)')
                action.setEnabled(False)
            pos = self.mapToGlobal(QtCore.QPoint(self.width() - 40, 0))
            pos.setY(pos.y() - menu.sizeHint().height())
            chosen = menu.exec_(pos)
            if chosen in window_actions:
                WT.window_action_chosen(chosen)
        except Exception as e:
            print('Window list error: ' + str(e))
    def closeAllDrawers(self):
        #first make new copy because Drawer.instancelist changes when closing drawers. Iterate over the copy 
        alldrawers=Drawer.instancelist[:] 
        for i in alldrawers: self.closeDrawer(i)


    #set mousetracking true/false for all children recursively
    #used when dragging /moving a combobutton around with the mouse
    def setMouseTracking(self, flag):
        def recursive_set(parent):
            for child in parent.findChildren(QtCore.QObject):
                try: child.setMouseTracking(flag)
                except: pass
                recursive_set(child)
        QtWidgets.QWidget.setMouseTracking(self, flag)
        recursive_set(self)
    #after a combobutton has been moved, the move operation can be stopped by a left mouse
    #click on the button. To prevent the associated app from being launched, all buttons have
    #to be temporarily disabled. Do this by adding an event filer to all children
    #setAllEnabled(true/false)
    def setAllEnabled(self, flag):
        def recursive_set(parent):
            for child in parent.findChildren(QtCore.QObject):
                try:
                    if flag: child.removeEventFilter(self)
                    else: child.installEventFilter(self)
                except:
                    pass
                recursive_set(child)
        recursive_set(self)

    def eventFilter(self,o,event):
        if event.type() == QtCore.QEvent.MouseButtonPress:
            return True
        return False
    #To move a combo button, mouse tracking is enabled on all children. Move the chosen combobutton here to follow the
    #mouse pointer, until mouse is clicked again.  When mouse is over left side of a combobutton, the butn to be moved is
    #inserted on the left, when it is on the right half, it is moved to the right.
    #initiate move combobutton operation. Move the vbox clicked on
        #set from contexgtmennu

    def setWorkspaceColor(self,N,colorset):
        self.opts.workspacecolors[N]=colorset
        #print(N)
        #print(colorset)
    #workspaces number from 1 to ... N not from 0 to N+1 or whatever 
    #return workspace color from opts or default value if none given
    def getWorkspaceColor(self,N):
        w=self.opts.workspacecolors
        if N>len(w)-1: c=self.opts.defaultworkspacecolor
        else: c=w[N]
        return c

    #see WorkspaceFuncs.py: Run
    def updateBlinkerList(self):
        # busy light: also stop for launches whose process has ended (in Qubes a qube
        # app's window belongs to the GUI daemon, never to the launched qvm-run), and
        # never blink longer than 30 s
        import time
        now=time.time()
        started=Globals.__dict__.setdefault('blinkerStarted',{})
        for pid in list(Globals.blinkerList):
            if not isinstance(pid,int): continue
            started.setdefault(pid,now)
            if now-started[pid]>30 or not os.path.exists('/proc/%d' % pid):
                Globals.blinkerList.remove(pid); started.pop(pid,None)
        wins = ewmh.getClientList()
        #print('-----------------')
        #print(Globals.blinkerList)
        for w in wins:
            #<class 'Xlib.display.Window'>(0x04600002)
            #[0] is kleine letters/[1] is hoofdletters (exec/name?)
            #print('w '+str(w))#__debug
            pid=ewmh.getWmPid(w)
            #print('pid '+str(pid))#__debug
            if pid in Globals.blinkerList: Globals.blinkerList.remove(pid)

    #try and find an application for browsing all available apps on the system
    #for freedesktop these are listed in /usr/share/applications. Just point a filemanager
    #to that location. Apps can then be dragged and dropped into the panel
    #new cdepanel-app-manager.desktop will be generated and put in configdir
    #this will launch the found filebrowser with /usr/share/applications, directory
    # findAppBrowser moved to process_launch.py (Phase 4); imported at top.



# CONFIG FILES AND SUCH ###################################################################



# config-dir / config-file discovery moved to config_discovery.py (Phase 4):
# findConfigDir / findConfigFile1 / cp_dir. Imported near the top of this file.

    
# MAIN PROGRAM #####################################################################
#errors before starting the panel
#this is shown befor tha panel starts so outside the raise/lower logic of trackMouseAndRaiseLower
Globals.errorMessageBox=None
def showErrorMessageBox (messages):
    messages='CDE/Motif Theme ERRORS\n'+messages+'\n\nCONTINUE AT OWN RISK :)'
    Globals.errorMessageBox = QtWidgets.QMessageBox()
    Globals.errorMessageBox.setIcon(QtWidgets.QMessageBox.Information)
    Globals.errorMessageBox.setText(messages)
    Globals.errorMessageBox.setWindowTitle("!!!CDE/Motif Theme ERRORS!!!")
    Globals.errorMessageBox.setStandardButtons(QtWidgets.QMessageBox.Ok)
    #exec start a new loop and doesnt return until win is closed
    #so do that here, dont continue until confirmed
    Globals.errorMessageBox.exec_()
    #Globals.errorMessageBox.show()
    return

#prepend ld_library_path root to search everywhere for use in pyinstaller. 
#have to use the convert installed on the system, including convert 
#in pyinstaller didnt work. But then also use the native libraries. 
#BUT those are not always installed in the same dirs, so just look in root /
#for using system installed libraries for external commands when opreating from pyinstaller env
Globals.ld_library_path="/lib:/lib64:/usr"
#hiery
def cmdExists(cmd):
    #test with --version appended so that if cmd exists and works, stdout is nonzero #and stderr is ''
    (stdout,stderr)=run_capture_oe([cmd, '--version'])
    if stdout:
        #sometimes there is some stderr info but not relevant so test for stdout first and if present, continue
        #.strip to remove newline because arguments have to be appended later
        return True
    else:
        return False

def convertVersion():
    try:
        (stdout,stderr)=run_capture_oe(['convert', '--version'])
        # Look for version in various possible formats
        match = re.search(r'Version:?\s*(\d+)', stdout) or \
                re.search(r'ImageMagick[^\d]*(\d+)', stdout) or \
                re.search(r'\b(\d+\.\d+\.\d+)\b', stdout)
        
        if match:
            # Get the first group and convert to int (taking only the major version if in x.y.z format)
            version_str = match.group(1).split('.')[0]
            return int(version_str)
        
        # Default to a recent version if we can't parse it'
        print("Warning: Could not determine ImageMagick version. Assuming version 7 or later.")
        return 7
        
    except Exception as e:
        print(f"Warning: Error getting ImageMagick version: {str(e)}")
        return 7  # Default to a recent version

def main():
    print('\nCDE/Motif Theme 1.5.3. Starting cdepanel ...')
    print('checking for some required executables...\n')
    errormessages=''
    if not cmdExists('convert'):
        errormessages="""
Required program 'convert' from package ImageMagick not found. /
Please do 'sudo apt install imagemagick' or look it up in your package manager. /
Without this cdepanel can't generate new icons and some backdrops won't display.
"""
    if not cmdExists('gtk-launch'):
        errormessages+="""
Required program 'gtk-launch' from package libgtk-3-0-dbg not found. /
Please do 'sudo apt install libgtk-3-0-dbg' or look it up in your package manager. /
 Without this package you may not be able to start apps by clicking the front panel.
        """
    if not cmdExists('orage'):
        # not worth a dialog at every start: the calendar button falls back to another
        # calendar app (PicButtonCommand.resolve_calendar_button_desktop_entry)
        print("Note: 'orage' not found; the calendar button uses another calendar app.")

    print(errormessages)

    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName('cdepanel')
    app.setApplicationDisplayName('CDE Panel')
    if hasattr(app, 'setDesktopFileName'):
        app.setDesktopFileName('cdepanel')
    app.setStyle("Gtk+") #app.setStyle("cde")
    import PopupKeys
    PopupKeys.install(app)   # Xfce shortcuts keep working while a panel menu is open
    #checks for required external progs
    if errormessages:
        showErrorMessageBox(errormessages)

    Globals.app=app

    Globals.distdir=''
    #when run from pyinstaller bundle, everything is unpacked to /tmp/_MEISblabla
    if hasattr(sys, '_MEIPASS'):
        Globals.distdir=sys._MEIPASS
    else:
        #path to cdepanel.py
        Globals.distdir=os.path.dirname(__file__)
    #dir containing everything in pyinstaller's 'imei' directory'
    #to be copied to various places in userhome
    Globals.cdethemedirsrc=''
    if hasattr(sys, '_MEIPASS'):
        Globals.cdethemedirsrc=os.path.normpath(os.path.join(sys._MEIPASS,'cdetheme'))
    else:
        Globals.cdethemedirsrc=os.path.abspath(os.path.normpath(os.path.join(os.path.dirname(__file__),'..')))
    #init some directories and such
    Globals.ncolorstosave=8
    Globals.ncolorsmax=8
    Globals.userhome=os.path.expanduser("~")
    Globals.themedir=os.path.normpath(os.path.join(Globals.userhome,'.themes/cdetheme'))
    Globals.configdir=findConfigDir()
    Globals.tmpdir=os.path.normpath(os.path.join(Globals.configdir,'tmp'))
    Globals.drawerdir=os.path.normpath(os.path.join(Globals.configdir,'drawers'))
    Globals.configfile=findConfigFile1()
    #note: for stand alone MotifColors.py palettes/ was moved to ~/.themes . But turns out not to
    #be convenient; if cdepanel is used without .themes, that dir is not installed. So keep palettes/
    #in ~/.config/CdePanel (or both for now convenience)
    Globals.palettedir=os.path.normpath(os.path.join(Globals.themedir,'palettes'))
    Globals.xpmdir=os.path.normpath(os.path.join(Globals.configdir,'xpm'))
    Globals.defaultxpm=os.path.normpath(os.path.join(Globals.xpmdir,'unknown.png'))
    Globals.emptyxpm=os.path.normpath(os.path.join(Globals.xpmdir,'emptyicon.png'))
    Globals.cache=os.path.normpath(os.path.join(Globals.configdir,'cache'))
    Globals.backdropdir=os.path.normpath(os.path.join(Globals.themedir,'backdrops'))
    #for hdd light
    Globals.blinkerList=[]


    Globals.convertversion=convertVersion()

    #init opts (options) for main panel. Loaded from default file pycdeconfig
    #note: the opts are passed down to PicButton.py objects, so they can set their backgrounds to the right colors
    mainopts=Opts() 
    mainopts.load(Globals.configfile)

    #todo change this
    #20221106 this must come after init, because of opts.font i believe
    Globals.font=mainopts.font
    Globals.fontStyle=mainopts.fontStyle
    Globals.fontSize=mainopts.fontSize
    #do via opts later
    Globals.greyicons=mainopts.greyicons

    cdepanel = CdePanel(mainopts)
    cdepanel.positionBottomCenter()
    #mainopts.save(Globals.configfile)
    cdepanel.show()
    Globals.cdepanel=cdepanel# oh.. yes i forgot


    sys.exit(app.exec_())

if __name__ == '__main__':

    main()




