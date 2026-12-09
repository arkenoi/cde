#!/usr/bin/env python3
"""Qt 6 palette for the CDE theme.

Qt's gtk3 platform theme (QT_QPA_PLATFORMTHEME=gtk3) derives Qt colours from the
GTK theme, but for the CDE theme that comes out all slate. Since Qt 6.5 it can
load fixed colours from a JSON file instead (QT_GUI_GTK_JSON). This writes that
file from the CDE colour sets in gtk-3.20/cdecolors.css, using the same roles as
the GTK theme: chrome = set 5, text fields/lists = set 4, selection = set 6.

  QtPalette.py CDECOLORS_CSS OUT_JSON
SPDX-License-Identifier: MIT
"""
import json
import os
import re
import sys


def read_sets(css_path):
    sets = {}
    for name, n, val in re.findall(r"@define-color\s+(bg|fg|ts|bs|sel)_color_(\d)\s+(#[0-9a-fA-F]{6})", open(css_path).read()):
        sets.setdefault(int(n), {})[name] = val.lower()
    return sets


def palette_json(sets):
    c, f, s = sets[5], sets[4], sets[6]   # chrome, fields, selection
    disabled_chrome = c["sel"] if c["sel"] != c["bg"] else c["bs"]

    def fixed(color, group="All", scheme="Unknown"):
        return {"ColorGroup": group, "ColorScheme": scheme, "SourceType": "Fixed",
                "SourceData": {"FixedBrush": {"Color": color, "Height": 0, "Width": 0}}}

    def role(normal, disabled=None):
        # list every colour scheme: Qt matches widget palettes per scheme
        out = []
        for scheme in ("Unknown", "Light", "Dark"):
            if disabled:
                out += [fixed(normal, "Active", scheme), fixed(normal, "Inactive", scheme),
                        fixed(disabled, "Disabled", scheme)]
            else:
                out.append(fixed(normal, "All", scheme))
        return out

    system = {
        "Window": role(c["bg"]), "WindowText": role(c["fg"], c["bs"]),
        "Button": role(c["bg"]), "ButtonText": role(c["fg"], c["bs"]),
        "Light": role(c["ts"]), "Midlight": role(c["ts"]), "Mid": role(disabled_chrome),
        "Dark": role(c["bs"]), "Shadow": role(c["bs"]),
        # general Base/Text stay chrome-coloured: Qt draws combo boxes with Button + Text
        # and has no per-class combo palette. Lists, entries and editors get the
        # slate field colours through their own palettes below.
        "Base": role(c["ts"]), "AlternateBase": role(c["ts"]), "Text": role(c["fg"], c["bs"]),
        "PlaceholderText": role(c["bs"]),
        "Highlight": role(s["bg"]), "HighlightedText": role(s["fg"]),
        "ToolTipBase": role(c["ts"]), "ToolTipText": role(c["fg"]),
        "BrightText": role("#ffffff"), "Link": role(s["bs"]), "LinkVisited": role(s["sel"]),
    }
    field = {"Base": role(f["bg"]), "Text": role(f["fg"], f["ts"]), "PlaceholderText": role(f["ts"]),
             "Highlight": role(s["bg"]), "HighlightedText": role(s["fg"])}
    chrome_text = {"WindowText": role(c["fg"], c["bs"]), "ButtonText": role(c["fg"], c["bs"]),
                   "Text": role(c["fg"], c["bs"])}
    return {"QtGtk3Palettes": {
        "SystemPalette": system,
        "LabelPalette": {"WindowText": role(c["fg"], c["bs"])},
        "TabBarPalette": {"WindowText": role(c["fg"], c["bs"])},
        "MenuPalette": {"ButtonText": role(c["fg"], c["bs"])},
        "GroupBoxPalette": dict(chrome_text),
        "CheckBoxPalette": {"Base": role(c["bg"]), "Text": role(c["fg"], c["bs"]), "WindowText": role(c["fg"], c["bs"])},
        "RadioButtonPalette": {"Base": role(c["bg"]), "Text": role(c["fg"], c["bs"]), "WindowText": role(c["fg"], c["bs"])},
        "TextLineEditPalette": field,
        "TextEditPalette": field,
        "ItemViewPalette": dict(field, AlternateBase=role(f["bg"])),
        "HeaderPalette": {"Button": role(f["sel"]), "ButtonText": role(f["fg"], f["ts"]),
                          "Light": role(f["ts"]), "Midlight": role(f["ts"]), "Dark": role(f["bs"]), "Shadow": role(f["bs"])},
        "MenuBarPalette": {"Window": role(s["bg"]), "Button": role(s["bg"]), "ButtonText": role(s["fg"], s["ts"]),
                           "WindowText": role(s["fg"], s["ts"]), "Light": role(s["ts"]), "Dark": role(s["bs"])},
    }}


def write(css_path, out_path):
    data = palette_json(read_sets(css_path))
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, out_path)


if __name__ == "__main__":
    write(sys.argv[1], sys.argv[2])
