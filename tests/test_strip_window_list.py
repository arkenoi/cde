# -*- coding: utf-8 -*-
#
# CDE / Motif Theme for XFCE & GTK
# Copyright (C) 2026 Alex Smirnoff
# SPDX-License-Identifier: MIT OR GPL-3.0-or-later
"""
The panel menu's "Window List..." (CdePanel.showPanelMenu) opens the list where
the menu was when the panel is folded into its strip; the panel itself is hidden
then, so the list's default place (the panel's right end) would be off screen.

CdePanel.showPanelMenu is taken from cdepanel.py with `ast` and run on a stand-in
panel, with QMenu.exec_ patched to pick "Window List...".

Run: QT_QPA_PLATFORM=offscreen python -m pytest -q tests/test_strip_window_list.py
"""
from __future__ import annotations

import ast
import os
import types

import pytest

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
SRC = os.path.join(SCRIPTS, "cdepanel.py")

pyqt = pytest.importorskip("PyQt5")
if not isinstance(vars(pyqt).get("__file__"), str):
    # tests/characterization/_legacy_env.py puts a stub PyQt5 in sys.modules
    pytest.skip("PyQt5 is a stub here", allow_module_level=True)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def run(app, monkeypatch):
    tree = ast.parse(open(SRC, encoding="utf-8").read(), filename=SRC)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CdePanel")
    fn = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "showPanelMenu"]
    ns = {"QtWidgets": QtWidgets, "QtCore": QtCore, "QtGui": QtGui,
          "restartPanel": lambda: None, "exitProgram": lambda: None}
    exec(compile(ast.Module(body=fn, type_ignores=[]), SRC, "exec"), ns)
    monkeypatch.setattr(QtWidgets.QMenu, "exec_",
                        lambda m, *a: next(x for x in m.actions() if x.text() == "Window List..."))

    def go(folded, pos, above):
        calls = []

        class Panel(QtWidgets.QWidget):
            def showWindowList(self, pos=None):
                calls.append(pos)

        panel = Panel()
        panel.strip = types.SimpleNamespace(isVisible=lambda: folded)
        ns["showPanelMenu"](panel, pos, above)
        return calls

    return go


def test_folded_strip_menu_opens_window_list_at_the_strip(run):
    at = QtCore.QPoint(10, 890)      # the strip's left end, as PanelStrip passes it
    assert run(True, at, True) == [at]


def test_panel_handle_menu_keeps_the_default_place(run):
    assert run(False, QtCore.QPoint(10, 700), False) == [None]
